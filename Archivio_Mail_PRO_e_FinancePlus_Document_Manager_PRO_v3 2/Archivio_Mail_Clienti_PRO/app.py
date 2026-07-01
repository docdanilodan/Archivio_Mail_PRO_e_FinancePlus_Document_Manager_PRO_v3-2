import base64
import csv
import datetime as dt
import email.utils
import hashlib
import io
import json
import os
import re
import sqlite3
import zipfile
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

import pandas as pd
import streamlit as st

try:
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import Flow
    from google.auth.transport.requests import Request
    from googleapiclient.discovery import build
except Exception:
    Credentials = None
    Flow = None
    Request = None
    build = None

APP_TITLE = "Archivio Mail Clienti PRO"
BASE_DIR = Path("archivio_mail_data")
DB_PATH = BASE_DIR / "archivio_mail.db"
CLIENT_SECRET_PATH = BASE_DIR / "client_secret.json"
TOKEN_PATH = BASE_DIR / "token_gmail.json"
SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]

DEFAULT_SENDERS = """elibetty731@gmail.com
Valentinaboratto82@gmail.com
stefano.faraone@eurofintechsrl.it
praticheBS@proton.me
sergio.pedolazzi@katudi.it
paolo.baldinelli@katudi.it
pratiche@katudi.it
niccolo.sovico@ener2crowd.com"""

st.set_page_config(page_title=APP_TITLE, page_icon="📥", layout="wide")
st.markdown(
    """
<style>
.block-container{padding-top:1.2rem;max-width:1500px;}
.card{background:#fff;border:1px solid #e8edf5;border-radius:16px;padding:16px;box-shadow:0 4px 18px rgba(0,0,0,.045)}
.ok{border:1px solid #a7f3d0;background:#ecfdf5;color:#064e3b;border-radius:12px;padding:10px;}
.warn{border:1px solid #facc15;background:#fffbeb;color:#713f12;border-radius:12px;padding:10px;}
.danger{border:1px solid #fecaca;background:#fef2f2;color:#7f1d1d;border-radius:12px;padding:10px;}
.small-muted{color:#667085;font-size:12px;}
</style>
""",
    unsafe_allow_html=True,
)

# -----------------------------------------------------------------------------
# Database
# -----------------------------------------------------------------------------

def db() -> sqlite3.Connection:
    BASE_DIR.mkdir(exist_ok=True)
    return sqlite3.connect(DB_PATH)


