'use strict';
(() => {
  const el = id => document.getElementById(id);
  const authorization = new URLSearchParams(location.search).get('authorization_id');
  let config, token, callback;
  const reconnect = 'Chiudi questa pagina e avvia di nuovo Connetti dal tuo assistente.';
  // Show only known error identifiers. Auth responses and redirect URLs can contain secrets.
  const codes = new Set(['invalid_credentials','invalid_request','invalid_client','unauthorized_client',
    'access_denied','invalid_scope','session_expired','session_not_found','bad_jwt','not_found',
    'validation_failed','unexpected_failure','server_error','over_request_rate_limit',
    'oauth_authorization_not_found','oauth_authorization_expired','oauth_authorization_already_processed']);
  const fail = message => {
    token = undefined;
    el('heading').textContent = 'Collegamento interrotto';
    el('status').textContent = message;
    el('approval').hidden = el('login').hidden = true;
  };

  class AuthFailure extends Error {
    constructor(reason, status, code) {
      super(reason);
      this.status = status;
      this.code = codes.has(code) ? code : '';
    }
  }

  function explain(step, error) {
    if (!(error instanceof AuthFailure)) return step+' · Errore inatteso. '+reconnect;
    if (error.message==='callback') {
      return 'Ritorno all’assistente · Destinazione assente o diversa da quella autorizzata. '+reconnect;
    }
    if (error.message==='client') {
      return 'Verifica OAuth · Client, indirizzo di ritorno o utente non corrispondente. '+reconnect;
    }
    if (error.message==='network') {
      return step+' · Nessuna risposta leggibile dal browser. Controlla la rete e prova una finestra privata. '+reconnect;
    }
    const tag = step+' · HTTP '+error.status+(error.code ? ' · '+error.code : '')+'. ';
    if (error.message==='format') return tag+'Risposta inattesa dal servizio di accesso. '+reconnect;
    if (error.status===429) return tag+'Troppe richieste. Attendi qualche minuto prima di riprovare.';
    if (error.status>=500) return tag+'Errore del servizio di accesso. Riprova tra qualche minuto.';
    if (error.code==='invalid_credentials') return tag+'Verifica le credenziali del tuo account MyCombo.';
    if (error.status===401) return tag+'Sessione non valida o scaduta. '+reconnect;
    if (error.status===403) return tag+'Accesso rifiutato. Verifica l’account MyCombo e i permessi del client.';
    if (error.status===404 || error.status===410 || error.code==='oauth_authorization_expired') {
      return tag+'Richiesta non trovata o scaduta. '+reconnect;
    }
    return tag+reconnect;
  }

  async function auth(path, body) {
    const headers = {apikey: config.publishable, Accept:'application/json'};
    if (token) headers.Authorization = 'Bearer '+token;
    if (body) headers['Content-Type'] = 'application/json';
    let response;
    try {
      response = await fetch(config.issuer + path, {
        method: body ? 'POST' : 'GET', headers, body: body && JSON.stringify(body),
        redirect:'error', credentials:'omit', cache:'no-store', referrerPolicy:'no-referrer'
      });
    } catch { throw new AuthFailure('network'); }
    const data = await response.json().catch(()=>null);
    if (!response.ok) throw new AuthFailure('http',response.status,data?.error_code || data?.error);
    if (!data || typeof data!=='object') throw new AuthFailure('format',response.status);
    return data;
  }

  function finish(raw) {
    let url;
    try { url = new URL(raw); }
    catch { throw new AuthFailure('callback'); }
    const target = url.origin+url.pathname;
    if (url.username || url.password || url.hash || !(callback ? target===callback :
        Object.values(config.clients).includes(target))) throw new AuthFailure('callback');
    token = undefined;
    location.replace(url.href);
  }

  const path = '/oauth/authorizations/'+encodeURIComponent(authorization);
  el('login').addEventListener('submit',async e => {
    e.preventDefault();
    const button = e.currentTarget.querySelector('button');
    if (button.disabled) return;
    button.disabled = true;
    let step = 'Accesso a MyCombo';
    try {
      const session = await auth('/token?grant_type=password', {
        email:el('email').value.trim(),password:el('password').value
      });
      if (!session.access_token || !session.user?.id) throw new AuthFailure('format',200);
      token = session.access_token;
      step = 'Verifica OAuth';
      const details = await auth(path);
      if (details.redirect_url) return finish(details.redirect_url);
      callback = config.clients[details.client?.id];
      if (!callback || details.redirect_uri!==callback || details.authorization_id!==authorization
          || details.user?.id!==session.user.id) throw new AuthFailure('client');
      el('heading').textContent = 'Autorizzi '+details.client.name+'?';
      el('status').textContent = 'Account '+details.user.email+' · Destinazione '+new URL(callback).hostname+
                                 ' · Permessi OAuth '+details.scope;
      el('login').hidden = true;
      el('approval').hidden = false;
      el('deny').focus();
    } catch (error) {
      if (token) fail(explain(step,error));
      else el('status').textContent = explain(step,error);
    } finally {
      el('password').value = '';
      button.disabled = false;
    }
  });

  async function consent(action) {
    if (!token || !callback || el('allow').disabled) return;
    el('allow').disabled = el('deny').disabled = true;
    el('status').textContent = 'Invio della scelta in corso…';
    try {
      const result = await auth(path+'/consent',{action});
      finish(result.redirect_url);
    } catch (error) {
      fail(explain('Consenso OAuth',error));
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
