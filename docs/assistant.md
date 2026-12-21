# MyCombo AI

La pagina `/ai` richiede un account web Premium. Ogni domanda viene valutata separatamente. La modalità **Solo dati MyCombo** funziona senza account Cloudflare. Python interpreta i filtri e la domanda, interroga lo stesso archivio di sola lettura degli strumenti MCP e produce la tabella. Se una selezione è ambigua, scegli il tipo di analisi, la squadra o il calciatore nei filtri. Il riconoscimento automatico copre gli argomenti elencati nell'interfaccia.

## Attivazione

1. Per una nuova installazione segui la [guida agli accessi](web-access.md). Su un impianto aggiornato alla migrazione 008 esegui una sola volta `python scripts/setup_mcp.py ai-init` dal computer dell'amministratore. Verifica che lo schema privato rimanga escluso dalla Data API.
2. Usa un account **Workers Free** di [Cloudflare](https://dash.cloudflare.com/). Evita di attivare Workers Paid o crediti a pagamento se vuoi un limite di spesa di zero. Le quote sono condivise con eventuali altre applicazioni dello stesso account.
3. Segui la [guida REST](https://developers.cloudflare.com/workers-ai/get-started/rest-api/) per ottenere Account ID e un token limitato all'account, con i permessi Workers AI Read ed Edit. Non usare la chiave globale.
4. Aggiungi `CLOUDFLARE_ACCOUNT_ID` e `CLOUDFLARE_AI_TOKEN` alle variabili di produzione Vercel. Il token è un segreto. In locale usa il file privato `.env.ai`, escluso da Git e dai pacchetti di deploy. Non mettere le credenziali nel file di esempio.
5. Pubblica la nuova versione o ripeti il deploy. Accedi con Premium e confronta le risposte di **Solo dati MyCombo**, **Qwen** e **GLM**. Il primo test con ciascun modello consuma quota. Se vuoi disattivare le chiamate, rimuovi il token dall'ambiente e ripubblica.

## Quota e riservatezza

I modelli ammessi sono [Qwen 3.8 27B](https://developers.cloudflare.com/workers-ai/models/qwen3.8-27b/) e [GLM-4.7-Flash](https://developers.cloudflare.com/workers-ai/models/glm-4.7-flash/). La scelta è manuale e ogni domanda richiede al massimo una chiamata. Sono previsti cinque tentativi esterni per account MyCombo al giorno UTC e un tetto applicativo di 9.000 unità stimate complessive. La prenotazione è atomica su PostgreSQL e precede la chiamata. Anche un errore può avere consumato risorse, quindi il tentativo resta conteggiato. Una seconda richiesta simultanea dello stesso account riceve soltanto la tabella.

Il limite è una stima prudenziale di 220 unità per Qwen e 40 per GLM, basata su un massimo di 2.200 byte di contenuto in ingresso e 320 o 512 token di completamento. Le unità effettive sono misurate da Cloudflare. Verifica periodicamente [tariffe e disponibilità](https://developers.cloudflare.com/workers-ai/platform/pricing/). Il piano gratuito dell'account è il limite effettivo contro la fatturazione.

Cloudflare riceve la domanda, le istruzioni e una selezione ridotta dei dati sportivi. Evita informazioni personali e credenziali. Le richieste su indisponibilità e quote storiche restano locali. Il modello non dispone di strumenti, SQL, credenziali del database o accesso ai feed. Verifica sempre le cifre nella tabella. La risposta viene mostrata come testo.

La cache su Supabase è separata per utente, modello, domanda e revisione. Conserva l'impronta della richiesta e il commento per il riuso entro 15 minuti. La successiva verifica della quota elimina i commenti scaduti e i record dei giorni UTC precedenti. Il browser mantiene fino a sei risultati nella pagina corrente. Una nuova domanda non invia la conversazione precedente.
