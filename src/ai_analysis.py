"""Build auditable evidence locally. The model never chooses SQL, tools or URLs."""
from collections import defaultdict
from html import unescape
import re
import unicodedata

import mcp_analytics as analytics
from mcp_analytics import SelectionError
from public_report import public_report


TOPICS = {
    'auto':'Riconosci dalla domanda', 'team':'Statistiche squadra','player':'Statistiche giocatore',
    'ranking':'Classifica statistica squadre','scorers':'Classifica statistica giocatori',
    'compare':'Confronto squadre','form':'Forma recente','split':'Casa e trasferta',
    'xg':'Expected goals','next':'Calendario','matchups':'Incroci sui tiri in porta',
    'elo':'Rating Elo','forecast':'Previsione prossima gara','patterns':'Anomalie statistiche',
    'odds':'Quote storiche','availability':'Indisponibili','coverage':'Copertura archivio',
}
LABELS = {
    'goals':'Gol','goals-conceded':'Gol subiti','first-half-goals':'Gol 1° tempo',
    'shots-total':'Tiri totali','shots-on-target':'Tiri in porta','shots-on-target-conceded':'Tiri in porta subiti',
    'shots-conceded':'Tiri subiti','corners':'Corner','fouls':'Falli commessi','yellowcards':'Gialli',
    'xg':'xG','xga':'xGA','xgd':'xGD','assists':'Assist','fouls-drawn':'Falli subiti','xa':'xA',
    'npxg':'npxG','key-passes':'Passaggi chiave','xg-chain':'xGChain','xg-buildup':'xGBuildup'
}
VENUES = {'all':'Tutti i campi','home':'Casa','away':'Trasferta'}


def catalog(snapshot):
    archive = analytics.archive_for(snapshot)
    return public_report([dict(league=lg,season=s,teams=sorted({r['team'] for r in rows}),
                               latest=rows[-1]['date'])
                          for (lg,s),rows in sorted(archive.teams.items()) if rows])


def words(text):
    folded = unicodedata.normalize('NFKD',unescape(text).casefold())
    return ' '.join(re.findall(r'[a-z0-9]+',''.join(c for c in folded if not unicodedata.combining(c))))


def mentioned(text,options):
    found = []
    for label in sorted(set(options),key=lambda x:(-len(x),x)):
        term = words(label)
        if not term or term in ('a','b','un','di','la','al','le','in','del','il'):
            continue
        pos = (' '+text+' ').find(' '+term+' ')
        if pos<0 or any(a<=pos<b for a,b,_ in found):
            continue
        found.append((pos,pos+len(term),label))
    return [label for _,_,label in sorted(found)]


def infer_topic(text,clubs,player):
    if player:
        return 'player'
    if re.search(r'\b(classifica|top|chi|quali squadre|quali giocatori|quale squadra|quale giocatore)\b',text) and not re.search(
            r'\b(elo|prossim\w*|avversari\w*|assent\w*|infortun\w*|incroci|contro)\b',text):
        if re.search(r'giocator|calciator|marcator|bomber|assist|capocannonier',text):
            return 'scorers'
        if not clubs:
            return 'ranking'
    for pattern,topic in [
        (r'copertura|aggiornat|dati mancanti','coverage'),
        (r'infortun|indisponibil|assenz|squalific','availability'),
        (r'incroci|matchup|abbinamenti','matchups'),
        (r'anomali|pattern|segnali','patterns'),(r'quote storiche','odds'),
        (r'previs|pronost|probabil|dixon|lightgbm','forecast'),
        (r'calendario|prossim|quando gioca','next'),(r'\belo\b','elo'),
        (r'\bforma\b|risultati|punti raccolti','form'),
    ]:
        if re.search(pattern,text):
            return topic
    if len(clubs)>1 or 'confronta' in text and 'trasferta' not in text:
        return 'compare'
    if 'casa' in text and 'trasfert' in text:
        return 'split'
    if re.search(r'\bxg[ad]?\b|expected goals',text) and not re.search(r'tiri|corner|gol |falli',text):
        return 'xg'
    return 'team'


