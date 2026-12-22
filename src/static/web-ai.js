'use strict';
(() => {
  const el=id=>document.getElementById(id);
  const number=new Intl.NumberFormat('it-IT',{maximumFractionDigits:2});
  const date=value=>value?value.slice(0,10).split('-').reverse().join('/'):'—';
  const cell=value=>value==null?'—':typeof value==='number'?number.format(value):String(value);
  const fold=s=>s.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g,'');
  const messages={
    offline:'Modelli non configurati sul server. L’amministratore deve verificare le due variabili Cloudflare e il deploy.',
    unavailable:'Controllo della quota AI non disponibile. Ricarica la pagina per riprovare.',
    local:'Hai selezionato solo i dati MyCombo.',
    empty:'Nessuna osservazione per i filtri indicati. Prova a estendere il periodo o a cambiare metrica.',
    restricted:'Indisponibilità, quote storiche e stime non aggiornate restano locali.',
    oversize:'Sintesi troppo grande per il modello. Restringi i filtri.',
    busy:'Hai già una richiesta in corso. Nessuna chiamata aggiuntiva.',
    private:'Possibile dato privato nella domanda. Nessun invio al modello.',
    stale:'Il calendario è cambiato dal momento della risposta. Riprova dopo la scadenza della cache.',
    cached:'Risposta riutilizzata dalla cache privata. Nessuna nuova chiamata.'
  };
  const reasons={
    credentials:'Cloudflare ha rifiutato le credenziali.',
    throttled:'Cloudflare ha imposto un limite di utilizzo.',
    length:'Il modello ha raggiunto il limite di risposta.',
    timeout:'Tempo di risposta del modello scaduto.',
    provider:'Il servizio AI non ha risposto correttamente.',
    plan:'Il modello ha proposto una lettura non valida. Prova a precisare la domanda.',
    size:'I dati richiesti superano lo spazio disponibile. Restringi il confronto.',
    invalid:'Risposta incompleta o non valida.'
  };
  let config,groups=[],kind='auto',running=false,usage={},roster=new Map();
  function feedback(text='',error=false){
    el('message').textContent=text;
    el('message').dataset.error=String(error);
  }
  function limit(info,model){
    if (info.remaining===0) return 'Tentativi personali esauriti.';
    if (info.budget<(model==='qwen'?220:40)) return 'Budget condiviso insufficiente per questo modello.';
    return '';
  }
  function info(){
    const model=el('model').value;
    const external=model!=='local';
    const warning=external?limit(usage,model):'';
    const privacy=el('privacy');
    privacy.dataset.warning=String(Boolean(warning||usage.state!=='ready'));
    privacy.textContent=external
      ? (warning?warning+' Fino alle 00:00 UTC sono disponibili cache e tabelle. ' : '')+
        'Il modello sceglie i dati e li interpreta. Cloudflare riceve la domanda, i filtri e una sintesi sportiva. Fino a due chiamate per domanda, una sola quota. Evita dati personali. Ogni domanda è indipendente.'
      : (messages[usage.state]||'Solo archivio MyCombo. Nessun invio esterno. Ogni domanda è indipendente.');
    el('quota').textContent=external&&usage.remaining!=null?usage.remaining+'/5 rimaste oggi':'';
  }
  function suggest(input){
    const value=fold(input.value.trim());
    const list=el('players');
    list.replaceChildren();
    for(const label of roster.keys()){
      if(!value||fold(label).includes(value)) list.append(new Option(label,label));
      if(list.children.length>=30) break;
    }
  }
  function profiles(){
    roster=new Map();
    const club=el('team').value;
    for(const g of groups){
      for(const [name,team,id] of g.players){
        if(!club||team===club){
          const label=name+' · '+team+' · '+g.league;
          roster.set(roster.has(label)?label+' · '+id.slice(-5):label,id);
        }
      }
    }
    for (const id of ['player','player2']) el(id).value='';
    el('players').replaceChildren();
    el('coverage').textContent=[groups.length+' '+(groups.length===1?'campionato':'campionati'),
      (club?1:groups.reduce((n,g)=>n+g.teams.length,0))+' squadre',number.format(roster.size)+' profili giocatore'].join(' · ');
  }
  function examples(){
    const [a,b]=groups[0].teams;
    const samples=kind==='players'?[
      'Chi ha più tiri in porta ogni 90 minuti con almeno 450 minuti?',
      'Quali calciatori hanno subito più falli nelle ultime 5 gare?',
      'Classifica dei giocatori per xG in trasferta.',
      'Chi ha più assist per gara?'
    ]:[
      'Prossimi incontri con tiri in porta fatti in casa sopra la media e tiri in porta subiti in trasferta sopra la media.',
      a && b && 'Confronta '+a+' e '+b+' sui tiri in porta fatti e subiti.',
      'Quali squadre hanno subito più tiri in porta?',
      kind==='auto'&&'Quali giocatori hanno più assist ogni 90 minuti con almeno 450 minuti?',
      'Quali sono i prossimi incroci sui tiri in porta?',
      'Mostra la copertura dei dati.'
    ];
    el('examples').replaceChildren();
    for (const question of samples.filter(Boolean)){
      const btn=document.createElement('button');
      btn.type='button';
      btn.textContent=question;
      btn.onclick=()=>{
        reset();
        el('question').value=question;
        el('question').focus();
      };
      el('examples').append(btn);
    }
  }
  function updateCriteria(){
    const active=el('topic').value==='matchups';
    const manual=active&&el('rules').childElementCount>0;
    el('criteria').hidden=!active;
    el('rule-settings').hidden=!manual;
    el('add-rule').hidden=el('rules').childElementCount>=4;
    for (const id of ['basis','metric','venue']) el(id).closest('label').hidden=active;
    for (const id of ['days','min_matches']) el(id).disabled=!manual;
    el('question').required=!manual;
  }
  function addCriterion(){
    if(el('rules').childElementCount>=4)return;
    const row=el('criterion').content.firstElementChild.cloneNode(true);
    const field=key=>row.querySelector('.'+key);
    for(const [key,label] of Object.entries(config.metrics.teams)) field('stat').add(new Option(label,key));
    const away=el('rules').childElementCount===1;
    field('side').value=away?'away':'home';
    field('stat').value=away?'shots-on-target-conceded':'shots-on-target';
    field('ref').onchange=()=>{
      const custom=field('ref').value==='value';
      field('value').disabled=field('value').hidden=!custom;
      field('value').required=custom;
    };
    row.querySelector('button').onclick=()=>{row.remove();updateCriteria();};
    el('rules').append(row);
    updateCriteria();
  }
  function resetCriteria(){
    el('rules').replaceChildren();
    el('logic').value='all';
    el('days').value='7';
    el('min_matches').value='5';
    updateCriteria();
  }
  function reset(){
    const league=el('league').value;
    groups=['all','top6'].includes(league)?config.leagues.filter(g=>
      (league==='all'||config.main_leagues.includes(g.league))&&
      !config.leagues.some(other=>other.league===g.league&&other.season>g.season))
      :[config.leagues[Number(el('league').value)]];
    const playerMode=kind==='players';
    for (const btn of document.querySelectorAll('[data-kind]')) btn.setAttribute('aria-pressed',String(btn.dataset.kind===kind));
    el('people').hidden=!playerMode;
    el('opponent-label').hidden=playerMode;
    el('min-label').hidden=!playerMode;
    el('min_minutes').value='0';
    el('topic').replaceChildren();
    for (const [k,v] of Object.entries(config.topics)){
      if (playerMode&&!['auto','player','scorers','coverage'].includes(k)) continue;
      if (kind==='teams'&&['player','scorers'].includes(k)) continue;
      el('topic').add(new Option(v,k));
    }
    el('metric').replaceChildren(new Option('Dalla domanda',''));
    const metrics=config.metrics[kind]||{...config.metrics.teams,...config.metrics.players};
    for (const [k,v] of Object.entries(metrics)) el('metric').add(new Option(v,k));
    el('basis').replaceChildren(new Option('Dalla domanda','auto'),new Option('Totale','total'),new Option('Media per gara','mean'));
    if (kind!=='teams') el('basis').add(new Option('Per 90 minuti','per90'));
    const teams=[...new Set(groups.flatMap(g=>g.teams))].sort((a,b)=>a.localeCompare(b,'it'));
    for (const id of ['team','opponent']) {
      el(id).replaceChildren(new Option(id==='team'?'Tutte le squadre':'Dalla domanda',''));
      for(const name of teams) el(id).add(new Option(name,name));
    }
    el('venue').value='all';
    el('window').value='0';
    resetCriteria();
    profiles();
    examples();
  }
  function tableRow(tag,values){
    const row=document.createElement('tr');
    for (const value of values) {
      const column=document.createElement(tag);
      column.textContent=cell(value);
      if (tag==='th') column.scope='col';
      row.append(column);
    }
    return row;
  }
  function fillTable(table,data){
    if (!data.rows.length) {table.hidden=true;return;}
    table.createTHead().append(tableRow('th',data.columns));
    const body=table.createTBody();
    for (const row of data.rows) body.append(tableRow('td',row));
  }
  function show(question,{report,additional=[],explanation:ai},model){
    const reports=report?[report,...additional]:[null];
    const group=document.createElement('div');
    for(const [index,r] of reports.entries()){
      const card=el('answer').content.firstElementChild.cloneNode(true);
      const put=(selector,s)=>{card.querySelector(selector).textContent=s;};
      const states={done:'AI · '+ai.model,cached:'Cache · '+ai.model,failed:'Errore · '+ai.model,
        clarify:'Da precisare · '+ai.model};
      card.dataset.state=ai.state;
      put('.meta',r?[r.league,r.season].filter(Boolean).join(' · '):'MyCombo AI');
      put('.state',index?'Lettura '+(index+1)+' di '+reports.length:states[ai.state]||
        (ai.calls?'Selezione · '+ai.model:'AI non chiamata'));
      put('h2',r?.title||(ai.state==='clarify'?'Serve un dettaglio':'Analisi non completata'));
      put('.asked',index?'':question);
      if (ai.answer&&!index) {
        card.querySelector('.comment').hidden=false;
        put('.comment',ai.answer);
      }
      let note=messages[ai.state];
      if(ai.state==='empty'&&r?.tool==='filter_upcoming_matches') note='Nessun incontro selezionato. Controlla la copertura per campionato.';
      if(ai.state==='failed') note=(reasons[ai.reason]||reasons.invalid)+' Tentativo conteggiato, nessuna ripetizione automatica.';
      if(ai.state==='limit') note=(limit(ai,model)||'Quota insufficiente.')+' Ripristino alle 00:00 UTC.';
      if(ai.state==='local'&&usage.state!=='ready') note=messages[usage.state];
      put('.notice',[index?'':note,r?.note].filter(Boolean).join(' '));
      if(r) fillTable(card.querySelector('table'),r);
      else card.querySelector('.scroll').hidden=true;
      if(r?.detail?.rows.length){
        card.querySelector('.detail').hidden=false;
        put('.detail summary',r.detail.title);
        fillTable(card.querySelector('.detail table'),r.detail);
      }
      const sizes=ai.sizes?.[index];
      const context=sizes&&r?'Righe inviate al modello '+sizes[0]+'/'+r.rows.length+
        (r.detail?.rows.length?' e '+sizes[1]+'/'+r.detail.rows.length+' di approfondimento':''):'';
      const calls=ai.calls&&!index?ai.calls+' '+(ai.calls===1?'chiamata AI':'chiamate AI'):'';
      put('footer',[r?'MyCombo · rev. '+r.revision:'',r?.latest?'Ultimo dato '+date(r.latest):'',
        r?'— dato assente':'',calls,context,ai.answer&&r?'Verifica le cifre nella tabella.':''].filter(Boolean).join(' · '));
      group.append(card);
    }
    const container=el('answers');
    container.before(el('message'));
    container.after(el('suggestions'));
    container.prepend(group);
    while (container.childElementCount>6) container.lastElementChild.remove();
    group.scrollIntoView({block:'start'});
    if (ai.remaining!=null) usage={...usage,remaining:ai.remaining,budget:ai.budget};
    info();
  }
  async function fetchJson(url,options){
    const res=await window.myComboFetch(url,options);
    const body=await res.json();
    if (!res.ok) throw new Error(body.error||'Servizio non disponibile.');
    return body;
  }
  el('analysis').onsubmit=async event=>{
    event.preventDefault();
    if (running||!groups.length) return;
    const manual=el('topic').value==='matchups'&&el('rules').childElementCount>0;
    const question=el('question').value.trim().replace(/\s+/g,' ')||
      (manual?'Analizza gli incontri che soddisfano i criteri selezionati.':'');
    if (question.length<3) return feedback('Scrivi una domanda.',true);
    const league=el('league').value;
    const scope=['all','top6'].includes(league)?{league,season:''}:groups[0];
    const params={question,kind,league:scope.league,season:scope.season,
      last_n:Number(el('window').value),min_minutes:Number(el('min_minutes').value)};
    for (const id of ['topic','team','opponent','player','player2','model','venue','metric','basis']) params[id]=el(id).value.trim();
    for(const id of ['player','player2']) params[id]=roster.get(params[id])||params[id];
    if(manual){
      params.logic=el('logic').value;
      params.days=Number(el('days').value);
      params.min_matches=Number(el('min_matches').value);
      params.conditions=Array.from(el('rules').children,row=>{
        const val=key=>row.querySelector('.'+key).value;
        return [val('side'),val('stat'),val('op'),val('ref')==='avg'?'avg':Number(val('value'))];
      });
    }
    running=el('send').disabled=true;
    feedback(params.model==='local'?'Analisi dell’archivio…':'Selezione dei dati e analisi con '+config.models[params.model]+'…');
    try {
      const result=await fetchJson('/api/ai/ask',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(params)});
      feedback();
      show(question,result,params.model);
    } catch (e) { feedback(e.message,true); }
    finally { running=el('send').disabled=false; }
  };
  async function start(){
    config=await fetchJson('/api/ai/options');
    usage=config.usage;
    if (!config.leagues.length) throw new Error('Nessuna competizione disponibile.');
    el('revision').textContent='Archivio / rev. '+config.revision;
    el('league').add(new Option('Tutti i campionati','all'));
    if(config.main_leagues?.some(lg=>config.leagues.some(g=>g.league===lg)))
      el('league').add(new Option('6 campionati principali','top6'));
    config.leagues.forEach((g,i)=>el('league').add(new Option(g.league+' · '+g.season,String(i))));
    for (const [name,label] of Object.entries(config.models)){
      const opt=new Option(label,name);
      opt.disabled=usage.state!=='ready';
      el('model').add(opt);
    }
    if (usage.state==='ready') el('model').value=usage.budget>=220?'qwen':'glm';
    el('model').onchange=info;
    el('league').onchange=reset;
    el('topic').onchange=resetCriteria;
    el('add-rule').onclick=addCriterion;
    el('team').onchange=profiles;
    for(const btn of document.querySelectorAll('[data-kind]')) btn.onclick=()=>{kind=btn.dataset.kind;reset();};
    for (const id of ['player','player2']) el(id).oninput=el(id).onfocus=()=>suggest(el(id));
    el('reset').onclick=reset;
    el('scope').open=usage.state!=='ready';
    reset();
    info();
    el('send').disabled=false;
  }
  start().catch(e=>{el('revision').textContent='Archivio non disponibile';feedback(e.message,true);});
})();
