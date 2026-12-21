'use strict';
(() => {
  const el = id => document.getElementById(id);
  const date = value => value ? value.split('-').reverse().join('/') : 'Senza scadenza';
  const timestamp = new Intl.DateTimeFormat('it-IT',{dateStyle:'short',timeStyle:'short',timeZone:'Europe/Rome'});
  const notice = (message,problem=false)=>{
    el('notice').textContent=message;
    el('notice').dataset.error=String(problem);
  };
  const node = (name,text,style='')=>{
    const item=document.createElement(name);
    if (text) item.textContent=text;
    item.className=style;
    return item;
  };
  let state,editing,busy=false;
  const submit=el('allow').querySelector('button[type=submit]');
  function button(label,handler,style=''){
    const item=node('button',label,style);
    item.type='button';
    item.onclick=handler;
    return item;
  }
  function render(){
    if (!state) return;
    const expired = row=>row.until && row.until<state.today;
    const active = row=>!row.suspended && !expired(row);
    el('active').textContent=state.members.filter(active).length;
    el('pending').textContent=state.pending.filter(active).length;
    el('devices').textContent=state.members.reduce((n,row)=>n+row.sessions,0);
    el('until').min=el('edit-until').min=state.today;
    const filter=el('filter').value.toLowerCase().trim();
    const rows=el('rows');
    rows.replaceChildren();
    const people=state.pending.map(r=>({...r,pending:true})).concat(state.members);
    for (const row of people) {
      if (!row.email.toLowerCase().includes(filter)) continue;
      const card=node('article','','member');
      const identity=node('div'),rights=node('div'),usage=node('div'),actions=node('div','','actions');
      const status = row.admin?'Amministratore':row.suspended?'Sospeso':expired(row)?'Scaduto':row.pending?'In attesa':'Attivo';
      identity.append(node('b',row.email),node('small',row.admin?'Proprietario':row.pending?'Primo accesso da completare':
        (row.last?'Accesso '+timestamp.format(new Date(row.last)):'Nessun nuovo accesso')));
      rights.append(node('b',status+' · '+(row.premium?'Premium':'Base'),!active(row)?'expired':row.pending?'waiting':'enabled'),
        node('small',row.until?'Fino al '+date(row.until):date(row.until)));
      const act=(action,label,question)=>{
        if (!question || confirm(label+' per '+row.email+'? '+question)) run({action,emails:[row.email]},label+' · '+row.email);
      };
      if (row.pending) {
        usage.append(node('small','Invia il link di accesso'));
        actions.append(button('Annulla invito',()=>act('cancel','Annulla invito','L’indirizzo perderà l’accesso.'),'danger'));
      } else {
        usage.append(node('b',row.reports+' report · '+row.exports+' Excel'),
          node('small','Sessioni web '+row.sessions+' · Permessi MCP '+row.connectors));
        if (!row.admin) {
          actions.append(button('Modifica',()=>{
            editing=row.email;
            el('editing').textContent=row.email;
            el('edit-premium').checked=row.premium;
            el('edit-until').value=row.until||'';
            el('edit').showModal();
          }));
          if (row.sessions) actions.append(button('Disconnetti',()=>act('logout','Disconnetti','Chiude tutte le sessioni web.')));
          actions.append(row.suspended?button('Riattiva',()=>act('restore','Riattiva')):
            button('Sospendi',()=>act('suspend','Sospendi','L’accesso al sito verrà bloccato. I permessi MCP rimangono separati.'),'danger'));
        }
      }
      card.append(identity,rights,usage,actions);
      rows.append(card);
    }
    if (!rows.childElementCount) rows.append(node('p','Nessun indirizzo corrispondente.'));
  }
  async function request(body){
    const res=await window.myComboFetch('/auth/web/members',body?{
      method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)
    }:{});
    const data=await res.json();
    if (!res.ok) throw new Error(data.error||'Operazione non disponibile.');
    return data;
  }
  async function run(body,message=''){
    if (busy) return;
    busy=true;
    submit.disabled=true;
    el('refresh').disabled=true;
    try {
      if (body) {
        const result=await request(body);
        if (body.action==='allow') {
          message=result.changed+' nuovi indirizzi autorizzati. Già presenti o duplicati ignorati. Copia e invia il link al gruppo.';
          el('addresses').value='';
        }
      }
      state=await request();
      render();
      notice(message);
    } catch (e) {
      state=null;
      el('rows').textContent='Elenco non disponibile. Riprova con Aggiorna.';
      for (const id of ['active','pending','devices']) el(id).textContent='—';
      notice(e.message,true);
    } finally {
      busy=false;
      el('refresh').disabled=false;
      submit.disabled=!state;
    }
  }
  el('allow').onsubmit=event=>{
    event.preventDefault();
    const emails=[...new Set(el('addresses').value.toLowerCase().split(/[,;\s]+/).filter(Boolean))];
    if (!emails.length||emails.length>50) return notice('Inserisci da 1 a 50 indirizzi.',true);
    run({action:'allow',emails,premium:el('premium').checked,until:el('until').value});
  };
  el('edit-form').onsubmit=event=>{
    event.preventDefault();
    el('edit').close();
    run({action:'update',emails:[editing],premium:el('edit-premium').checked,until:el('edit-until').value},'Accesso aggiornato.');
  };
  el('cancel').onclick=()=>el('edit').close();
  el('refresh').onclick=()=>run();
  el('filter').oninput=render;
  el('copy').onclick=async()=>{
    const url=location.origin+'/login';
    try { await navigator.clipboard.writeText(url); notice('Link copiato. Puoi inviarlo al gruppo.'); }
    catch { notice('Copia questo link per il gruppo — '+url); }
  };
  fetch('/auth/web/providers',{cache:'no-store',redirect:'error'}).then(res=>res.json()).then(data=>{
    const names=(data.providers||[]).map(name=>name==='apple'?'Apple':'Google');
    el('method').textContent=names.length
      ? 'Accesso attivo con '+names.join(' e ')+'. Il pannello non invia email.'
      : data.registration?'L’utente può registrarsi dal link con email e password. Per le conferme esterne configura SMTP su Supabase. Il pannello non invia email.':
      'Per i nuovi utenti abilita un provider su Supabase o usa l’invito email di Supabase Auth. Il pannello non invia email.';
  }).catch(()=>{el('method').textContent='Impossibile verificare i metodi di accesso.';});
  run();
})();
