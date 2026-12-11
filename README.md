# PSOZ – prosty system obsługi zgłoszeń

System zgłoszeń i działań prowadzonych **na obiektach** (budynkach, pomieszczeniach,
urządzeniach), dostępny przez przeglądarkę, z logowaniem kontem Active Directory.

Stack: **Python 3.13, Django 5.2 LTS, PostgreSQL** (SQLite do pracy lokalnej), szablony Django z odrobiną JavaScriptu, Docker Compose.

## Stan prac

| Etap | Zakres | Stan |
|---|---|---|
| 0. Fundamenty | drzewo obiektów, typy obiektów z atrybutami, uprawnienia (rola × zakres), logowanie AD + synchronizacja, dziennik zdarzeń | ✅ |
| 1. MVP | edytor typów obiektów w UI, edycja obiektów, zgłoszenia z wersjonowanym workflow i edytorem, komentarze, załączniki, powiadomienia SMTP, import CSV | ✅ |
| 2. Automatyzacja | reguły „Kiedy / Jeśli / Wtedy” (harmonogram, zdarzenia, eskalacje SLA) z edytorem i symulacją, kalendarz roboczy ze świętami, kolejka zadań i worker | ✅ |
| 3. Współpraca | rozmowy (czat) przy obiektach i zgłoszeniach z @wspomnieniami, integracja z Paperless-ngx (podpinanie, podgląd, wysyłanie załączników), propozycje funkcji | ✅ |
| 4. Wygoda | etykiety z kodami QR, widok na telefon i zgłoszenie ze zdjęciem, poczta przychodząca (odpowiedzi → komentarze), raporty z eksportem CSV, logowanie kontem Windows (Kerberos) | ✅ |

## Najważniejsze pojęcia

- **Typ obiektu** (`catalog.ObjectType`) – np. Budynek, Klimatyzator. Ma listę **atrybutów**
  (tekst, liczba, data, lista wyboru, odwołanie do obiektu…) oraz dozwolone typy nadrzędne.
- **Obiekt** (`catalog.Asset`) – element drzewa lokalizacji. Wartości atrybutów są w polu JSON,
  walidowane względem definicji typu. Ścieżka zmaterializowana (`path`) pozwala jednym
  zapytaniem pobrać całe poddrzewo.
- **Rola** (`access.Role`) – zestaw uprawnień, np. `asset.view`, `ticket.handle`.
- **Przypisanie roli** (`access.RoleAssignment`) – *kto* (użytkownik, grupa AD albo firma
  zewnętrzna) ma *jaką rolę* w *jakim zakresie* (węzeł drzewa, dziedziczone w dół; puste = wszędzie).
- **Grupa AD** (`accounts.DirectoryGroup`) – grupy z AD, które mają znaczenie w PSOZ.
  Członkostwo, także pośrednie (grupy zagnieżdżone), odświeża się przy logowaniu i przez `sync_ldap`.
- **Dziennik zdarzeń** (`audit.AuditEvent`) – kto, kiedy i co zmienił; logowania udane i nieudane.
- **Workflow** (`tickets.Workflow`) – wersjonowany proces: stany (kategorie: nowe, w toku,
  oczekuje, zamknięte) i przejścia (kto może je wykonać, czy wymagają komentarza lub przypisania).
  Opublikowanej wersji się nie zmienia: edytuje się szkic nowej wersji, a otwarte zgłoszenia
  zostają na swojej wersji.
- **Typ zgłoszenia** (`tickets.TicketType`) – np. Awaria, Przegląd; wskazuje workflow i typy obiektów.
- **Zgłoszenie** (`tickets.Ticket`) – dotyczy obiektu; widzi je ten, kto ma `ticket.view` na obiekcie,
  oraz zawsze zgłaszający, osoba przypisana i użytkownicy przypisanej firmy zewnętrznej.
- **Komentarze i załączniki** (`activity`) – przy obiektach i zgłoszeniach; wpisy „wewnętrzne”
  widzą tylko osoby z `internal.view`, nigdy firmy zewnętrzne. Pliki są wydawane tylko przez aplikację
  (po sprawdzeniu uprawnień), nie bezpośrednio z serwera WWW.
- **Powiadomienia** – e-mail do zgłaszającego, przypisanego i firmy przy utworzeniu, przypisaniu,
  zmianie stanu i komentarzu; tylko do osób, które mogą zobaczyć zgłoszenie (i treść wewnętrzną).

