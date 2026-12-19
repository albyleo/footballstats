"""Import completed match reports matched against the production results archive."""
import argparse
from collections import Counter
from datetime import datetime, timezone, timedelta
import json
import os
from pathlib import Path
import re
import sys
import time
from urllib.error import HTTPError
from urllib.parse import quote

from psycopg.types.json import Jsonb

import check_pitchapi as pitch
from supabase_data import ROOT, connect, load_config
from scheduled_sync import Store, retry_delay, utcnow
from sync_diff import SYNC_LOCK
from csv_stats import LEAGUES, fixture_id
from fetch_org_standings import COMPETITIONS
import fetch_provider
import standings
from pitch_stats import REPORTS

LEAGUE_IDS = {'I1':'l_0ALvwF', 'E0':'l_4WFCIZ', 'SP1':'l_0ErfuF',
              'D1':'l_1Isor4', 'F1':'l_3FJFUl', 'P1':'l_4QexZg'}
# Explicit equivalences for club names in the results archive.
ALIASES = {
    'AFC Bournemouth':'Bournemouth', 'Brighton & Hove Albion':'Brighton',
    'Coventry City':'Coventry', 'Hull City':'Hull', 'Ipswich Town':'Ipswich',
    'Leeds United':'Leeds', 'Manchester City':'Man City', 'Manchester United':'Man United',
    'Newcastle United':'Newcastle', 'Nottingham Forest':"Nott'm Forest", 'Tottenham Hotspur':'Tottenham',
    '1. FC Köln':'FC Koln', 'Bayer Leverkusen':'Leverkusen', 'Bayern München':'Bayern Munich',
    'Borussia Dortmund':'Dortmund', 'Borussia Mönchengladbach':"M'gladbach",
    'Eintracht Frankfurt':'Ein Frankfurt', 'Hamburger SV':'Hamburg', 'Mainz 05':'Mainz',
    'VfB Stuttgart':'Stuttgart', 'Paris Saint-Germain':'Paris SG', 'Athletic Club':'Ath Bilbao',
    'Atlético Madrid':'Ath Madrid', 'Celta Vigo':'Celta', 'Deportivo A Coruña':'La Coruna',
    'Deportivo Alavés':'Alaves', 'Espanyol':'Espanol', 'Racing Santander':'Santander',
    'Rayo Vallecano':'Vallecano', 'Real Betis':'Betis', 'Real Sociedad':'Sociedad',
    'Braga':'Sp Braga', 'Casa Pia AC':'Casa Pia', 'Estrela da Amadora':'Estrela',
    'FC Porto':'Porto', 'Sporting CP':'Sp Lisbon', 'Vitória de Guimarães':'Guimaraes',
}
CACHE = ROOT / 'data/providers/pitchapi/pilot'


def club(name):
    return pitch.normalized(ALIASES.get(name, name)).strip()


def get_json(store, path, filename, key, *, catalog=False):
    file = CACHE / filename
    if file.exists() and (not catalog or
            datetime.fromtimestamp(file.stat().st_mtime, timezone.utc).date() == utcnow().date()):
        return json.loads(file.read_bytes())
    store.reserve('pitchapi')
    delay = 0.5 - (time.monotonic() - store.last_request)
    if delay > 0:
        time.sleep(delay)
    store.last_request = time.monotonic()
    try:
        result = pitch.get(path, key)
    except HTTPError as exc:
        if exc.code in (401,403,429,503):
            now = utcnow()
            store.set('cooldown:pitchapi', now.timestamp() + retry_delay(exc.headers.get('Retry-After'), now))
        raise
    content = json.dumps(result, ensure_ascii=True, allow_nan=False)
    if key in content:
        raise ValueError('Unexpected credential echo')
    file.parent.mkdir(parents=True, exist_ok=True)
    temporary = file.with_suffix('.tmp')
    temporary.write_text(content, encoding='utf-8')
    temporary.replace(file)
    return result


