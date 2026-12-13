"""Small, read-only view over the offline forecast. No model dependencies here."""
from datetime import datetime, timezone
from functools import lru_cache
import json
import math
from pathlib import Path

import cloud_store

REPORT = Path(__file__).resolve().parents[1] / 'data/providers/forecasting/report.json'


@lru_cache(maxsize=1)
def _read_file(path, modified):
    return json.loads(path.read_bytes())


def local():
    if REPORT.is_file():
        return _read_file(REPORT, REPORT.stat().st_mtime_ns)
    return None


def score_grid(home, away, rho=0.0):
    """Collapse the entire Poisson tail into the last cell of each margin."""
    def margin(rate):
        if not math.isfinite(rate) or rate <= 0:
            raise ValueError('Invalid goal rate')
        probabilities = [math.exp(-rate)]
        for goals in range(1, 6):
            probabilities.append(probabilities[-1] * rate / goals)
        return probabilities + [max(0, 1 - sum(probabilities))]

    visitors = margin(away)
    grid = [[h*a for a in visitors] for h in margin(home)]
    # Dixon-Coles preserves both Poisson margins. Keep all four cells positive.
    rho = max(-0.999/max(home, away), min(rho, 0.999, 0.999/(home*away)))
    shift = grid[1][1] * rho
    grid[0][0] -= shift
    grid[0][1] += shift
    grid[1][0] += shift
    grid[1][1] -= shift
    return grid


def distribution(home, away, rho=0.0):
    grid = score_grid(home, away, rho)
    # Compute 1X2 independently of the 6+ display bin, including 7-6 etc.
    home_win = draw = 0.0
    ph, pa = math.exp(-home), math.exp(-away)
    below = 0.0
    for goals in range(1, 65):
        home_win += ph * below
        draw += ph * pa
        below += pa
        ph *= home / goals
        pa *= away / goals
    shift = grid[1][0] - home * math.exp(-home-away)
    home_win += shift
    draw -= 2 * shift
    under = sum(grid[i][j] for i in range(3) for j in range(3-i))
    both = sum(sum(row[1:]) for row in grid[1:])
    return dict(rates=[home,away], grid=grid, result=[home_win,draw,1-home_win-draw],
                over=1-under, both=both)


def pending(game, now):
    if game.get('kickoff'):
        return datetime.fromisoformat(game['kickoff']) > now
    return game['date'] >= now.date().isoformat()


def report(league='', season='', team='', *, state=None, now=None):
    now = now or datetime.now(timezone.utc)
    if state is None:
        state = cloud_store.FORECASTS.get() if cloud_store.enabled() else dict(forecast=local())
    data = state.get('forecast')
    if not data or not data.get('leagues'):
        return dict(status='empty', leagues=[])
    leagues = sorted({item['league'] for item in data['leagues']})
    league = league or ('Serie A' if 'Serie A' in leagues else leagues[0])
    seasons = sorted((item['season'] for item in data['leagues'] if item['league']==league), reverse=True)
    if not seasons or (season and season not in seasons):
        raise ValueError('Unknown competition')
    season = season or seasons[0]
    entry = next(item for item in data['leagues'] if (item['league'],item['season']) == (league,season))
    clubs = entry['clubs']
    if team and team not in clubs:
        raise ValueError('Unknown team')
    games = [game for game in entry['fixtures'] if pending(game,now)]
    team = team or (games[0]['home'] if games else sorted(clubs)[0])
    match = next((game for game in games if team in (game['home'],game['away'])),None)
    if match and match.get('dc'):
        match = {**match, 'dc':distribution(*match['dc'])}
        if match.get('ml'):
            match['ml'] = distribution(*match['ml'])
    return dict(status='ready', leagues=leagues, seasons=seasons, teams=sorted(clubs),
                league=league, season=season, team=team, profile=clubs[team], match=match,
                history=entry['history'], validation=entry['validation'], trained=data['trained'],
                latest=entry['latest'], cutoff=data['cutoff'], samples=data['samples'],
                outdated='revision' in state and state['revision'] != data.get('revision'))