- **Reguły** (`automation.Rule`) – *kiedy*: według harmonogramu (co godzinę / dzień / tydzień),
  po zdarzeniu (utworzenie, zmiana stanu, przypisanie, komentarz, zmiana obiektu) albo po upływie
  czasu (SLA, eskalacja; w czasie roboczym według kalendarza); *jeśli*: warunek na cechach obiektu
  i zgłoszenia (np. „od ostatniego przeglądu minęło więcej dni niż okres przeglądu”); *wtedy*:
  utwórz zgłoszenie, wyślij e-mail (także do osób z daną rolą w zakresie obiektu), komentarz,
  priorytet, przypisanie, zmiana stanu, ustawienie atrybutu. Przycisk „Symuluj” pokazuje, co reguła
  zrobiłaby teraz, niczego nie zmieniając.
- **Kolejka zadań** (`automation.Job`) – e-maile i reguły wykonuje worker (`manage.py run_worker`).
  Kolejka jest w bazie danych (bez Redisa). Nieudane zadania są ponawiane, a po wyczerpaniu prób
  widoczne w Konfiguracja → Automatyzacja → Kolejka zadań.
- **Propozycje funkcji** (`ideas.Idea`, menu „Propozycje”) – każdy użytkownik może zapisać pomysł
  na usprawnienie, poprzeć cudze propozycje i je skomentować. Osoba z `config.manage` nadaje status
  (nowa, zaplanowana, może później, zrealizowana, odrzucona) i odpowiedź zespołu. Firmy zewnętrzne
  widzą tylko własne propozycje.
- **Rozmowa** (`chat.Message`) – czat przy obiekcie i zgłoszeniu, odświeżany co kilka sekund
  (bez WebSocketów). `@login` powiadamia daną osobę e-mailem, o ile ma dostęp do obiektu/zgłoszenia.
  Menu „Rozmowy” pokazuje rozmowy użytkownika z liczbą nieprzeczytanych wiadomości; rozmowę
  można wyciszyć. Komentarze zostają formalnym zapisem, rozmowa służy do szybkich uzgodnień.
- **Dokumenty Paperless** (`paperless.DocumentLink`) – dokument z Paperless-ngx podpięty do obiektu
  lub zgłoszenia. Plik zostaje w Paperless; PSOZ pokazuje miniaturę i podgląd przez siebie,
  sprawdzając uprawnienia, więc użytkownicy nie potrzebują kont w Paperless. Załącznik PSOZ
  można jednym kliknięciem wysłać do Paperless (robi to worker; po OCR dokument sam się podpina).
  Wyszukiwanie i podpinanie wymaga uprawnienia `documents.link` (dla firm zewnętrznych nigdy).
- **Etykiety QR** – na karcie obiektu „Etykieta QR” (także dla całego poddrzewa) tworzy arkusz do
  wydruku. Kod prowadzi pod stały adres `/q/<id>`, a po zeskanowaniu telefonem otwiera kartę obiektu
  z przyciskiem „Zgłoś problem”; do zgłoszenia można od razu dołączyć zdjęcia.
- **Raporty** (menu „Raporty”) – zgłoszenia utworzone i zamknięte w okresie, otwarte, po terminie,
  czas do zamknięcia, podział na typy, obiekty i osoby, 12 miesięcy wstecz; eksport do Excela (CSV).
  Każdy widzi w raportach tylko zgłoszenia, do których ma dostęp.
- **Poczta przychodząca** – worker co kilka minut czyta skrzynkę PSOZ (IMAP). Odpowiedź na powiadomienie
  (numer zgłoszenia w temacie) staje się komentarzem nadawcy razem z załącznikami; opcjonalnie nowa
  wiadomość tworzy zgłoszenie. Dziennik: Konfiguracja → Poczta.

Konfigurację (typy obiektów, typy zgłoszeń, workflow, reguły, kalendarz, import) obsługuje w aplikacji osoba
z globalną rolą zawierającą `config.manage` (menu „Konfiguracja”).

Wszystkie decyzje o dostępie zapadają w [`apps/access/services.py`](apps/access/services.py)
(`has_perm`, `assets_for`). Nowy kod nie powinien filtrować obiektów samodzielnie.