def resolve_request(data,archive):
    if not isinstance(data,dict):
        raise SelectionError('Richiesta non valida.')
    keys = ('league','season','team','opponent','player','topic','venue','model','question','last_n')
    if set(data)-set(keys):
        raise SelectionError('Parametri non validi.')
    for key in keys[:-1]:
        value = data.get(key,'')
        if not isinstance(value,str) or len(value)>(360 if key=='question' else 96) or not value.isprintable():
            raise SelectionError('Controlla i filtri e la domanda.')
    question = data.get('question','').strip()
    if len(question)<3:
        raise SelectionError('Scrivi la domanda da analizzare.')
    text = words(question)
    topic = data.get('topic','auto')
    venue = data.get('venue','all')
    n = data.get('last_n',0)
    if topic not in TOPICS or venue not in VENUES or type(n)!=int or n not in (0,5,10,20):
        raise SelectionError('Selezione non disponibile.')
    match = re.search(r'\bultim[ei] (\d+)\b',text)
    if match:
        n = int(match[1])
        if n not in (5,10,20):
            raise SelectionError('Puoi selezionare le ultime 5, 10 o 20 gare.')
    if 'trasfert' in text and 'casa' not in text:
        venue = 'away'
    elif 'in casa' in text and 'trasfert' not in text:
        venue = 'home'
    leagues = {lg for lg,_ in archive.teams}
    named = mentioned(text,leagues)
    if len(named)>1:
        raise SelectionError('Scegli un solo campionato per volta.')
    league = named[0] if named else data.get('league')
    if league not in leagues:
        raise SelectionError('Seleziona un campionato disponibile.')
    seasons = {s for lg,s in archive.teams if lg==league}
    season = data.get('season') if data.get('league')==league else ''
    explicit = re.search(r'\b\d{4}/\d{4}\b',question)
    season = analytics.resolve(explicit.group() if explicit else season or max(seasons),seasons)
    teams = {r['team'] for r in archive.teams[league,season]}
    clubs = mentioned(text,teams)
    for key in ('team','opponent'):
        selected = data.get(key)
        if selected and selected not in clubs and league==data.get('league'):
            clubs.append(analytics.resolve(selected,teams))
    if len(clubs)>2:
        raise SelectionError('Seleziona al massimo due squadre.')
    player = data.get('player','').strip()
    if not player and topic in ('auto','player'):
        names = {r['name'] for r in archive.players.get((league,season),[])
                 if not clubs or r['team'] in clubs}
        candidates = mentioned(text,names)
        if not candidates and (topic=='player' or not clubs or re.search(r'\b(giocatore|calciatore|assist|minuti)\b',text)):
            # Compound surnames may be catalogued with a hyphen or a second surname.
            tokens = {word for name in names for word in words(name).split()[1:] if len(word)>=4}
            candidates = mentioned(text,tokens-{'forma','casa','porta','campo','squadra','media','dati','tiri'})
        candidates = [p for p in candidates if words(p) not in {words(c) for c in clubs}]
        if len(candidates)==1:
            player=candidates[0]
        elif len(candidates)>1 and not clubs:
            raise SelectionError('Indica un solo calciatore nel campo Giocatore.')
    if topic=='auto':
        topic = infer_topic(text,clubs,player)
    if topic=='player' and not player:
        raise SelectionError('Inserisci il nome del calciatore nel campo Giocatore.')
    if topic=='compare' and len(clubs)!=2:
        raise SelectionError('Per il confronto scegli due squadre diverse.')
    if topic in ('team','compare','form','split','xg','availability','forecast') and not clubs:
        raise SelectionError('Seleziona la squadra o scrivi il nome completo nella domanda.')
    if topic=='form' and n==20:
        raise SelectionError('Per la forma recente scegli 5 o 10 gare.')
    return dict(league=league,season=season,team=clubs[0] if clubs else '',opponent=clubs[1] if len(clubs)>1 else '',
                player=player,venue=venue,last_n=n,topic=topic)


