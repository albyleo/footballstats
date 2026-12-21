'use strict';
(() => {
  const el = id => document.getElementById(id);
  const request = el('request');
  const update = el('update');
  let config, token;

  function feedback(text) {
    el('feedback').textContent = text;
    el('feedback').hidden = !text;
  }

  function show(title, text, form) {
    el('heading').textContent = title;
    el('status').textContent = text;
    feedback('');
    request.hidden = form !== request;
    update.hidden = form !== update;
  }

  function clearSession() {
    token = undefined;
    update.reset();
    el('account').value = '';
  }

  function expired() {
    clearSession();
    show('Richiedi un nuovo link', 'Il link è scaduto, incompleto o già utilizzato. Apri solo il messaggio più recente.', request);
  }

  const options = {credentials:'omit', cache:'no-store', redirect:'error', referrerPolicy:'no-referrer'};
  async function auth(path, method, body) {
    const headers = {apikey:config.publishable, Accept:'application/json'};
    if (token) headers.Authorization = 'Bearer ' + token;
    if (body) headers['Content-Type'] = 'application/json';
    return fetch(config.issuer + path, {...options,method,headers,body:JSON.stringify(body)});
  }

  function onSubmit(form, action) {
    form.addEventListener('submit',async event => {
      event.preventDefault();
      const button = form.querySelector('button');
      if (form.hidden || button.disabled) return;
      button.disabled = true;
      feedback('');
      try {
        await action();
      } catch {
        feedback('Connessione non riuscita. Controlla la rete e riprova.');
      } finally {
        button.disabled = false;
      }
    });
  }

  onSubmit(request,async () => {
    // Let Supabase use the configured Site URL, including for dashboard emails.
    const response = await auth('/recover','POST',{email:el('email').value.trim()});
    if (response.status === 429) return feedback('Attendi qualche minuto prima di richiedere un altro link.');
    if (!response.ok) return feedback('Invio non riuscito. Riprova tra qualche minuto.');
    request.reset();
    show('Controlla la posta', 'Se l’indirizzo è associato a MyCombo, riceverai un link per impostare la nuova password. Controlla anche lo spam.');
  });

  onSubmit(update,async () => {
    if (!token) return expired();
    const password = el('password').value;
    if (!password || password !== el('confirm').value) {
      feedback('Le password non coincidono. Controlla la conferma.');
      el('confirm').focus();
      return;
    }
    const response = await auth('/user','PUT',{password});
    if (response.status === 401 || response.status === 403) return expired();
    if (!response.ok) {
      const {error_code:code} = await response.json().catch(() => ({}));
      if (code === 'same_password') return feedback('Scegli una password diversa dalla precedente.');
      if (code === 'weak_password') return feedback('Prova una password più lunga con maiuscole, minuscole, numeri e simboli.');
      if (response.status === 429) return feedback('Troppi tentativi. Attendi qualche minuto e riprova.');
      return feedback('Password non aggiornata. Controlla i dati e riprova.');
    }
    // Only close this recovery session, never other connected clients.
    void auth('/logout?scope=local','POST').catch(() => {});
    clearSession();
    show('Password aggiornata', 'Accedi a MyCombo con la nuova password. Per usare un assistente, seleziona Connetti anche nella sua app.');
  });

  async function start() {
    const fragment = new URLSearchParams(location.hash.slice(1));
    const hasCallback = Boolean(location.hash || location.search);
    history.replaceState(null,'',location.pathname);
    const type = fragment.get('type');
    if (['recovery','invite'].includes(type) && !fragment.has('error') && !fragment.has('error_code')) {
      token = fragment.get('access_token');
    }
    const response = await fetch('/auth/reset-password/config',options);
    if (!response.ok) throw new Error('config');
    config = await response.json();
    if (!token) {
      if (hasCallback) return expired();
      return show('Recupera la password', 'Inserisci l’email che usi per accedere a MyCombo.',request);
    }
    const user = await auth('/user','GET');
    if (user.status === 401 || user.status === 403) return expired();
    if (!user.ok) throw new Error('unavailable');
    const account = await user.json();
    if (!account.email || account.is_anonymous) return expired();
    el('account').value = account.email;
    show(type==='invite' ? 'Benvenuto su MyCombo' : 'Scegli la nuova password',
         'Verifica che l’indirizzo email sia il tuo e scegli una password.',update);
  }

  window.addEventListener('pagehide',clearSession);
  window.addEventListener('pageshow',event => { if (event.persisted) location.reload(); });
  start().catch(() => {
    clearSession();
    show('Recupero non disponibile', 'Riprova tra qualche minuto e richiedi un nuovo link.',config ? request : null);
  });
})();
