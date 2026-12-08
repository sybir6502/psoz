"""Ustawienia PSOZ. Wszystko, co zależy od środowiska, pochodzi ze zmiennych środowiskowych."""

import os
from pathlib import Path

import dj_database_url

BASE_DIR = Path(__file__).resolve().parent.parent


def env(name, default=None):
    return os.environ.get(name, default)


def env_bool(name, default=False):
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "tak", "on"}


def env_list(name, default=""):
    return [item.strip() for item in os.environ.get(name, default).split(",") if item.strip()]


DEBUG = env_bool("PSOZ_DEBUG", False)
SECRET_KEY = env("PSOZ_SECRET_KEY")
if not SECRET_KEY:
    if not DEBUG:
        raise RuntimeError("Ustaw PSOZ_SECRET_KEY (albo PSOZ_DEBUG=1 w środowisku deweloperskim).")
    SECRET_KEY = "dev-only-insecure-key"

ALLOWED_HOSTS = env_list("PSOZ_ALLOWED_HOSTS", "localhost,127.0.0.1")
CSRF_TRUSTED_ORIGINS = env_list("PSOZ_CSRF_TRUSTED_ORIGINS")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "apps.accounts",
    "apps.access",
    "apps.catalog",
    "apps.audit",
    "apps.tickets",
    "apps.activity",
    "apps.notifications",
    "apps.automation",
    "apps.ideas",
    "apps.chat",
    "apps.paperless",
    "apps.mailin",
    "apps.reports",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "apps.audit.middleware.AuditContextMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "apps.access.context_processors.navigation",
                "apps.chat.context_processors.unread",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {
    "default": dj_database_url.parse(
        env("DATABASE_URL", f"sqlite:///{BASE_DIR / 'db.sqlite3'}"),
        conn_max_age=60,
    )
}

AUTH_USER_MODEL = "accounts.User"

# Kolejność ma znaczenie: najpierw AD, potem konta lokalne (firmy zewnętrzne, admin awaryjny).
# ScopedPermissionBackend nie loguje, tylko odpowiada na user.has_perm(kod, obiekt).
AUTHENTICATION_BACKENDS = [
    "apps.accounts.ldap.LDAPBackend",
    "apps.accounts.sso.SSOBackend",
    "django.contrib.auth.backends.ModelBackend",
    "apps.access.backends.ScopedPermissionBackend",
]

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 12}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "catalog:asset_list"
# Ważność linku do ustawienia nowego hasła (tylko konta lokalne).
PASSWORD_RESET_TIMEOUT = int(env("PSOZ_PASSWORD_RESET_HOURS", 24)) * 3600
LOGOUT_REDIRECT_URL = "login"

LANGUAGE_CODE = "pl"
TIME_ZONE = env("PSOZ_TIME_ZONE", "Europe/Warsaw")
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"
        if DEBUG
        else "whitenoise.storage.CompressedManifestStaticFilesStorage"
    },
}
MEDIA_URL = "media/"
MEDIA_ROOT = Path(env("PSOZ_MEDIA_ROOT", BASE_DIR / "media"))

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Za reverse proxy (Caddy) z TLS.
if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SESSION_COOKIE_SECURE = env_bool("PSOZ_SECURE_COOKIES", True)
    CSRF_COOKIE_SECURE = SESSION_COOKIE_SECURE

SESSION_COOKIE_AGE = int(env("PSOZ_SESSION_AGE", 60 * 60 * 10))

# --- Active Directory (on-prem) ---------------------------------------------------------
# Logowanie przez AD jest włączone, gdy ustawiono PSOZ_LDAP_SERVER_URI.
LDAP = {
    "SERVER_URI": env("PSOZ_LDAP_SERVER_URI", ""),  # np. ldaps://dc1.firma.local
    "START_TLS": env_bool("PSOZ_LDAP_START_TLS", False),
    "CA_CERT_FILE": env("PSOZ_LDAP_CA_CERT_FILE", ""),  # certyfikat CA domeny (PEM)
    "BIND_DN": env("PSOZ_LDAP_BIND_DN", ""),  # konto serwisowe tylko do odczytu
    "BIND_PASSWORD": env("PSOZ_LDAP_BIND_PASSWORD", ""),
    "USER_BASE_DN": env("PSOZ_LDAP_USER_BASE_DN", ""),  # np. OU=Uzytkownicy,DC=firma,DC=local
    "USER_FILTER": env("PSOZ_LDAP_USER_FILTER", "(&(objectClass=user)(sAMAccountName={username}))"),
    "GROUP_BASE_DN": env("PSOZ_LDAP_GROUP_BASE_DN", ""),  # domyślnie USER_BASE_DN
    # Jeśli ustawione, logować się mogą tylko członkowie tej grupy (także pośrednio).
    "REQUIRE_GROUP_DN": env("PSOZ_LDAP_REQUIRE_GROUP_DN", ""),
    "TIMEOUT": int(env("PSOZ_LDAP_TIMEOUT", 5)),
}

