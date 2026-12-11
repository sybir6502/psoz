# Instalacja PSOZ na serwerze: PostgreSQL + nginx (bez Dockera)

Instrukcja dla Debiana 12/13 i Ubuntu 22.04/24.04. Układ:

```
przeglądarka ──HTTPS──> nginx ──> gunicorn 127.0.0.1:8000 (psoz-web) ──> PostgreSQL
                                   worker (psoz-worker): e-maile, reguły, SLA, poczta
```

| Co | Gdzie |
|---|---|
| kod aplikacji | `/opt/psoz/app` |
| środowisko Pythona | `/opt/psoz/venv` |
| ustawienia (hasła!) | `/etc/psoz/psoz.env` |
| załączniki | `/var/lib/psoz/media` |
| certyfikat TLS | `/etc/ssl/psoz/` |
| kopie zapasowe | `/var/backups/psoz/` |

Gotowe pliki konfiguracyjne są w katalogu [`deploy/`](../deploy) repozytorium.

> Wszystkie polecenia wykonuj przez `sudo`. Pliki `/etc/psoz/psoz.env` i `/proc/*/environ` czyta tylko root –
> bez `sudo` dostaniesz „Permission denied”, a edytor po cichu nie zapisze zmian.

## 1. Pakiety, użytkownik systemowy, baza

```bash
sudo apt update
sudo apt install -y python3 python3-venv git postgresql nginx

sudo -u postgres psql -c "CREATE USER psoz WITH PASSWORD 'SILNE_HASLO';"
sudo -u postgres psql -c "CREATE DATABASE psoz OWNER psoz;"

sudo useradd --system --create-home --home-dir /opt/psoz --shell /usr/sbin/nologin psoz
sudo chmod 755 /opt/psoz          # nginx musi czytać pliki statyczne
sudo -u psoz git clone https://github.com/sybir6502/psoz /opt/psoz/app
sudo -u psoz python3 -m venv /opt/psoz/venv
sudo -u psoz /opt/psoz/venv/bin/pip install -r /opt/psoz/app/requirements.txt

sudo mkdir -p /etc/psoz /var/lib/psoz/media
sudo chown psoz:psoz /var/lib/psoz/media
```

## 2. Ustawienia – `/etc/psoz/psoz.env`

```bash
sudo cp /opt/psoz/app/.env.example /etc/psoz/psoz.env
sudo nano /etc/psoz/psoz.env
sudo chown root:psoz /etc/psoz/psoz.env && sudo chmod 640 /etc/psoz/psoz.env
```

Usuń z pliku `POSTGRES_PASSWORD` i `PSOZ_DOMAIN` (są tylko dla Dockera), dopisz bazę i katalog załączników,
uzupełnij resztę:

```ini
DATABASE_URL=postgres://psoz:SILNE_HASLO@127.0.0.1:5432/psoz
PSOZ_MEDIA_ROOT=/var/lib/psoz/media
PSOZ_SECRET_KEY=...        # python3 -c "import secrets; print(secrets.token_urlsafe(50))"
PSOZ_DEBUG=0

# Każdy adres, pod którym użytkownicy wchodzą do PSOZ (nazwa, IP):
PSOZ_ALLOWED_HOSTS=psoz.firma.local,192.168.84.17
PSOZ_CSRF_TRUSTED_ORIGINS=https://psoz.firma.local,https://192.168.84.17
PSOZ_BASE_URL=https://psoz.firma.local

PSOZ_EMAIL_HOST=smtp.firma.local
PSOZ_EMAIL_PORT=25
PSOZ_EMAIL_FROM=psoz@firma.local

# Active Directory opcjonalnie – puste = tylko konta lokalne
PSOZ_LDAP_SERVER_URI=
```

Zasady zapisu:

- jedna zmienna w linii, **bez spacji wokół `=`**, każda zmienna tylko raz (przy powtórzeniu wygrywa ostatnia);
- wartości ze spacjami w cudzysłowie: `PSOZ_LDAP_BIND_DN="CN=svc-psoz,OU=Konta serwisowe,DC=firma,DC=local"`;
- `PSOZ_ALLOWED_HOSTS` – same nazwy/IP, bez `https://` i portu;
  `PSOZ_CSRF_TRUSTED_ORIGINS` – pełne adresy z `https://` (bez nich logowanie kończy się błędem 403 CSRF);
