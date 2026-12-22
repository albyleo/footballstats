# MyCombo AI

La pagina `/ai` richiede un account web Premium. Scrivi una domanda libera, anche su giocatori o squadre di campionati diversi. Ogni domanda è indipendente. I filtri e gli esempi sono facoltativi. Se non specifichi un campionato, la ricerca può includere l'ultima stagione disponibile di ciascuna lega.

Con Qwen o GLM il modello legge la domanda e propone fino a tre operazioni in un unico messaggio JSON. Il backend convalida i parametri, risolve i profili e calcola le tabelle sulla stessa revisione dell'archivio. Se la selezione è ambigua, l'assistente può chiedere un chiarimento. Invia di nuovo la domanda completa con il dettaglio richiesto.

Una seconda chiamata interpreta i risultati. La pagina riporta le tabelle, la copertura e quante righe ha visto il modello. Le classifiche mostrano fino a 25 profili. Il confronto tra gol e xG o tra assist e xA include lo scarto calcolato sulle sole gare con entrambi i dati. I modelli possono sbagliare i confronti o scegliere una statistica inadatta. Verifica le cifre nelle tabelle.

In **Solo dati MyCombo** Python interpreta la domanda e i filtri con regole locali. Questa modalità funziona anche senza credenziali Cloudflare.

## Confronti condizionali

Per trovare le prossime partite puoi scrivere «Cerca nei 6 campionati principali incontri con tiri in porta fatti in casa sopra la media e tiri in porta subiti in trasferta sopra la media». Il gruppo comprende Serie A, Premier League, La Liga, Bundesliga, Ligue 1 e Primeira Liga.

In **Archivio e filtri facoltativi → Analisi e filtri → Prossimi incontri e filtri** puoi aggiungere fino a quattro criteri. Scegli casa o trasferta, statistica, confronto e soglia numerica o media della lega. Con **Tutte** ogni criterio deve essere verificato. Con **Almeno una** basta un criterio verificato. Puoi usare la tabella anche senza digitare una domanda.

Ogni squadra è valutata nelle gare di campionato già disputate nella stessa sede e stagione. La media di riferimento è la somma dei valori disponibili divisa per il numero di osservazioni della lega nella stessa sede. La finestra delle ultime N gare si applica a ciascun club prima di escludere i dati mancanti. I confronti precedono gli arrotondamenti. Un valore pari alla media non supera il filtro «maggiore di».

La selezione iniziale copre sette giorni di calendario UTC e richiede cinque gare con dato per ciascun criterio. Si possono scegliere fino a 31 giorni. Il riepilogo distingue partite assenti dal calendario, campioni insufficienti, orari incerti nella giornata corrente e partite che non superano i filtri. La copertura dipende dall'ultimo aggiornamento dell'archivio.

Con criteri manuali o confronti espliciti riconosciuti, Python filtra tutto il calendario prima del commento. Se ci sono risultati serve al massimo una chiamata al modello. Se mancano risultati non viene prenotata quota. Per domande più articolate il modello può anche proporre criteri su classifiche di squadre e calciatori. In queste classifiche il riferimento è la media dei profili della lega sulla base scelta, prima di selezionare un club o limitare la tabella.

## Attivazione

1. Per una nuova installazione segui la [guida agli accessi](web-access.md). Su un impianto aggiornato alla migrazione 008 esegui una sola volta `python scripts/setup_mcp.py ai-init` dal computer dell'amministratore. Verifica che lo schema privato rimanga escluso dalla Data API.
2. Usa un account **Workers Free** di [Cloudflare](https://dash.cloudflare.com/). Evita di attivare Workers Paid o crediti a pagamento se vuoi un limite di spesa di zero. Le quote sono condivise con eventuali altre applicazioni dello stesso account.
3. Segui la [guida REST](https://developers.cloudflare.com/workers-ai/get-started/rest-api/) per ottenere Account ID e un token limitato all'account, con i permessi Workers AI Read ed Edit. Non usare la chiave globale.
4. Aggiungi `CLOUDFLARE_ACCOUNT_ID` e `CLOUDFLARE_AI_TOKEN` alle variabili di produzione Vercel. Il token è un segreto. In locale usa il file privato `.env.ai`, escluso da Git e dai pacchetti di deploy. Non mettere le credenziali nel file di esempio.
5. Pubblica la nuova versione o ripeti il deploy. Accedi con Premium e confronta le risposte di **Solo dati MyCombo**, **Qwen** e **GLM**. Il primo test con ciascun modello consuma quota. Se vuoi disattivare le chiamate, rimuovi il token dall'ambiente e ripubblica.

## Quota e riservatezza

I modelli ammessi sono [Qwen 3.8 27B](https://developers.cloudflare.com/workers-ai/models/qwen3.8-27b/) e [GLM-4.7-Flash](https://developers.cloudflare.com/workers-ai/models/glm-4.7-flash/). Una domanda nuova richiede al massimo due chiamate e occupa un solo tentativo giornaliero. Una risposta in cache non genera chiamate. Sono previsti cinque tentativi esterni per account MyCombo al giorno UTC e un tetto applicativo di 9.000 unità stimate complessive. La prenotazione è atomica su PostgreSQL e precede la chiamata. Anche un errore può avere consumato risorse, quindi il tentativo resta conteggiato. Una seconda richiesta simultanea dello stesso account può ricevere solo i dati elaborati in locale.

Il server riserva 220 unità per Qwen e 40 per GLM per l'intera domanda. Dopo la prima chiamata riduce il budget della seconda in base al consumo comunicato dal servizio, con una stima cautelativa se il consumo manca. Le unità effettive sono misurate da Cloudflare. Verifica periodicamente [tariffe e disponibilità](https://developers.cloudflare.com/workers-ai/platform/pricing/). Il piano gratuito dell'account è il limite effettivo contro la fatturazione.

Cloudflare riceve la domanda, i filtri, le istruzioni e una selezione ridotta dei dati sportivi. Evita informazioni personali e credenziali. Le richieste su indisponibilità e quote storiche restano locali. Il modello può scegliere solo letture consentite. Non riceve SQL, credenziali del database o accesso ai feed. La risposta viene mostrata come testo.

La cache su Supabase è separata per utente, modello, domanda e revisione. Conserva l'impronta della richiesta, il piano di lettura con i parametri sportivi e il commento per il riuso entro 15 minuti. La successiva verifica della quota elimina i commenti scaduti e i record dei giorni UTC precedenti. Il browser mantiene fino a sei risultati nella pagina corrente. Una nuova domanda non invia la conversazione precedente.
