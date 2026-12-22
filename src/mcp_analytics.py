"""Bounded football queries over the same read-only observations as the dashboard."""
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from functools import cached_property
from threading import Lock

import availability
import forecasting
import pitch_stats
import premium_stats
import upcoming
from entity_identity import identity
from public_report import public_report


class SelectionError(ValueError):
    pass


def resolve(text, options):
    keys = sorted(set(options))
    if text in keys:
        return text
    found = [k for k in keys if pitch_stats.normalized(text) == pitch_stats.normalized(k)]
    if len(found) == 1:
        return found[0]
    raise SelectionError('Selezione non disponibile. Valori ammessi: ' + ', '.join(keys[:24]))


def select(rows, venue, last_n):
    filtered = [r for r in rows if venue == 'all' or r.get('venue') == venue]
    return filtered[-last_n:] if last_n else filtered


def metrics(rows, names, per90=False):
    result = {}
    for key in names:
        values = [v for r in rows if (v := premium_stats.number(r['stats'].get(key))) is not None]
        total = sum(values) if values else None
        item = dict(total=round(total,4) if values else None, covered=len(values),
                    mean=round(total/len(values),4) if values else None)
        if per90:
            minutes = sum(r['minutes'] for r in rows if (r.get('minutes') or 0)>0
                          and premium_stats.number(r['stats'].get(key)) is not None)
            rate = premium_stats.aggregate(rows,key,'per90')
            item.update(per90=round(rate,4) if rate is not None else None, covered_minutes=minutes)
        result[key] = item
    return result


TEAM = ('goals','goals-conceded','first-half-goals','shots-total','shots-on-target',
        'shots-on-target-conceded','shots-conceded','corners','fouls','yellowcards','xg','xga','xgd')
PLAYER = ('goals','assists','shots-total','shots-on-target','fouls','fouls-drawn',
          'yellowcards','xg','xa','npxg','key-passes','xg-chain','xg-buildup')


