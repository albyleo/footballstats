"""Reconcile supplementary match sheets with the selected results and appearances."""
from collections import defaultdict
from functools import lru_cache
from html import unescape
import json
from pathlib import Path
import unicodedata

REPORTS = Path(__file__).resolve().parents[1] / 'data/providers/pitchapi/reports'


def files():
    return sorted(REPORTS.glob('m_*.json'))


@lru_cache(maxsize=1)
def local_reports(signature):
    return [json.loads(path.read_bytes()) for path, _ in signature]


def reports(snapshot):
    if snapshot is not None:
        return snapshot.get('pitch_reports', [])
    return local_reports(tuple((path,path.stat().st_mtime_ns) for path in files()))


def normalized(name):
    return ''.join(c for c in unicodedata.normalize('NFKD',unescape(name).casefold()) if c.isalnum())


def appeared(row):
    return (row.get('minutes') or 0)>0 or row.get('confirmed_appearance') is True


def add_missing(row, values):
    added = {k:v for k,v in values.items() if v is not None and row['stats'].get(k) is None}
    if not added:
        return row
    return {**row,'stats':{**row['stats'],**added},
            'metric_sources':{**row.get('metric_sources',{}), **dict.fromkeys(added,'pitchapi')}}


def name_parts(name):
    return {part for part in map(normalized,name.replace('-',' ').split()) if len(part) >= 4}


def profiles(players, sheets, played):
    """Use unique names or corroborate a variant with two shared match sheets."""
    original = defaultdict(set)
    by_id = {}
    for r in players:
        club = (r['league'],r['season'],r['team'])
        identifier = (r['provider'],r['id'])
        original[(*club,normalized(r['name']))].add(identifier)
        by_id[(*club,identifier)] = unescape(r['name'])
    incoming = defaultdict(set)
    labels = {}
    evidence = defaultdict(set)
    for sheet in sheets:
        clubs = {t['id']:sheet[t['venue']] for t in sheet['teams']}
        for p in sheet['players']:
            team = clubs[p['team_id']]
            club = (sheet['league'],sheet['season'],team)
            source = (*club,p['player_id'])
            name = p['name']
            if club[0]=='La Liga' and team=='Real Madrid' and p['player_id']=='p_217YMB':
                name = 'Kylian Mbappe-Lottin'
            key = (*club,normalized(name))
            incoming[key].add(p['player_id'])
            labels[source] = key
            if original.get(key) or p['minutes'] is None:
                continue
            opponent = sheet['away'] if team == sheet['home'] else sheet['home']
            roster = played.get((*club,sheet['date'],opponent),{})
            parts = name_parts(name)
            for identifier,index in roster.items():
                r = players[index]
                if (r.get('starter') == p['starter'] and abs(r['minutes']-p['minutes']) <= 2
                        and parts.intersection(name_parts(r['name']))):
                    evidence[source,identifier].add(sheet['date'])
    candidates, claimants = defaultdict(set), defaultdict(set)
    for source,key in labels.items():
        if len(incoming[key]) == 1:
            candidates[source].update(original.get(key,()))
    for (source,identifier),days in evidence.items():
        if len(days)>=2 and len(incoming[labels[source]]) == 1:
            candidates[source].add(identifier)
    for source,ids in candidates.items():
        for identifier in ids:
            claimants[(*source[:3],identifier)].add(source)
    result = {}
    for source,ids in candidates.items():
        if len(ids) == 1:
            identifier, = ids
            target = (*source[:3],identifier)
            if len(claimants[target]) == 1:
                result[source] = (*identifier,by_id[target])
    return result


