# Accesso a MyCombo su invito

Ogni persona usa il proprio account MyCombo in Supabase Auth. L'amministratore può abilitare separatamente il sito e ciascun client OAuth. Un account creato o confermato da solo non dà accesso ai dati. Il proprietario del progetto esegue i comandi seguenti dalla radice del repository con la propria configurazione locale. Sostituisci i segnaposto UUID con gli identificativi di Supabase.

## Prima configurazione

1. Configura [Supabase e il ruolo runtime](mcp.md). Il sito usa `FOOTBALL_STORAGE=supabase`, `FOOTBALL_DATABASE_URL`, `MCP_RUNTIME_DATABASE_URL`, `MCP_ISSUER`, `MCP_ORIGIN` e `MCP_PUBLISHABLE_KEY`. Per gli assistenti configura anche `MCP_OAUTH_CLIENTS`. Mantieni le connessioni amministrative fuori da Vercel e da Git.
2. Controlla che il **Site URL** in Supabase Auth corrisponda al dominio HTTPS di produzione. Verifica gli inviti con un indirizzo autorizzato. Il [servizio email predefinito di Supabase](https://supabase.com/docs/guides/auth/auth-smtp) limita i destinatari ai membri del progetto. Per gli utenti esterni configura SMTP personalizzato. Evita di aggiungere ospiti al team amministrativo.
3. Esegui una volta il seguente comando dopo aver confermato il primo account. Installa la migrazione 007 se manca e abilita l'utente indicato.

```powershell
.\.venv\Scripts\python.exe scripts\setup_mcp.py web-init --user-id UUID_PROPRIETARIO
.\.venv\Scripts\python.exe scripts\setup_mcp.py web-status
```

4. Abilita il proprietario per la gestione del sito. Il comando applica la migrazione 008 in una transazione. Per un aggiornamento da 007 esegui questo comando prima del deploy. Il ruolo non può essere assegnato dall'interfaccia web.

```powershell
.\.venv\Scripts\python.exe scripts\setup_mcp.py web-admin-init --user-id UUID_PROPRIETARIO
```

In locale avvia il server su `127.0.0.1` con i file privati `.env.supabase` e `.env.mcp`. Anche il server locale richiede l'accesso. In produzione viene accettato il dominio configurato in `MCP_ORIGIN`. Una configurazione incompleta impedisce la lettura. Gli account che richiedono un secondo fattore restano bloccati finché non sarà disponibile la relativa schermata.

## Login con Google e Apple

1. In Supabase, in **Authentication → URL Configuration → Redirect URLs**, aggiungi l'URL HTTPS del sito seguito da `/auth/web/callback`. Mantieni l'indirizzo di produzione come Site URL. Usa percorsi esatti. Per test locali puoi autorizzare separatamente il percorso completo come `http://127.0.0.1:8078/auth/web/callback`.
2. Per [Google](https://supabase.com/docs/guides/auth/social-login/auth-google) crea un client OAuth di tipo applicazione web in Google Cloud. Usa l'origine del sito come origine JavaScript autorizzata. Inserisci come URI di reindirizzamento l'URL fornito da Supabase, `https://PROJECT_REF.supabase.co/auth/v1/callback`. Configura nome e contatti della schermata di consenso e, se il client è in modalità test, gli utenti di prova. Salva Client ID e Client Secret nel provider Google di Supabase Auth e abilitalo.
3. Per [Apple](https://supabase.com/docs/guides/auth/social-login/auth-apple) servono un [App ID primario abilitato e un Services ID collegato](https://developer.apple.com/help/account/capabilities/configure-sign-in-with-apple-for-the-web/). Usa `PROJECT_REF.supabase.co` come dominio e la stessa callback Supabase come Return URL. In Supabase imposta il Services ID come primo identificativo e configura il secret generato con la chiave Apple. Rinnova il secret prima della scadenza, almeno ogni sei mesi. Custodisci la chiave privata fuori dal progetto.
4. I pulsanti su `/login` compaiono solo per i provider abilitati. La configurazione è memorizzata per un massimo di due minuti per istanza. Se non è disponibile rimane il login con password. Nessun segreto dei provider va in Git, nel browser o su Vercel. Il percorso `/oauth/consent` è riservato ai connettori e resta separato.

La risposta del provider torna a Supabase. L'applicazione scambia il codice monouso con PKCE sul server e verifica la firma del token, la sessione e l'identità. L'account Supabase può essere creato anche per un indirizzo privo di invito se le registrazioni sono aperte. Senza abilitazione la dashboard rimane inaccessibile. Il primo accesso di nuovi utenti social richiede che Supabase consenta la creazione del loro account.

## Abilitare un gruppo

1. Accedi con l'account proprietario, apri **Gestisci accessi** oppure `/admin`.
2. Incolla gli indirizzi email separati da virgola o su più righe. Scegli se includere Premium e l'eventuale ultimo giorno di accesso, secondo il fuso italiano. Premi **Autorizza**. Gli indirizzi già presenti vengono ignorati.
3. Premi **Copia link di accesso** e condividi il link con il gruppo. Il pannello salva una lista di indirizzi autorizzati, senza inviare messaggi. Se hai attivato Google o Apple non serve un invito SMTP. Con Apple chi usa la funzione Nascondi la mia email deve farsi autorizzare l'indirizzo relay verificato oppure condividere l'indirizzo già abilitato al primo accesso.
4. Al primo login valido il permesso viene associato allo UUID dell'account. Il pannello mostra l'ultimo login web, le sessioni attive e i totali dei report e degli Excel dall'aggiornamento. Puoi annullare una richiesta in attesa, cambiare Premium e scadenza, disconnettere tutte le sessioni di un utente, sospenderlo o riabilitarlo. I permessi MCP sono indipendenti e si revocano separatamente. L'accesso Base comprende l'esploratore e l'esportazione. Premium aggiunge analisi e forecasting.

## Alternativa con password

Per la registrazione autonoma abilita email e password, registrazioni e conferma email in Supabase Auth. Configura [SMTP per utenti esterni](https://supabase.com/docs/guides/auth/auth-smtp) e verifica il Site URL. Una volta autorizzato nel pannello, l'utente apre `/login`, sceglie **Prima volta? Registrati con email**, imposta una password di almeno 10 caratteri, conferma l'email e accede. Il modulo compare quando la configurazione Supabase consente la conferma. La password va direttamente a Supabase. L'autorizzazione all'archivio resta separata dalla creazione dell'account e viene verificata sul server.

Per chi preferisce una password, autorizza l'indirizzo nel pannello e invia un invito da **Supabase → Authentication → Users → Add user → Invite user**. Con il link standard la persona arriva al sito e imposta la sua password. Se preferisci gestire l'accesso da riga di comando, usa lo UUID di un account già confermato senza invito pendente. Il primo comando abilita la dashboard con Premium e il secondo revoca l'accesso web ed elimina le sessioni web registrate.

```powershell
.\.venv\Scripts\python.exe scripts\setup_mcp.py web-grant --user-id UUID_UTENTE
.\.venv\Scripts\python.exe scripts\setup_mcp.py web-revoke --user-id UUID_UTENTE
```

La persona può entrare da `/login` sul dominio di produzione. La dashboard comprende esploratore, Premium, forecasting ed export Excel. La home, i testi della documentazione, il recupero password e i metadati OAuth restano pubblici.

## Consentire l'uso da ChatGPT

- **Stesso workspace Business o Enterprise**. Se consentito, apri MyCombo nei plugin e usa **Share plugin** con la persona. Usa il Client ID dell'integrazione condivisa per il permesso qui sotto. Consulta la [guida alla condivisione](https://help.openai.com/en/articles/20001256-plugins-in-chatgpt).
- **Account separato**. Un plugin privato non compare con una ricerca globale. Se l'account lo permette, la persona apre [Plugins](https://chatgpt.com/plugins), seleziona **+ → Add custom MCP server**, inserisce MyCombo, l'URL HTTPS del sito seguito da `/mcp` e sceglie OAuth. Chiedile il solo redirect ufficiale indicato da ChatGPT. In Supabase registra un altro client manuale con quell'unico redirect esatto, lasciando invariati i client esistenti. Se l'interfaccia supporta un client pubblico preregistrato, scegli **Public Client** con PKCE e metodo `none`. Fornisci alla persona il relativo **Client ID** da inserire nelle impostazioni OAuth avanzate. Se viene richiesto obbligatoriamente un secret, evita di condividere le credenziali esistenti. Usa la condivisione nel workspace o l'accesso web. Vedi [configurazione ChatGPT](https://developers.openai.com/plugins/deploy/connect-chatgpt) e [registrazione OAuth su Supabase](https://supabase.com/docs/guides/auth/oauth-server/getting-started).

Per abilitare l'utente al client selezionato, esegui il comando seguente in modalità registro `chatgpt` o `chatgpt,claude`.

```powershell
.\.venv\Scripts\python.exe scripts\setup_mcp.py chatgpt --user-id UUID_UTENTE --client-id UUID_CLIENT_CHATGPT
```

La persona termina il collegamento in ChatGPT, accede con il proprio account MyCombo e autorizza la lettura. In una nuova chat seleziona il plugin e chiedi di eseguire `get_data_coverage`. Per Claude usa il [client dedicato](mcp.md) e il comando `claude` con i relativi identificativi. Questi permessi sono indipendenti dall'accesso al sito e non richiedono un nuovo deploy. Per rimuovere un permesso usa il comando seguente e revoca il relativo consenso OAuth.

```powershell
.\.venv\Scripts\python.exe scripts\setup_mcp.py revoke --user-id UUID_UTENTE --client-id UUID_CLIENT
```

## Controllo dopo il deploy

Controlla anche gli URL delle versioni precedenti con [Vercel Deployment Protection](https://vercel.com/docs/deployment-protection). Standard Protection consente di proteggere le distribuzioni precedenti lasciando raggiungibile il dominio di produzione per il flusso OAuth.

```powershell
.\.venv\Scripts\python.exe scripts\check_web_access.py https://esempio.it
```

Il controllo senza credenziali si aspetta 401 per i tre report, l'export, il POST MCP, il profilo, la gestione degli utenti e le due API dell'assistente. Le cinque pagine private devono restituire 303 verso il login. Verifica anche un accesso reale, il download di un Excel e il logout. Dopo il logout un URL di report deve tornare a rispondere 401.

Il server verifica la sessione prima della cache. Il cookie di produzione è HttpOnly, Secure e SameSite=Lax. Normalmente scade entro un'ora. Se selezioni **Resta connesso su questo dispositivo**, la sessione applicativa si rinnova durante l'uso per un massimo di 30 giorni e scade dopo circa 7 giorni di inattività. Il rinnovo riguarda esclusivamente la sessione web. MyCombo non conserva il refresh token di Supabase. Il database conserva l'impronta del cookie e verifica a ogni richiesta la presenza della sessione Supabase, eventuali sospensioni e l'abilitazione. I limiti condivisi per utente sono 90 richieste ai report e 6 esportazioni al minuto, con risposta 429 al superamento. I contenuti già scaricati dall'utente restano in suo possesso.