- hasło do bazy ze znakami `@ : / ?` trzeba w `DATABASE_URL` zakodować (URL-encode).

## 3. Pierwsze uruchomienie

Pomocnik uruchamiający `manage.py` z ustawieniami z `psoz.env`:

```bash
sudo install -m 755 /opt/psoz/app/deploy/bin/psoz-manage /usr/local/bin/

sudo -u psoz psoz-manage migrate
sudo -u psoz psoz-manage collectstatic --noinput
sudo -u psoz psoz-manage createsuperuser      # awaryjne konto lokalne administratora
sudo -u psoz psoz-manage check --deploy
```

## 4. Usługi systemd

```bash
sudo cp /opt/psoz/app/deploy/systemd/psoz-web.service /opt/psoz/app/deploy/systemd/psoz-worker.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now psoz-web psoz-worker
systemctl status psoz-web psoz-worker --no-pager
```

Worker jest konieczny – bez niego nie wychodzą e-maile i nie działają reguły automatyzacji.

## 5. Certyfikat TLS

**Docelowo:** certyfikat z firmowego CA. Wymagania:

- format PEM; w `psoz.crt` najpierw certyfikat serwera, potem pośrednie (`cat serwer.crt posredni.crt > psoz.crt`);
- klucz bez hasła (`openssl rsa -in zaszyfrowany.key -out psoz.key`);
- w **SAN** wszystkie adresy z `PSOZ_ALLOWED_HOSTS` (przeglądarki ignorują samo CN);
- klucz pasuje do certyfikatu – obie sumy muszą być równe:
  ```bash
  openssl x509 -noout -modulus -in psoz.crt | md5sum
  openssl rsa  -noout -modulus -in psoz.key | md5sum
  ```
- konwersja z innych formatów: DER → `openssl x509 -inform der -in cert.cer -out psoz.crt`,
  PFX → `openssl pkcs12 -in cert.pfx -nodes -out all.pem`.

**Na czas testów:** certyfikat self-signed (przeglądarka pokaże ostrzeżenie):

```bash
sudo mkdir -p /etc/ssl/psoz
sudo openssl req -x509 -nodes -newkey rsa:2048 -days 825 \
  -keyout /etc/ssl/psoz/psoz.key -out /etc/ssl/psoz/psoz.crt \
  -subj "/CN=psoz.firma.local" \
  -addext "subjectAltName=DNS:psoz.firma.local,IP:192.168.84.17"
sudo chmod 600 /etc/ssl/psoz/psoz.key
```

## 6. nginx

```bash
sudo cp /opt/psoz/app/deploy/nginx/psoz.conf /etc/nginx/sites-available/psoz
sudo nano /etc/nginx/sites-available/psoz          # server_name, ścieżki certyfikatu
sudo ln -s /etc/nginx/sites-available/psoz /etc/nginx/sites-enabled/
sudo rm -f /etc/nginx/sites-enabled/default
sudo nginx -t && sudo systemctl reload nginx
```

Ważne w konfiguracji:

- **HTTP/2:** nginx starszy niż 1.25.1 (`nginx -v`) nie zna dyrektywy `http2 on;` – użyj `listen 443 ssl http2;`
  (tak jest w pliku z `deploy/`). W nowszym obie formy działają, starsza z ostrzeżeniem.
- **`X-Forwarded-Proto`** – bez niego Django nie wie o HTTPS (błędy CSRF, pętla przekierowań).
- **`proxy_set_header X-Remote-User ""`** – nie usuwaj. Gdy włączysz logowanie Kerberos (SSO), bez tej linii
  każdy mógłby zalogować się jako dowolna osoba.
- **Nie wystawiaj `/media/`** – załączniki wydaje aplikacja po sprawdzeniu uprawnień.

Gotowe: `https://psoz.firma.local/`, panel administracyjny: `/admin/`.

## 7. Zadania cykliczne i kopie zapasowe