## Uruchomienie lokalne (bez Dockera)

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
$env:PSOZ_DEBUG = "1"
.venv\Scripts\python manage.py migrate
.venv\Scripts\python manage.py createsuperuser
.venv\Scripts\python manage.py psoz_demo      # opcjonalnie: dane przykładowe (konta: kierownik, technik, serwis)
.venv\Scripts\python manage.py runserver
```

W drugim oknie uruchom worker (e-maile, reguły); w trybie deweloperskim e-maile trafiają na konsolę:

```powershell
$env:PSOZ_DEBUG = "1"; .venv\Scripts\python manage.py run_worker
```

Aplikacja: http://127.0.0.1:8000/, konfiguracja: http://127.0.0.1:8000/admin/.

Testy:

```powershell
$env:PSOZ_DEBUG = "1"; .venv\Scripts\python manage.py test
```

## Uruchomienie na serwerze bez Dockera (PostgreSQL + nginx)

Pełna instrukcja z usługami systemd, konfiguracją nginx i kopiami zapasowymi:
[`docs/INSTALACJA.md`](docs/INSTALACJA.md) (pliki pomocnicze w [`deploy/`](deploy)).

## Uruchomienie na serwerze (Docker Compose)

1. `cp .env.example .env` i uzupełnij wartości.
2. Dla LDAPS umieść certyfikat CA domeny w `certs/ad-ca.pem` i odkomentuj montowanie w `docker-compose.yml`.
3. `docker compose up -d --build` (uruchamia też kontener `worker`)
4. `docker compose exec web python manage.py createsuperuser` (konto lokalne awaryjnego administratora).
5. Synchronizację z AD uruchamiaj cyklicznie, np. z crona hosta:
   `docker compose exec -T web python manage.py sync_ldap`

## Import obiektów z CSV

W aplikacji: Konfiguracja → Import obiektów (najpierw tryb „tylko sprawdź”). Z wiersza poleceń:

```powershell
.venv\Scripts\python manage.py import_assets obiekty.csv --sprawdz
.venv\Scripts\python manage.py import_assets obiekty.csv [--aktualizuj]
```

Kolumny: `typ`, `nazwa`, `oznaczenie`, `nadrzedny` (oznaczenie rodzica), `opis` i kody atrybutów.
Jeden błędny wiersz wycofuje cały import.

## Integracja z Paperless-ngx

1. W Paperless utwórz konto serwisowe (np. `psoz`) i nadaj mu prawo **podglądu tylko tych dokumentów,
   które wolno pokazywać w PSOZ** (wyszukiwarka w PSOZ widzi wszystko, co widzi to konto),
   a do wysyłania plików – prawo dodawania dokumentów. Wygeneruj dla niego token (Profil → API Auth Token).
2. W `.env` ustaw `PSOZ_PAPERLESS_URL` (adres osiągalny z serwera PSOZ), `PSOZ_PAPERLESS_TOKEN`,
   opcjonalnie `PSOZ_PAPERLESS_PUBLIC_URL` (adres dla przeglądarek) i `PSOZ_PAPERLESS_TAGS`
   (numery tagów nadawanych plikom z PSOZ, np. tagu „PSOZ”).
3. Sprawdź połączenie: `python manage.py paperless_check`.
4. Dodaj uprawnienie „Dokumenty Paperless: wyszukiwanie i podpinanie” rolom, które mają podpinać dokumenty.

## Poczta przychodząca

1. Załóż skrzynkę dla PSOZ (najlepiej ten sam adres, z którego PSOZ wysyła powiadomienia – `PSOZ_EMAIL_FROM`),
   żeby „Odpowiedz” w programie pocztowym trafiało do PSOZ.
2. Ustaw `PSOZ_IMAP_HOST`, `PSOZ_IMAP_USER`, `PSOZ_IMAP_PASSWORD` (IMAP przez TLS, port 993).
   Opcjonalnie `PSOZ_IMAP_DONE_FOLDER` – folder, do którego trafią przetworzone wiadomości.
3. Nowe zgłoszenia e-mailem (bez numeru w temacie) włączysz, ustawiając `PSOZ_MAIL_TICKET_TYPE` (kod typu)
   i `PSOZ_MAIL_ASSET` (oznaczenie obiektu, np. „Budynek A”).

Przyjmowana jest tylko poczta od aktywnych użytkowników PSOZ (po adresie e-mail) z dostępem do zgłoszenia.
Autoodpowiedzi i zwroty są pomijane, a PSOZ oznacza swoje wiadomości jako automatyczne, więc nie powstają pętle.
Adres nadawcy da się podrobić: serwer poczty powinien odrzucać z zewnątrz wiadomości podszywające się pod
domenę firmy (SPF/DKIM/DMARC) albo skrzynka PSOZ powinna przyjmować pocztę tylko z sieci wewnętrznej.

## Logowanie kontem Windows (Kerberos)

PSOZ nie obsługuje Kerberosa sam – robi to serwer pośredniczący, który obsługuje **tylko adres
`/logowanie/sso/`**, sprawdza bilet Kerberos przeglądarki i przekazuje do PSOZ nagłówek z nazwą użytkownika.
Na stronie logowania pojawia się wtedy przycisk „Zaloguj kontem Windows”. Konta lokalne (np. awaryjny
administrator) zawsze logują się hasłem.

1. W AD utwórz konto usługi i SPN `HTTP/psoz.firma.local`, wygeneruj keytab (`ktpass`).
2. Uruchom serwer pośredniczący, np. Apache z `mod_auth_gssapi`:

   ```apache
   <Location /logowanie/sso/>
       AuthType GSSAPI
       AuthName "PSOZ"
       GssapiCredStore keytab:/etc/psoz.keytab
       Require valid-user
       RequestHeader set X-Remote-User "%{REMOTE_USER}s"
   </Location>
   ProxyPass /logowanie/sso/ http://web:8000/logowanie/sso/
   ```

   i w `Caddyfile` odkomentuj blok `handle /logowanie/sso/*`, kierujący ten adres do serwera pośredniczącego.
3. Ustaw `PSOZ_SSO_HEADER=X-Remote-User`, `PSOZ_SSO_TRUSTED_PROXIES` (adres serwera pośredniczącego –
   tylko od niego PSOZ przyjmie nagłówek) i `PSOZ_SSO_REALM=FIRMA.LOCAL`.
4. W przeglądarkach dodaj adres PSOZ do strefy „Intranet lokalny” (zasady grupy), żeby logowanie było bez pytania.

**Ważne:** `Caddyfile` usuwa nagłówek `X-Remote-User` z żądań przeglądarek. Jeśli zmienisz nazwę nagłówka,
zmień ją też tam – inaczej każdy mógłby zalogować się jako dowolna osoba.

## Integracja z Active Directory

- Logowanie: `login`, `DOMENA\login` lub `login@domena`. Puste hasło jest zawsze odrzucane.
- Konto serwisowe tylko do odczytu (`PSOZ_LDAP_BIND_DN`) wyszukuje użytkownika i jego grupy.
- Konto wyłączone w AD nie zaloguje się, a `sync_ldap` dezaktywuje je w PSOZ.
- Konto AD nie przejmie istniejącego konta lokalnego o tej samej nazwie.
- `PSOZ_LDAP_REQUIRE_GROUP_DN` ogranicza logowanie do członków jednej grupy.

## Konta lokalne (bez AD)

AD jest opcjonalne. Gdy `PSOZ_LDAP_SERVER_URI` jest puste, PSOZ działa wyłącznie na kontach lokalnych
(login i hasło w bazie PSOZ). Konta lokalne mają też firmy zewnętrzne i awaryjny administrator.

- Pierwsze konto: `python manage.py createsuperuser`; kolejne w panelu **Administracja → Użytkownicy**
  (wpisz adres e-mail – bez niego nie zadziała reset hasła).
- Hasło: co najmniej 12 znaków, nie same cyfry, nie podobne do loginu.
- **Zmień hasło** – link w górnym pasku (`/haslo/zmiana/`), widoczny tylko dla kont lokalnych.
- **Nie pamiętasz hasła?** – link na stronie logowania (`/haslo/reset/`). PSOZ wysyła na adres konta
  jednorazowy link ważny `PSOZ_PASSWORD_RESET_HOURS` godzin (domyślnie 24). Adres w linku bierze się
  z `PSOZ_BASE_URL`, a poczta wychodzi przez serwer z `PSOZ_EMAIL_*`. Strona nie zdradza, czy adres
  istnieje w systemie.
- Konta z AD nie mogą zmienić ani zresetować hasła w PSOZ – zmieniają je w Windows.
- Zmiana i reset hasła trafiają do dziennika zdarzeń.

## Licencja

MIT
