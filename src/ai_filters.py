"""Validated comparisons over archived football observations; no generated query language."""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from math import fsum
import operator
import re

import forecasting
import mcp_analytics as analytics
from mcp_analytics import SelectionError
from premium_stats import number
from public_report import public_report


MAIN = ('Serie A', 'Premier League', 'La Liga', 'Bundesliga', 'Ligue 1', 'Primeira Liga')
OPS = {'gt': (operator.gt, '>'), 'gte': (operator.ge, '≥'),
       'lt': (operator.lt, '<'), 'lte': (operator.le, '≤')}
SIDES = {'home':'Casa', 'away':'Trasferta'}
FIELDS = {'conditions', 'logic', 'days', 'min_matches'}


def main_leagues(text):
    return bool(re.search(r'\b(?:(?:principali|top|big) (?:6|sei)|(?:6|sei) (?:principali|maggiori)|(?:6|sei) campionati principali)\b',text))


def validate(filters,topic):
    if not FIELDS.intersection(filters):
        return
    if topic not in ('matchups','ranking','scorers') or filters.get('logic','all') not in ('all','any'):
        raise SelectionError('I criteri richiedono incroci o classifiche statistiche.')
    if 'days' in filters and topic!='matchups':
        raise SelectionError('Il periodo futuro è disponibile per gli incroci.')
    for key,cap in (('days',31),('min_matches',38)):
        if key in filters and (type(filters[key])!=int or not 1<=filters[key]<=cap):
            raise SelectionError('Periodo o campione non valido.')
    conditions=filters.get('conditions')
    if not isinstance(conditions,list) or not 1<=len(conditions)<=4:
        raise SelectionError('Indica da uno a quattro criteri statistici.')
    sides={'matchups':SIDES,'ranking':('team',),'scorers':('player',)}[topic]
    metrics=analytics.PLAYER if topic=='scorers' else analytics.TEAM
    for condition in conditions:
        if not isinstance(condition,list) or len(condition)!=4:
            raise SelectionError('Criterio statistico non valido.')
        side,metric,op,target=condition
        if not all(isinstance(k,str) for k in (side,metric,op)) or side not in sides or metric not in metrics or op not in OPS:
            raise SelectionError('Controlla la squadra, la metrica e il confronto.')
        if target!='avg' and (type(target) not in (int,float) or not -10000<=target<=10000):
            raise SelectionError('Indica la media o una soglia numerica.')


def describe(filters,labels):
    def describe_one(rule):
        side,metric,op,target=rule
        title=' '.join(s for s in [SIDES.get(side),labels[metric]] if s)
        return f"{title} {OPS[op][1]} "+('media lega' if target=='avg' else str(target).replace('.',','))
    joiner=' oppure ' if filters.get('logic')=='any' else ' e '
    return joiner.join(map(describe_one,filters['conditions']))


def evaluate(filters,observed,references):
    """False, True or unknown. A missing observation never passes a comparison."""
    checks=[]
    cells=[]
    for side,metric,op,target in filters['conditions']:
        value,count=observed.get((side,metric),(None,0))
        ref=references.get((side,metric)) if target=='avg' else target
        checks.append(OPS[op][0](value,ref) if value is not None and ref is not None else None)
        cells.extend([round(value,4) if value is not None else None,
                      round(ref,4) if ref is not None else None,count])
    if filters.get('logic')=='any' and any(checks):
        return True,cells
    return (None if None in checks else all(checks)),cells


def columns(filters,labels):
    result=[]
    for side,metric,_,target in filters['conditions']:
        title=' · '.join(v for v in [SIDES.get(side),labels[metric]] if v)
        result.extend([title,'Media lega' if target=='avg' else 'Soglia','Gare'])
    return result


def ranking_samples(groups,options):
    """Unfiltered cohort in the selected league, before restricting to a club or top N."""
    filters=options['filters']
    if not filters:
        return {},{}
    basis=options['basis']
    criteria=list(dict.fromkeys((side,key) for side,key,_,_ in filters['conditions']))
    samples={}
    reference={}
    for identity,rows in groups.items():
        selected=analytics.select(rows,options['venue'],options['last_n'])
        sample={}
        for side,key in criteria:
            known=[r for r in selected if number(r['stats'].get(key)) is not None
                   and (basis!='per90' or (r.get('minutes') or 0)>0)]
            minutes=sum(r.get('minutes') or 0 for r in known)
            if len(known)<filters.get('min_matches',1) or minutes<options['minimum']:
                continue
            total=fsum(r['stats'][key] for r in known)
            value=total*90/minutes if basis=='per90' else total/len(known) if basis=='mean' else total
            sample[side,key]=(value,len(known))
        samples[identity]=sample
    for key in criteria:
        known=[sample[key][0] for sample in samples.values() if key in sample]
        if len(known)>=2:
            reference[key]=fsum(known)/len(known)
    return samples,reference


