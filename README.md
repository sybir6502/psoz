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
| 4. Wygoda | kody QR, widok mobilny, poczta przychodząca, raporty, logowanie Kerberos | ⏳ |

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

## Integracja z Active Directory

- Logowanie: `login`, `DOMENA\login` lub `login@domena`. Puste hasło jest zawsze odrzucane.
- Konto serwisowe tylko do odczytu (`PSOZ_LDAP_BIND_DN`) wyszukuje użytkownika i jego grupy.
- Konto wyłączone w AD nie zaloguje się, a `sync_ldap` dezaktywuje je w PSOZ.
- Konto AD nie przejmie istniejącego konta lokalnego o tej samej nazwie.
- `PSOZ_LDAP_REQUIRE_GROUP_DN` ogranicza logowanie do członków jednej grupy.

## Licencja

MIT
