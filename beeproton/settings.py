"""
Django settings - BeeProton PeopleDesk.
Designed and developed by Bablu Kumar Jha
(https://github.com/bablukumarjha - https://www.beeprotonai.info/).

Every secret and every server-specific value comes from the .env file
next to manage.py (see .env.example). Create it with:

    python setup_env.py

Nothing secret is kept in the code or in the database.
"""

import sys
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from django.core.exceptions import ImproperlyConfigured
from django.utils.csp import CSP

from beeproton.env import env, env_bool, env_int, env_list, load_env_file

BASE_DIR = Path(__file__).resolve().parent.parent
load_env_file(BASE_DIR / ".env")

TESTING = len(sys.argv) > 1 and sys.argv[1] == "test"

# DEBUG is OFF unless DJANGO_DEBUG=1 (only on your own PC while coding).
DEBUG = env_bool("DJANGO_DEBUG", False)


def _required(name, dev_value=None):
    """Secret from .env. Tests (and DEBUG) get a throw-away value if missing."""
    value = env(name).strip()
    if value:
        return value
    if (TESTING or DEBUG) and dev_value is not None:
        return dev_value
    raise ImproperlyConfigured(
        f"{name} is not set. Run `python setup_env.py` once to create the .env file."
    )


def _throwaway_fernet_key():
    from cryptography.fernet import Fernet

    return Fernet.generate_key().decode("ascii")


SECRET_KEY = _required("DJANGO_SECRET_KEY", dev_value="insecure-dev-only-" + "x" * 40)

# Encryption at rest (app/crypto.py). First key encrypts, all keys decrypt.
FIELD_ENCRYPTION_KEYS = env_list("FIELD_ENCRYPTION_KEYS") or [
    _required("FIELD_ENCRYPTION_KEYS", dev_value=_throwaway_fernet_key())
]
BLIND_INDEX_KEY = _required("BLIND_INDEX_KEY", dev_value="insecure-dev-blind-index-key")

ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "127.0.0.1,localhost")
CSRF_TRUSTED_ORIGINS = env_list("DJANGO_CSRF_TRUSTED_ORIGINS")

# ---------------------------------------------------------------------
# Organisation (shown in the menu / salary slips when the HR Rules page
# has no organisation name yet). No organisation data is in the code.
# ---------------------------------------------------------------------
ORG_NAME = env("ORG_NAME", "").strip()
APP_TITLE = env("APP_TITLE", "BeeProton PeopleDesk").strip() or "BeeProton PeopleDesk"
ORG_LOGO = env("ORG_LOGO", "app/img/logo.png").strip()  # path inside static/
ORG_BRAND_COLOR = env("ORG_BRAND_COLOR", "#4A21AA").strip()

# ---------------------------------------------------------------------
# Applications
# ---------------------------------------------------------------------
INSTALLED_APPS = [
    "app.apps.BeeProtonAppConfig",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.middleware.csp.ContentSecurityPolicyMiddleware",
    "app.security.SecurityHeadersMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "app.audit.AuditMiddleware",
    "app.middleware.EmployeePortalMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "app.security.SessionIdleTimeoutMiddleware",
    "app.ratelimit.RateLimitMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "beeproton.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.template.context_processors.csp",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "app.context_processors.hrm_access",
                "app.context_processors.branding",
            ],
        },
    },
]

WSGI_APPLICATION = "beeproton.wsgi.application"
ASGI_APPLICATION = "beeproton.asgi.application"


# ---------------------------------------------------------------------
# Database
#   DATABASE_URL=sqlite:///db.sqlite3                      (default)
#   DATABASE_URL=postgres://user:pass@host:5432/hrm        (recommended for many users)
#   DATABASE_URL=mysql://user:pass@host:3306/hrm
# ---------------------------------------------------------------------
_DB_ENGINES = {
    "sqlite": "django.db.backends.sqlite3",
    "postgres": "django.db.backends.postgresql",
    "postgresql": "django.db.backends.postgresql",
    "pgsql": "django.db.backends.postgresql",
    "mysql": "django.db.backends.mysql",
}