def recent_teams(teams, sheets):
    """Use a checked sheet until the results archive supplies this home/away pair."""
    clubs = {(r['league'],r['season'],r['team']) for r in teams}
    pairs = {(r['league'],r['season'],r['team'],r.get('opponent'))
             for r in teams if r.get('venue')=='home'}
    busy = {(r['league'],r['season'],r['date'],r['team']) for r in teams}
    for sheet in sheets:
        early = sheet.get('early')
        if not early:
            continue
        league, season, day = sheet['league'],sheet['season'],sheet['date']
        home, away = sheet['home'],sheet['away']
        if home == away or any((league,season,name) not in clubs for name in (home,away)):
            continue
        pair = (league,season,home,away)
        if pair in pairs or any((league,season,day,name) in busy for name in (home,away)):
            continue
        sides = {t['venue']:t for t in sheet['teams']}
        if set(sides) != {'home','away'} or any(
                len({p['player_id'] for p in sheet['players'] if p['starter'] and p['team_id']==t['id']}) != 11
                for t in sides.values()):
            continue
        pairs.add(pair)
        busy.update((league,season,day,name) for name in (home,away))
        for i,side in enumerate(('home','away')):
            other = 'away' if side=='home' else 'home'
            team,opp = sides[side],sides[other]
            goals,against = team['stats']['goals'],opp['stats']['goals']
            stats = {'goals':goals,'goals-conceded':against,
                     'first-half-goals':early['ht'][i],'first-half-goals-conceded':early['ht'][1-i]}
            yield dict(provider='pitchapi',fixture=sheet['fixture'],league=league,season=season,
                       league_id='csv:'+early['code'],name=sheet[side],team=sheet[side],id=team['id'],
                       date=day,opponent=sheet[other],venue=side,stats=stats,starters=[],
                       fetched_at=sheet['acquired_at'],outcome='V' if goals>against else 'P' if goals==against else 'S')


def merge(players, teams, sheets):
    if not sheets:
        return players, teams
    players, teams = list(players), list(teams)
    teams.extend(recent_teams(teams, sheets))
    games = {(r['league'],r['season'],r['date'],r['team'],r.get('opponent'),r.get('venue')):i
             for i,r in enumerate(teams)}
    played = defaultdict(dict)
    for i,r in enumerate(players):
        if (r.get('minutes') or 0) > 0:
            club = (r['league'],r['season'],r['team'])
            played[(*club,r['date'],r.get('opponent'))][r['provider'],r['id']] = i
    # Both the original result and the supplemental score must still agree
    # after subsequent corrections to the results archive.
    accepted = {}
    for sheet in sheets:
        prefix = (sheet['league'],sheet['season'],sheet['date'])
        sides = {t['venue']:t for t in sheet['teams']}
        indices = {s:games.get((*prefix,sheet[s],sheet[o],s))
                   for s,o in [('home','away'),('away','home')]}
        if any(i is None or teams[i]['stats'].get('goals') != sides[s]['stats']['goals']
               for s,i in indices.items()):
            continue
        accepted[indices['home']] = (sheet,sides,indices)
    mapped = profiles(players,[entry[0] for entry in accepted.values()],played)
    for sheet,sides,indices in accepted.values():
        for side, other in [('home','away'),('away','home')]:
            i = indices[side]
            row, source = teams[i], sides[side]
            club = (row['league'],row['season'],row['team'])
            roster = played[(*club,row['date'],row['opponent'])]
            values = dict(source['stats'])
            opponent = sides[other]['stats']
            for key,orig in [('shots-on-target-conceded','shots-on-target'),('shots-conceded','shots-total'),
                             ('corners-conceded','corners')]:
                values[key] = opponent.get(orig)
            if values.get('xg') is not None:
                values['goals-minus-xg'] = values['goals'] - values['xg']
                if values.get('xga') is not None:
                    values['xgd'] = values['xg'] - values['xga']
            updated = add_missing(row,values)
            starters = {}
            for p in sheet['players']:
                if p['team_id'] != source['id']:
                    continue
                pid = p['player_id']
                source_id,canonical,name = mapped.get((*club,pid),('pitchapi',pid,p['name']))
                if p['starter']:
                    starters[canonical] = source_id
                values = dict(p['stats'])
                if values.get('xg') is not None and values.get('goals') is not None:
                    values['goals-minus-xg'] = values['goals'] - values['xg']
                if roster:
                    index = roster.get((source_id,canonical))
                    if index is not None:
                        players[index] = add_missing(players[index],values)
                    continue
                players.append(dict(provider='pitchapi',profile_provider=source_id,id=canonical,
                    pitch_id=pid,name=name,team=row['team'],team_id=row['id'],venue=side,
                    date=row['date'],league=row['league'],league_id=row['league_id'],season=row['season'],
                    fetched_at=sheet.get('acquired_at',row['fetched_at']),opponent=row['opponent'],
                    fixture_provider=row['provider'],fixture=row['fixture'],source_fixture=sheet['fixture'],
                    minutes=p['minutes'],starter=p['starter'],confirmed_appearance=True,stats=values))
            if len(starters)==11 and not roster and not row.get('starters'):
                updated = {**updated,'starters':list(starters),'starter_providers':starters}
            teams[i] = updated
    return players, teams