```bash
sudo install -m 750 /opt/psoz/app/deploy/bin/psoz-backup /opt/psoz/app/deploy/bin/psoz-restore /usr/local/sbin/

sudo tee /etc/cron.d/psoz >/dev/null <<'EOF'
30 2 * * * root /usr/local/sbin/psoz-backup >> /var/log/psoz-backup.log 2>&1
# Synchronizacja z AD (tylko gdy używasz AD):
# 15 * * * * psoz /usr/local/bin/psoz-manage sync_ldap
EOF

sudo psoz-backup        # pierwsza kopia ręcznie
```

`psoz-backup` zapisuje do `/var/backups/psoz/RRRR-MM-DD_GGMM/`: zrzut bazy (sprawdzany po zapisie),
załączniki, konfigurację (`psoz.env`, nginx, certyfikaty, usługi), wersję kodu i sumy kontrolne.
Kopie starsze niż 14 dni są usuwane (`KEEP_DAYS`). Kopie zawierają hasła – dostęp tylko dla roota.

Kopia na tym samym dysku nie chroni przed awarią serwera – w skrypcie jest zakomentowana linia `rsync`
do kopiowania na inną maszynę.

Przywracanie (zatrzymuje PSOZ, odtwarza bazę i załączniki, uruchamia migracje):

```bash
sudo psoz-restore /var/backups/psoz/2026-12-11_0230
```

Przywracanie warto raz przećwiczyć na serwerze testowym.

## 8. Aktualizacja do nowej wersji

```bash
sudo psoz-backup
sudo -u psoz git -C /opt/psoz/app pull
sudo -u psoz /opt/psoz/venv/bin/pip install -r /opt/psoz/app/requirements.txt
sudo -u psoz psoz-manage migrate
sudo -u psoz psoz-manage collectstatic --noinput
sudo systemctl restart psoz-web psoz-worker
```

Po zmianie `psoz.env` zawsze: `sudo systemctl restart psoz-web psoz-worker`.

## Rozwiązywanie problemów

| Objaw | Przyczyna i rozwiązanie |
|---|---|
| `Bad Request (400)` w przeglądarce | Adres nie jest w `PSOZ_ALLOWED_HOSTS`. Log pokaże, którego brakuje: `journalctl -u psoz-web \| grep -i "Invalid HTTP_HOST"`. Dopisz go (też do `PSOZ_CSRF_TRUSTED_ORIGINS` z `https://`) i zrestartuj usługi. |
| Zmiana w `psoz.env` nie działa | Plik zapisany bez `sudo`, zmienna powtórzona, spacja wokół `=` albo brak restartu. Co widzi działający proces: `sudo sh -c 'tr "\0" "\n" < /proc/$(systemctl show -p MainPID --value psoz-web)/environ \| grep PSOZ_'` |
| `403 CSRF verification failed` przy logowaniu | Brak adresu w `PSOZ_CSRF_TRUSTED_ORIGINS` (z `https://`) albo brak `X-Forwarded-Proto` w nginx. |
| `unknown directive "http2"` | Starszy nginx – użyj `listen 443 ssl http2;` (punkt 6). |
| `cannot load certificate` w `nginx -t` | Brak plików w `/etc/ssl/psoz/`, zły format (nie PEM) albo klucz z hasłem (punkt 5). |
| `bad unit file setting` przy starcie usługi | Najczęściej dwie linie `ExecStart=` w pliku usługi. Skopiuj plik z `deploy/systemd/`, potem `systemctl daemon-reload`. Szczegóły: `journalctl -u psoz-worker -n 20`. |
| `502 Bad Gateway` | Gunicorn nie działa: `systemctl status psoz-web`, `journalctl -u psoz-web -n 50`. Częsty powód: brak `PSOZ_SECRET_KEY` albo zły `DATABASE_URL`. |
| Strona bez stylów | Nie wykonano `collectstatic` albo nginx nie może czytać `/opt/psoz` (`sudo chmod 755 /opt/psoz`). |
| Nie wychodzą e-maile | Worker nie działa (`systemctl status psoz-worker`) albo błędne `PSOZ_EMAIL_*`. Nieudane zadania: Konfiguracja → Automatyzacja → Kolejka zadań. |
