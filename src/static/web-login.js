'use strict';
(() => {
  const el = id => document.getElementById(id);
  const next = new URLSearchParams(location.search).get('next');
  function destination() {
    try {
      const url = new URL(next || '/providers',location.origin);
      if (url.origin===location.origin && ['/providers','/premium','/premium/forecasting','/documentation','/admin'].includes(url.pathname)) {
        return url.pathname+url.search+(location.hash||url.hash);
      }
    } catch {}
    return '/providers';
  }
  const feedback = message => {
    el('feedback').textContent = message;
    el('feedback').hidden = !message;
  };
  const opts = {cache:'no-store',redirect:'error',referrerPolicy:'no-referrer'};
  const reason = new URLSearchParams(location.search).get('error');
  if (reason==='invite') feedback('Account non abilitato. Usa l’email autorizzata oppure contatta chi ti ha invitato.');
  if (reason==='social') feedback('Accesso non completato. Riprova in questa finestra.');
  const remember = () => el('remember')?.checked ? '1' : '0';
  if (typeof window!=='undefined') window.addEventListener('pageshow',event=>{
    if (event.persisted) for (const name of ['google','apple']) el(name).disabled=false;
  });
  async function loadProviders() {
    try {
      const response = await fetch('/auth/web/providers',opts);
      if (!response.ok) return;
      const {providers} = await response.json();
      for (const name of ['google','apple']) {
        if (!providers.includes(name)) continue;
        const button = el(name);
        button.hidden = false;
        el('social').hidden = false;
        if (name==='apple') el('relay').hidden = false;
        button.onclick = async () => {
          button.disabled = true;
          try {
            const params = new URLSearchParams({provider:name,remember:remember(),next:destination()});
            const res = await fetch('/auth/web/social?'+params,{...opts,method:'POST'});
            if (!res.ok) throw new Error();
            const {url} = await res.json();
            if (!url.startsWith(config.issuer+'/authorize?')) throw new Error();
            location.assign(url);
          } catch {
            button.disabled = false;
            feedback('Accesso non disponibile. Riprova tra poco.');
          }
        };
      }
    } catch { /* Password sign-in remains available. */ }
  }
  let config;
  el('login').addEventListener('submit',async event=>{
    event.preventDefault();
    const button = el('submit');
    if (!config || button.disabled) return;
    button.disabled = true;
    feedback('');
    try {
      const response = await fetch(config.issuer+'/token?grant_type=password',{
        ...opts,method:'POST',credentials:'omit',
        headers:{apikey:config.publishable,'Content-Type':'application/json'},
        body:JSON.stringify({email:el('email').value.trim(),password:el('password').value})
      });
      if (response.status===429) return feedback('Troppi tentativi. Attendi prima di riprovare.');
      if (response.status>=500) throw new Error();
      if (!response.ok) return feedback('Verifica email e password del tuo account MyCombo.');
      const {access_token} = await response.json();
      if (!access_token) throw new Error();
      const session = await fetch('/auth/web/session',{
        ...opts,method:'POST',credentials:'same-origin',
        headers:{Authorization:'Bearer '+access_token,'X-MyCombo-Remember':remember()}
      });
      if (session.status===403) return feedback('Account non abilitato. Richiedi l’accesso all’amministratore di MyCombo.');
      if (!session.ok) throw new Error();
      location.replace(destination());
    } catch {
      feedback('Accesso non disponibile. Riprova tra poco.');
    } finally {
      el('password').value = '';
      button.disabled = false;
    }
  });
  fetch('/auth/web/config',opts).then(async response=>{
    if (!response.ok) throw new Error();
    config = await response.json();
    el('submit').disabled = false;
    if (el('social')) void loadProviders();
  }).catch(()=>feedback('Servizio di accesso non disponibile. Ricarica la pagina tra poco.'));
})();
