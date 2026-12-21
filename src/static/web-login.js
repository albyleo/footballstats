'use strict';
(() => {
  const el = id => document.getElementById(id);
  const next = new URLSearchParams(location.search).get('next');
  function destination() {
    try {
      const url = new URL(next || '/providers',location.origin);
      if (url.origin===location.origin && ['/providers','/premium','/premium/forecasting','/documentation'].includes(url.pathname)) {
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
        ...opts,method:'POST',credentials:'same-origin',headers:{Authorization:'Bearer '+access_token}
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
  }).catch(()=>feedback('Servizio di accesso non disponibile. Ricarica la pagina tra poco.'));
})();
