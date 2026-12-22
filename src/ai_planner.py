"""Translate a model's proposed reads into bounded operations on a single snapshot."""
import json
import re

import ai_analysis as analysis
import ai_filters
import mcp_analytics as analytics
from mcp_analytics import SelectionError


READS = {'team','player','compare','ranking','scorers','form','split','next','matchups',
         'elo','forecast','patterns','coverage','xg'}
FIELDS = {'topic','team','opponent','player','player2','leagues','season','metric','secondary',
          'venue','last_n','min_minutes','basis','ascending','split'}
SYSTEM = """Sei il selettore dati di un archivio di calcio. Restituisci SOLO un oggetto JSON valido.
Formato classifiche {"reads":[{"topic":"scorers","metric":"xg","secondary":"goals"}]}.
Formato confronto giocatori {"reads":[{"topic":"player","player":"nome","player2":"nome"}]}.
Adatta i campi alla domanda. Usa una lettura, fino a tre solo se indispensabili, senza SQL.
Un confronto include tutte le metriche di entrambi: non aggiungere profili singoli. Topic disponibili:
team (tutte le statistiche), compare (team e opponent), split (casa/trasferta squadra),
player (nome in player, eventuale player2 per confronto, split per casa/trasferta),
ranking (ordina squadre), scorers (ordina calciatori, anche per metriche diverse dai gol),
form (risultati squadra), next (calendario semplice), matchups (prossimi incontri con filtri statistici),
elo, forecast (prossima gara di team), patterns, coverage.
Campi facoltativi: team, opponent, player, player2, leagues (array, ometti per tutte),
season, last_n (1..38), venue (home/away), basis (total/mean/per90), min_minutes,
ascending (booleano), split (booleano). In ogni classifica metric è obbligatorio, secondary facoltativo.
Ometti i campi inutilizzati. Mai imporre una soglia di minuti o periodo se non richiesti.
Usa solo nomi e filtri richiesti, mai restringere il campione arbitrariamente.
Metriche comuni: goals,shots-total,shots-on-target,fouls,yellowcards,xg.
Squadre: goals-conceded,first-half-goals,shots-on-target-conceded,shots-conceded,corners,xga,xgd.
Calciatori: assists,fouls-drawn,xa,npxg,key-passes,xg-chain,xg-buildup.
Usa matchups per FILTRARE partite future. Confronti su medie per gara nella rispettiva sede.
Esempio {"reads":[{"topic":"matchups","conditions":[["home","shots-on-target","gt","avg"],["away","shots-on-target-conceded","gt","avg"]]}]}.
Da 1 a 4 conditions insieme nella stessa lettura: [lato,metrica,gt/gte/lt/lte,"avg" o numero].
avg = media del campionato. Sopra gt, sotto lt, almeno gte, al massimo lte. logic: all (default) o any.
Lato home/away per matchups, team per ranking, player per scorers. days (1..31, default 7) solo matchups.
Per i 6 principali usa leagues:["top6"]. Non omettere i filtri.
Se mancano informazioni indispensabili o servono dati estranei restituisci {"clarify":"breve domanda o limite in italiano"}."""


class InvalidPlan(ValueError):
    pass


def instructions(data,snapshot):
    archive = analytics.archive_for(snapshot)
    filters = {k:v for k,v in data.items() if k not in ('question','model')
               and v not in ('auto','all','',0)}
    # Send display names for explicit selections, never private session identifiers.
    for field in ('player','player2'):
        for index in archive.player_profiles.values():
            if filters.get(field) in index:
                row=index[filters[field]][-1]
                filters[field]=row['name']+' ('+row['team']+')'
                break
    body = dict(question=data['question'],filters=filters,
                leagues=sorted({lg for lg,_ in archive.teams}))
    return [{'role':'system','content':SYSTEM},
            {'role':'user','content':json.dumps(body,ensure_ascii=False,separators=(',',':'))}]


def parse(answer):
    try:
        # Some models wrap even a JSON-only response in a Markdown fence.
        raw = re.sub(r'^```(?:json)?\s*|\s*```$','',answer.strip(),flags=re.I)
        plan = json.loads(raw)
    except (ValueError,TypeError,AttributeError,RecursionError):
        raise InvalidPlan() from None
    if not isinstance(plan,dict):
        raise InvalidPlan()
    if set(plan)=={'clarify'}:
        text=plan['clarify']
        if not isinstance(text,str) or not text.strip() or len(text)>400 or not text.isprintable():
            raise InvalidPlan()
        return plan
    if set(plan)!={'reads'} or not isinstance(plan['reads'],list) or not 1<=len(plan['reads'])<=3:
        raise InvalidPlan()
    for read in plan['reads']:
        if not isinstance(read,dict) or set(read)-FIELDS-ai_filters.FIELDS or not isinstance(read.get('topic'),str) or read['topic'] not in READS:
            raise InvalidPlan()
        try:
            ai_filters.validate(read,read['topic'])
        except SelectionError:
            raise InvalidPlan() from None
        for key,value in read.items():
            if key in ai_filters.FIELDS:
                continue
            if key=='leagues':
                if not isinstance(value,list) or len(value)>24 or any(
                        not isinstance(lg,str) or not 1<=len(lg)<=96 or not lg.isprintable() for lg in value):
                    raise InvalidPlan()
            elif key in ('ascending','split'):
                if type(value)!=bool:
                    raise InvalidPlan()
            elif key in ('last_n','min_minutes'):
                if type(value)!=int or not 0<=value<=(38 if key=='last_n' else 6000):
                    raise InvalidPlan()
            elif not isinstance(value,str) or not 1<=len(value)<=96 or not value.isprintable():
                raise InvalidPlan()
        if read.get('venue','all') not in analysis.VENUES or read.get('basis','total') not in ('total','mean','per90'):
            raise InvalidPlan()
        if any(read[k] not in analysis.LABELS for k in ('metric','secondary') if k in read):
            raise InvalidPlan()
    return plan


def run(plan,data,snapshot):
    reports=[]
    for read in plan['reads']:
        query={k:v for k,v in read.items() if k not in ('leagues','ascending','split','secondary')
               and k not in ai_filters.FIELDS}
        query['question']='Analisi'
        for key in ('league','season','topic','team','opponent','player','player2','metric','venue','last_n',
                    'basis','min_minutes'):
            if data.get(key) not in (None,'','auto','all',0):
                query[key]=data[key]
        topic=query['topic']
        if 'conditions' in data:
            read={**read,**{k:data[k] for k in ai_filters.FIELDS if k in data}}
        ai_filters.validate(read,topic)
        if query.get('league') is None and (read.get('leagues')==['top6'] or
                ai_filters.main_leagues(analysis.words(data.get('question','')))):
            query['league']='top6'
        if topic in ('ranking','scorers'):
            keys=analytics.TEAM if topic=='ranking' else analytics.PLAYER
            if query.get('metric') not in keys or read.get('secondary',keys[0]) not in keys:
                raise SelectionError('Metrica non disponibile per questa classifica.')
        if topic=='player' and not query.get('player'):
            raise SelectionError('Specifica il nome del calciatore.')
        if query.get('season') and not query.get('league'):
            query['question']='Stagione '+query['season']
        if query.get('season') and not re.fullmatch(r'\d{4}(?:/\d{4})?',query['season']):
            raise InvalidPlan()
        report=analysis.analyze(query,snapshot,plan=read)
        if report not in reports:
            reports.append(report)
    return reports
