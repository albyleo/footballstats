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

In locale avvia il server su `127.0.0.1` con i file privati `.env.supabase` e `.env.mcp`. Anche il server locale richiede l'accesso. In produzione viene accettato il dominio configurato in `MCP_ORIGIN`. Una configurazione incompleta impedisce la lettura. Il login web gestisce email e password. Gli account che richiedono un secondo fattore restano bloccati finché non sarà disponibile la relativa schermata.

## Invitare una persona

In **Supabase → Authentication → Users → Add user → Invite user** invia l'invito. Con il link standard la persona arriva al sito e imposta la sua password. Dopo la conferma copia il suo **User UID** da Users. Per concedere solo la dashboard esegui il primo comando seguente. Per revocarla esegui il secondo. La revoca elimina anche le sessioni web registrate per quell'utente.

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

Il controllo senza credenziali si aspetta 401 per i tre report, l'export e il POST MCP, e 303 verso il login per le tre pagine private. Verifica anche un accesso reale, il download di un Excel e il logout. Dopo il logout un URL di report deve tornare a rispondere 401.

Il server verifica la sessione prima della cache. Il cookie di produzione è HttpOnly, Secure e SameSite=Lax. Scade entro un'ora. Il database conserva la sua impronta e verifica a ogni richiesta la sessione Supabase e l'abilitazione. I limiti condivisi per utente sono 90 richieste ai report e 6 esportazioni al minuto, con risposta 429 al superamento. I contenuti già scaricati dall'utente restano in suo possesso.
