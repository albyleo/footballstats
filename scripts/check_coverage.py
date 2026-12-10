"""Audit what the web application can actually read after all imports."""
import os
from pathlib import Path
from collections import Counter, defaultdict

from supabase_data import load_config
from cloud_store import read_snapshot
from premium_stats import observations
from pitch_stats import appeared


def coverage(snapshot):
    players, teams, _ = observations(snapshot)
    counts = Counter((p.get('fixture_provider',p['provider']),p['fixture'],p['team'])
                     for p in players if appeared(p))
    groups = defaultdict(list)
    for row in teams:
        groups[row['league'],row['season']].append(row)
    for (league,season),rows in sorted(groups.items()):
        games = defaultdict(list)
        for row in rows:
            games[row['provider'],row['fixture']].append(row)
        complete = [pair[0]['date'] for key,pair in games.items()
                    if len(pair)==2 and all(counts[(*key,r['team'])]>=11 for r in pair)]
        yield dict(league=league,season=season,teams=len({r['team'] for r in rows}),
                   matches=len(games),covered=len(complete),latest=max(r['date'] for r in rows),
                   latest_players=max(complete,default=None),
                   xg=sum(r['stats'].get('xg') is not None for r in rows),team_rows=len(rows))


def main():
    load_config()
    snapshot = read_snapshot('FOOTBALL_IMPORT_DATABASE_URL')
    lines = ['## Copertura Supabase', '',
             '| Campionato | Stagione | Squadre | Gare con almeno 11 giocatori per parte | Ultima gara | Ultimo tabellino | xG squadra |',
             '|---|---|---:|---:|---|---|---:|']
    stale = []
    for r in coverage(snapshot):
        lines.append('| {league} | {season} | {teams} | {covered}/{matches} | {latest} | {latest_players} | {xg}/{team_rows} |'.format(**r))
        if r['latest'] != r['latest_players']:
            stale.append(r['league'])
    print('\n'.join(lines))
    if target := os.getenv('GITHUB_STEP_SUMMARY'):
        with Path(target).open('a',encoding='utf-8') as stream:
            stream.write('\n'.join(lines)+'\n')
    if not snapshot['teams'] or stale:
        raise SystemExit('Verificare le ultime presenze in archivio. '+', '.join(stale))


if __name__ == '__main__':
    main()
