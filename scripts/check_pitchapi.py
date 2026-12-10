"""Acquire completed Real Madrid fixtures into the private local PitchAPI cache."""
import argparse
import csv
import json
import math
import os
from pathlib import Path
import re
import sys
import time
import unicodedata
from urllib.error import HTTPError, URLError
from urllib.request import build_opener, HTTPRedirectHandler, Request

ROOT = Path(__file__).resolve().parents[1]
# Use both teams and the venue to disambiguate fixtures on the same day.
FIXTURES = {
    '2026-11-01': {'racing santander', 'racing de santander', 'racing'},
    '2026-11-07': {'valencia', 'valencia cf'},
    '2026-11-21': {'celta vigo', 'rc celta', 'celta', 'celta de vigo'},
    '2026-11-28': {'alaves', 'deportivo alaves'},
    '2026-12-06': {'athletic club', 'athletic bilbao'},
    '2026-12-02': {'real sociedad', 'real sociedad de futbol'},
}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise ValueError('Redirect refused')


def api_key():
    key = os.getenv('PITCHAPI_API_KEY', '').strip()
    if not key and (ROOT / '.env').exists():
        for line in (ROOT / '.env').read_text(encoding='utf-8-sig').splitlines():
            name, sep, value = line.partition('=')
            if sep and name.strip() == 'PITCHAPI_API_KEY':
                key = value.strip().strip('"\'')
    if not key:
        raise ValueError('Configura PITCHAPI_API_KEY nel file .env locale.')
    return key


def get(path, key):
    req = Request('https://api.pitchapi.dev/v1/' + path,
                  headers={'X-API-KEY': key, 'Accept': 'application/json', 'User-Agent': 'MyComboDataSync/1.0'})
    with build_opener(NoRedirect()).open(req, timeout=20) as res:
        if res.status != 200 or res.headers.get_content_type() != 'application/json':
            raise ValueError('Expected JSON response')
        raw = res.read(4_194_305)
    if len(raw) > 4_194_304:
        raise ValueError('Response too large')
    return json.loads(raw)['data']


def cached(path, key):
    cache = ROOT / 'data/providers/pitchapi/pilot'
    if not re.fullmatch(r'date/[0-9-]{10}|matches/m_[A-Za-z0-9_-]{1,64}/(?:players|lineups|shots|stats)', path):
        raise ValueError('Unexpected endpoint')
    filename = path.removeprefix('matches/').replace('/', '-') + '.json'
    target = cache / filename
    if target.exists():
        return json.loads(target.read_bytes())
    time.sleep(0.5)
    data = get(path, key)
    content = json.dumps(data, ensure_ascii=True)
    if key in content:
        raise ValueError('Unexpected credential echo')
    cache.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix('.tmp')
    tmp.write_text(content, encoding='utf-8')
    tmp.replace(target)
    return data


def archived_game(day):
    y, m, d = day.split('-')
    with (ROOT / 'data/raw/SP1_2026-27.csv').open(encoding='utf-8-sig', newline='') as stream:
        return next(r for r in csv.DictReader(stream) if r['Date'] == f'{d}/{m}/{y}'
                    and 'Real Madrid' in (r['HomeTeam'], r['AwayTeam']))


def normalized(s):
    return ''.join(c for c in unicodedata.normalize('NFKD', s.casefold()) if not unicodedata.combining(c))