def ranking(question,archive,options):
    text=words(question)
    is_player=options['topic']=='scorers'
    metric=None
    for pattern,key in [
        (r'tiri in porta (?:subiti|concessi)|(?:subit|subisc|concess|conced).*tiri in porta','shots-on-target-conceded'),
        (r'tiri in porta|tira.*in porta','shots-on-target'),(r'tiri (?:subiti|concessi)','shots-conceded'),
        (r'\btir[ia]\b','shots-total'),(r'gol subiti|subisce.*gol','goals-conceded'),
        (r'primo tempo|1 tempo','first-half-goals'),(r'\bxga\b','xga'),(r'\bxgd\b','xgd'),
        (r'\bxg\b','xg'),(r'\bxa\b','xa'),(r'assist','assists'),(r'giall|ammoni','yellowcards'),
        (r'falli subiti','fouls-drawn'),(r'falli','fouls'),(r'corner|angolo','corners'),
        (r'gol|reti|segn|marcator|capocannonier','goals')]:
        if re.search(pattern,text):
            metric=key
            break
    if metric not in (analytics.PLAYER if is_player else analytics.TEAM):
        raise SelectionError('Indica una statistica disponibile, ad esempio gol, tiri in porta o gialli.')
    scope=options['league'],options['season']
    groups=defaultdict(list)
    source=(archive.players if is_player else archive.teams).get(scope,[])
    for row in source:
        if is_player and options['team'] and options['team']!=row['team']:
            continue
        group=analytics.identity(row,'players') if is_player else row['team']
        groups[group].append(row)
    values=[]
    for group in groups.values():
        selected=analytics.select(group,options['venue'],options['last_n'])
        stat=analytics.metrics(selected,[metric])[metric]
        if stat['covered']:
            label=group[0]['name']+' · '+group[0]['team'] if is_player else group[0]['team']
            values.append([label,stat['total'],stat['mean'],stat['covered'],len(selected)])
    order=2 if 'media' in text else 1
    sign=1 if 'meno' in text else -1
    values.sort(key=lambda row:(sign*row[order],-row[3],row[0]))
    note='Ordine per '+('media' if order==2 else 'totale')+' · '+VENUES[options['venue']]
    if options['last_n']:
        note+=f" · Ultime {options['last_n']} per profilo"
    if not values:
        note+=' · Nessun valore rilevato.'
    return public_report(dict(league=scope[0],season=scope[1],revision=archive.revision,
        latest=source[-1]['date'] if source else None,title=LABELS[metric]+' · '+TOPICS[options['topic']],
        columns=['Giocatore' if is_player else 'Squadra','Totale','Media','Con dato','Gare'],
        rows=values[:10],tool=options['topic'],note=note))


