"""Pobieranie nieprzeczytanej poczty ze skrzynki PSOZ (IMAP over TLS)."""

import imaplib
import logging
import ssl

from django.conf import settings

from . import services

logger = logging.getLogger(__name__)


def fetch(limit=50, connection_factory=None):
    """Przetwarza do `limit` nieprzeczytanych wiadomości; zwraca ich liczbę.

    Wiadomość jest oznaczana jako przeczytana (i przenoszona do PSOZ_IMAP_DONE_FOLDER, jeśli ustawiono)
    dopiero po zapisaniu wyniku w bazie. Błąd połączenia = wyjątek = ponowienie przez kolejkę."""
    factory = connection_factory or _connect
    conn = factory()
    try:
        conn.select(settings.PSOZ_IMAP_FOLDER)
        status, data = conn.uid("SEARCH", None, "UNSEEN")
        if status != "OK":
            raise imaplib.IMAP4.error(f"SEARCH: {status}")
        uids = data[0].split()[:limit]
        for uid in uids:
            status, parts = conn.uid("FETCH", uid, "(BODY.PEEK[])")
            if status != "OK" or not parts or not isinstance(parts[0], tuple):
                logger.warning("IMAP: nie udało się pobrać wiadomości %s", uid)
                continue
            services.process(parts[0][1])
            conn.uid("STORE", uid, "+FLAGS", "(\\Seen)")
            done = settings.PSOZ_IMAP_DONE_FOLDER
            if done:
                status, _ = conn.uid("COPY", uid, done)
                if status == "OK":
                    conn.uid("STORE", uid, "+FLAGS", "(\\Deleted)")
        if settings.PSOZ_IMAP_DONE_FOLDER and uids:
            conn.expunge()
        return len(uids)
    finally:
        try:
            conn.logout()
        except Exception:  # noqa: BLE001
            pass


def _connect():
    context = ssl.create_default_context()
    if settings.PSOZ_IMAP_CA_FILE:
        context.load_verify_locations(settings.PSOZ_IMAP_CA_FILE)
    conn = imaplib.IMAP4_SSL(settings.PSOZ_IMAP_HOST, settings.PSOZ_IMAP_PORT, ssl_context=context, timeout=30)
    conn.login(settings.PSOZ_IMAP_USER, settings.PSOZ_IMAP_PASSWORD)
    return conn
