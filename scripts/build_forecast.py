"""Fit the Premium team forecast offline or publish it alongside a Supabase revision."""
import argparse
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
import gzip
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from psycopg.types.json import Jsonb

from supabase_data import load_config, local_snapshot
from scheduled_sync import ALLOWED, Store, SYNC_LOCK, utcnow
from fetch_org_standings import COMPETITIONS
import cloud_store
import csv_stats
import fetch_provider
import forecast_models as models
import forecasting
import premium_stats
import standings
import upcoming
from entity_identity import identity


def schedule(raw, now, teams):
    """Only keep validated competition, names and kickoff, without other provider fields."""
    clubs = {(r['league'],r['season'],r['team']) for r in teams}
    aliases = {(league,season,standings.ORG_NAMES.get(league,{}).get(name,name).casefold()):name
               for league,season,name in clubs}
    start = now.date()
    until = start + timedelta(days=10)
    if raw.get('resultSet',{}).get('count') != len(raw['matches']):
        raise ValueError('Incomplete calendar response')
    fixtures = []
    for row in raw['matches']:
        league = COMPETITIONS.get(row['competition']['code'])
        if not league or row['status'] not in ('TIMED','SCHEDULED'):
            continue
        year = date.fromisoformat(row['season']['startDate']).year
        season = f'{year}/{year+1}'
        kickoff = datetime.fromisoformat(row['utcDate']).astimezone(timezone.utc)
        if not start <= kickoff.date() < until:
            continue
        names = []
        for field in ('homeTeam','awayTeam'):
            team = row[field]
            mapped = {aliases[league,season,label.casefold()] for label in (team.get('name'),team.get('shortName'))
                      if label and (league,season,label.casefold()) in aliases}
            if len(mapped) != 1:
                raise ValueError('Unknown or ambiguous team')
            names.append(mapped.pop())
        if names[0] == names[1] or type(row['id']) is not int:
            raise ValueError('Invalid fixture')
        fixtures.append(dict(league=league,season=season,id=str(row['id']),date=kickoff.date().isoformat(),
                             home=names[0],away=names[1],fetched_at=now.isoformat(),
                             kickoff=kickoff.isoformat() if row['status']=='TIMED' else None))
    if not fixtures:
        raise ValueError('Empty calendar')
    return {'from':start.isoformat(),'until':until.isoformat(),'fixtures':fixtures}


def calendar_for(snapshot, now, store, refresh):
    previous = (snapshot.get('forecast') or {}).get('calendar')
    if previous and previous['from']==now.date().isoformat():
        return previous
    if not refresh:
        return previous
    if store is None:
        raise ValueError('Schedule refresh requires shared budget')
    fetch_provider.load_env()
    token = os.environ.get('FOOTBALL_DATA_ORG','').strip()
    if not token:
        print('Calendar key unavailable. Using saved fixtures.')
        return previous
    start = now.date()
    end = start + timedelta(days=10)
    try:
        response = store.fetch('football-data.org',
            f'https://api.football-data.org/v4/matches?dateFrom={start}&dateTo={end}',
            {'X-Auth-Token':token,'Accept':'application/json','User-Agent':'MyComboDataSync/1.0'})
        return schedule(json.loads(response),now,snapshot['teams'])
    except (OSError,ValueError,TypeError,KeyError,RuntimeError) as exc:
        print('::warning::Using saved calendar. Refresh failed ('+type(exc).__name__+').')
        return previous


def odds_from(paths):
    odds = {}
    _,warnings = csv_stats.load_rows(paths,odds=odds)
    if warnings:
        raise ValueError('Invalid result file')
    return odds


def stored_odds(conn):
    # A runner may start without local CSVs, e.g. after the recovery job skips acquisition.
    with TemporaryDirectory() as directory:
        for path,blob in conn.execute("SELECT path,payload FROM football.sync_cache WHERE path LIKE 'data/raw/%.csv'"):
            if not ALLOWED.fullmatch(path):
                raise ValueError('Unexpected cached result file')
            (Path(directory)/Path(path).name).write_bytes(gzip.decompress(blob))
        return odds_from(csv_stats.files(Path(directory)))


