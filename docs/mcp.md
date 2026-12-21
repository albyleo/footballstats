# MyCombo MCP

Il server remoto usa la stessa app Starlette del sito. Accetta Streamable HTTP su `/mcp`. Il programma locale `src/server.py` usa stdio e DuckDB e resta escluso dal deploy. I due programmi hanno strumenti distinti.

## Attivazione con ChatGPT

Usa un client OAuth registrato manualmente. Il server espone i metadati pubblici anche prima del primo collegamento. Tutti gli strumenti richiedono un token valido e un permesso esplicito. La disponibilità dei server MCP personalizzati dipende dall'account ChatGPT e dalle regole del workspace. Per [invitare un altro utente](web-access.md) scegli separatamente i permessi per il sito e per ciascun assistente.

1. Prepara il database una sola volta con il comando `provision` descritto sotto. Se hai già applicato la migrazione 004, applica solo `supabase/migrations/202612190005_mcp_chatgpt.sql` se manca. La funzione `mcp_api.chatgpt_clients` restituisce soltanto identificativi pubblici e redirect dei client manuali attivi autorizzati per questa risorsa.
2. In Supabase Auth conferma l'utente, il Site URL di produzione, OAuth Server e il percorso `/oauth/consent`. Mantieni disattivata la registrazione dinamica. In **Authentication → Hooks → Custom Access Token** verifica che sia attiva `mcp_api.access_token_hook`. Se è già attivo un hook diverso, integra la logica prima di sostituirlo. Usa una chiave di firma asimmetrica ES256 o RS256.
3. In `.env.mcp` imposta `MCP_OAUTH_CLIENTS=chatgpt` e completa `MCP_PUBLISHABLE_KEY` con la chiave pubblica `sb_publishable_…` di **Project Settings → API Keys**. Copia in Vercel Production le cinque variabili MCP indicate nella tabella sotto. Contrassegna `MCP_RUNTIME_DATABASE_URL` come sensibile. Pubblica il codice. Il file privato deve restare fuori da Git.
4. Verifica che `/.well-known/oauth-protected-resource/mcp` restituisca JSON e che una POST a `/mcp` senza token restituisca 401. Apri [ChatGPT Plugins](https://chatgpt.com/plugins), aggiungi un server MCP personalizzato con URL `https://app.example.com/mcp` sul tuo dominio, seleziona OAuth e il client predefinito registrato da te. Copia il redirect esatto mostrato da ChatGPT.
5. In **Supabase → Authentication → OAuth Server** registra manualmente un client dedicato, con un solo redirect. Usa quello fornito da ChatGPT, senza wildcard. Sono supportati il percorso stabile e quello specifico della connessione su `chatgpt.com`. Inserisci il Client ID e l'eventuale Client Secret nei campi OAuth di ChatGPT. Il server MyCombo non usa il secret.
6. Dal progetto esegui i comandi seguenti. Il primo usa l'unico utente confermato attivo. Con più utenti aggiungi `--user-id UUID_UTENTE`. Ogni conferma riguarda la coppia utente e client, per il dominio configurato.

```powershell
.\.venv\Scripts\python.exe scripts\setup_mcp.py chatgpt --client-id UUID_CLIENT_CHATGPT
.\.venv\Scripts\python.exe scripts\setup_mcp.py status
```

Il comando verifica il redirect e simula il contenuto del token nella stessa transazione. L'attivazione dell'hook nella dashboard si verifica con un login reale. L'aggiunta o revoca di un client ChatGPT in questa modalità non richiede un altro deploy.

7. Completa il collegamento in ChatGPT, accedi a MyCombo e autorizza la lettura. Prova `get_data_coverage` per la Serie A e `get_team_stats` per le ultime cinque partite in casa della Roma. Verifica date, copertura e campione. Per revocare usa il comando `revoke` più sotto con gli UUID corretti e scollega il plugin.

Vedi le guide OpenAI sulla [connessione a ChatGPT](https://developers.openai.com/plugins/deploy/connect-chatgpt) e sui [redirect OAuth](https://developers.openai.com/plugins/build/auth).

## Aggiungere Claude a ChatGPT

Per Claude.ai e Claude Desktop usa lo stesso URL HTTPS `/mcp`, gli stessi strumenti e lo stesso account MyCombo. Ciascun assistente ha un client OAuth e un consenso separati. La quota per utente è condivisa. Non serve una chiave API Anthropic. Questa procedura presuppone che ChatGPT funzioni già con `MCP_OAUTH_CLIENTS=chatgpt`.

1. In **Supabase → Authentication → OAuth Server** crea un nuovo client manuale chiamato `Claude - MyCombo`. Imposta come unico redirect `https://claude.ai/api/mcp/auth_callback`. Per un client riservato lascia **Public Client** disattivato e scegli **Token Endpoint Auth Method → client_secret_post** (credenziali nel corpo della richiesta). Conserva ID e segreto in un gestore di password. Mantieni il client ChatGPT, l’hook e il percorso di consenso esistenti. Lascia disattivata la registrazione dinamica.
2. Nella radice del progetto esegui il comando seguente con il solo UUID del nuovo client. Se esistono più utenti confermati aggiungi `--user-id UUID_UTENTE`. Evita di inserire il segreto nella shell, nel repository e su Vercel.

```powershell
.\.venv\Scripts\python.exe scripts\setup_mcp.py claude --client-id UUID_CLIENT_CLAUDE
.\.venv\Scripts\python.exe scripts\setup_mcp.py status
```

Il primo comando installa la funzione della migrazione 006 se manca, verifica il redirect e simula l'hook nella stessa transazione del permesso. Se un controllo fallisce, annulla le modifiche. Prima di procedere controlla che `status` riporti entrambi i client autorizzati. È normale che manchi ancora il consenso di Claude.

3. Pubblica il backend aggiornato mantenendo inizialmente la modalità `chatgpt`. Dopo il deploy e la verifica del punto 2, imposta `MCP_OAUTH_CLIENTS=chatgpt,claude` in `.env.mcp`. In **Vercel → Production** modifica la variabile esistente `MCP_OAUTH_CLIENTS` inserendo solo `chatgpt,claude` e avvia un nuovo deploy del codice aggiornato. Abilitare la modalità doppia prima di avere sia la nuova funzione SQL sia il nuovo backend può interrompere l'accesso MCP.
4. Verifica che `/oauth/consent/config` restituisca i due redirect attesi in `clients`. In [Claude → Connettori](https://claude.ai/customize/connectors) scegli **+ Add → Add custom connector** e incolla l'URL completo `https://app.example.com/mcp` sul tuo dominio. Seleziona **OAuth → Your own OAuth client**, inserisci ID e segreto di Claude e premi **Connect**. Accedi sul dominio MyCombo e autorizza la lettura dopo aver controllato la destinazione `claude.ai`.
5. In una nuova chat chiedi «Usa esclusivamente MyCombo. Esegui get_data_coverage per la Serie A e mostra source, tool, revision e latest_result. Se non hai accesso, fermati senza cercare online». Controlla la chiamata allo strumento. Con `status` puoi verificare consensi e sessioni per assistente. L'orario dell'ultima richiesta MCP è aggregato per utente e da solo non identifica l'assistente.

Per disattivare solo Claude usa `revoke --user-id UUID_UTENTE --client-id UUID_CLIENT_CLAUDE` con lo stesso script, revoca il relativo consenso OAuth e scollega il connettore. Per ripristinare la modalità originale su Vercel imposta `MCP_OAUTH_CLIENTS=chatgpt` e ridistribuisci il backend. La funzione SQL 005 rimane invariata.

Riferimenti per [connettori remoti di Claude](https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp), [OAuth su Claude](https://claude.com/docs/connectors/building/authentication) e [registrazione manuale su Supabase](https://supabase.com/docs/guides/auth/oauth-server/getting-started).

## Gestione dell'account e dei collegamenti

### Recupero della password MyCombo

Apri `/auth/reset-password` sul dominio di produzione oppure **Password dimenticata?** durante il collegamento. Inserisci l’email dell’utente Supabase Auth. Usa il messaggio più recente e verifica l’account mostrato prima di impostare la nuova password. Dopo il salvataggio riavvia la connessione dall’assistente.

Questo flusso usa il modello email standard di Supabase e il Site URL della home. Anche i link generati da **Authentication → Users → Reset password** possono arrivare alla home. Il browser legge il frammento di recupero, elimina i parametri dall’indirizzo e verifica la sessione con Supabase prima di mostrare il modulo. La pagina usa il flusso con frammento `type=recovery`. I modelli personalizzati con scambio di codice PKCE o `token_hash` richiedono un gestore dedicato.

Non inoltrare i link di recupero. Se il link è già stato usato, è scaduto o hai ricaricato la pagina, richiedine uno nuovo. Il reset riguarda solo la password dell’account MyCombo. Le credenziali del database e del client OAuth restano invariate.

### Verificare che una risposta provenga da MyCombo

Il permesso amministrativo e il consenso OAuth sono due passaggi distinti. Se la richiesta è scaduta, torna al plugin in ChatGPT, seleziona **Connetti**, accedi e premi **Autorizza la lettura**. Dopo l'aggiunta di strumenti, aggiorna i metadati con **Refresh** e apri una nuova chat. Seleziona il plugin con `@` nel messaggio che richiede i dati.

> Usa solo MyCombo. Chiama get_data_coverage per la Serie A. Riporta fonte, strumento, revisione e data dell'ultima partita. Se non hai accesso, fermati e spiegami il problema senza cercare online.

Le risposte degli strumenti includono `source`, `tool`, `revision` e `as_of` in UTC. La revisione identifica l'archivio, mentre `as_of` indica quando è stata eseguita l'analisi. Controlla la data dell'ultima partita anche per le classifiche. Nei log di Vercel la stringa `MyCombo MCP tool=` distingue una richiesta completata dai soli messaggi di connessione. Il comando locale `scripts/setup_mcp.py status` mostra stato OAuth, consensi, sessioni e ultima richiesta ammessa, che può includere il solo protocollo.

Per una classifica su tutti i campionati, chiama `rank_shots_on_target_matchups` lasciando vuoto `league`. La finestra temporale predefinita comprende oggi e i successivi sei giorni UTC. Le gare odierne senza orario certo sono escluse. Ogni direzione combina la media dei tiri in porta fatti in quella sede e la media subita dall'avversaria nella sede opposta. Servono almeno cinque osservazioni per entrambe le medie, salvo diversa scelta di `min_matches`. Ogni partita compare una sola volta, ordinata per il più alto dei due indici validi. I campioni restano separati per campionato, stagione e sede. L'indice descrive i dati osservati e non fornisce probabilità.

### Copia locale facoltativa su Windows

Il Client Secret serve al client OAuth di ChatGPT. Tienilo fuori dalle variabili di Vercel e dai file di configurazione del backend. Per conservare una copia locale, salva solo il Client ID in `.secrets/chatgpt-client-id.txt`. La cartella è esclusa da Git e Vercel. Da PowerShell, nella radice del progetto, esegui il primo comando e inserisci il segreto soltanto al prompt mascherato. Il secondo comando verifica la leggibilità della copia.

```powershell
.\scripts\save_chatgpt.ps1
.\scripts\save_chatgpt.ps1 -Check
```

Il file `.secrets/chatgpt.xml` contiene l'identificativo pubblico e il segreto cifrato con [Windows DPAPI](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.utility/export-clixml). Il segreto è recuperabile con lo stesso account sullo stesso PC, anche dai programmi eseguiti con quell'account. Mantieni una copia in un gestore di password se devi cambiare computer. Lo script evita di sovrascrivere una copia esistente. La verifica locale non autentica il client su Supabase.

## Configurazione alternativa con elenco JSON manuale

La modalità JSON sostituisce il registro PostgreSQL dei client ammessi. Se stai aggiungendo Claude a ChatGPT segui la procedura sopra. Per più servizi in modalità JSON includi tutti gli UUID e i redirect autorizzati nella mappa. Conserva i permessi individuali anche in questa modalità.

Il progetto non invia richieste a un’API LLM. Restano i limiti di utilizzo del servizio scelto e dell’infrastruttura. Consulta le [istruzioni di Claude](https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp).

Servono il dominio HTTPS di produzione, un progetto Supabase e i ruoli di lettura e importazione del sito. Sostituisci `https://app.example.com` con il dominio di produzione, senza slash finale.

### 1. Database e ambiente locale

**Se esiste già il file privato `.env.mcp`, passa al punto 2.** Non rigenerare le credenziali.

Solo per una nuova installazione, dopo le prime tre migrazioni dell’archivio, il comando seguente applica le migrazioni MCP 004, 005 e 006 e genera la password del ruolo tecnico. Occorrono la connessione locale del proprietario e quella del lettore Supabase tramite pooler.

```powershell
.\.venv\Scripts\python.exe scripts\setup_mcp.py provision --origin https://app.example.com
```

La password rimane nel file escluso da Git e Vercel. Il comando evita di cambiare password a ruoli esistenti. Se il ruolo è stato creato separatamente, configura la sua connessione tramite l’amministratore del progetto.

### 2. Identità e autorizzazione Supabase

1. In **Authentication → Users** crea l’utente personale con email confermata e password. Annota il suo UUID. Usa un account dedicato. La schermata di consenso usa il login con password e non gestisce flussi MFA interattivi.
2. In **Authentication → URL Configuration** verifica che **Site URL** corrisponda al dominio HTTPS di produzione. La modifica influisce anche sugli altri flussi di accesso del progetto.
3. In **Authentication → OAuth Server** abilita il server OAuth 2.1 e imposta **Authorization Path** a `/oauth/consent`. Lascia disattivata la registrazione dinamica. Usa una chiave di firma asimmetrica ES256 o RS256.
4. Registra un client OAuth dedicato a Claude con redirect esatto `https://claude.ai/api/mcp/auth_callback`. Usa il flusso Authorization Code con PKCE S256 e, per un client riservato, il metodo `client_secret_post`. Conserva il Client ID e, se presente, il Client Secret per il connettore Claude. Il server MyCombo non usa il Client Secret.
5. In **Authentication → Hooks → Custom Access Token** seleziona la funzione Postgres `mcp_api.access_token_hook` e abilitala. Se esiste già un hook, integra la logica in quello esistente prima di cambiarlo. La funzione assegna il destinatario del token e il permesso di lettura alle sole coppie utente/client autorizzate.
6. In **Project Settings → API Keys** copia la **Publishable key** con prefisso `sb_publishable_`. La pagina di consenso la usa per contattare direttamente Supabase Auth. Non usare chiavi segrete o di servizio.

Vedi [configurazione OAuth](https://supabase.com/docs/guides/auth/oauth-server/getting-started), [sicurezza dei token](https://supabase.com/docs/guides/auth/oauth-server/token-security) e [autenticazione MCP](https://supabase.com/docs/guides/auth/oauth-server/mcp-authentication).

### 3. File privato e permessi

Nel file `.env.mcp` completa le due righe seguenti, sostituendo i segnaposto. Usa JSON su una sola riga, senza virgolette esterne.

```dotenv
MCP_PUBLISHABLE_KEY=sb_publishable_INSERISCI_LA_CHIAVE_PUBBLICA
MCP_OAUTH_CLIENTS={"UUID_CLIENT_CLAUDE":"https://claude.ai/api/mcp/auth_callback"}
```

Concedi l’accesso soltanto alla coppia utente e client scelta. Il comando usa il ruolo proprietario locale e non stampa password.

```powershell
.\.venv\Scripts\python.exe scripts\setup_mcp.py grant --user-id UUID_UTENTE --client-id UUID_CLIENT_CLAUDE
.\.venv\Scripts\python.exe scripts\setup_mcp.py status
```

### 4. Vercel e pubblicazione

In **Settings → Environment Variables** aggiungi in Production i cinque valori del file `.env.mcp`. Mantieni `FOOTBALL_STORAGE=supabase`, la connessione `FOOTBALL_DATABASE_URL` del solo lettore e la modalità Premium aperta. Evita di incollare l’intero file `.env` o `.env.supabase`.

| Nome | Uso |
|---|---|
| `MCP_RUNTIME_DATABASE_URL` | Credenziale sensibile. Solo server, ruolo dedicato a cache e limiti |
| `MCP_ORIGIN` | Dominio HTTPS senza percorso né slash finale |
| `MCP_ISSUER` | URL Supabase del progetto terminante in `/auth/v1` |
| `MCP_PUBLISHABLE_KEY` | Chiave pubblica per la pagina di consenso |
| `MCP_OAUTH_CLIENTS` | `chatgpt` per il solo ChatGPT, `chatgpt,claude` per entrambi con migrazione 006, oppure mappa JSON degli ID e redirect HTTPS |

Non aggiungere le credenziali dei fornitori sportivi, la connessione proprietario o quella di importazione all’ambiente web. Dopo aver salvato le variabili pubblica il codice o avvia un nuovo deploy.

### 5. Connettore

1. Verifica che `https://app.example.com/.well-known/oauth-protected-resource/mcp` restituisca il documento di discovery. Una POST senza token a `/mcp` deve ricevere HTTP 401. Una GET a `/mcp` può ricevere 405.
2. In Claude apri **Settings → Connectors → Add custom connector**. Usa `https://app.example.com/mcp`, **OAuth** e **Your own OAuth client**. Inserisci il Client ID e l’eventuale Client Secret nei campi di Claude.
3. Accedi alla pagina MyCombo solo sul dominio configurato. Verifica nome e destinazione, quindi autorizza la lettura.
4. Chiedi «Usa MyCombo per controllare la copertura della Serie A e confrontare Roma e Lazio nelle ultime cinque partite. Mostra le date e i campioni di tiri in porta fatti e subiti».

Per disabilitare subito l’accesso applicativo, usa il comando seguente. Revoca anche il consenso OAuth in Supabase e scollega il connettore.

```powershell
.\.venv\Scripts\python.exe scripts\setup_mcp.py revoke --user-id UUID_UTENTE --client-id UUID_CLIENT_CLAUDE
```

## Dati e limiti

I risultati sono condivisi solo perché questi strumenti restituiscono le stesse statistiche sportive per tutti gli utenti autorizzati. Prima di aggiungere contenuti personali o abbonamenti differenziati occorre separare la cache per autorizzazione. L’accesso MCP non cambia i permessi delle pagine web esistenti.

| Strumento | Dati e interpretazione |
|---|---|
| `get_data_coverage` | Campionati, squadre, gare e tabellini con almeno 11 giocatori per parte. Con `league` aggiunge la copertura per metrica |
| `get_team_stats` | Totali, medie per gara con dato e dimensione del campione |
| `get_player_stats` | Nome anche parziale, club, presenze, titolarità e statistiche per 90 minuti osservati |
| `get_next_matches` | Calendario disponibile, con orario UTC se acquisito. Se manca l’ora può includere gare di oggi già iniziate |
| `compare_teams` | Statistiche contro tutti gli avversari dello stesso campionato |
| `get_recent_form` | Risultati e punti delle ultime 5 o 10 gare, in ordine cronologico |
| `get_home_away_stats` | Campioni separati in casa e trasferta |
| `rank_shots_on_target_matchups` | Prossime gare ordinate per tiri in porta fatti e concessi, con campioni ed esclusioni per campionato |
| `get_expected_goals` | xG, xGA e xGD osservati dove disponibili |
| `get_elo_rating` | Rating per squadra o campionato all’ultimo calcolo |
| `get_match_forecast` | Stime Dixon-Coles e LightGBM per il prossimo incontro. Matrice 0–5 e 6+ gol, casa sulle righe |
| `detect_patterns` | Incroci fra attacco e difesa sopra o sotto la media del campionato. Campioni e valori di riferimento inclusi |
| `get_player_availability` | Assenze segnalate per la squadra nella prossima partita. Oltre 48 ore il dato è da riconfermare |
| `get_historical_odds` | Quote medie 1X2 e Over/Under 2,5 pre-chiusura e chiusura, solo per gare concluse |

Le metriche mancanti restano `null`. Un valore assente non dimostra l’assenza di un evento. Il forecasting esclude il giorno corrente UTC e segue gli aggiornamenti programmati. Il server segnala le revisioni discordanti e sospende le stime e i pattern fino al ricalcolo.

Il ruolo `football_reader` legge l’archivio con transazioni di sola lettura. `mycombo_runtime` controlla il permesso e il budget a ogni POST autenticata, incluso il protocollo, senza accesso diretto allo schema sportivo. Il limite è di 30 richieste per utente per minuto UTC su tutte le istanze. Le risposte sono riutilizzabili per 60 secondi a parità di revisione, data UTC, strumento e filtri. La cache PostgreSQL ha 512 slot e non contiene token. Il controllo delle firme legge le chiavi pubbliche Supabase con cache locale di cinque minuti.

### Diagnosi del collegamento OAuth

Se Claude restituisce un riferimento `ofid_…`, esegui `scripts/setup_mcp.py status`. Una richiesta approvata con consenso attivo e zero sessioni richiede di controllare lo scambio del codice presso Supabase. Nei log Auth cerca `POST /oauth/token` all’ora del tentativo. Se compare `invalid authentication method`, confronta il metodo richiesto con quello configurato per il client Claude. Per le credenziali inviate nel corpo della richiesta serve `client_secret_post`. Correggi solo quel client e riparti da **Connect**. Il riferimento di Claude serve all’assistenza e da solo non identifica l’errore. Consulta i [metodi di autenticazione di Supabase](https://supabase.com/docs/guides/auth/oauth-server/oauth-flows) e la [segnalazione sul connettore Claude](https://github.com/anthropics/claude-ai-mcp/issues/667).

Se ChatGPT segnala che non riesce a rilevare OAuth, verifica sul dominio di produzione i passaggi seguenti, in ordine.

1. Apri `/.well-known/oauth-protected-resource/mcp`. Deve rispondere con HTTP 200, `resource` uguale all'URL completo di `/mcp` e `authorization_servers` contenente l'issuer Supabase con il suffisso `/auth/v1`. I metadati pubblici funzionano anche prima della registrazione di un client.
2. Controlla che una POST senza credenziali a `/mcp` restituisca HTTP 401 e l'intestazione `WWW-Authenticate`. La GET dal browser può restituire 405. Mantieni OAuth obbligatorio.
3. Controlla che `/oauth/consent/config` restituisca HTTP 200. Un oggetto `clients` vuoto è previsto prima di autorizzare il primo client. Se i metadati funzionano ma il consenso restituisce 404, cerca `MyCombo MCP configuration` nei log di esecuzione di Vercel. Il log indica il nome dell'impostazione da verificare senza mostrarne il valore. Dopo aver modificato le variabili, esegui un nuovo deploy.

HTTP 404 può indicare una configurazione incompleta, un dominio diverso o la modalità Premium disattivata. HTTP 403 indica un accesso non autorizzato. HTTP 429 richiede di attendere il tempo indicato in `Retry-After`. HTTP 503 può indicare configurazione privata incompleta o servizio di autenticazione o database temporaneamente indisponibile. Non inviare token tramite parametri URL.

## MCP e DuckDB per esperimenti locali

L'installazione facoltativa per il vecchio archivio CSV usa un client stdio.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-mcp.txt
.\.venv\Scripts\python.exe src\ingest.py --no-samples
.\.venv\Scripts\python.exe scripts\smoke_test.py
```

`ingest.py` importa i CSV in `football_mvp.duckdb`. Verifica le fonti caricate prima di analizzare i dati. I risultati sintetici in `data/samples/` servono soltanto ai test. L'archivio locale è indipendente dai dati del sito.

`src/server.py` espone `describe_schema`, `find_team` e `query` tramite stdio. Configura il client con il percorso locale dell'interprete e dello script. La variabile `FOOTBALL_DB` seleziona un database diverso. Conserva l'eventuale configurazione `.mcp.json` fuori da Git.

`src/db.py` apre DuckDB in sola lettura con accesso esterno disabilitato. Le scritture, la lettura di file esterni, COPY e ATTACH sono bloccati. Una lista di operazioni ammesse e un limite di righe restringono le query generate. Il server remoto non espone alcun endpoint SQL.

Le viste di `src/schema.py` normalizzano i CSV. `matches` contiene le gare, `team_match_stats` una riga per squadra e partita e `team_match_form` aggiunge risultati, punti e ordine delle partite. Usa entrambe le sedi quando calcoli i totali stagionali. I campi assenti rimangono NULL e le date storiche con anno a due cifre vengono normalizzate.