def observations(day, match, lineups, players, totals, league, season):
    """Keep unknown minutes null when a start or on-field action confirms play."""
    if lineups.get('match_id') != match['id'] or totals.get('match_id') != match['id']:
        raise ValueError('Fixture mismatch')
    clubs = {match[side+'_team']['id']: side for side in ('home', 'away')}
    if len(clubs) != 2 or not all(isinstance(tid,str) and tid for tid in clubs):
        raise ValueError('Invalid teams')
    starters = {}
    for tid, side in clubs.items():
        xi = lineups[side]['starters']
        ids = {p['player_id'] for p in xi}
        if lineups[side].get('confirmed') is not True or len(ids) != 11 or len(xi) != 11:
            raise ValueError('Incomplete starting lineup')
        starters[tid] = ids
    fields = {'goals':'goals', 'assists':'assists', 'total_shots':'shots-total',
              'ShotsOnTarget':'shots-on-target', 'expected_goals':'xg', 'expected_assists':'xa',
              'expected_goals_non_penalty':'npxg', 'fouls':'fouls', 'was_fouled':'fouls-drawn'}
    observed, seen = [], set()
    for row in players:
        pid, tid = row['player']['id'], row['team_id']
        if (not isinstance(pid,str) or not pid or pid in seen or tid not in clubs
                or not isinstance(row['player']['name'],str) or not row['player']['name'].strip()):
            raise ValueError('Unexpected player or team')
        seen.add(pid)
        values = {v['key']:v['stat']['value'] for group in row['stats'] for v in group['stats'].values()
                  if v.get('key') and v['stat'].get('type') in ('integer','double')
                  and type(v['stat'].get('value')) in (int,float) and math.isfinite(v['stat']['value'])}
        minutes = values.get('minutes_played')
        if minutes is None:
            active = any(values.get(k,0)>0 for k in ('touches','total_shots','goals','assists','saves'))
            if pid not in starters[tid] and not active:
                continue
        elif minutes <= 0:
            continue
        if (minutes or 0)>150 or any(values.get(field,0)<0 for field in fields):
            raise ValueError('Invalid individual statistic')
        observed.append(dict(player_id=pid, name=row['player']['name'], team_id=tid,
                             minutes=minutes, starter=pid in starters[tid],
                             stats={target:values.get(source) for source,target in fields.items()}))
    if any(not ids.issubset({p['player_id'] for p in observed if p['team_id']==tid})
           for tid,ids in starters.items()):
        raise ValueError('Missing starting player')
    full, = [period for period in totals['periods'] if period['period']=='All']
    raw = {item['key']:item for group in full['groups'] for item in group['items']}
    teams = []
    team_fields = {'expected_goals':'xg','total_shots':'shots-total','ShotsOnTarget':'shots-on-target',
                   'corners':'corners','yellow_cards':'yellowcards','fouls':'fouls'}
    for tid,side in clubs.items():
        other = 'away' if side=='home' else 'home'
        if totals[side+'_team']['id'] != tid or lineups[side+'_team']['id'] != tid:
            raise ValueError('Team identifiers disagree')
        def metric(source, venue):
            value = raw.get(source, {}).get(venue)
            return float(value) if value is not None and re.fullmatch(r'[0-9]{1,4}(?:\.[0-9]+)?',str(value)) else None
        stats = {target:metric(source,side) for source,target in team_fields.items()}
        stats.update(xga=metric('expected_goals',other), goals=match['score_'+side])
        teams.append(dict(id=tid, name=match[side+'_team']['name'], venue=side, stats=stats))
    return dict(provider='pitchapi',fixture=match['id'],league=league,season=season,
                  date=day, teams=teams, players=observed)


def save_observations(day, match, lineups, players, totals):
    report = observations(day, match, lineups, players, totals, 'La Liga', '2026/2027')
    target = ROOT/'data/providers/pitchapi/observations'/f'{day}-{match["id"]}.json'
    target.parent.mkdir(parents=True,exist_ok=True)
    tmp = target.with_suffix('.tmp')
    tmp.write_text(json.dumps(report,ensure_ascii=True,allow_nan=False),encoding='utf-8')
    tmp.replace(target)
    return len(report['players'])