def matchups(archive,options,filters,labels,now=None):
    """Compare each club at its assigned venue to its own league at that venue."""
    now=now or datetime.now(timezone.utc)
    start=now.date()
    days=filters.get('days',7)
    stop=start+timedelta(days=days)
    n=options['last_n']
    minimum=filters.get('min_matches',min(n or 5,5))
    if n and minimum>n:
        raise SelectionError('Il minimo di gare con dato supera il periodo selezionato.')
    scopes=options['scopes']
    dates,results,detail=[],[],[]
    wanted=list(dict.fromkeys((side,key) for side,key,_,_ in filters['conditions']))
    fixtures=defaultdict(list)
    for game in archive.calendar:
        scope=game['league'],game['season']
        if scope not in scopes or not start.isoformat()<=game['date']<stop.isoformat():
            continue
        if not all(c in (game['home'],game['away']) for c in options['clubs']):
            continue
        if forecasting.pending(game,now):
            fixtures[scope].append(game)

    for scope in scopes:
        games=fixtures[scope]
        # Include only completed fixtures. Never use a result on or after the
        # fixture date. For a later kickoff today use yesterday as the cutoff.
        history=[r for r in archive.teams[scope] if r['date']<=start.isoformat()]
        latest=max((r['date'] for r in history),default=None)
        if latest:
            dates.append(latest)
        samples={}
        def sample(cutoff):
            if cutoff in samples:
                return samples[cutoff]
            by_club=defaultdict(list)
            for row in history:
                if row['date']<cutoff:
                    by_club[row['team'],row.get('venue')].append(row)
            values=defaultdict(dict)
            refs={}
            for side,key in wanted:
                pooled=[]
                contributors=0
                for (club,venue),rows in by_club.items():
                    if venue!=side:
                        continue
                    known=[v for r in rows[-n:] if (v:=number(r['stats'].get(key))) is not None]
                    if known:
                        contributors+=1
                        pooled.extend(known)
                    avg=fsum(known)/len(known) if len(known)>=minimum else None
                    values[club][side,key]=(avg,len(known))
                if contributors>=2:
                    refs[side,key]=fsum(pooled)/len(pooled)
            samples[cutoff]=values,refs
            return values,refs

        complete=passed=unknown=0
        for game in games:
            if game['date']==start.isoformat() and not game.get('kickoff'):
                unknown+=1
                continue
            cutoff=min(game['date'],(start+timedelta(days=1)).isoformat())
            values,refs=sample(cutoff)
            observed={(side,key):values[game[side]].get((side,key),(None,0)) for side,key in wanted}
            verdict,cells=evaluate(filters,observed,refs)
            if verdict is not None:
                complete+=1
            if verdict:
                passed+=1
                results.append([game['date'],scope[0],game['home'],game['away'],*cells])
        detail.append([*scope,latest,len(games),complete,passed,len(games)-complete-unknown,unknown])
    results.sort(key=lambda r:r[:4])
    total=sum(r[3] for r in detail)
    tested=sum(r[4] for r in detail)
    window=f'Ultime {n}' if n else 'Stagione'
    note=(f'{describe(filters,labels)}. {len(results)} incontri su {tested} valutabili, {total} in calendario. '
          f'{days} giorni dal {start.isoformat()} UTC. {window} in ciascuna sede, minimo {minimum} gare con dato.')
    if any(rule[3]=='avg' for rule in filters['conditions']):
        note+=' Media di lega per gara nella stessa sede.'
    seasons={s for _,s in scopes}
    return public_report(dict(tool='filter_upcoming_matches',revision=archive.revision,
        title='Prossimi incontri · filtri statistici',latest=max(dates,default=None),
        league=scopes[0][0] if len(scopes)==1 else f'{len(scopes)} campionati',
        season=next(iter(seasons)) if len(seasons)==1 else 'Stagioni diverse',
        columns=['Data','Campionato','Casa','Trasferta',*columns(filters,labels)],rows=results,note=note,
        detail=dict(title='Calendario e copertura per campionato',
                    columns=['Campionato','Stagione','Ultimo risultato','In programma','Valutabili',
                             'Selezionate','Dati insufficienti','Orario incerto'],rows=detail)))