def _database_from_url(url):
    parsed = urlparse(url)
    scheme = parsed.scheme.split("+")[0]
    if scheme not in _DB_ENGINES:
        raise ImproperlyConfigured(f"Unsupported DATABASE_URL scheme: {scheme!r}")
    engine = _DB_ENGINES[scheme]
    if scheme == "sqlite":
        name = unquote(parsed.path.lstrip("/")) or "db.sqlite3"
        path = Path(name)
        if not path.is_absolute():
            path = BASE_DIR / path
        return {
            "ENGINE": engine,
            "NAME": path,
            "OPTIONS": {
                # WAL = readers never block the writer; IMMEDIATE avoids
                # "database is locked" errors when several users save at once.
                "init_command": (
                    "PRAGMA journal_mode=WAL;"
                    "PRAGMA synchronous=NORMAL;"
                    "PRAGMA foreign_keys=ON;"
                    "PRAGMA busy_timeout=20000;"
                ),
                "transaction_mode": "IMMEDIATE",
                "timeout": 20,
            },
        }
    options = {k: v[-1] for k, v in parse_qs(parsed.query).items()}
    if scheme.startswith("p") and "sslmode" not in options and env_bool("DB_REQUIRE_SSL", False):
        options["sslmode"] = "require"
    return {
        "ENGINE": engine,
        "NAME": unquote(parsed.path.lstrip("/")),
        "USER": unquote(parsed.username or ""),
        "PASSWORD": unquote(parsed.password or ""),
        "HOST": parsed.hostname or "",
        "PORT": str(parsed.port or ""),
        "OPTIONS": options,
        # Re-use connections between requests (big win under load).
        "CONN_MAX_AGE": env_int("DB_CONN_MAX_AGE", 60),
        "CONN_HEALTH_CHECKS": True,
    }


DATABASES = {"default": _database_from_url(env("DATABASE_URL", "sqlite:///db.sqlite3"))}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"


# ---------------------------------------------------------------------
# Cache (login lockout counters, organisation name ...)
#   one server process : default in-memory cache is fine
#   several workers    : CACHE_URL=redis://127.0.0.1:6379/1   (pip install redis)
#                        or CACHE_URL=db  (then: python manage.py createcachetable)
# ---------------------------------------------------------------------
_cache_url = env("CACHE_URL", "").strip()
if _cache_url.startswith(("redis://", "rediss://")):
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.redis.RedisCache", "LOCATION": _cache_url}}
elif _cache_url == "db":
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.db.DatabaseCache", "LOCATION": "hrm_cache"}}
else:
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "hrm"}}


# ---------------------------------------------------------------------
# Passwords
# ---------------------------------------------------------------------
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher",
    "django.contrib.auth.hashers.ScryptPasswordHasher",
]
if TESTING:
    # Fast hashing keeps the test-suite quick (never used outside tests).
    PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"] + PASSWORD_HASHERS

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": env_int("PASSWORD_MIN_LENGTH", 10)},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# Login lockout (app/login_guard.py): 5 wrong passwords for one username
# (or 30 from one IP) -> 15 min lock. Covers HR, employee and admin logins.
AUTHENTICATION_BACKENDS = ["app.login_guard.LockoutModelBackend"]
LOGIN_FAILURE_LIMIT = env_int("LOGIN_FAILURE_LIMIT", 5)
LOGIN_IP_FAILURE_LIMIT = env_int("LOGIN_IP_FAILURE_LIMIT", 30)
LOGIN_LOCKOUT_SECONDS = env_int("LOGIN_LOCKOUT_MINUTES", 15) * 60

# Request rate limits (app/ratelimit.py): "count/seconds" per user or IP.
# Off while the test suite runs (dedicated tests switch it on).
RATE_LIMIT_ENABLED = env_bool("RATE_LIMIT_ENABLED", True) and not TESTING
RATE_LIMITS = {
    name: env(f"RATE_LIMIT_{name.upper()}", "")
    for name in ("login", "upload", "heavy", "export", "portal", "device", "api", "global")
}

LOGIN_URL = "app:login"
LOGIN_REDIRECT_URL = "app:home"


# ---------------------------------------------------------------------
# Internationalisation
# ---------------------------------------------------------------------
LANGUAGE_CODE = env("LANGUAGE_CODE", "en-us")
TIME_ZONE = env("TIME_ZONE", "Asia/Kolkata")
USE_I18N = True
USE_TZ = True


# ---------------------------------------------------------------------
# Static files (served by WhiteNoise - compressed + cached, no extra server needed)
# ---------------------------------------------------------------------
STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

# After `python manage.py collectstatic` files get cache-busting names and are
# served compressed with long cache headers. Before that (or while coding) they
# are served straight from static/ so the app always looks right.
_COLLECTING = len(sys.argv) > 1 and sys.argv[1] == "collectstatic"
_COLLECTED = not (DEBUG or TESTING) and (_COLLECTING or (STATIC_ROOT / "staticfiles.json").exists())
STORAGES = {
    # Uploaded import files are encrypted on disk (see app/storage.py).
    "default": {"BACKEND": "app.storage.EncryptedFileSystemStorage"},
    "staticfiles": {
        "BACKEND": (
            "whitenoise.storage.CompressedManifestStaticFilesStorage"
            if _COLLECTED
            else "django.contrib.staticfiles.storage.StaticFilesStorage"
        )
    },
}
WHITENOISE_USE_FINDERS = not _COLLECTED
WHITENOISE_MAX_AGE = 60 * 60 * 24 * 365 if _COLLECTED else 60

# Uploads hold personal data: NEVER serve MEDIA_ROOT publicly.
MEDIA_ROOT = Path(env("MEDIA_ROOT", str(BASE_DIR / "private_uploads")))
MEDIA_URL = "media/"
HRM_BACKUP_DIR = Path(env("BACKUP_DIR", str(BASE_DIR / "backups")))