class Archive:
    """Immutable after construction. A selection belongs to just one league and season."""
    def __init__(self, snapshot):
        self.raw = snapshot
        self.revision = snapshot['revision']
        self.teams = defaultdict(list)
        self.players = defaultdict(list)
        players,teams,warnings = premium_stats.observations(snapshot)
        self.warnings = public_report(warnings[:5])
        for rows,index in ((teams,self.teams),(players,self.players)):
            for r in sorted(rows,key=lambda r:r['date']):
                if index is self.players and not pitch_stats.appeared(r):
                    continue
                index[r['league'],r['season']].append(r)

    @cached_property
    def player_profiles(self):
        """Group appearances once per revision, keeping club transfers separate."""
        profiles = {}
        for scope, rows in self.players.items():
            groups = defaultdict(list)
            for row in rows:
                groups[identity(row, 'players')].append(row)
            profiles[scope] = dict(groups)
        return profiles

    @cached_property
    def calendar(self):
        fixtures = upcoming.reconcile(self.raw.get('upcoming',[]),
                                      (self.raw.get('forecast') or {}).get('calendar'))
        played = {(lg,s,r['date'],r['team'],r.get('opponent')) for (lg,s),rows in self.teams.items()
                  for r in rows if r.get('venue')=='home'}
        seen, result = set(), []
        for g in sorted(fixtures,key=lambda x:(x['date'],x.get('kickoff') or '',str(x['id']))):
            key = g['league'],g['season'],g['date'],g['home'],g['away']
            if key in seen or key in played:
                continue
            seen.add(key)
            result.append({k:g.get(k) for k in ('league','season','home','away','date','kickoff','fetched_at')})
        return result

    def coverage(self, league='', season=''):
        results = []
        if league:
            league = resolve(league, (lg for lg,_ in self.teams))
        for (lg,s),rows in sorted(self.teams.items()):
            if (league and league!=lg) or (season and season!=s):
                continue
            players = self.players.get((lg,s),[])
            games = defaultdict(list)
            for r in rows:
                games[r['provider'],r['fixture']].append(r)
            counts = Counter((r.get('fixture_provider',r['provider']),r['fixture'],r['team']) for r in players)
            covered = [pair[0]['date'] for key,pair in games.items()
                       if len(pair)==2 and all(counts[(*key,r['team'])]>=11 for r in pair)]
            item = dict(league=lg,season=s,fixtures=len(games),with_eleven_each_side=len(covered),
                        latest_result=rows[-1]['date'],latest_roster=max(covered,default=None),
                        teams=sorted({r['team'] for r in rows}), appearances=len(players))
            if league:
                for kind,group,keys in [('team',rows,TEAM),('player',players,PLAYER)]:
                    item[kind+'_observations'] = len(group)
                    item[kind+'_coverage'] = {k:sum(r['stats'].get(k) is not None for r in group) for k in keys}
            results.append(item)
        return dict(leagues=results[:24],truncated=len(results)>24,quality_warnings=self.warnings)

    def shot_matchups(self, now, league='', season='', last_n=0, min_matches=5,
                      days_ahead=7, limit=10, date_from=''):
        try:
            start = date.fromisoformat(date_from) if date_from else now.date()
            stop = start + timedelta(days=days_ahead)
        except (ValueError,OverflowError):
            raise SelectionError('Data iniziale non valida. Usa AAAA-MM-GG.') from None
        if start < now.date():
            raise SelectionError('Per le partite future usa oggi o una data successiva in UTC.')
        if last_n and last_n < min_matches:
            raise SelectionError('Il minimo di partite supera la finestra selezionata.')
        keys = set(self.teams) | {(g['league'],g['season']) for g in self.calendar}
        if league:
            league = resolve(league,(lg for lg,_ in keys))
        groups = sorted((lg,s) for lg,s in keys if (not league or lg==league) and (not season or s==season))
        if not groups:
            raise SelectionError('Stagione non disponibile.')

        # Index completed league matches by venue once, never mix seasons or use future results.
        index = defaultdict(list)
        coverage = {}
        for key in groups:
            rows = self.teams.get(key,[])
            coverage[key] = dict(league=key[0],season=key[1],scheduled=0,eligible=0,
                                 insufficient_data=0,unknown_time_today=0,
                                 latest_result=rows[-1]['date'] if rows else None)
            for row in rows:
                index[key,row['team'],row.get('venue')].append(row)

        def summarize(key,game,side):
            rows = [r for r in index[key,game[side],side] if r['date'] < game['date']]
            if last_n:
                rows = rows[-last_n:]
            shots = metrics(rows,('shots-on-target','shots-on-target-conceded'))
            return dict(team=game[side],matches=len(rows),latest=rows[-1]['date'] if rows else None,
                        made=shots['shots-on-target'],allowed=shots['shots-on-target-conceded'])

        def score(attack,defense):
            made,allowed = attack['made'],defense['allowed']
            if min(made['covered'],allowed['covered']) < min_matches:
                return None
            return round((made['total']/made['covered'] + allowed['total']/allowed['covered'])/2,4)

        results = []
        for game in self.calendar:
            key = game['league'],game['season']
            if key not in coverage or not start.isoformat() <= game['date'] < stop.isoformat():
                continue
            if not forecasting.pending(game,now):
                continue
            info = coverage[key]
            info['scheduled'] += 1
            if not game.get('kickoff') and game['date']==now.date().isoformat():
                info['unknown_time_today'] += 1
                continue
            home,away = summarize(key,game,'home'),summarize(key,game,'away')
            scores = {'home':score(home,away),'away':score(away,home)}
            valid = [v for v in scores.values() if v is not None]
            if not valid:
                info['insufficient_data'] += 1
                continue
            info['eligible'] += 1
            results.append(dict(fixture=game,home=home,away=away,indices=scores,
                                leading_sides=[side for side,v in scores.items() if v==max(valid)],
                                index=max(valid)))
        # Calendar is already chronological, so ties favour earlier fixtures.
        results.sort(key=lambda item:-item['index'])
        return dict(from_utc=start.isoformat(),until_exclusive_utc=stop.isoformat(),
                    last_n=last_n,min_matches=min_matches,available=len(results),
                    method='Media tra tiri in porta fatti nella sede e subiti dall’avversaria nella sede opposta. '
                           'Ordine per il maggiore dei due indici. Confronto descrittivo, non una previsione.',
                    coverage=list(coverage.values()),matches=results[:limit])

    def query(self, name, args, now):
        if name=='get_data_coverage':
            return self.coverage(**args)
        if name=='rank_shots_on_target_matchups':
            return self.shot_matchups(now,**args)
        league = resolve(args['league'],(lg for lg,_ in self.teams))
        seasons = {s for lg,s in self.teams if lg==league}
        season = resolve(args.get('season') or max(seasons),seasons)
        rows = self.teams[league,season]
        clubs = {r['team'] for r in rows}
        team = resolve(args['team'],clubs) if args.get('team') else None
        games = [g for g in self.calendar if (g['league'],g['season'])==(league,season)
                 and (not team or team in (g['home'],g['away'])) and forecasting.pending(g,now)]
        output = dict(league=league,season=season,latest_league_result=rows[-1]['date'])
        if name=='get_next_matches':
            return {**output,'fixtures':games[:args['limit']],'available':len(games)}
        if name=='get_player_availability':
            if not games:
                return dict(**output,team=team,status='missing',reason='Nessuna prossima gara in archivio.')
            g = games[0]
            other = g['home'] if g['away']==team else g['away']
            data = availability.for_fixture(self.raw.get('availability') or {},league,season,team,other,g['date'],now=now)
            absent = [{k:r.get(k) for k in ('name','category','reason','start','expected_end')}
                      for r in data['absences'][:40]]
            return dict(**output,team=team,fixture=g,status=data['status'],checked_at=data['checked_at'],
                        absences=absent,message=data['message'])
        if name in ('get_elo_rating','get_match_forecast','detect_patterns','get_historical_odds'):
            return self.prediction(name,args,now,output,team,games)
        if name=='get_player_stats':
            players = self.players.get((league,season),[])
            needle = pitch_stats.normalized(args['player'])
            if len(needle)<2 or not args['player'].strip():
                raise SelectionError('Inserisci almeno due caratteri del nome.')
            groups = defaultdict(list)
            for r in players:
                if (not team or team==r['team']) and needle in pitch_stats.normalized(r['name']):
                    groups[identity(r,'players')].append(r)
            exact = {k:v for k,v in groups.items() if pitch_stats.normalized(v[0]['name'])==needle}
            groups = exact or groups
            if len(groups)!=1:
                return dict(**output,status='ambiguous' if groups else 'missing',
                            candidates=[dict(name=v[0]['name'],team=v[0]['team']) for v in list(groups.values())[:10]])
            profile, = groups.values()
            selected = select(profile,args['venue'],args['last_n'])
            return dict(**output,player=profile[0]['name'],team=profile[0]['team'],venue=args['venue'],
                        appearances=len(selected),starts=sum(r.get('starter') is True for r in selected),
                        minutes=sum(r.get('minutes') or 0 for r in selected) if any(r.get('minutes') for r in selected) else None,
                        minutes_covered=sum((r.get('minutes') or 0)>0 for r in selected),
                        latest_appearance=selected[-1]['date'] if selected else None,stats=metrics(selected,PLAYER,True))

        def summary(club,venue,keys=TEAM):
            selected = select([r for r in rows if r['team']==club],venue,args['last_n'])
            return dict(team=club,venue=venue,matches=len(selected),stats=metrics(selected,keys),
                        latest=selected[-1]['date'] if selected else None)
        if name=='compare_teams':
            other = resolve(args['opponent'],clubs)
            if team==other:
                raise SelectionError('Seleziona due squadre distinte.')
            return dict(**output,teams=[summary(team,'all'),summary(other,'all')])
        if name=='get_home_away_stats':
            return dict(**output,home=summary(team,'home'),away=summary(team,'away'))
        if name=='get_recent_form':
            recent = select([r for r in rows if r['team']==team],'all',args['last_n'])
            games = [dict(date=r['date'],opponent=r.get('opponent'),venue=r.get('venue'),
                          goals=r['stats'].get('goals'),conceded=r['stats'].get('goals-conceded'),
                          result=r.get('outcome')) for r in recent]
            return dict(**output,team=team,fixtures=games,points=sum({'V':3,'P':1,'S':0}[g['result']]
                       for g in games) if games and all(g['result'] in ('V','P','S') for g in games) else None)
        if name=='get_expected_goals':
            return dict(**output,**summary(team,args['venue'],('xg','xga','xgd')))
        if name=='get_team_stats':
            return dict(**output,**summary(team,args['venue']))
        raise SelectionError('Strumento non disponibile.')

    def prediction(self,name,args,now,output,team,games):
        data = self.raw.get('forecast') or {}
        entry = next((e for e in data.get('leagues',[]) if
                      (e['league'],e['season'])==(output['league'],output['season'])),None)
        if not entry:
            return dict(**output,status='missing',reason='Calendario previsionale non disponibile.')
        output = dict(**output,trained=data['trained'],results_before_utc=data['cutoff'],
                      outdated=data.get('revision')!=self.revision)
        if name=='get_historical_odds':
            history = [g for g in entry['history'] if not team or team in (g['home'],g['away'])]
            priced = [g for g in history if g['odds']]
            return dict(**output,available=len(priced),matches=len(history),history=priced[:args['limit']])
        if name=='get_elo_rating':
            ratings = [dict(team=c,elo=v['elo'],played=v['played']) for c,v in entry['clubs'].items()
                       if not team or team==c]
            return dict(**output,ratings=sorted(ratings,key=lambda r:-r['elo'])[:40])
        if output['outdated']:
            return dict(**output,status='stale',reason='Previsioni da ricalcolare dopo aggiornamento dati.')
        by_game = {(g['date'],g['home'],g['away']):g for g in entry['fixtures'] if forecasting.pending(g,now)}
        if name=='detect_patterns':
            found = []
            for g in games:
                match = by_game.get((g['date'],g['home'],g['away']))
                if not match or not match.get('patterns'):
                    continue
                for i,side in enumerate(('home','away')):
                    f = match['features'][i]
                    for stat,produced,conceded in [('shots','shots','allowed'),('goals','attack','defence'),('xg','xg','xga')]:
                        detail = match['patterns'][i][stat]
                        if detail['signal']:
                            found.append(dict(date=g['date'],team=g[side],opponent=g['away' if i==0 else 'home'],
                                         metric='shots-on-target' if stat=='shots' else stat,
                                         produced=f[produced],conceded=f[conceded],**detail))
            return dict(**output,signals=found[:args['limit']],available=len(found),window=10,
                        fixtures_with_patterns=sum(bool(m.get('patterns')) for k,m in by_game.items()
                            if not team or team in k[1:]))
        match = by_game.get((games[0]['date'],games[0]['home'],games[0]['away'])) if games else None
        if not match or not match.get('dc'):
            return dict(**output,status='missing',reason='Manca la prossima gara o il campione è insufficiente.')
        result = dict(**output,fixture=games[0],validation_over_2_5=entry.get('validation'))
        for key,label in (('dc','dixon_coles'),('ml','lightgbm')):
            if not match.get(key):
                result[label] = None
                continue
            dist = forecasting.distribution(*match[key])
            result[label] = dict(goals=dist['rates'],probabilities_1x2=dist['result'],over_2_5=dist['over'],
                                 both_score=dist['both'],score_matrix_home_away_0_to_6plus=dist['grid'])
        return result


_lock = Lock()
_current = None


def archive_for(snapshot):
    """Share the read-only, revision-bound index between MCP and the web assistant."""
    global _current
    with _lock:
        if _current is None or _current.revision != snapshot['revision']:
            _current = Archive(snapshot)
        return _current


def read(name, args, snapshot):
    archive = archive_for(snapshot)
    now = datetime.now(timezone.utc)
    result = archive.query(name,args,now)
    return public_report(dict(source='MyCombo',tool=name,revision=archive.revision,
                              as_of=now.isoformat(),**result))
