"""Local read-only analytics for both manual selections and validated AI requests."""
from collections import defaultdict
from html import unescape
import re
import unicodedata

import mcp_analytics as analytics
import ai_filters
import premium_stats
from mcp_analytics import SelectionError
from public_report import public_report


TOPICS = {
    'auto':'Riconosci dalla domanda', 'team':'Statistiche squadra','player':'Statistiche giocatore',
    'ranking':'Classifica statistica squadre','scorers':'Classifica statistica giocatori',
    'compare':'Confronto squadre','form':'Forma recente','split':'Casa e trasferta',
    'xg':'Expected goals','next':'Calendario','matchups':'Prossimi incontri e filtri',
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
    result = []
    for scope, rows in sorted(archive.teams.items()):
        players = archive.player_profiles.get(scope, {})
        result.append(dict(
            league=scope[0], season=scope[1], teams=sorted({r['team'] for r in rows}),
            latest=rows[-1]['date'], players=sorted(
                [[g[-1]['name'], g[-1]['team'], key] for key, g in players.items()])))
    return public_report(result)


def words(text):
    folded = unicodedata.normalize('NFKD',unescape(text).casefold())
    return ' '.join(re.findall(r'[a-z0-9]+',''.join(c for c in folded if not unicodedata.combining(c))))


def mentioned(text, options):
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


METRICS = (
    (r'tiri in porta (?:subiti|concessi)|(?:subit|subisc|concess|conced).*tiri in porta','shots-on-target-conceded'),
    (r'tiri in porta|tira.*in porta|tiri nello specchio','shots-on-target'),
    (r'tiri (?:subiti|concessi)','shots-conceded'), (r'\btir[iao]\b','shots-total'),
    (r'gol subiti|subisc.*gol|reti subite','goals-conceded'), (r'primo tempo|1 tempo','first-half-goals'),
    (r'\bxga\b','xga'), (r'\bxgd\b','xgd'), (r'\bnpxg\b','npxg'),
    (r'xg ?chain','xg-chain'), (r'xg ?buildup','xg-buildup'), (r'passaggi chiave|key passes','key-passes'),
    (r'\bxg\b|expected goals','xg'), (r'\bxa\b','xa'), (r'assist','assists'),
    (r'giall|ammoni','yellowcards'), (r'falli subiti|subisc.*falli|falli ricevuti','fouls-drawn'),
    (r'falli','fouls'), (r'corner|angolo','corners'), (r'gol|reti|segn|marcator|capocannonier','goals'),
)
PLAYER_HINT = r'giocator|calciator|marcator|bomber|capocannonier|attaccant|per 90|ogni 90'
RANK_HINT = r'\b(classifica|top|chi|quali|quale|miglior\w*|peggior\w*|piu|meno|leader)\b'


def scopes_for(data, archive, text):
    leagues = {lg for lg,_ in archive.teams}
    named = mentioned(text, leagues)
    requested = data.get('league','')
    explicit = re.search(r'\b\d{4}/\d{4}\b', data['question'])
    season = explicit.group() if explicit else ''
    if requested=='top6' or (requested in ('','all') and ai_filters.main_leagues(text)):
        named = [name for name in ai_filters.MAIN if name in leagues]
        if not named:
            raise SelectionError('Nessuno dei sei campionati principali è disponibile.')
    elif not named and requested and requested!='all' and not re.search(r'tutt[ei] (?:i |le )?(?:campionati|leghe)', text):
        named = [analytics.resolve(requested, leagues)]
    scopes = []
    for lg in sorted(named or leagues):
        seasons = {s for name,s in archive.teams if name==lg}
        selected = season or (data.get('season') if lg==requested else '')
        if selected and selected not in seasons:
            if len(named)==1:
                raise SelectionError('Stagione non disponibile per questo campionato.')
            continue
        scopes.append((lg, selected or max(seasons)))
    if not scopes:
        raise SelectionError('Nessuna competizione per questa stagione.')
    return scopes


def profile_matches(archive, scopes, clubs, data, text):
    profiles = {key: (scope, group) for scope in scopes
                for key, group in archive.player_profiles.get(scope, {}).items()
                if not clubs or group[-1]['team'] in clubs}
    # IDs from the selector must belong to the requested archive scope.
    names = {key: words(group[-1]['name']) for key, (_,group) in profiles.items()}
    terms = [v.strip() for v in (data.get('player',''), data.get('player2','')) if v.strip()]
    if not terms:
        # Only match complete names and distinctive surnames, never substrings of the question.
        banned = {'forma','casa','porta','campo','squadra','media','dati','tiri','rossi','gol','gialli',
                  'assist','punte','anni','campionato','partite','stagione','primo','tempo','minuti',
                  'calcio','reale','premier','liga','serie','sport','real','city','united','villa'}
        excluded = {w for name in [*clubs,*(lg for lg,_ in scopes)] for w in words(name).split()}
        tokens = set(text.split()) - excluded
        labels = {name for name in names.values() if len(name)>2 and name not in excluded
                  and name.split()[0] in tokens and (name not in banned or name=='rossi' and 'cartellini' not in text)}
        # A player may be stored with an additional surname or suffix.
        labels.update(' '.join(name.split()[:i]) for name in names.values()
                      if name and name.split()[0] in tokens for i in range(2,len(name.split())))
        labels.update(w for name in names.values() for w in name.split()[1:]
                      if w in tokens and len(w)>=4 and w not in banned)
        terms = mentioned(text, labels)
    if len(terms)>2:
        raise SelectionError('Per confrontare due calciatori, selezionali nei campi dedicati.')
    found = []
    for term in terms:
        needle = words(term)
        matches = [term] if term in profiles else [key for key, name in names.items() if name==needle]
        if not matches and len(needle)>=2:
            matches = [key for key, name in names.items() if ' '+needle+' ' in ' '+name+' ']
            if not matches and len(needle)>=4:
                matches = [key for key, name in names.items() if needle in name]
        if not matches:
            raise SelectionError('Giocatore non trovato. Controlla campionato e squadra o usa i suggerimenti.')
        if len(matches)>1:
            candidates = [profiles[k][1][-1] for k in matches[:5]]
            raise SelectionError('Scegli il giocatore dai suggerimenti. '+', '.join(
                r['name']+' ('+r['team']+')' for r in candidates))
        found.append(profiles[matches[0]])
    if len(found)==2 and found[0][1] is found[1][1]:
        raise SelectionError('Scegli due giocatori diversi.')
    return found


def infer_topic(text,clubs):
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
    if not clubs and re.search(RANK_HINT,text):
        return 'ranking'
    if len(clubs)>1:
        return 'compare'
    if 'casa' in text and 'trasfert' in text:
        return 'split'
    if re.search(r'\bxg[ad]?\b|expected goals',text) and not re.search(r'tiri|corner|gol |falli',text):
        return 'xg'
    return 'team'


def fixture_conditions(question):
    """Recognize explicit venue/metric comparisons; defer other requests to the model."""
    if '%' in question:
        return None
    phrase=question.casefold().replace(' è ',' ').replace('>=',' almeno ').replace('<=',' al massimo ')
    phrase=phrase.replace('>',' piu di ').replace('<',' meno di ')
    text=words(re.sub(r'(?<=\d)[.,](?=\d)',' virgola ',phrase))
    if not re.search(r'incontr|partit|incroci|gare|match',text) or not re.search(r'casa|trasfert|ospit',text):
        return None
    if re.search(r'giocatori|calciatori|scors[ei]|ieri|gia giocat|passat[ei]|scontri diretti|\bcontro\b|domani|weekend',text):
        return None
    if re.search(r'\be\b',text) and re.search(r'\b(o|oppure)\b',text):
        return None
    clauses=re.split(r'\b(?:e|oppure|o)\b',text.replace('fuori casa','trasferta'))
    conditions=[]
    for clause in clauses:
        above=bool(re.search(r'(?:sopra|superior[ei] a|oltre) *(?:la |lla )?media',clause))
        below=bool(re.search(r'(?:sotto|inferior[ei] a) *(?:la |lla )?media',clause))
        numeric=re.findall(r'\b(almeno|al massimo|piu di|meno di|oltre|sopra|sotto) (\d+(?: virgola \d+)?)\b(?! (?:partite|gare|giorni|minuti))',clause)
        home='casa' in clause
        away=bool(re.search(r'trasfert|ospit',clause))
        if home==away or above+below+len(numeric)!=1:
            return None
        metric=next((k for pattern,k in METRICS if re.search(pattern,clause)),None)
        if re.search(r'subit|subisc|concess|conced',clause):
            metric={'shots-on-target':'shots-on-target-conceded','shots-total':'shots-conceded',
                    'goals':'goals-conceded','xg':'xga'}.get(metric,metric)
        if metric not in analytics.TEAM:
            return None
        op,target=('gt' if above else 'lt'),'avg'
        if numeric:
            action,threshold=numeric[0]
            op={'almeno':'gte','al massimo':'lte','sotto':'lt','meno di':'lt'}.get(action,'gt')
            target=float(threshold.replace(' virgola ','.'))
        conditions.append(['home' if home else 'away',metric,op,target])
    if not 1<=len(conditions)<=4:
        return None
    filters=dict(conditions=conditions,logic='any' if re.search(r'\b(o|oppure)\b',text) else 'all')
    if m:=re.search(r'\b(\d+) giorni\b',text):
        filters['days']=int(m[1])
    if m:=re.search(r'\balmeno (\d+) (?:partite|gare)\b',text):
        filters['min_matches']=int(m[1])
    return filters


def direct_filters(data):
    if data.get('conditions'):
        return True
    return (data.get('topic','auto') in ('auto','matchups') and data.get('kind')!='players'
            and not data.get('player') and bool(fixture_conditions(data['question'])))


def validate_request(data):
    keys = {'league','season','team','opponent','player','player2','kind','topic','venue',
            'model','question','metric','basis','last_n','min_minutes'}
    if not isinstance(data,dict) or set(data)-keys-ai_filters.FIELDS:
        raise SelectionError('Parametri non validi.')
    for key in keys-{'last_n','min_minutes'}:
        value = data.get(key,'')
        if not isinstance(value,str) or len(value)>(360 if key=='question' else 96) or not value.isprintable():
            raise SelectionError('Controlla i filtri e la domanda.')
    question = data.get('question','').strip()
    if len(question)<3:
        raise SelectionError('Scrivi la domanda da analizzare.')
    topic = data.get('topic','auto')
    kind = data.get('kind','auto')
    venue = data.get('venue','all')
    n = data.get('last_n',0)
    minimum = data.get('min_minutes',0)
    basis = data.get('basis','auto')
    metric = data.get('metric','')
    if (topic not in TOPICS or venue not in VENUES or type(n)!=int or not 0<=n<=38
            or kind not in ('auto','teams','players') or basis not in ('auto','total','mean','per90')
            or type(minimum)!=int or not 0<=minimum<=6000 or metric and metric not in LABELS):
        raise SelectionError('Selezione non disponibile.')
    ai_filters.validate(data,topic)
    return question


def resolve_request(data, archive, *, plan=None):
    question = validate_request(data)
    # Planned reads use typed arguments. Only the local-only UI uses keyword routing.
    text = words(question) if plan is None else ''
    topic = data.get('topic','auto')
    filters={k:v for k,v in (plan or data).items() if k in ai_filters.FIELDS}
    if not plan and not filters and topic in ('auto','matchups'):
        filters=fixture_conditions(question) or {}
        if filters:
            topic='matchups'
            ai_filters.validate(filters,topic)
    kind = data.get('kind','auto')
    venue = data.get('venue','all')
    n = data.get('last_n',0)
    minimum = data.get('min_minutes',0)
    basis = data.get('basis','auto')
    metric = data.get('metric','')
    match = re.search(r'\bultim[ei] (\d+)\b',text)
    if match:
        n = int(match[1])
        if (filters and not 1<=n<=38) or (not filters and n not in (5,10,20)):
            raise SelectionError('Puoi selezionare le ultime 5, 10 o 20 gare.')
    if 'trasfert' in text and 'casa' not in text:
        venue = 'away'
    elif 'in casa' in text and 'trasfert' not in text:
        venue = 'home'
    if basis=='auto':
        basis = 'per90' if re.search(r'\b(per|ogni|su) 90\b',text) else 'mean' if re.search(r'media|per gara|a partita',text) else 'total'
    if not metric:
        metric = next((key for pattern,key in METRICS if re.search(pattern,text)), '')
    if m:=re.search(r'\b(?:almeno|minimo) (\d{1,4}) min',text):
        minimum = int(m[1])

    scopes = scopes_for(data,archive,text)
    if plan and plan.get('leagues') and data.get('league')!='top6':
        selected = {analytics.resolve(lg,(name for name,_ in scopes)) for lg in plan['leagues']}
        scopes = [scope for scope in scopes if scope[0] in selected]
    teams = {r['team'] for scope in scopes for r in archive.teams[scope]}
    clubs = mentioned(text.replace('manchester city','man city').replace('manchester united','man united'),teams)
    for key in ('team','opponent'):
        selected = data.get(key)
        if selected and selected not in clubs:
            aliases = {'manchester city':'Man City','manchester united':'Man United',
                       'inter milan':'Inter','ac milan':'Milan','atletico madrid':'Ath Madrid'}
            clubs.append(analytics.resolve(aliases.get(words(selected),selected),teams))
    if len(clubs)>2:
        raise SelectionError('Seleziona al massimo due squadre.')
    players = []
    specific = data.get('player') or data.get('player2')
    sensitive = re.search(r'infortun|indisponibil|assenz|squalific|quote storiche',text)
    if topic=='player' or topic=='auto' and not sensitive and kind!='teams' and (
            specific or kind=='players' or not re.search(r'\b(squadre|club|campionati|classifica|incroci|partite in calendario)\b',text)):
        # When a player is explicitly selected, only use the explicit club filter.
        filters = [data['team']] if data.get('team') else []
        players = profile_matches(archive,scopes,filters if specific else clubs,data,text)
    if topic=='auto':
        player_intent = kind=='players' or kind=='auto' and (
            re.search(PLAYER_HINT,text) or metric in set(analytics.PLAYER)-set(analytics.TEAM) or minimum or basis=='per90')
        if sensitive:
            topic=infer_topic(text,clubs)
        elif players:
            topic='player'
        elif player_intent:
            topic='scorers'
        else:
            topic=infer_topic(text,clubs)
            if not clubs and metric and topic in ('team','xg','compare','split'):
                topic='ranking'
            if not clubs and topic=='team' and re.search(r'campionat|panoramica|riepilogo|leghe',text):
                topic='coverage'
    if topic=='player' and not players:
        raise SelectionError('Scegli un calciatore dai suggerimenti o scrivi il nome completo.')
    if topic=='compare' and len(clubs)!=2:
        raise SelectionError('Per il confronto scegli due squadre diverse.')
    if topic in ('team','form','split','xg','availability','forecast') and not clubs:
        raise SelectionError('Indica una squadra oppure seleziona una classifica per confrontare i campionati.')
    if topic in ('ranking','scorers'):
        if clubs:
            scopes = list(dict.fromkeys(club_scope(archive,scopes,club) for club in clubs))
        if not metric:
            metric=filters['conditions'][0][1] if filters else 'goals'
        if metric not in (analytics.PLAYER if topic=='scorers' else analytics.TEAM):
            raise SelectionError('Questa metrica non è disponibile per il tipo di classifica scelto.')
        if topic=='ranking' and (basis=='per90' or minimum):
            raise SelectionError('Minuti e valori per 90′ si applicano ai calciatori.')
    return dict(scopes=scopes,clubs=clubs,players=players,venue=venue,last_n=n,topic=topic,filters=filters,
                metric=metric,basis=basis,minimum=minimum,secondary=(plan or {}).get('secondary'),
                ascending=plan.get('ascending',False) if plan else 'meno' in text.split(),
                split=plan.get('split',False) if plan else 'casa' in text and 'trasfert' in text)


def scope_label(scopes):
    names = [lg for lg,_ in scopes]
    seasons = {s for _,s in scopes}
    return dict(league=' · '.join(names) if len(names)<=2 else f'{len(names)} campionati',
                season=next(iter(seasons)) if len(seasons)==1 else 'Stagioni diverse')


def ranking(archive, options):
    is_player = options['topic']=='scorers'
    filters = options['filters']
    metric, basis, scopes = (options[k] for k in ('metric','basis','scopes'))
    sign = 1 if options['ascending'] else -1
    secondary = options.get('secondary')
    difference = {metric,secondary} in ({'goals','xg'},{'assists','xa'})
    multi = len(scopes)>1
    values, breakdown, dates = [], [], []
    for scope in scopes:
        groups = defaultdict(list)
        if is_player:
            groups = archive.player_profiles.get(scope,{})
        else:
            for row in archive.teams[scope]:
                groups[row['team']].append(row)
        candidates, eligible, latest = 0, [], None
        samples,reference=ai_filters.ranking_samples(groups,options)
        for identity,group in groups.items():
            if options['clubs'] and group[-1]['team'] not in options['clubs']:
                continue
            candidates+=1
            if filters:
                passed,cells=ai_filters.evaluate(filters,samples[identity],reference)
                if not passed:
                    continue
            selected = analytics.select(group,options['venue'],options['last_n'])
            stat = analytics.metrics(selected,[metric],is_player)[metric]
            if stat[basis] is None or stat.get('covered_minutes',0)<options['minimum']:
                continue
            label = group[-1]['name']+' · '+group[-1]['team'] if is_player else group[-1]['team']
            row = [label,stat['total'],stat['mean'],stat['covered'],len(selected)]
            if is_player:
                row.extend([stat['per90'],stat['covered_minutes']])
            if secondary:
                extra=analytics.metrics(selected,[secondary],is_player)[secondary]
                row.extend([extra[basis],extra['covered']])
                if difference:
                    paired=[r for r in selected if (basis!='per90' or (r.get('minutes') or 0)>0)
                            and all(premium_stats.number(r['stats'].get(k)) is not None for k in (metric,secondary))]
                    both=analytics.metrics(paired,[metric,secondary],is_player)
                    a,b=both[metric][basis],both[secondary][basis]
                    row.extend([round(a-b,4) if None not in (a,b) else None,len(paired)])
            if multi:
                row.append(scope[0] if len({s for _,s in scopes})==1 else ' · '.join(scope))
            if filters:
                row.extend(cells)
            eligible.append((sign*stat[basis],-stat['covered'],row))
            stamp = max(r['date'] for r in selected if r['stats'].get(metric) is not None)
            latest = max(latest or stamp,stamp)
        if latest:
            dates.append(latest)
        values.extend(eligible)
        best = min(eligible) if eligible else None
        breakdown.append([*scope,candidates,len(eligible),latest,
                          best[2][0] if best else None,sign*best[0] if best else None])
    values.sort()
    order = {'mean':'media per gara','per90':'valore per 90′','total':'totale'}[basis]
    note = f'{len(values)} profili idonei su {sum(r[2] for r in breakdown)}. Ordine per {order} '
    note+=('crescente' if sign==1 else 'decrescente')+' · '+VENUES[options['venue']]
    if options['minimum']:
        note+=f" · Almeno {options['minimum']} minuti con dato"
    if options['last_n']:
        note+=f" · Ultime {options['last_n']} per profilo"
    if len(values)>25:
        note+=' · Primi 25 in tabella'
    columns = ['Giocatore' if is_player else 'Squadra',LABELS[metric]+' · totale','Media','Con dato','Gare']
    if is_player:
        columns+=['Per 90′','Min. con dato']
    if secondary:
        columns += [LABELS[secondary]+' · '+order,'Con dato']
        if difference:
            columns += [LABELS[metric]+' − '+LABELS[secondary],'Gare comuni']
    if multi:
        columns.append('Campionato')
    if filters:
        columns.extend(ai_filters.columns(filters,LABELS))
        note+=' · '+ai_filters.describe(filters,LABELS)+' (stessa base della classifica)'
    return public_report(dict(**scope_label(scopes),revision=archive.revision,
        latest=max(dates,default=None),title=LABELS[metric]+' · '+TOPICS[options['topic']],
        columns=columns, rows=[r for _,_,r in values[:25]],tool=options['topic'],note=note,
        detail=dict(title='Copertura e primo profilo per campionato',
                    columns=['Campionato','Stagione','Profili','Idonei','Ultimo dato','Primo','Valore'],
                    rows=breakdown)))


def club_scope(archive,scopes,club):
    matches = [scope for scope in scopes if any(r['team']==club for r in archive.teams[scope])]
    if len(matches)!=1:
        raise SelectionError('Indica il campionato della squadra.')
    return matches[0]


def profile(archive, options):
    topic, n, venue = (options[k] for k in ('topic','last_n','venue'))
    player = topic=='player'
    split = topic=='split' or player and options['split']
    if player:
        groups = options['players']
        labels = [g[-1]['name']+' · '+g[-1]['team'] for _,g in groups]
        keys = analytics.PLAYER
        if split and len(groups)>1:
            raise SelectionError('Per dividere tra casa e trasferta seleziona un solo giocatore.')
    else:
        labels = options['clubs'][:2 if topic=='compare' else 1]
        groups = []
        for club in labels:
            scope = club_scope(archive,options['scopes'],club)
            groups.append((scope,[r for r in archive.teams[scope] if r['team']==club]))
        keys = ('xg','xga','xgd') if topic=='xg' else analytics.TEAM
    scopes = list(dict.fromkeys(scope for scope,_ in groups))
    title = ' vs '.join(labels)
    if split:
        title+=' · Casa e trasferta'
        groups = groups*2
        labels = ['Casa','Trasferta']
    venues = ['home','away'] if split else [venue]*len(groups)
    selected = [analytics.select(g,v,n) for (_,g),v in zip(groups,venues)]
    stats = [analytics.metrics(g,keys,player) for g in selected]
    metric = options['metric']
    if metric in keys:
        keys = sorted(keys,key=lambda key:key!=metric)
    compare = len(groups)>1
    if compare:
        basis = 'per90' if player and options['basis']=='per90' else 'mean'
        columns = ['Metrica',labels[0],'Gare',labels[1],'Gare']
        rows = [[LABELS[k],stats[0][k][basis],stats[0][k]['covered'],
                 stats[1][k][basis],stats[1][k]['covered']] for k in keys]
        note = 'Valori per 90′' if basis=='per90' else 'Medie per gara con dato'
    else:
        columns = ['Metrica','Totale','Media','Con dato']+(['Per 90′'] if player else [])
        rows = [[LABELS[k],item['total'],item['mean'],item['covered']]+([item['per90']] if player else [])
                for k in keys for item in [stats[0][k]]]
        note = f'{len(selected[0])} '+('presenze' if player else 'partite')
        if player:
            minutes = [r['minutes'] for r in selected[0] if (r.get('minutes') or 0)>0]
            if minutes:
                note+=f' · {sum(minutes)} minuti in {len(minutes)} presenze con minutaggio'
    if not split:
        note+=' · '+VENUES[venue]
    if n:
        note+=f' · Ultime {n} per profilo'
    if not any(item['covered'] for result in stats for item in result.values()):
        rows=[]
    # Additional reference window, computed on the same club and venue.
    trend = []
    for label,(_,group),v in zip(labels,groups,venues):
        season = analytics.select(group,v,0)
        focus = [key for key in keys if key in (metric,'goals','shots-on-target','xg','assists' if player else 'goals-conceded')]
        recent = analytics.metrics(season[-5:],focus)
        full = analytics.metrics(season,focus)
        for key in focus:
            if full[key]['covered']:
                trend.append([label,LABELS[key],recent[key]['mean'],recent[key]['covered'],
                              full[key]['mean'],full[key]['covered']])
    tool = dict(player='compare_players' if compare else 'get_player_stats',compare='compare_teams',
                split='get_home_away_stats',team='get_team_stats',xg='get_expected_goals')[topic]
    return public_report(dict(**scope_label(scopes),revision=archive.revision,tool=tool,title=title,
        columns=columns,rows=rows,note=note,
        latest=max((r['date'] for group in selected for r in group),default=None),
        detail=dict(title='Medie per gara nella stessa sede · ultime 5 e stagione',
                    columns=['Profilo','Metrica','Ultime 5','Con dato','Stagione','Con dato'],rows=trend)))


def analyze(data,snapshot,*,plan=None):
    archive = analytics.archive_for(snapshot)
    options = resolve_request(data,archive,plan=plan)
    topic = options['topic']
    if topic=='matchups' and options['filters']:
        return ai_filters.matchups(archive,options,options['filters'],LABELS)
    if topic in ('ranking','scorers'):
        return ranking(archive,options)
    if topic in ('team','player','compare','split','xg'):
        return profile(archive,options)
    scopes = options['scopes']
    team = options['clubs'][0] if options['clubs'] else ''
    if team and topic not in ('coverage','matchups'):
        scopes = [club_scope(archive,scopes,team)]
    reports = [league_report(snapshot,scope,team,topic,options['last_n']) for scope in scopes]
    if len(reports)==1:
        return reports[0]
    rows = [[*r,lg,s] for (lg,s),report in zip(scopes,reports) for r in report['rows']]
    if topic=='matchups':
        rows.sort(key=lambda r:-max(x for x in r[3:5] if x is not None))
    elif topic=='elo':
        rows.sort(key=lambda r:-r[1])
    elif topic in ('next','patterns','odds'):
        rows.sort(key=lambda r:r[0] or '',reverse=topic=='odds')
    sources = [r for r in reports if r['rows']]
    first = (sources or reports)[0]
    return dict(first,**scope_label(scopes),columns=first['columns']+['Campionato','Stagione'],
                latest=max((r['latest'] for r in sources if r['latest']),default=None),
                rows=rows if topic=='coverage' else rows[:25],
                note=f'{len(sources)}/{len(scopes)} campionati con dati. '+first['note']+
                     (' Prime 25 righe.' if len(rows)>25 and topic!='coverage' else ''),
                explainable=all(r['explainable'] for r in reports))


def league_report(snapshot,scope,team,topic,n):
    base = dict(league=scope[0],season=scope[1])
    def read(name,**args):
        return analytics.read(name,{**base,**args},snapshot)

    note = ''
    title = TOPICS[topic]
    rows = []
    if topic=='form':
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
        result=read('rank_shots_on_target_matchups',last_n=n,days_ahead=7,min_matches=5,limit=25)
        columns=['Data','Casa','Trasferta','Indice casa','Indice ospite']
        rows=[[m['fixture']['date'],m['home']['team'],m['away']['team'],m['indices']['home'],m['indices']['away']] for m in result['matches']]
        note='Prossimi 7 giorni. Media dei tiri in porta fatti e concessi nella sede di gara, minimo 5 osservazioni per parte.'
    elif topic=='next':
        result=read('get_next_matches',team=team,limit=25)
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
        result=read('detect_patterns',team=team,limit=25)
        columns=['Data','Squadra','Avversaria','Metrica','Prodotti','Concessi']
        rows=[[r['date'],r['team'],r['opponent'],LABELS.get(r['metric'],r['metric']),r['produced'],r['conceded']]
              for r in result.get('signals',[])]
        note='Segnali statistici sulle ultime 10 partite.'
    elif topic=='odds':
        result=read('get_historical_odds',team=team,limit=25)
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
    if n and topic=='matchups':
        note+=f' · Finestra richiesta {n}'
    if not rows:
        note=result.get('reason') or ('Nessun dato per questi filtri. '+note)
    latest=result.get('latest_appearance') or result.get('latest') or result.get('latest_league_result')
    if topic=='coverage' and rows:
        latest=rows[0][1]
    if topic=='matchups' and result['coverage']:
        latest=result['coverage'][0]['latest_result']
    return public_report(dict(**base,title=title,latest=latest,revision=result['revision'],tool=result['tool'],
                              columns=columns,rows=rows,note=note,
                              explainable=topic not in ('availability','odds') and not result.get('outdated')))
