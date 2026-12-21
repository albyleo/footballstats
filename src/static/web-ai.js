'use strict';
(() => {
  const el=id=>document.getElementById(id);
  const number=new Intl.NumberFormat('it-IT',{maximumFractionDigits:2});
  const date=value=>value?value.slice(0,10).split('-').reverse().join('/'):'—';
  const cell=value=>value==null?'—':typeof value==='number'?number.format(value):String(value);
  const messages={
    offline:'Modelli esterni non configurati. Sono disponibili le analisi sui dati MyCombo.',
    unavailable:'Controllo della quota non disponibile. Analisi limitata ai dati MyCombo.',
    local:'Analisi calcolata dall’archivio. Nessuna chiamata a un modello.',
    limit:'Quota disponibile insufficiente. I dati MyCombo restano consultabili. Ripristino alle 00:00 UTC.',
    busy:'Hai già una richiesta in corso. Nessuna chiamata aggiuntiva.',
    failed:'Il modello non ha completato la risposta. Il tentativo è conteggiato e non viene ripetuto.',
    private:'Possibile dato privato nella domanda. Nessun invio al modello.'
  };
  let catalog=[],running=false,usage={};
  const active=()=>catalog[Number(el('league').value)];
  function feedback(text='',error=false){
    el('message').textContent=text;
    el('message').dataset.error=String(error);
  }
  function info(){
    const external=el('model').value!=='local';
    el('privacy').textContent=external
      ? 'Cloudflare riceve la domanda e una sintesi dei dati della tabella. Non inserire dati personali. Ogni domanda è indipendente.'
      : messages[usage.state]||'Solo archivio MyCombo. Nessun invio esterno. Ogni domanda è indipendente.';
    el('quota').textContent=external&&usage.remaining!=null?usage.remaining+'/5 rimaste oggi':'';
  }
  function reset(){
    const group=active();
    for (const id of ['team','opponent']) {
      el(id).replaceChildren(new Option('Automatico',''));
      group.teams.forEach(name=>el(id).add(new Option(name,name)));
    }
    el('venue').value='all';
    el('window').value='0';
    el('topic').value='auto';
    el('player').value='';
    el('examples').replaceChildren();
    const [a,b]=group.teams;
    const samples=[
      a && 'Come sta giocando '+a+' nelle ultime 5 gare? Mostra la forma.',
      a && b && 'Confronta '+a+' e '+b+' sui tiri in porta fatti e subiti.',
      a && 'Come cambiano gli xG di '+a+' tra casa e trasferta?',
      'Quali giocatori hanno più assist?',
      'Quali squadre hanno subito più tiri in porta?',
      'Quali sono i prossimi incroci sui tiri in porta?'
    ];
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
  function show(question,{report:r,explanation:ai}){
    const card=el('answer').content.firstElementChild.cloneNode(true);
    const put=(selector,s)=>{card.querySelector(selector).textContent=s;};
    put('.meta',[r.league,r.season,ai.model||'Archivio',ai.state==='cached'?'in cache':''].filter(Boolean).join(' · '));
    put('h2',r.title);
    put('.asked',question);
    if (ai.answer) {
      card.querySelector('.comment').hidden=false;
      put('.comment',ai.answer);
    }
    put('.notice',[r.note,messages[ai.state]].filter(Boolean).join(' '));
    const table=card.querySelector('table');
    if (r.rows.length) {
      table.createTHead().append(tableRow('th',r.columns));
      const body=table.createTBody();
      for (const row of r.rows) body.append(tableRow('td',row));
    } else table.hidden=true;
    put('footer',['MyCombo · rev. '+r.revision,r.latest?'Ultimo dato '+date(r.latest):'',
      '— dato assente',ai.answer?'Commento generato con AI, verifica i dati nella tabella.':''].filter(Boolean).join(' · '));
    const container=el('answers');
    container.before(el('message'));
    container.after(el('examples'));
    container.prepend(card);
    while (container.childElementCount>6) container.lastElementChild.remove();
    card.scrollIntoView({block:'nearest'});
    if (ai.remaining!=null) usage={...usage,remaining:ai.remaining};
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
    if (running||!active()) return;
    const question=el('question').value.trim().replace(/\s+/g,' ');
    if (question.length<3) return feedback('Scrivi una domanda.',true);
    const {league,season}=active();
    const params={question,league,season,last_n:Number(el('window').value)};
    for (const id of ['topic','team','opponent','player','model','venue']) params[id]=el(id).value.trim();
    running=el('send').disabled=true;
    feedback('Analisi delle partite in archivio…');
    try {
      const result=await fetchJson('/api/ai/ask',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(params)});
      feedback();
      show(question,result);
    } catch (e) { feedback(e.message,true); }
    finally { running=el('send').disabled=false; }
  };
  async function start(){
    const config=await fetchJson('/api/ai/options');
    catalog=config.leagues;
    usage=config.usage;
    if (!catalog.length) throw new Error('Nessuna competizione disponibile.');
    el('revision').textContent='Archivio / rev. '+config.revision;
    for (const [k,v] of Object.entries(config.topics)) el('topic').add(new Option(v,k));
    catalog.forEach((g,i)=>el('league').add(new Option(g.league+' · '+g.season,String(i))));
    const preferred=catalog.findLastIndex(g=>g.league==='Serie A');
    if (preferred>=0) el('league').selectedIndex=preferred;
    if (usage.state==='ready'){
      for (const [name,label] of Object.entries(config.models)) el('model').add(new Option(label,name));
      if (usage.remaining>0) el('model').value=usage.budget>=220?'qwen':usage.budget>=40?'glm':'local';
    }
    el('model').onchange=info;
    el('league').onchange=()=>{reset();el('question').value='';};
    el('reset').onclick=reset;
    el('filters').open=window.innerWidth>850;
    reset();
    info();
    el('send').disabled=false;
  }
  start().catch(e=>{el('revision').textContent='Archivio non disponibile';feedback(e.message,true);});
})();