def init_db() -> None:
    BASE_DIR.mkdir(exist_ok=True)
    c = db(); cur = c.cursor()
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS allegati(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            message_id TEXT,
            thread_id TEXT,
            data_mail TEXT,
            mittente TEXT,
            azienda TEXT,
            oggetto TEXT,
            nome_file TEXT,
            tipo TEXT,
            dimensione INTEGER,
            md5 TEXT UNIQUE,
            percorso TEXT,
            fonte TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS email_downloads(
            message_id TEXT PRIMARY KEY,
            thread_id TEXT,
            data_mail TEXT,
            mittente TEXT,
            oggetto TEXT,
            azienda_principale TEXT,
            attachments_count INTEGER DEFAULT 0,
            saved_count INTEGER DEFAULT 0,
            duplicate_count INTEGER DEFAULT 0,
            status TEXT,
            gmail_link TEXT,
            deleted_gmail INTEGER DEFAULT 0,
            deleted_at TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    cur.execute("CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT)")
    # Compatibility for old databases.
    cur.execute("PRAGMA table_info(allegati)")
    existing = {r[1] for r in cur.fetchall()}
    for col, typ in {
        "message_id": "TEXT", "thread_id": "TEXT", "fonte": "TEXT"
    }.items():
        if col not in existing:
            cur.execute(f"ALTER TABLE allegati ADD COLUMN {col} {typ}")
    c.commit(); c.close()


def get_setting(key: str, default: str = "") -> str:
    c = db(); cur = c.cursor(); cur.execute("SELECT value FROM settings WHERE key=?", (key,)); row = cur.fetchone(); c.close()
    return row[0] if row else default


def set_setting(key: str, value: str) -> None:
    c = db(); c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (key, value)); c.commit(); c.close()

# -----------------------------------------------------------------------------
# Utility
# -----------------------------------------------------------------------------

def clean_name(value: str, fallback: str = "Da verificare") -> str:
    value = (value or "").strip()
    value = re.sub(r"[\\/:*?\"<>|]+", "-", value)
    value = re.sub(r"\s+", " ", value).strip()
    return value[:100] or fallback


def normalize_space(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def md5_bytes(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


def b64url_decode(data: str) -> bytes:
    data = data or ""
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def detect_company(text: str) -> str:
    raw = normalize_space(text).upper()
    patterns = [
        r"([A-Z0-9À-Ù '&.,\-]{2,100}\s+(?:S\.R\.L\.|SRL|S\.P\.A\.|SPA|S\.A\.S\.|SAS|S\.N\.C\.|SNC|SRLS|S\.R\.L\.S\.))",
        r"(?:azienda|cliente|pratica|documenti|bilancio|visura|societ[aà])\s*[:\-]?\s*([A-Z0-9À-Ù '&.,\-]{3,100})",
    ]
    for p in patterns:
        m = re.search(p, raw, re.I)
        if m:
            val = re.sub(r"\b(?:PARTITA IVA|CODICE FISCALE|PEC|REA|SEDE LEGALE)\b.*$", "", m.group(1), flags=re.I)
            return clean_name(val.strip(" :-;,."), "Da verificare")
    return "Da verificare"


def parse_senders(text: str) -> List[str]:
    rows = [x.strip() for x in re.split(r"[\n,;]+", text or "") if x.strip()]
    seen, out = set(), []
    for r in rows:
        key = r.lower()
        if key not in seen:
            out.append(r); seen.add(key)
    return out


def end_exclusive(end_date: dt.date) -> str:
    return (end_date + dt.timedelta(days=1)).strftime("%Y/%m/%d")


def gmail_link(message_id: str) -> str:
    return f"https://mail.google.com/mail/u/0/#all/{message_id}"


def get_header(headers: List[Dict], name: str) -> str:
    for h in headers or []:
        if h.get("name", "").lower() == name.lower():
            return h.get("value", "")
    return ""


def get_msg_date(msg: Dict) -> str:
    internal = msg.get("internalDate")
    if internal:
        try:
            return dt.datetime.fromtimestamp(int(internal) / 1000).date().isoformat()
        except Exception:
            pass
    headers = msg.get("payload", {}).get("headers", [])
    date_raw = get_header(headers, "Date")
    try:
        return email.utils.parsedate_to_datetime(date_raw).date().isoformat()
    except Exception:
        return dt.date.today().isoformat()


def iter_parts(payload: Dict) -> Iterable[Dict]:
    if not payload:
        return
    if payload.get("filename") or payload.get("body", {}).get("attachmentId"):
        yield payload
    for part in payload.get("parts", []) or []:
        yield from iter_parts(part)


def read_table(sql: str, params: Tuple = ()) -> pd.DataFrame:
    c = db()
    try:
        return pd.read_sql_query(sql, c, params=params)
    finally:
        c.close()

# -----------------------------------------------------------------------------
# Google OAuth / Gmail API
# -----------------------------------------------------------------------------

def google_libs_ok() -> bool:
    return all([Credentials, Flow, Request, build])


def save_client_secret(uploaded) -> None:
    BASE_DIR.mkdir(exist_ok=True)
    CLIENT_SECRET_PATH.write_bytes(uploaded.getvalue())


def token_status() -> Tuple[bool, str]:
    if not TOKEN_PATH.exists():
        return False, "Token non ancora creato"
    try:
        creds = Credentials.from_authorized_user_file(str(TOKEN_PATH), SCOPES)
        if creds.valid:
            return True, "Token Gmail valido"
        if creds.expired and creds.refresh_token:
            creds.refresh(Request())
            TOKEN_PATH.write_text(creds.to_json(), encoding="utf-8")
            return True, "Token Gmail aggiornato automaticamente"
        return False, "Token presente ma non valido: reimpostare autorizzazione"
    except Exception as exc:
        return False, f"Token non leggibile: {exc}"


def get_redirect_uri() -> str:
    return get_setting("google_redirect_uri", "http://localhost:8501")


def make_flow() -> Flow:
    flow = Flow.from_client_secrets_file(str(CLIENT_SECRET_PATH), scopes=SCOPES, redirect_uri=get_redirect_uri())
    return flow


def get_authorization_url() -> str:
    flow = make_flow()
    auth_url, _ = flow.authorization_url(access_type="offline", include_granted_scopes="true", prompt="consent")
    return auth_url


def store_token_from_code(code: str) -> None:
    flow = make_flow()
    flow.fetch_token(code=code.strip())
    TOKEN_PATH.write_text(flow.credentials.to_json(), encoding="utf-8")


def get_gmail_service():
    ok, msg = token_status()
    if not ok:
        raise RuntimeError(msg)
    creds = Credentials.from_authorized_user_file(str(TOKEN_PATH), SCOPES)
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
        TOKEN_PATH.write_text(creds.to_json(), encoding="utf-8")
    return build("gmail", "v1", credentials=creds)


def gmail_search_ids(service, sender: str, start: dt.date, end: dt.date, limit: int) -> List[str]:
    query = f"from:{sender} after:{start.strftime('%Y/%m/%d')} before:{end_exclusive(end)} has:attachment"
    ids: List[str] = []
    page_token = None
    while len(ids) < limit:
        resp = service.users().messages().list(
            userId="me", q=query, maxResults=min(500, limit - len(ids)), pageToken=page_token
        ).execute()
        ids.extend([m["id"] for m in resp.get("messages", [])])
        page_token = resp.get("nextPageToken")
        if not page_token:
            break
    return ids


def get_attachment_bytes(service, message_id: str, part: Dict) -> bytes:
    body = part.get("body", {})
    if body.get("data"):
        return b64url_decode(body["data"])
    att_id = body.get("attachmentId")
    if not att_id:
        return b""
    att = service.users().messages().attachments().get(userId="me", messageId=message_id, id=att_id).execute()
    return b64url_decode(att.get("data", ""))


def save_attachment_record(
    *,
    root_name: str,
    sender: str,
    company: str,
    date_mail: str,
    subject: str,
    filename: str,
    data: bytes,
    message_id: str,
    thread_id: str,
    fonte: str,
) -> Tuple[str, str]:
    digest = md5_bytes(data)
    year_month = date_mail[:7]
    dest_dir = BASE_DIR / clean_name(root_name, "Archivio") / clean_name(sender) / clean_name(company) / year_month
    dest_dir.mkdir(parents=True, exist_ok=True)
    safe_name = clean_name(filename, "allegato")
    dest = dest_dir / safe_name

    c = db(); cur = c.cursor()
    try:
        cur.execute(
            """
            INSERT INTO allegati(message_id,thread_id,data_mail,mittente,azienda,oggetto,nome_file,tipo,dimensione,md5,percorso,fonte)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (message_id, thread_id, date_mail, sender, company, subject, safe_name, Path(safe_name).suffix.lower(), len(data), digest, str(dest), fonte),
        )
        if dest.exists():
            dest = dest.with_name(f"{dest.stem}_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}{dest.suffix}")
        dest.write_bytes(data)
        c.commit(); return "salvato", str(dest)
    except sqlite3.IntegrityError:
        return "duplicato", ""
    finally:
        c.close()


def upsert_email_download(row: Dict) -> None:
    c = db(); cur = c.cursor()
    cur.execute(
        """
        INSERT INTO email_downloads(message_id,thread_id,data_mail,mittente,oggetto,azienda_principale,attachments_count,saved_count,duplicate_count,status,gmail_link,deleted_gmail)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,COALESCE((SELECT deleted_gmail FROM email_downloads WHERE message_id=?),0))
        ON CONFLICT(message_id) DO UPDATE SET
            thread_id=excluded.thread_id,
            data_mail=excluded.data_mail,
            mittente=excluded.mittente,
            oggetto=excluded.oggetto,
            azienda_principale=excluded.azienda_principale,
            attachments_count=excluded.attachments_count,
            saved_count=excluded.saved_count,
            duplicate_count=excluded.duplicate_count,
            status=excluded.status,
            gmail_link=excluded.gmail_link
        """,
        (
            row["message_id"], row["thread_id"], row["data_mail"], row["mittente"], row["oggetto"], row["azienda_principale"],
            row["attachments_count"], row["saved_count"], row["duplicate_count"], row["status"], row["gmail_link"], row["message_id"],
        ),
    )
    c.commit(); c.close()


def mark_deleted(message_id: str) -> None:
    c = db(); c.execute("UPDATE email_downloads SET deleted_gmail=1, deleted_at=CURRENT_TIMESTAMP WHERE message_id=?", (message_id,)); c.commit(); c.close()


def download_from_gmail(
    *,
    start: dt.date,
    end: dt.date,
    senders: List[str],
    root_name: str,
    limit_per_sender: int,
    delete_after_saved: bool,
) -> pd.DataFrame:
    service = get_gmail_service()
    processed_ids = set()
    report_rows = []
    progress = st.progress(0)
    total_steps = max(1, len(senders))

    for s_idx, sender in enumerate(senders, start=1):
        ids = gmail_search_ids(service, sender, start, end, int(limit_per_sender))
        for mid in ids:
            if mid in processed_ids:
                continue
            processed_ids.add(mid)
            msg = service.users().messages().get(userId="me", id=mid, format="full").execute()
            payload = msg.get("payload", {})
            headers = payload.get("headers", [])
            subject = get_header(headers, "Subject") or "Senza oggetto"
            from_header = get_header(headers, "From") or sender
            parsed_sender = email.utils.parseaddr(from_header)[1] or sender
            date_mail = get_msg_date(msg)
            snippet = msg.get("snippet", "")
            thread_id = msg.get("threadId", "")
            saved_count, dup_count, att_count = 0, 0, 0
            companies = []
            for part in iter_parts(payload):
                filename = part.get("filename") or ""
                if not filename:
                    continue
                data = get_attachment_bytes(service, mid, part)
                if not data:
                    continue
                att_count += 1
                company = detect_company(f"{subject} {snippet} {filename}")
                companies.append(company)
                status, path = save_attachment_record(
                    root_name=root_name,
                    sender=parsed_sender,
                    company=company,
                    date_mail=date_mail,
                    subject=subject,
                    filename=filename,
                    data=data,
                    message_id=mid,
                    thread_id=thread_id,
                    fonte="gmail_api",
                )
                if status == "salvato":
                    saved_count += 1
                elif status == "duplicato":
                    dup_count += 1
                report_rows.append({
                    "data_mail": date_mail, "mittente": parsed_sender, "azienda": company, "oggetto": subject,
                    "file": filename, "esito": status, "percorso": path, "message_id": mid,
                })
            status_mail = "Salvata" if saved_count else ("Gia presente" if dup_count else "Nessun allegato")
            upsert_email_download({
                "message_id": mid,
                "thread_id": thread_id,
                "data_mail": date_mail,
                "mittente": parsed_sender,
                "oggetto": subject,
                "azienda_principale": companies[0] if companies else "Da verificare",
                "attachments_count": att_count,
                "saved_count": saved_count,
                "duplicate_count": dup_count,
                "status": status_mail,
                "gmail_link": gmail_link(mid),
            })
            if delete_after_saved and att_count > 0 and (saved_count + dup_count) == att_count:
                service.users().messages().trash(userId="me", id=mid).execute()
                mark_deleted(mid)
        progress.progress(min(1.0, s_idx / total_steps))
    return pd.DataFrame(report_rows)


def trash_selected_messages(message_ids: List[str]) -> Tuple[int, List[str]]:
    service = get_gmail_service()
    ok, errors = 0, []
    for mid in message_ids:
        try:
            service.users().messages().trash(userId="me", id=mid).execute()
            mark_deleted(mid)
            ok += 1
        except Exception as exc:
            errors.append(f"{mid}: {exc}")
    return ok, errors


def export_zip() -> io.BytesIO:
    mem = io.BytesIO()
    with zipfile.ZipFile(mem, "w", zipfile.ZIP_DEFLATED) as z:
        if BASE_DIR.exists():
            for p in BASE_DIR.rglob("*"):
                if p.is_file() and p.name not in {"client_secret.json", "token_gmail.json"}:
                    z.write(p, p.relative_to(BASE_DIR.parent))
    mem.seek(0)
    return mem


def save_manual_files(files, sender: str, subject: str, date_mail: str, root_name: str) -> Tuple[int, int]:
    saved, skipped = 0, 0
    for up in files:
        data = up.getvalue()
        company = detect_company(f"{subject} {up.name}")
        status, _ = save_attachment_record(
            root_name=root_name,
            sender=sender,
            company=company,
            date_mail=date_mail,
            subject=subject,
            filename=up.name,
            data=data,
            message_id=f"manuale_{md5_bytes((sender+subject+up.name).encode())}",
            thread_id="manuale",
            fonte="upload/manuale",
        )
        if status == "salvato": saved += 1
        else: skipped += 1
    return saved, skipped

# -----------------------------------------------------------------------------
# UI
# -----------------------------------------------------------------------------

init_db()
st.title("📥 Archivio Mail Clienti PRO")
st.caption("Scarica allegati Gmail, salva configurazione/token, archivia per mittente e azienda, elimina da Gmail le email selezionate gia salvate.")

with st.sidebar:
    st.header("Stato")
    libs_ok = google_libs_ok()
    if not libs_ok:
        st.error("Librerie Google mancanti. Installa requirements.txt aggiornato.")
    secret_ok = CLIENT_SECRET_PATH.exists()
    tok_ok, tok_msg = token_status() if libs_ok else (False, "Token non verificabile")
    st.write("Client secret:", "✅ presente" if secret_ok else "⚠️ assente")
    st.write("Token Gmail:", "✅ " + tok_msg if tok_ok else "⚠️ " + tok_msg)
    st.download_button("⬇️ Scarica archivio ZIP", data=export_zip(), file_name="Archivio_Mail_Clienti_PRO_export.zip", mime="application/zip")

# automatic handling of OAuth callback code
try:
    q_code = st.query_params.get("code", "")
except Exception:
    q_code = ""
if isinstance(q_code, list):
    q_code = q_code[0] if q_code else ""
if q_code and google_libs_ok() and CLIENT_SECRET_PATH.exists() and not TOKEN_PATH.exists():
    try:
        store_token_from_code(q_code)
        st.success("Autorizzazione Gmail completata: token salvato. Dalla prossima volta non devi rifare l'accesso.")
    except Exception as exc:
        st.error(f"Errore salvataggio token: {exc}")

(tab_download, tab_saved, tab_search, tab_settings, tab_manual) = st.tabs([
    "📥 Scarica Gmail", "🗑️ Mail salvate / elimina", "🔍 Cerca", "⚙️ Configurazione", "📎 Import manuale"
])

with tab_download:
    c1, c2, c3 = st.columns(3)
    default_start = dt.date.fromisoformat(get_setting("mail_start", "2026-05-01"))
    default_end = dt.date.fromisoformat(get_setting("mail_end", "2026-06-30"))
    start = c1.date_input("Da data", default_start)
    end = c2.date_input("A data", default_end)
    root_name = c3.text_input("Cartella generale", get_setting("root_name", "ALLEGATI_MAIL_01-05-2026_30-06-2026"))
    senders_text = st.text_area("Mittenti da scaricare", get_setting("mail_senders", DEFAULT_SENDERS), height=170)
    c4, c5 = st.columns(2)
    limit_per_sender = c4.number_input("Limite messaggi per mittente", min_value=10, max_value=5000, value=int(get_setting("limit_per_sender", "500")), step=50)
    delete_after_saved = c5.checkbox("Dopo il salvataggio sposta subito le email Gmail nel Cestino", value=False)
    if st.button("💾 Salva impostazioni", type="secondary"):
        set_setting("mail_start", start.isoformat()); set_setting("mail_end", end.isoformat())
        set_setting("root_name", root_name); set_setting("mail_senders", senders_text); set_setting("limit_per_sender", str(limit_per_sender))
        st.success("Impostazioni salvate. Dalla prossima volta saranno gia compilate.")
    if st.button("📥 Scarica allegati e genera archivio", type="primary"):
        if not token_status()[0]:
            st.error("Prima completa la configurazione Gmail nella scheda Configurazione.")
        else:
            with st.spinner("Scarico Gmail e salvo allegati..."):
                df = download_from_gmail(start=start, end=end, senders=parse_senders(senders_text), root_name=root_name, limit_per_sender=int(limit_per_sender), delete_after_saved=delete_after_saved)
            st.success(f"Operazione completata. Allegati processati: {len(df)}")
            st.dataframe(df, use_container_width=True, hide_index=True)
            if not df.empty:
                st.download_button("Scarica report CSV", df.to_csv(index=False).encode("utf-8"), "report_download_gmail.csv", "text/csv")

with tab_saved:
    st.subheader("Mail gia salvate")
    st.markdown("Da qui puoi selezionare le email gia archiviate e spostarle nel Cestino Gmail. Non vengono cancellati gli allegati salvati nell'archivio.")
    emails = read_table("SELECT message_id,data_mail,mittente,azienda_principale,oggetto,attachments_count,saved_count,duplicate_count,status,deleted_gmail,gmail_link FROM email_downloads ORDER BY data_mail DESC, created_at DESC")
    if emails.empty:
        st.info("Nessuna email salvata nel database.")
    else:
        show_only_not_deleted = st.checkbox("Mostra solo email non ancora eliminate da Gmail", value=True)
        view = emails[emails["deleted_gmail"] == 0] if show_only_not_deleted else emails
        st.dataframe(view, use_container_width=True, hide_index=True)
        labels = [f"{r.data_mail} | {r.mittente} | {r.azienda_principale} | {r.oggetto[:80]} | {r.message_id}" for r in view.itertuples()]
        selected = st.multiselect("Seleziona mail da spostare nel Cestino Gmail", labels)
        selected_ids = [x.split(" | ")[-1] for x in selected]
        confirm = st.text_input("Per confermare scrivi ELIMINA")
        if st.button("🗑️ Sposta le mail selezionate nel Cestino Gmail", type="primary"):
            if confirm != "ELIMINA":
                st.error("Conferma non valida. Scrivi ELIMINA.")
            elif not selected_ids:
                st.error("Nessuna email selezionata.")
            else:
                ok, errors = trash_selected_messages(selected_ids)
                st.success(f"Email spostate nel Cestino Gmail: {ok}")
                if errors:
                    st.error("Errori: " + "\n".join(errors[:5]))

with tab_search:
    q = st.text_input("Cerca per azienda, mittente, oggetto, file o percorso")
    rows = read_table("SELECT data_mail,mittente,azienda,oggetto,nome_file,tipo,dimensione,percorso,message_id FROM allegati ORDER BY data_mail DESC, id DESC")
    if q and not rows.empty:
        rows = rows[rows.apply(lambda r: q.lower() in " ".join(map(str, r.values)).lower(), axis=1)]
    st.dataframe(rows, use_container_width=True, hide_index=True)

with tab_settings:
    st.subheader("Configurazione Gmail una sola volta")
    st.markdown("""
1. In Google Cloud abilita **Gmail API**.
2. Crea credenziali **OAuth Client ID - Web application**.
3. Inserisci tra gli URI autorizzati il redirect della tua app Streamlit.
4. Scarica `client_secret.json` e caricalo qui.
5. Premi **Genera link autorizzazione**, autorizza Gmail e salva il token. Dopo la prima volta il token resta salvato.
""")
    redirect = st.text_input("Redirect URI autorizzato Google", get_redirect_uri(), help="Su Streamlit Cloud usa l'URL pubblico della tua app. In locale puoi usare http://localhost:8501")
    if st.button("💾 Salva Redirect URI"):
        set_setting("google_redirect_uri", redirect)
        st.success("Redirect URI salvato.")
    secret = st.file_uploader("Carica client_secret.json", type=["json"])
    if secret and st.button("💾 Salva client_secret.json"):
        save_client_secret(secret)
        st.success("Client secret salvato. Rimarra memorizzato per le prossime esecuzioni.")
    if google_libs_ok() and CLIENT_SECRET_PATH.exists():
        try:
            url = get_authorization_url()
            st.link_button("🔐 Apri autorizzazione Google", url)
            code = st.text_input("Codice OAuth ricevuto / parametro code", type="password")
            if st.button("✅ Salva token Gmail") and code:
                store_token_from_code(code)
                st.success("Token salvato. Dalla prossima volta non devi intervenire.")
        except Exception as exc:
            st.error(f"Errore generazione autorizzazione: {exc}")
    st.divider()
    if st.button("♻️ Reimposta token Gmail"):
        if TOKEN_PATH.exists(): TOKEN_PATH.unlink()
        st.warning("Token rimosso. Dovrai autorizzare di nuovo Gmail.")

with tab_manual:
    st.subheader("Import manuale allegati")
    sender = st.text_input("Mittente", parse_senders(get_setting("mail_senders", DEFAULT_SENDERS))[0])
    subject = st.text_input("Oggetto/testo utile per riconoscere azienda", "Documenti bilancio BEL GARDEN EUROPE SRL")
    date_mail = st.date_input("Data mail", dt.date(2026, 5, 1)).isoformat()
    root_manual = st.text_input("Cartella generale import manuale", get_setting("root_name", "ALLEGATI_MAIL_01-05-2026_30-06-2026"), key="root_manual")
    files = st.file_uploader("Carica allegati", accept_multiple_files=True)
    if st.button("📎 Archivia allegati manuali") and files:
        saved, skipped = save_manual_files(files, sender, subject, date_mail, root_manual)
        st.success(f"Archiviati: {saved} - duplicati saltati: {skipped}")
