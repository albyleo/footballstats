'use strict';
(() => {
  const login = () => '/login?next='+encodeURIComponent(location.pathname+location.search+location.hash);
  const docs = location.pathname==='/documentation';
  let channel;
  try { channel = new BroadcastChannel('mycombo-web'); } catch { /* Optional cross-tab sign-out. */ }
  if (channel) channel.onmessage = event => {
    if (event.data==='logout') location.replace('/');
  };
  window.addEventListener('pageshow',event=>{ if (event.persisted) location.reload(); });
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'web-signout';
  button.textContent = 'Esci';
  button.hidden = docs;
  button.onclick = async () => {
    button.disabled = true;
    try {
      const response = await fetch('/auth/web/session',{method:'DELETE',cache:'no-store',redirect:'error'});
      if (!response.ok) throw new Error();
      channel?.postMessage('logout');
      location.replace('/');
    } catch {
      button.disabled = false;
      alert('Disconnessione non riuscita. Riprova.');
    }
  };
  document.querySelector('.app-header nav')?.append(button);
  if (!docs && location.pathname!=='/admin' && document.querySelector('.app-header nav')) {
    fetch('/auth/web/me',{cache:'no-store',redirect:'error'}).then(async response=>{
      if (!response.ok) return;
      const profile = await response.json();
      if (profile.premium && location.pathname!=='/ai') {
        const ai=document.createElement('a');
        ai.href='/ai';
        ai.textContent='MyCombo AI';
        button.before(ai);
      }
      if (profile.admin) {
        const link = document.createElement('a');
        link.href='/admin';
        link.textContent='Gestisci accessi';
        button.before(link);
      }
      if (profile.premium===false) {
        window.myComboBasic=true;
        for (const a of document.querySelectorAll('.app-header nav a[href^="/premium"]')) a.remove();
        for (const a of document.querySelectorAll('a.profile-link')) a.replaceWith(a.textContent);
      }
    }).catch(()=>{});
  }
  window.myComboFetch = async (path,options={})=>{
    const response = await fetch(path,{...options,cache:'no-store',credentials:'same-origin',redirect:'error'});
    if (response.status===401) {
      if (docs) {
        const link = document.createElement('a');
        link.href = login();
        link.textContent = 'Accedi per consultare i dati di copertura ↗';
        document.getElementById('docs-status').replaceChildren(link);
        document.getElementById('half-summary').textContent = 'Accedi a MyCombo per consultare i controlli.';
        for (const id of ['catalog','half-table','data-warnings','sync']) document.getElementById(id).replaceChildren();
        document.getElementById('export-audit').disabled = true;
        document.getElementById('audit-league').disabled = true;
        button.hidden = true;
      } else location.replace(login());
    } else if (response.ok) button.hidden = false;
    return response;
  };
})();