def recent_results(data, teams, now, year):
    """Keep only identifiable matches, never infer a score from the schedule."""
    season = f'{year}/{year+1}'
    names = {}
    for row in teams:
        league = row['league']
        for name in (row['team'],row['opponent']):
            label = standings.ORG_NAMES.get(league,{}).get(name,name)
            names.setdefault((league,label.casefold()),set()).add(name)
    if data['resultSet']['count'] != len(data['matches']):
        raise ValueError('Incomplete result list')
    recent = []
    for game in data['matches']:
        league = COMPETITIONS.get(game['competition']['code'])
        if not league or game['status'] not in ('FINISHED','TIMED'):
            continue
        kickoff = datetime.fromisoformat(game['utcDate']).astimezone(timezone.utc)
        if not now-timedelta(days=8) <= kickoff <= now or int(game['season']['startDate'][:4]) != year:
            continue
        sides = []
        for side in ('homeTeam','awayTeam'):
            labels = [game[side].get(k) for k in ('shortName','name')]
            sides.append({n for label in labels if label for n in names.get((league,label.casefold()),())})
        if any(len(side)!=1 for side in sides) or sides[0]==sides[1]:
            continue
        home,away = [side.pop() for side in sides]
        day = kickoff.date().isoformat()
        ft,ht = None,[None,None]
        if game['status']=='FINISHED':
            ft = [game['score']['fullTime'][s] for s in ('home','away')]
            if not all(type(n) is int and 0 <= n <= 50 for n in ft):
                continue
            half = [(game['score'].get('halfTime') or {}).get(s) for s in ('home','away')]
            if all(type(n) is int and 0 <= n <= f for n,f in zip(half,ft)):
                ht = half
        elif kickoff.date()!=now.date() or kickoff+timedelta(minutes=90)>now:
            continue
        code = next(c for c in LEAGUE_IDS if LEAGUES[c][0]==league)
        recent.append(dict(league=league,season=season,date=day,team=home,opponent=away,
                           fixture=fixture_id(code,day,home,away),halftime_audit={'ft':ft,'ht':ht},
                           early=dict(code=code,ht=ht,official_id=game['id'],score_verified=ft is not None)))
    return recent


def recent_catalog(store, teams, year):
    now = utcnow()
    if year != (now.year if now.month >= 7 else now.year-1):
        return []
    cached = store.get('recent:football-data.org') or {}
    if cached.get('day') == now.date().isoformat():
        return cached['rows']
    fetch_provider.load_env()
    token = os.environ.get('FOOTBALL_DATA_ORG','').strip()
    if not token:
        return []
    start, end = now.date()-timedelta(days=7), now.date()+timedelta(days=1)
    raw = store.fetch('football-data.org',
        f'https://api.football-data.org/v4/matches?dateFrom={start}&dateTo={end}',
        {'X-Auth-Token':token,'Accept':'application/json','User-Agent':'MyComboDataSync/1.0'})
    rows = recent_results(json.loads(raw),teams,now,year)
    store.set('recent:football-data.org',dict(day=now.date().isoformat(),rows=rows))
    return rows


def confirmed_today(listing, match, lid):
    # A timed fixture alone is not evidence that the game has finished.
    if listing.get('date') != match['date']:
        return False
    pair = [m for m in listing['matches'] if m.get('id')==match['id']]
    return (len(pair)==1 and pair[0]['league']['id']==lid and pair[0]['status']=='finished'
            and pair[0]['time_utc']==match['time_utc'] and match['time_utc'][:10]==match['date']
            and all(pair[0][s+'_team']['id']==match[s+'_team']['id']
                    and type(pair[0]['score_'+s]) is int and pair[0]['score_'+s]==match['score_'+s]
                    for s in ('home','away')))


