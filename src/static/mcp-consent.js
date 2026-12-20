'use strict';
(() => {
  const el = id => document.getElementById(id);
  const authorization = new URLSearchParams(location.search).get('authorization_id');
  let config, token, callback;
  const fail = message => {
    token = undefined;
    el('status').textContent = message;
    el('approval').hidden = el('login').hidden = true;
  };

  async function auth(path, body) {
    const headers = {apikey: config.publishable, Accept:'application/json'};
    if (token) headers.Authorization = 'Bearer '+token;
    if (body) headers['Content-Type'] = 'application/json';
    const response = await fetch(config.issuer + path, {
      method: body ? 'POST' : 'GET', headers, body: body && JSON.stringify(body),
      redirect:'error', credentials:'omit', cache:'no-store', referrerPolicy:'no-referrer'
    });
    if (!response.ok) throw new Error('auth');
    return response.json();
  }

  function finish(raw) {
    const url = new URL(raw);
    const target = url.origin+url.pathname;
    if (url.username || url.password || url.hash || !(callback ? target===callback :
        Object.values(config.clients).includes(target))) throw new Error('callback');
    token = undefined;
    location.replace(url.href);
  }

  const path = '/oauth/authorizations/'+encodeURIComponent(authorization);
  el('login').addEventListener('submit',async e => {
    e.preventDefault();
    const button = e.currentTarget.querySelector('button');
    if (button.disabled) return;
    button.disabled = true;
    try {
      const session = await auth('/token?grant_type=password', {
        email:el('email').value.trim(),password:el('password').value
      });
      if (!session.access_token) throw new Error('login');
      token = session.access_token;
      const details = await auth(path);
      if (details.redirect_url) return finish(details.redirect_url);
      callback = config.clients[details.client.id];
      if (!callback || details.redirect_uri!==callback || details.authorization_id!==authorization
          || details.user.id!==session.user.id) throw new Error('client');
      el('heading').textContent = 'Autorizzi '+details.client.name+'?';
      el('status').textContent = 'Account '+details.user.email+' · Destinazione '+new URL(callback).hostname+
                                 ' · Permessi OAuth '+details.scope;
      el('login').hidden = true;
      el('approval').hidden = false;
      el('deny').focus();
    } catch {
      if (token) fail('La richiesta è scaduta o non è valida. Chiudi questa pagina e seleziona di nuovo Connetti nel tuo assistente. Usa il nuovo link e completa Autorizza la lettura.');
      else el('status').textContent = 'Accesso non riuscito. Verifica le credenziali del tuo account MyCombo.';
    } finally {
      el('password').value = '';
      button.disabled = false;
    }
  });

  async function consent(action) {
    el('allow').disabled = el('deny').disabled = true;
    try {
      const result = await auth(path+'/consent',{action});
      finish(result.redirect_url);
    } catch {
      fail('Collegamento non completato. Chiudi questa pagina e seleziona di nuovo Connetti nel tuo assistente.');
    }
  }
  el('allow').onclick = () => consent('approve');
  el('deny').onclick = () => consent('deny');

  async function start() {
    if (!authorization || !/^[a-zA-Z0-9_-]{10,128}$/.test(authorization)) {
      return fail('Apri questa pagina dal connettore del tuo assistente.');
    }
    const response = await fetch('/oauth/consent/config',{cache:'no-store',redirect:'error'});
    if (!response.ok) throw new Error('config');
    config = await response.json();
    if (!Object.keys(config.clients).length) {
      return fail('Collegamento non ancora attivo. Registra e autorizza il client prima di accedere.');
    }
    el('login').hidden = false;
    el('status').textContent = 'Accedi con il tuo account MyCombo, poi scegli se autorizzare la lettura. Se hai appena reimpostato la password, avvia una nuova connessione dal tuo assistente.';
  }
  start().catch(() => fail('Accesso non disponibile. Riprova più tardi.'));
})();
