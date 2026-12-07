"""Minimalny klient REST API Paperless-ngx (biblioteka standardowa, bez zależności).

PSOZ łączy się z Paperless jednym kontem serwisowym (token). Użytkownicy PSOZ nie potrzebują
kont w Paperless: dokumenty podpięte do obiektu/zgłoszenia oglądają przez PSOZ, który sprawdza
uprawnienia. Konto serwisowe powinno widzieć w Paperless tylko dokumenty, które wolno
pokazywać w PSOZ.
"""

import json
import uuid
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from django.conf import settings


class PaperlessError(Exception):
    """retry=True: błąd przejściowy (brak połączenia, przeciążenie) – warto spróbować później."""

    def __init__(self, message, retry=False):
        super().__init__(message)
        self.retry = retry


def is_configured():
    return bool(settings.PSOZ_PAPERLESS_URL and settings.PSOZ_PAPERLESS_TOKEN)


def public_url(document_id):
    base = (settings.PSOZ_PAPERLESS_PUBLIC_URL or settings.PSOZ_PAPERLESS_URL).rstrip("/")
    return f"{base}/documents/{document_id}/details"


class PaperlessClient:
    def __init__(self, url=None, token=None, timeout=None):
        self.url = (url or settings.PSOZ_PAPERLESS_URL).rstrip("/")
        self.token = token or settings.PSOZ_PAPERLESS_TOKEN
        self.timeout = timeout or settings.PSOZ_PAPERLESS_TIMEOUT

    # --- niskopoziomowe -------------------------------------------------------------------

    def _open(self, path, params=None, data=None, headers=None, method=None):
        url = f"{self.url}/api/{path.lstrip('/')}"
        if params:
            url += "?" + urlencode(params, doseq=True)
        request = Request(url, data=data, method=method)
        request.add_header("Authorization", f"Token {self.token}")
        request.add_header("Accept", "application/json")
        for key, value in (headers or {}).items():
            request.add_header(key, value)
        try:
            return urlopen(request, timeout=self.timeout)  # noqa: S310 (adres z konfiguracji)
        except HTTPError as exc:
            if exc.code == 404:
                raise PaperlessError("Nie ma takiego dokumentu w Paperless (albo brak do niego dostępu).") from exc
            if exc.code in (401, 403):
                raise PaperlessError("Paperless odrzucił token PSOZ (sprawdź PSOZ_PAPERLESS_TOKEN).") from exc
            body = exc.read()[:500].decode("utf-8", "replace")
            retry = exc.code == 429 or exc.code >= 500
            raise PaperlessError(f"Paperless zwrócił błąd {exc.code}: {body}", retry=retry) from exc
        except (URLError, TimeoutError, OSError) as exc:
            raise PaperlessError(f"Brak połączenia z Paperless: {getattr(exc, 'reason', exc)}", retry=True) from exc

    def _json(self, path, params=None, data=None, headers=None, method=None):
        with self._open(path, params, data, headers, method) as response:
            try:
                return json.load(response)
            except ValueError as exc:
                raise PaperlessError("Paperless zwrócił nieoczekiwaną odpowiedź.") from exc

    # --- operacje -------------------------------------------------------------------------

    def search(self, query, page_size=15):
        params = {"page_size": page_size, "ordering": "-created"}
        if query:
            params["query"] = query
        data = self._json("documents/", params)
        return [self._summary(d) for d in data.get("results", [])]

    def document(self, document_id):
        return self._summary(self._json(f"documents/{int(document_id)}/"))

    def file(self, document_id, variant="preview"):
        """Odpowiedź HTTP z plikiem (variant: preview, download, thumb). Zamknij po użyciu."""
        if variant not in ("preview", "download", "thumb"):
            raise ValueError(variant)
        return self._open(f"documents/{int(document_id)}/{variant}/")

    def upload(self, fileobj, filename, title="", tags=()):
        """Wysyła plik do Paperless; zwraca identyfikator zadania przetwarzania (UUID)."""
        fields = [("title", title)] if title else []
        fields += [("tags", str(t)) for t in tags]
        body, content_type = _multipart(fields, ("document", filename, fileobj.read()))
        result = self._json(
            "documents/post_document/", data=body, headers={"Content-Type": content_type}, method="POST"
        )
        if isinstance(result, dict):  # nowsze wersje mogą zwracać obiekt
            result = result.get("task_id") or result.get("id")
        if not result:
            raise PaperlessError("Paperless nie zwrócił identyfikatora zadania.")
        return str(result)

    def task(self, task_id):
        """Stan przetwarzania wysłanego pliku: dict(status, document_id, message)."""
        data = self._json("tasks/", {"task_id": task_id})
        items = data if isinstance(data, list) else data.get("results", [])
        if not items:
            return {"status": "PENDING", "document_id": None, "message": ""}
        item = items[0]
        related = item.get("related_document")
        return {
            "status": (item.get("status") or "PENDING").upper(),
            "document_id": int(related) if related not in (None, "") else None,
            "message": item.get("result") or "",
        }

    @staticmethod
    def _summary(d):
        return {
            "id": d["id"],
            "title": d.get("title") or d.get("original_file_name") or f"Dokument {d['id']}",
            "created": (d.get("created_date") or d.get("created") or "")[:10],
            "original_file_name": d.get("original_file_name") or "",
        }


def _multipart(fields, file_field):
    boundary = uuid.uuid4().hex
    lines = []
    for name, value in fields:
        lines += [f"--{boundary}", f'Content-Disposition: form-data; name="{name}"', "", value]
    name, filename, content = file_field
    safe_name = filename.replace('"', "").replace("\r", "").replace("\n", "")
    head = "\r\n".join(
        [*lines, f"--{boundary}", f'Content-Disposition: form-data; name="{name}"; filename="{safe_name}"',
         "Content-Type: application/octet-stream", "", ""]
    ).encode("utf-8")
    return head + content + f"\r\n--{boundary}--\r\n".encode(), f"multipart/form-data; boundary={boundary}"


def get_client():
    if not is_configured():
        raise PaperlessError("Integracja z Paperless nie jest skonfigurowana.")
    return PaperlessClient()