# --- Poczta (SMTP) ----------------------------------------------------------------------
EMAIL_HOST = env("PSOZ_EMAIL_HOST", "localhost")
EMAIL_PORT = int(env("PSOZ_EMAIL_PORT", 25))
EMAIL_HOST_USER = env("PSOZ_EMAIL_USER", "")
EMAIL_HOST_PASSWORD = env("PSOZ_EMAIL_PASSWORD", "")
EMAIL_USE_TLS = env_bool("PSOZ_EMAIL_USE_TLS", False)
DEFAULT_FROM_EMAIL = env("PSOZ_EMAIL_FROM", "psoz@localhost")
EMAIL_BACKEND = env(
    "PSOZ_EMAIL_BACKEND",
    "django.core.mail.backends.console.EmailBackend" if DEBUG else "django.core.mail.backends.smtp.EmailBackend",
)
EMAIL_TIMEOUT = 10
# Adres aplikacji używany w linkach w e-mailach.
PSOZ_BASE_URL = env("PSOZ_BASE_URL", "http://localhost:8000")

# --- Załączniki -------------------------------------------------------------------------
PSOZ_MAX_UPLOAD_MB = int(env("PSOZ_MAX_UPLOAD_MB", 25))
DATA_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024

# --- Logowanie kontem Windows (Kerberos) przez zaufany serwer pośredniczący -----------------
# Patrz apps/accounts/sso.py i README. Puste = wyłączone.
PSOZ_SSO_HEADER = env("PSOZ_SSO_HEADER", "")  # np. X-Remote-User
PSOZ_SSO_TRUSTED_PROXIES = env_list("PSOZ_SSO_TRUSTED_PROXIES")  # adresy/sieci serwera pośredniczącego
PSOZ_SSO_REALM = env("PSOZ_SSO_REALM", "")  # np. FIRMA.LOCAL – inne domeny odrzucane

# --- Poczta przychodząca (puste PSOZ_IMAP_HOST = wyłączona) ----------------------------------
PSOZ_IMAP_HOST = env("PSOZ_IMAP_HOST", "")
PSOZ_IMAP_PORT = int(env("PSOZ_IMAP_PORT", 993))
PSOZ_IMAP_USER = env("PSOZ_IMAP_USER", "")
PSOZ_IMAP_PASSWORD = env("PSOZ_IMAP_PASSWORD", "")
PSOZ_IMAP_CA_FILE = env("PSOZ_IMAP_CA_FILE", "")  # własny certyfikat CA serwera poczty (PEM)
PSOZ_IMAP_FOLDER = env("PSOZ_IMAP_FOLDER", "INBOX")
PSOZ_IMAP_DONE_FOLDER = env("PSOZ_IMAP_DONE_FOLDER", "")  # np. „PSOZ-przetworzone”; puste = tylko „przeczytane”
PSOZ_IMAP_INTERVAL = int(env("PSOZ_IMAP_INTERVAL", 2))  # minuty
# Nowe zgłoszenia z poczty (bez numeru w temacie): kod typu zgłoszenia i oznaczenie (albo id) obiektu.
PSOZ_MAIL_TICKET_TYPE = env("PSOZ_MAIL_TICKET_TYPE", "")
PSOZ_MAIL_ASSET = env("PSOZ_MAIL_ASSET", "")

# --- Paperless-ngx (puste PSOZ_PAPERLESS_URL = integracja wyłączona) -----------------------
PSOZ_PAPERLESS_URL = env("PSOZ_PAPERLESS_URL", "")  # adres API widziany z serwera PSOZ
PSOZ_PAPERLESS_TOKEN = env("PSOZ_PAPERLESS_TOKEN", "")  # token konta serwisowego
PSOZ_PAPERLESS_PUBLIC_URL = env("PSOZ_PAPERLESS_PUBLIC_URL", "")  # adres dla przeglądarek (domyślnie jak wyżej)
PSOZ_PAPERLESS_TAGS = env_list("PSOZ_PAPERLESS_TAGS")  # numery tagów nadawanych plikom wysłanym z PSOZ
PSOZ_PAPERLESS_TIMEOUT = int(env("PSOZ_PAPERLESS_TIMEOUT", 15))

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": env("PSOZ_LOG_LEVEL", "INFO")},
}