# Upload limits (import files are small; this blocks memory-exhaustion uploads).
MAX_UPLOAD_MB = env_int("MAX_UPLOAD_MB", 10)
DATA_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024
DATA_UPLOAD_MAX_NUMBER_FIELDS = 5000
FILE_UPLOAD_PERMISSIONS = 0o600
FILE_UPLOAD_DIRECTORY_PERMISSIONS = 0o700


# ---------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------
SESSION_ENGINE = "django.contrib.sessions.backends.cached_db"
SESSION_COOKIE_AGE = env_int("SESSION_HOURS", 10) * 60 * 60
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
# Logged out after this many minutes without any click (shared PCs).
SESSION_IDLE_TIMEOUT_MINUTES = env_int("SESSION_IDLE_MINUTES", 30)
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_HTTPONLY = True
CSRF_COOKIE_SAMESITE = "Lax"
CSRF_FAILURE_VIEW = "django.views.csrf.csrf_failure"


# ---------------------------------------------------------------------
# Security headers
# ---------------------------------------------------------------------
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"

# Content Security Policy: everything (CSS, JS, fonts, icons) is served from
# this site - no CDN, no inline <script>/<style>, no inline event handlers.
SECURE_CSP = {
    "default-src": [CSP.SELF],
    "script-src": [CSP.SELF],
    "style-src": [CSP.SELF],
    "font-src": [CSP.SELF],
    "img-src": [CSP.SELF, "data:"],
    "connect-src": [CSP.SELF],
    "object-src": [CSP.NONE],
    "base-uri": [CSP.SELF],
    "form-action": [CSP.SELF],
    "frame-ancestors": [CSP.NONE],
}

# Turn on once the site is served over HTTPS: DJANGO_HTTPS=1
if env_bool("DJANGO_HTTPS", False):
    SECURE_SSL_REDIRECT = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SESSION_COOKIE_NAME = "__Secure-sessionid"
    CSRF_COOKIE_NAME = "__Secure-csrftoken"
    SECURE_HSTS_SECONDS = env_int("DJANGO_HSTS_SECONDS", 31536000)
    SECURE_HSTS_INCLUDE_SUBDOMAINS = env_bool("DJANGO_HSTS_INCLUDE_SUBDOMAINS", False)
    SECURE_HSTS_PRELOAD = False
    SECURE_CSP["upgrade-insecure-requests"] = True
    # Only when running behind nginx / IIS / a load balancer that terminates HTTPS:
    if env_bool("DJANGO_BEHIND_PROXY", False):
        SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# Use X-Forwarded-For for the client IP only behind a trusted reverse proxy.
TRUST_X_FORWARDED_FOR = env_bool("DJANGO_BEHIND_PROXY", False)

# Django admin lives at a non-guessable path (set ADMIN_URL in .env).
ADMIN_URL = env("ADMIN_URL", "admin/").strip().strip("/") + "/"


# ---------------------------------------------------------------------
# Secrets for outside services (all from .env, never the database)
# ---------------------------------------------------------------------
ONROLL_EMAIL_PASSWORD = env("ONROLL_EMAIL_PASSWORD", "")
OFFROLL_EMAIL_PASSWORD = env("OFFROLL_EMAIL_PASSWORD", "")
BIOMETRIC_API_PASSWORD = env("BIOMETRIC_API_PASSWORD", "")
BIOMETRIC_API_KEY = env("BIOMETRIC_API_KEY", "")
BIOMETRIC_INBOUND_API_KEY = env("BIOMETRIC_INBOUND_API_KEY", "")


# ---------------------------------------------------------------------
# Logging: errors and security events go to logs/hrm.log (rotated).
# Personal data is never logged.
# ---------------------------------------------------------------------
LOG_DIR = Path(env("LOG_DIR", str(BASE_DIR / "logs")))
if not TESTING:
    LOG_DIR.mkdir(parents=True, exist_ok=True)

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "plain": {"format": "{asctime} {levelname} {name}: {message}", "style": "{"},
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "plain"},
        "file": {
            "class": "logging.handlers.RotatingFileHandler",
            "filename": str(LOG_DIR / "hrm.log"),
            "maxBytes": 5 * 1024 * 1024,
            "backupCount": 10,
            "formatter": "plain",
            "encoding": "utf-8",
            "delay": True,
        },
    },
    "root": {"handlers": ["console"] if TESTING else ["console", "file"], "level": "WARNING"},
    "loggers": {
        "django.security": {
            "handlers": ["console"] if TESTING else ["console", "file"],
            "level": "WARNING",
            "propagate": False,
        },
        "hrm.security": {
            "handlers": ["console"] if TESTING else ["console", "file"],
            "level": "ERROR" if TESTING else "INFO",
            "propagate": False,
        },
    },
}