def analyze(data,snapshot):
    archive=analytics.archive_for(snapshot)
    options=resolve_request(data,archive)
    if options['topic'] in ('ranking','scorers'):
        return ranking(data['question'],archive,options)
    league,season,team = (options[k] for k in ('league','season','team'))
    topic,n,venue = (options[k] for k in ('topic','last_n','venue'))
    base = dict(league=league,season=season)
    def read(name,**args):
        return analytics.read(name,{**base,**args},snapshot)

    note = ''
    title = TOPICS[topic]
    rows = []
    if topic in ('team','player','xg'):
        args = dict(team=team,venue=venue,last_n=n)
        if topic=='player':
            result = read('get_player_stats',player=options['player'],**args)
            if result.get('status')=='ambiguous':
                raise SelectionError('Specifica nome e squadra. '+', '.join(c['name']+' ('+c['team']+')' for c in result['candidates']))
            if not result.get('player'):
                raise SelectionError('Giocatore non trovato per i filtri selezionati.')
            title = result['player']+' · '+result['team']
            note = f"{result['appearances']} presenze · {result['minutes'] if result['minutes'] is not None else '—'} minuti · {VENUES[venue]}"
        else:
            result = read('get_expected_goals' if topic=='xg' else 'get_team_stats',**args)
            title = team+' · '+VENUES[venue]
            note = f"{result['matches']} partite di campionato"
        columns = ['Metrica','Totale','Media','Con dato']+(['Per 90′'] if topic=='player' else [])
        for key,item in result['stats'].items():
            rows.append([LABELS[key],item['total'],item['mean'],item['covered']]+([item['per90']] if topic=='player' else []))
    elif topic in ('compare','split'):
        if topic=='compare':
            result = read('compare_teams',team=team,opponent=options['opponent'],last_n=n)
            first,second = result['teams']
            labels = [first['team'],second['team']]
            note = 'Medie contro tutti gli avversari, in casa e fuori.'
        else:
            result = read('get_home_away_stats',team=team,last_n=n)
            first,second = result['home'],result['away']
            labels = ['Casa','Trasferta']
            title = team+' · Casa e trasferta'
            note = 'Medie per gara in ciascuna sede.'
        columns = ['Metrica',labels[0],'Gare',labels[1],'Gare']
        for key,a in first['stats'].items():
            b=second['stats'][key]
            rows.append([LABELS[key],a['mean'],a['covered'],b['mean'],b['covered']])
    elif topic=='form':
        result=read('get_recent_form',team=team,last_n=n or 5)
        title=team+' · Forma recente'
        columns=['Data','Avversaria','Campo','Gol','Subiti','Esito']
        rows=[[g['date'],g['opponent'],VENUES.get(g['venue']),g['goals'],g['conceded'],g['result']] for g in result['fixtures']]
        note=f"{len(rows)} gare · Punti sul campo {result['points'] if result['points'] is not None else '—'}"
    elif topic=='coverage':
        result=read('get_data_coverage')
        columns=['Gare','Ultimo risultato','Presenze','Ultima rosa completa']
        rows=[[g['fixtures'],g['latest_result'],g['appearances'],g['latest_roster']] for g in result['leagues']]
        note='Rosa completa indica almeno 11 giocatori registrati per parte.'
    elif topic=='matchups':
        result=read('rank_shots_on_target_matchups',last_n=n,days_ahead=7,min_matches=5,limit=10)
        columns=['Data','Casa','Trasferta','Indice casa','Indice ospite']
        rows=[[m['fixture']['date'],m['home']['team'],m['away']['team'],m['indices']['home'],m['indices']['away']] for m in result['matches']]
        note='Prossimi 7 giorni. Media dei tiri in porta fatti e concessi nella sede di gara, minimo 5 osservazioni per parte.'
    elif topic=='next':
        result=read('get_next_matches',team=team,limit=10)
        columns=['Data','Casa','Trasferta','Calcio di inizio UTC']
        rows=[[g['date'],g['home'],g['away'],g.get('kickoff')] for g in result['fixtures']]
    elif topic=='elo':
        result=read('get_elo_rating',team=team)
        columns=['Squadra','Elo','Partite']
        rows=[[r['team'],r['elo'],r['played']] for r in result.get('ratings',[])]
        if result.get('outdated'):
            note='Rating precedente all’ultima revisione dell’archivio.'
    elif topic=='availability':
        result=read('get_player_availability',team=team)
        columns=['Giocatore','Categoria','Rientro indicato']
        rows=[[r['name'],r['category'],r['expected_end']] for r in result.get('absences',[])]
        note=result.get('message') or 'L’assenza di segnalazioni non conferma la disponibilità.'
    elif topic=='patterns':
        result=read('detect_patterns',team=team,limit=10)
        columns=['Data','Squadra','Avversaria','Metrica','Prodotti','Concessi']
        rows=[[r['date'],r['team'],r['opponent'],LABELS.get(r['metric'],r['metric']),r['produced'],r['conceded']]
              for r in result.get('signals',[])]
        note='Segnali statistici sulle ultime 10 partite.'
    elif topic=='odds':
        result=read('get_historical_odds',team=team,limit=10)
        columns=['Data','Casa','Trasferta','1','X','2']
        for r in result.get('history',[]):
            prices=r['odds'].get('pre',{}).get('1x2') or [None]*3
            rows.append([r.get('date'),r['home'],r['away'],*prices])
        note='Quote medie storiche prima della chiusura.'
    else:
        result=read('get_match_forecast',team=team)
        columns=['Modello','Casa %','Pari %','Trasferta %','Gol casa stimati','Gol ospite stimati']
        if 'fixture' in result:
            g=result['fixture']
            title=g['home']+' – '+g['away']+' · '+g['date']
            for key,label in (('dixon_coles','Dixon-Coles'),('lightgbm','LightGBM')):
                if model:=result.get(key):
                    rows.append([label,*[round(x*100,1) for x in model['probabilities_1x2']],*model['goals']])
            note='Stime di modello elaborate il '+str(result.get('trained','—'))
    if n and topic in ('player','team','xg','compare','split','matchups'):
        note+=f' · Finestra richiesta {n}'
    if not rows:
        note=result.get('reason') or ('Nessun dato per questi filtri. '+note)
    if topic in ('team','xg','player','compare','split') and not any(
        row[1] is not None or (topic in ('compare','split') and row[3] is not None) for row in rows
    ):
        note='Nessun dato per questi filtri. '+note
        rows=[]
    latest=result.get('latest_appearance') or result.get('latest') or result.get('latest_league_result')
    if topic=='coverage' and rows:
        latest=rows[0][1]
    if topic=='matchups' and result['coverage']:
        latest=result['coverage'][0]['latest_result']
    return public_report(dict(**base,title=title,latest=latest,revision=result['revision'],tool=result['tool'],
                              columns=columns,rows=rows,note=note,
                              explainable=topic not in ('availability','odds') and not result.get('outdated')))