def build(snapshot, odds, now, calendar):
    cutoff = now.date().isoformat()
    _,rows,_ = premium_stats.observations(snapshot)
    games = models.matches(rows,cutoff,odds)
    if not games:
        raise ValueError('No valid pre-match history')
    states = models.features_by_date(games)
    models.validate(games)
    model = models.fit_ml(games)
    by_league = defaultdict(list)
    for game in games:
        by_league[game['league'],game['season']].append(game)
    schedule_rows = upcoming.reconcile(snapshot.get('upcoming',[]),calendar)
    limit = (now.date()+timedelta(days=35)).isoformat()
    leagues = []
    for (league,season),past in sorted(by_league.items()):
        state = states[league,season]
        clubs = {name:dict(elo=round(rating,1), played=state.count[name],
                           entity=identity(dict(league=league,season=season,team=name),'teams'))
                 for name,rating in state.elo.items()}
        history = [{key:g[key] for key in ('date','home','away','goals','odds')} for g in reversed(past)]
        dc = models.fit_dc(past,cutoff) if len(past)>=30 else None
        fixtures = []
        played = {(g['date'],g['home'],g['away']) for g in past}
        for g in sorted(schedule_rows,key=lambda r:(r['date'],r.get('kickoff') or '',str(r['id']))):
            if (g['league'],g['season']) != (league,season) or not cutoff <= g['date'] <= limit:
                continue
            if (g['date'],g['home'],g['away']) in played or g['home']==g['away']:
                continue
            match = {k:g.get(k) for k in ('date','home','away','kickoff','fetched_at')}
            match['clubs'] = [clubs.get(g['home']),clubs.get(g['away'])]
            features = state.features(g)
            if features and dc:
                match['dc'] = dc(g)
                match['features'] = features
                match['patterns'] = [state.patterns(g['home'],g['away']),
                                     state.patterns(g['away'],g['home'])]
                if model is not None:
                    match['ml'],match['factors'] = models.predict_ml(model,features)
            fixtures.append(match)
        leagues.append(dict(league=league,season=season,clubs=clubs,history=history,
                            validation=models.validation_summary(past),latest=past[-1]['date'],fixtures=fixtures))
    return dict(cutoff=cutoff,trained=now.isoformat(),calendar=calendar,leagues=leagues,
                samples=sum(bool(g['features']) for g in games))


def save_local(bundle):
    target = forecasting.REPORT
    target.parent.mkdir(parents=True,exist_ok=True)
    tmp = target.with_suffix('.tmp')
    tmp.write_text(json.dumps(bundle,allow_nan=False),encoding='utf-8')
    tmp.replace(target)


def publish(conn, bundle, snapshot):
    previous = snapshot.get('forecast') or {}
    revision = snapshot['revision']
    if (previous.get('revision') == revision and previous.get('cutoff') == bundle['cutoff']
            and all(previous.get(k)==v for k,v in bundle.items() if k!='trained')):
        return previous
    if previous.get('leagues') and not any(g['odds'] for l in bundle['leagues'] for g in l['history']):
        raise ValueError('Missing cached odds')
    bundle['revision'] = revision+1
    # Preserve all other metadata. Never publish over a concurrently imported dataset.
    updated = conn.execute(
        "UPDATE football.dataset_state SET metadata=jsonb_set(metadata,'{forecast}',%s),"
        " revision=revision+1,updated_at=now() WHERE id=1 AND revision=%s RETURNING revision",
        [Jsonb(bundle,dumps=lambda d:json.dumps(d,allow_nan=False)),revision]).fetchone()
    if not updated:
        raise RuntimeError('Archive changed during training')
    return bundle


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--publish',action='store_true',help='Use Supabase results and publish the fitted estimates')
    parser.add_argument('--refresh-schedule',action='store_true',help='One budgeted calendar request per UTC day')
    args = parser.parse_args()
    now = utcnow()
    if args.publish:
        load_config()
        with cloud_store.connect('FOOTBALL_IMPORT_DATABASE_URL') as conn:
            conn.autocommit = True
            if conn.info.host.endswith('.pooler.supabase.com') and conn.info.port==6543:
                raise ValueError('Session pooler required')
            if not conn.execute('SELECT pg_try_advisory_lock(%s)',[SYNC_LOCK]).fetchone()[0]:
                raise RuntimeError('Another import is active')
            snapshot = cloud_store.read_snapshot('FOOTBALL_IMPORT_DATABASE_URL')
            calendar = calendar_for(snapshot,now,Store(conn),args.refresh_schedule)
            bundle = build(snapshot,stored_odds(conn),now,calendar)
            bundle = publish(conn,bundle,snapshot)
    else:
        if args.refresh_schedule:
            parser.error('--refresh-schedule requires --publish')
        calendar = (forecasting.local() or {}).get('calendar')
        bundle = build(local_snapshot(),odds_from(csv_stats.files()),now,calendar)
    if not os.getenv('GITHUB_ACTIONS'):
        save_local(bundle)
    for league in bundle['leagues']:
        print(league['league'],league['season'],'games',len(league['history']),
              'prices',sum(bool(g['odds']) for g in league['history']),
              'projections',sum('dc' in g for g in league['fixtures']))


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        sys.exit('Forecast build failed ('+type(exc).__name__+').')