def candidates(conn, store, key, year, max_requests=240):
    season = f'{year}/{year+1}'
    teams = [r[0] for r in conn.execute(
        "select t.payload from football.team_match_stats t join football.fixtures f on "
        "(t.provider,t.fixture_id)=(f.provider,f.id) where f.season=%s and f.provider='football-data.co.uk' "
        "and t.payload->>'venue'='home'", [season])]
    indexed = {(r['league'], r['date'], club(r['team']), club(r['opponent'])):r for r in teams}
    try:
        recent = recent_catalog(store,teams,year)
    except (OSError,ValueError,TypeError,KeyError,RuntimeError) as exc:
        print('::warning::Recent schedule unavailable. Using archived results.',type(exc).__name__)
        recent = []
    pairs = {(r['league'],r['team'],r['opponent']) for r in teams}
    for r in recent:
        if (r['league'],r['team'],r['opponent']) not in pairs:
            indexed[r['league'],r['date'],club(r['team']),club(r['opponent'])] = r
    covered = set(conn.execute(
        "select distinct f.league, f.match_date::text, p.payload->>'team' from football.player_match_stats p "
        "join football.fixtures f on (p.provider,p.fixture_id)=(f.provider,f.id) where f.season=%s "
        "and (p.payload->>'minutes')::numeric>0 group by 1,2,3 having count(*)>=11", [season]).fetchall())
    saved = {r[0] for r in conn.execute("select csv_fixture from football.pitch_match_archive")}
    targets, unmatched = [], Counter()
    for code, lid in LEAGUE_IDS.items():
        league = LEAGUES[code][0]
        if not any(r['league'] == league and r['fixture'] not in saved for r in indexed.values()):
            continue
        if store.calls['pitchapi'] >= max_requests:
            break
        data = get_json(store, f'leagues/{lid}/matches?season={quote(season,safe="")}',
                        f'{lid}-{year}.json', key, catalog=True)
        if data['league']['id'] != lid or data['league']['season'] != season:
            raise ValueError('League/season mismatch')
        for m in data['matches']:
            if m['status'] != 'finished':
                continue
            day = m['date']
            r = indexed.get((league, day, club(m['home_team']['name']), club(m['away_team']['name'])))
            score = [m['score_home'],m['score_away']]
            if not r or not all(type(n) is int and 0 <= n <= 50 for n in score):
                unmatched[league] += 1
                continue
            if r['fixture'] in saved:
                continue
            if r.get('early') and not r['early']['score_verified']:
                if store.calls['pitchapi'] >= max_requests:
                    continue
                listing = get_json(store,'date/'+day,'date-'+day+'.json',key,catalog=True)
                if not confirmed_today(listing,m,lid):
                    unmatched[league] += 1
                    continue
            elif r['halftime_audit']['ft'] != score:
                unmatched[league] += 1
                continue
            both_covered = all((league,day,name) in covered for name in (r['team'],r['opponent']))
            targets.append((not both_covered, day, r, m))
    print('Finished games without matching archived result:', dict(unmatched), flush=True)
    return sorted(targets, key=lambda t:(t[0],t[1]), reverse=True)


def persist(conn, report, fixture):
    with conn.transaction():
        changed = conn.execute(
            'insert into football.pitch_match_archive(fixture_id,csv_fixture,payload) values(%s,%s,%s) '
            'on conflict(fixture_id) do update set payload=excluded.payload,acquired_at=now() '
            'where football.pitch_match_archive.csv_fixture=excluded.csv_fixture and '
            'football.pitch_match_archive.payload is distinct from excluded.payload returning fixture_id',
            [report['fixture'],fixture,Jsonb(report)]).fetchone()
        if changed:
            conn.execute('update football.dataset_state set revision=revision+1,updated_at=now() where id=1')


