# Archivio Mail PRO + FinancePlus Document Manager PRO v3

Pacchetto Streamlit/GitHub con due web app:

1. `Archivio_Mail_Clienti_PRO/app.py`
2. `FinancePlus_Document_Manager/app.py`

## Novita v3

- Gmail operativo tramite OAuth con permesso `gmail.modify`.
- Salvataggio del `client_secret.json` e del `token_gmail.json` dopo la prima configurazione.
- Date, mittenti, limiti e cartelle vengono salvati: dopo la prima impostazione non devi reinserirli.
- Possibilita di aggiungere piu mittenti da scaricare.
- Download allegati da Gmail per intervallo data e mittenti.
- Archiviazione automatica per mittente e azienda.
- Creazione/aggiornamento fascicolo cliente in FinancePlus Document Manager.
- Lettura PDF quando possibile per riconoscere azienda, P.IVA, PEC, sede e amministratore.
- Anti-duplicati con MD5.
- Elenco email gia salvate.
- Eliminazione delle email selezionate da Gmail: vengono spostate nel Cestino, non cancellate definitivamente.
- Report CSV scaricabile.

## Percorsi Streamlit

Per pubblicare le app su Streamlit Cloud usa:

- Archivio Mail Clienti PRO: `Archivio_Mail_Clienti_PRO/app.py`
- FinancePlus Document Manager: `FinancePlus_Document_Manager/app.py`

## Prima configurazione Google

1. Google Cloud Console > abilita Gmail API.
2. Crea credenziali OAuth Client ID, tipo Web application.
3. Inserisci come Redirect URI l'URL pubblico Streamlit della web app.
4. Scarica `client_secret.json`.
5. Nella web app apri Configurazione Gmail e carica `client_secret.json`.
6. Genera il link di autorizzazione e autorizza l'account Gmail.
7. Salva il token.

Dopo questa prima configurazione, il sistema usa il token salvato e non richiede intervento a ogni scarico.

## Sicurezza

Il pulsante di eliminazione mail sposta le email nel Cestino Gmail. Gli allegati salvati restano nell'archivio.
