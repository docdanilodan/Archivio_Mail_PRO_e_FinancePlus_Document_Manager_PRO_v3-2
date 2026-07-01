# Archivio Mail Clienti PRO v3

Web app Streamlit per scaricare allegati Gmail, organizzarli per mittente/azienda, gestire duplicati e spostare nel Cestino Gmail le email gia salvate.

## Funzioni

- Configurazione Gmail OAuth salvata dopo la prima volta.
- Salvataggio automatico di mittenti, date, cartella generale e limite messaggi.
- Download allegati per intervallo data.
- Piu mittenti da controllare.
- Cartelle: `Cartella generale / mittente / azienda / anno-mese`.
- Anti-duplicati MD5.
- Report CSV.
- Elenco mail salvate.
- Eliminazione selettiva da Gmail tramite spostamento nel Cestino.

## Avvio locale

```bash
pip install -r requirements.txt
streamlit run app.py
```

## Streamlit Cloud

Main file path:

```text
Archivio_Mail_Clienti_PRO/app.py
```

## Google OAuth

Serve un client OAuth Web Application con Gmail API abilitata e scope `gmail.modify`.