def audit(day, key):
    listing = cached('date/' + day, key)
    if listing['date'] != day:
        raise ValueError('Unexpected fixture date')
    candidates = []
    for m in listing['matches']:
        home, away = (normalized(m[k]['name']) for k in ('home_team','away_team'))
        if normalized(m['league']['name']) not in ('la liga','laliga','laliga ea sports','la liga ea sports'):
            continue
        if ({home,away} & {'real madrid','real madrid cf'} and {home,away} & FIXTURES[day]
                and all(type(m[k]) is int for k in ('score_home','score_away'))):
            candidates.append(m)
    if len(candidates) != 1:
        return {'date': day, 'matching_scored_fixtures': len(candidates)}
    m = candidates[0]
    game = archived_game(day)
    if (m['status'] != 'finished' or (m['score_home'],m['score_away']) != (int(game['FTHG']),int(game['FTAG']))
            or (game['HomeTeam'] == 'Real Madrid') != (normalized(m['home_team']['name']) in ('real madrid','real madrid cf'))):
        raise ValueError('Fixture is unfinished or conflicts with the archived score/venue')
    mid = m['id']
    if not re.fullmatch(r'm_[A-Za-z0-9_-]{1,64}', mid):
        raise ValueError('Invalid match identifier')
    prefix = 'matches/' + mid
    lineups = cached(prefix + '/lineups', key)
    players = cached(prefix + '/players', key)
    shots = cached(prefix + '/shots', key)
    totals = cached(prefix + '/stats', key)
    if totals['match_id'] != mid:
        raise ValueError('Team stats fixture mismatch')
    if shots['match_id'] != mid or lineups['match_id'] != mid:
        raise ValueError('Fixture mismatch')
    side = 'home' if normalized(m['home_team']['name']) in ('real madrid','real madrid cf') else 'away'
    madrid_id = m[side+'_team']['id']
    mbappe = [p for p in players if p['team_id']==madrid_id and 'mbappe' in normalized(p['player']['name']).split()]
    lineup = lineups[side]
    starter = None
    if len(mbappe)==1 and lineup.get('confirmed') is True and len(lineup['starters'])==11:
        starter = any(p['player_id']==mbappe[0]['player']['id'] for p in lineup['starters'])
    observed = [s for period in shots['periods'] for s in period['shots']]
    # Count distinct shots in case multiple periods refer to the same event.
    unique = {s['id']:s for s in observed}
    with_xg = sum(type(s.get('expected_goals')) in (int,float) and math.isfinite(s['expected_goals'])
                  and 0 <= s['expected_goals'] <= 1 for s in unique.values())
    mbstats = {item['key']: item['stat'].get('value') for group in (mbappe[0]['stats'] if len(mbappe)==1 else [])
               for item in group['stats'].values() if item.get('key') and item['stat'].get('type') in ('integer','double')}
    team_xg = next(((item['home'],item['away']) for period in totals['periods'] if period['period']=='All'
                    for group in period['groups'] for item in group['items'] if item['key']=='expected_goals'), None)
    appearances = save_observations(day, m, lineups, players, totals)
    return dict(date=day, match_id=mid, appearances=appearances, home=m['home_team']['name'], away=m['away_team']['name'],
                score=[m['score_home'],m['score_away']], status=m['status'], player_rows=len(players),
                mbappe_stat_rows=len(mbappe), mbappe_confirmed_starter=starter,
                mbappe_stats={k: mbstats.get(k) for k in ('minutes_played','goals','total_shots','ShotsOnTarget','expected_goals','expected_assists')},
                team_xg_home_away=team_xg,
                shots=len(unique), shots_with_xg=with_xg)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--all', action='store_true', help='Check the six archived dates (up to 30 requests on a cold cache)')
    args = parser.parse_args()
    try:
        key = api_key()
        for day in sorted(FIXTURES) if args.all else ['2026-12-02']:
            print(json.dumps(audit(day,key), ensure_ascii=True))
    except HTTPError as exc:
        print(f'PitchAPI HTTP {exc.code}; stopped, no retry.', file=sys.stderr)
        return 1
    except (ValueError, KeyError, TypeError, URLError, TimeoutError) as exc:
        print('Pilot stopped: ' + ('Configura PITCHAPI_API_KEY in .env.' if not os.getenv('PITCHAPI_API_KEY') and str(exc).startswith('Configura') else type(exc).__name__),file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