def restore_reports(conn):
    """Keep offline reports separate from raw replies and the legacy import."""
    REPORTS.mkdir(exist_ok=True,parents=True)
    for mid, report, acquired in conn.execute(
            'select fixture_id,payload,acquired_at from football.pitch_match_archive'):
        if not re.fullmatch(r'm_[A-Za-z0-9_-]{1,64}',mid):
            raise ValueError('Invalid fixture id')
        path = REPORTS / (mid+'.json')
        content = json.dumps(dict(report,acquired_at=acquired.isoformat()),ensure_ascii=True)
        if not path.exists() or path.read_text(encoding='utf-8') != content:
            tmp = path.with_suffix('.tmp')
            tmp.write_text(content,encoding='utf-8')
            tmp.replace(path)


def run(conn, key, year, max_requests):
    if conn.info.host.endswith('.pooler.supabase.com') and conn.info.port == 6543:
        raise ValueError('Use the session pooler on port 5432')
    if not conn.execute('select pg_try_advisory_lock(%s)', [SYNC_LOCK]).fetchone()[0]:
        print('Another import is active.'); return 1
    store = Store(conn)
    targets = candidates(conn, store, key, year, max_requests)
    print('Pending fixtures:',len(targets),'without full player coverage:',sum(t[0] for t in targets),flush=True)
    imported, invalid, deferred = Counter(), Counter(), 0
    for missing, day, row, m in targets:
        mid = m['id']
        if not re.fullmatch(r'm_[A-Za-z0-9_-]{1,64}', mid):
            raise ValueError('Invalid fixture id')
        if store.calls['pitchapi'] + 3 > max_requests:
            break
        retry_key = 'pitch-retry:'+mid
        if store.get(retry_key, 0) > utcnow().timestamp():
            deferred += 1
            continue
        try:
            items = [get_json(store, f'matches/{mid}/{kind}', f'{mid}-{kind}.json', key)
                     for kind in ('lineups','players','stats')]
            report = pitch.observations(day, m, *items, row['league'], row['season'])
        except (ValueError, KeyError, TypeError, AttributeError, HTTPError) as exc:
            if isinstance(exc,HTTPError) and exc.code != 404:
                raise
            invalid[type(exc).__name__] += 1
            print('Incomplete sheet:',row['league'],day,mid,type(exc).__name__,flush=True)
            store.set(retry_key, utcnow().timestamp() + 86400)
            for kind in ('lineups','players','stats'):
                (CACHE / f'{mid}-{kind}.json').unlink(missing_ok=True)
            continue
        report['home'], report['away'] = row['team'], row['opponent']
        if 'early' in row:
            report['early'] = row['early']
        persist(conn, report, row['fixture'])
        imported[row['league']] += 1
        if sum(imported.values()) % 10 == 0:
            print('Saved:',dict(imported),flush=True)
    summary = dict(imported=dict(imported),requests=store.calls['pitchapi'],invalid=dict(invalid),
                   deferred=deferred,remaining=len(targets)-sum(imported.values()))
    print(json.dumps(summary),flush=True)
    if summary_path := os.getenv('GITHUB_STEP_SUMMARY'):
        with Path(summary_path).open('a', encoding='utf-8') as stream:
            stream.write('### PitchAPI\n\n`'+json.dumps(summary)+'`\n')
    if not os.getenv('GITHUB_ACTIONS'):
        restore_reports(conn)
    return int(bool(invalid))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    now = utcnow()
    parser.add_argument('--season',type=int,default=now.year if now.month >= 7 else now.year-1)
    parser.add_argument('--max-requests',type=int,default=240)
    args = parser.parse_args()
    if not 6 <= args.max_requests <= 3000:
        parser.error('max-requests must be 6..3000')
    load_config()
    with connect('FOOTBALL_IMPORT_DATABASE_URL') as conn:
        conn.autocommit = True
        return run(conn, pitch.api_key(), args.season, args.max_requests)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except HTTPError as exc:
        sys.exit(f'PitchAPI HTTP {exc.code}. Progress already saved.')
    except Exception as exc:
        # Connection errors and HTTP exceptions can contain private details.
        sys.exit(f'PitchAPI sync stopped ({type(exc).__name__}). Progress already saved.')
