'use strict';
(() => {
  const el = id => document.getElementById(id);
  const next = new URLSearchParams(location.search).get('next');
  function destination() {
    try {
      const url = new URL(next || '/providers',location.origin);
      if (url.origin===location.origin && ['/providers','/premium','/premium/forecasting','/documentation','/admin','/ai'].includes(url.pathname)) {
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
  if (new URLSearchParams(location.search).get('confirmed')==='1') feedback('Conferma ricevuta. Accedi con email e password.');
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
      const {providers,registration} = await response.json();
      if (registration && el('register')) el('register').hidden = false;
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
  let config,registering=false;
  function mode(signup) {
    registering=signup;
    el('password').value=el('confirm').value='';
    el('password').autocomplete=signup?'new-password':'current-password';
    el('password').minLength=signup?10:1;
    el('confirm-wrap').hidden=el('confirm').disabled=!signup;
    el('confirm').required=signup;
    el('remember').parentElement.hidden=el('recovery').hidden=signup;
    el('mode-title').textContent=signup?'Crea il tuo account':'Accedi all’archivio';
    el('submit-text').textContent=signup?'Registrati':'Accedi';
    el('register').textContent=signup?'Hai già un account? Accedi':'Prima volta? Registrati con email';
    feedback(signup?'Usa l’email autorizzata e una password di almeno 10 caratteri. Ti invieremo un link di conferma.':'');
  }
  if (el('register')) el('register').onclick=()=>mode(!registering);
  el('login').addEventListener('submit',async event=>{
    event.preventDefault();
    const button = el('submit');
    if (!config || button.disabled) return;
    if (registering && (el('password').value.length<10 || el('password').value!==el('confirm').value)) {
      return feedback('Verifica che le due password coincidano e abbiano almeno 10 caratteri.');
    }
    button.disabled = true;
    if (el('register')) el('register').disabled=true;
    feedback('');
    try {
      const response = await fetch(config.issuer+(registering?'/signup':'/token?grant_type=password'),{
        ...opts,method:'POST',credentials:'omit',
        headers:{apikey:config.publishable,'Content-Type':'application/json'},
        body:JSON.stringify({email:el('email').value.trim(),password:el('password').value})
      });
      if (response.status===429) return feedback('Troppi tentativi. Attendi prima di riprovare.');
      if (registering) {
        if (!response.ok) {
          const code = (await response.json().catch(()=>({}))).error_code;
          return feedback(code==='weak_password'?'Scegli una password più sicura.':
            'Registrazione non completata. Verifica l’indirizzo o contatta chi ti ha invitato per controllare l’invio email.');
        }
        mode(false);
        return feedback('Controlla la posta e conferma l’indirizzo per accedere. Se sei già registrato, usa la tua password.');
      }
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
      if (el('confirm')) el('confirm').value='';
      if (el('register')) el('register').disabled=false;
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
