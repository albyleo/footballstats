"""Bounded football-data.org standings acquisition using the shared Store."""
import json
import os
from datetime import date
from fetch_understat import save
from sync_diff import checked_today

COMPETITIONS = {'SA': 'Serie A', 'PL': 'Premier League', 'PD': 'La Liga',
                'BL1': 'Bundesliga', 'FL1': 'Ligue 1', 'PPL': 'Primeira Liga'}


def normalize(payload, code):
    if not isinstance(payload, dict) or payload.get('competition', {}).get('code') != code:
        raise ValueError('Unexpected football-data.org competition')
    season = payload.get('season') or {}
    start = date.fromisoformat(season['startDate'])
    end = date.fromisoformat(season['endDate'])
    if not start < end or end.year != start.year + 1:
        raise ValueError('Invalid standings season')
    tables = [s for s in payload.get('standings', [])
              if s.get('type') == 'TOTAL' and s.get('stage') == 'REGULAR_SEASON' and s.get('group') in (None, '', 'Matchday')]
    if len(tables) != 1 or not tables[0].get('table'):
        raise ValueError('Missing or ambiguous overall standings')
    rows = []
    for row in tables[0]['table']:
        team = row['team']
        if type(row.get('position')) is not int or row['position'] < 1 or type(team.get('id')) is not int:
            raise ValueError('Invalid standings row')
        rows.append(dict(league=COMPETITIONS[code], season=f'{start.year}/{end.year}',
                         team_id=team['id'], names=[n for n in (team.get('name'), team.get('shortName')) if n],
                         position=row['position'], points=row.get('points'), played=row.get('playedGames')))
    # The official table may assign the same rank to two different clubs.
    if len({r['team_id'] for r in rows}) != len(rows):
        raise ValueError('Duplicate standings row')
    return rows, start.year


def download(store, root, now):
    token = os.environ.get('FOOTBALL_DATA_ORG', '').strip()
    if not token:
        raise ValueError('football-data.org: key missing; standings not refreshed')
    year = now.year if now.month >= 7 else now.year - 1
    skipped = []
    for code in COMPETITIONS:
        path = root / f'data/providers/football-data-org/standings-{code}-{year}.json'
        if path.exists() and checked_today(path.stat().st_mtime, now):
            continue
        raw = store.fetch('football-data.org',
            f'https://api.football-data.org/v4/competitions/{code}/standings',
            {'X-Auth-Token': token, 'Accept': 'application/json', 'User-Agent': 'MyComboDataSync/1.0'})
        try:
            rows, actual_year = normalize(json.loads(raw), code)
            if actual_year != year:
                raise ValueError('Unexpected season')
        except (ValueError, KeyError, TypeError) as exc:
            # One invalid table must not prevent the remaining leagues from refreshing.
            skipped.append(code)
            print(f'football-data.org {code}: invalid standings ({type(exc).__name__}); retained previous table.', flush=True)
            continue
        # Keep only needed fields, never arbitrary response fields or credentials.
        save(path, dict(provider='football-data.org', fetched_at=now.isoformat(), data=rows))
        store.persist(path)
        print(f'football-data.org {code}: {len(rows)} teams', flush=True)
    if skipped:
        raise RuntimeError('Invalid official standings: ' + ', '.join(skipped))
