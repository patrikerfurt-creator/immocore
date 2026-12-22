from pathlib import Path
from datetime import timedelta
import os
from dotenv import load_dotenv

try:
    from celery.schedules import crontab as celery_crontab
except ImportError:
    celery_crontab = None

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / '.env')

SECRET_KEY = os.environ.get('SECRET_KEY', 'django-insecure-change-me-in-production')

DEBUG = os.environ.get('DEBUG', 'True') == 'True'

ALLOWED_HOSTS = os.environ.get('ALLOWED_HOSTS', 'localhost,127.0.0.1').split(',')

DJANGO_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django.contrib.postgres',
]

THIRD_PARTY_APPS = [
    'rest_framework',
    'rest_framework_simplejwt',
    'corsheaders',
]

LOCAL_APPS = [
    'apps.objekte',
    'apps.personen',
    'apps.konten',
    'apps.buchhaltung',
    'apps.rechnungen',
    'apps.prozesse',
    'apps.dokumente',
    'apps.vorgaenge',
    'apps.handwerker',
    'apps.massenimport',
    'apps.mitarbeiter',
    'apps.abrechnung_wp',
    'apps.versammlung',
    'apps.korrespondenz',
    'apps.epostbox',
    'apps.portal',
]

INSTALLED_APPS = DJANGO_APPS + THIRD_PARTY_APPS + LOCAL_APPS

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'corsheaders.middleware.CorsMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'
ASGI_APPLICATION = 'config.asgi.application'

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': os.environ.get('DB_NAME', 'immocore'),
        'USER': os.environ.get('DB_USER', 'immocore'),
        'PASSWORD': os.environ.get('DB_PASSWORD', 'immocore'),
        'HOST': os.environ.get('DB_HOST', 'localhost'),
        'PORT': os.environ.get('DB_PORT', '5432'),
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

LANGUAGE_CODE = 'de-de'
TIME_ZONE = 'Europe/Berlin'
USE_I18N = True
USE_TZ = True

STATIC_URL = 'static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'

MEDIA_URL = 'media/'
MEDIA_ROOT = BASE_DIR / 'media'

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# Django REST Framework
REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': (
        'rest_framework_simplejwt.authentication.JWTAuthentication',
        'rest_framework.authentication.SessionAuthentication',
    ),
    'DEFAULT_PERMISSION_CLASSES': (
        'rest_framework.permissions.IsAuthenticated',
    ),
    # Bewusst KEIN 'DEFAULT_THROTTLE_CLASSES' — sonst würde jeder bestehende
    # Endpunkt gethrottelt. Nur der neue öffentliche Auftragsbestätigungs-
    # Endpunkt (Phase C) nutzt ScopedRateThrottle mit throttle_scope
    # 'auftrag_token', explizit an der jeweiligen View gesetzt.
    'DEFAULT_THROTTLE_RATES': {
        'auftrag_token': '30/hour',
        # Portal-Anmeldung (Spec 1a): grober Missbrauchsschutz auf den
        # anonymen Endpunkten. Das fachliche Limit aus Spec Kap. 3.3
        # (5 Magic-Link-Anfragen je E-Mail-Adresse pro Stunde) sitzt
        # zusätzlich im Service, weil es je ADRESSE zählt, nicht je IP.
        'portal_auth': '60/hour',
        # Vorgangsanlage aus dem Portal (Spec Portal-Erweiterung v1.1
        # Kap. 5.3). Zählt je Portal-Identität, weil ``PortalNutzer.pk``
        # gesetzt und ``is_authenticated`` True ist — nicht je IP.
        'portal_vorgang_erstellen': '20/day',
        # SEPA-Mandat aus dem Portal anfordern (löst einen Mailversand aus):
        # je Portal-Identität, nicht je IP.
        'portal_sepa_mandat': '5/hour',
    },
    # Bewusst KEIN globales 'DEFAULT_PAGINATION_CLASS' — würde die
    # Antwortform ALLER bestehenden Endpunkte ändern (Frontend erwartet
    # dort reine Listen ohne count/results). Pagination nur am neuen
    # Handwerkerauftrags-Dashboard-ViewSet gesetzt.
}

# Simple JWT
SIMPLE_JWT = {
    'ACCESS_TOKEN_LIFETIME': timedelta(hours=8),
    'REFRESH_TOKEN_LIFETIME': timedelta(days=7),
    'ROTATE_REFRESH_TOKENS': False,
    'BLACKLIST_AFTER_ROTATION': False,
    'AUTH_HEADER_TYPES': ('Bearer',),
}

# CORS
_cors_extra = os.environ.get('CORS_ALLOWED_ORIGINS', '')
CORS_ALLOWED_ORIGINS = [
    'http://localhost:3000',
    'http://127.0.0.1:3000',
] + [o.strip() for o in _cors_extra.split(',') if o.strip()]

_csrf_extra = os.environ.get('CSRF_TRUSTED_ORIGINS', '')
CSRF_TRUSTED_ORIGINS = [
    'http://localhost:3000',
    'http://127.0.0.1:3000',
    'http://localhost:8000',
    'http://127.0.0.1:8000',
] + [o.strip() for o in _csrf_extra.split(',') if o.strip()]

# Anthropic / KI
ANTHROPIC_API_KEY = os.environ.get('ANTHROPIC_API_KEY', '')
ANTHROPIC_MODEL = os.environ.get('ANTHROPIC_MODEL', 'claude-sonnet-4-5')

# ---------------------------------------------------------------------------
# E-Mail (Handwerkerauftrag Phase B, Patrik-Entscheidung)
# ---------------------------------------------------------------------------
# Default: Konsolen-Backend — lokal wird nichts versendet, sondern nur
# protokolliert. Per Env auf SMTP umstellbar (Live-Betrieb).
EMAIL_BACKEND = os.environ.get('EMAIL_BACKEND', 'django.core.mail.backends.console.EmailBackend')
EMAIL_HOST = os.environ.get('EMAIL_HOST', '')
EMAIL_PORT = int(os.environ.get('EMAIL_PORT', '587'))
EMAIL_HOST_USER = os.environ.get('EMAIL_HOST_USER', '')
EMAIL_HOST_PASSWORD = os.environ.get('EMAIL_HOST_PASSWORD', '')
EMAIL_USE_TLS = os.environ.get('EMAIL_USE_TLS', 'True') == 'True'
DEFAULT_FROM_EMAIL = os.environ.get('DEFAULT_FROM_EMAIL', 'info@demme-immobilien.de')

# Microsoft-Graph-Versand (app-only). Nur aktiv, wenn EMAIL_BACKEND auf
# config.email_backends.GraphEmailBackend gestellt UND die drei Werte in
# .env.prod eingetragen sind. Solange leer, versendet IMMOCORE nichts über Graph.
MS_GRAPH_TENANT_ID = os.environ.get('MS_GRAPH_TENANT_ID', '')
MS_GRAPH_CLIENT_ID = os.environ.get('MS_GRAPH_CLIENT_ID', '')
MS_GRAPH_CLIENT_SECRET = os.environ.get('MS_GRAPH_CLIENT_SECRET', '')
MS_GRAPH_SENDER = os.environ.get('MS_GRAPH_SENDER', 'info@demme-immobilien.de')

# Portal-Einladungen laufen über einen EIGENEN SMTP-Weg (nicht über das globale
# Graph-Backend): Absender noreply@immospace.cloud, SMTP-Verbindung aus den
# EMAIL_*-Variablen. So bleiben info@ (Graph, Handwerker/EV) und noreply@ (SMTP,
# Portal) sauber getrennt. Siehe apps/portal/services/mail_service.py.
PORTAL_FROM_EMAIL = os.environ.get('PORTAL_FROM_EMAIL', 'noreply@immospace.cloud')
# Verwalter als Vertreter der Zahlungsempfänger im SEPA-Mandatstext des Portals
# (templates/email/sepa_mandat_text.txt).
PORTAL_VERWALTER_NAME = os.environ.get('PORTAL_VERWALTER_NAME', 'Demme Immobilien Verwaltung GmbH')

# Portal-Einwilligung und Portal-Zustellung (docs/ARCHITEKTUR_PORTAL_EINWILLIGUNG_ZUSTELLUNG.md).
# Beide Schalter sind standardmäßig aus; Reihenfolge des Einschaltens: erst
# EINWILLIGUNG (sperrt Bestandsnutzer bis zur Zustimmung), dann ZUSTELLUNG.
PORTAL_EINWILLIGUNG_AKTIV = os.environ.get(
    'PORTAL_EINWILLIGUNG_AKTIV', 'False'
).strip().lower() in ('1', 'true', 'yes', 'ja', 'on')
PORTAL_ZUSTELLUNG_AKTIV = os.environ.get(
    'PORTAL_ZUSTELLUNG_AKTIV', 'False'
).strip().lower() in ('1', 'true', 'yes', 'ja', 'on')
PORTAL_ERINNERUNG_NACH_TAGEN = int(os.environ.get('PORTAL_ERINNERUNG_NACH_TAGEN', '3'))
PORTAL_POST_SEITENPREIS_CENT = int(os.environ.get('PORTAL_POST_SEITENPREIS_CENT', '30'))
# Einseitiger Druck beim E-Post-Dienst (Blatt = Seiten); True rechnet Seiten/2 aufgerundet.
PORTAL_POST_DRUCK_DOPPELSEITIG = os.environ.get(
    'PORTAL_POST_DRUCK_DOPPELSEITIG', 'False'
).strip().lower() in ('1', 'true', 'yes', 'ja', 'on')

# Modul Vorlagen & Korrespondenz, Anbindung Mahnwesen (Spec 9.1). Solange False,
# verhält sich der Mahnlauf exakt wie bisher (keine Schreiben, keine Prüfung, kein
# Kontoauszug). Erst bei True erzeugt `fuehre_mahnlauf_aus` je Mahnung ein
# freigegebenes Mahnschreiben und blockiert bei fehlender Vorlage. Bewusst nur per
# Umgebungsvariable schaltbar (kein Admin-Toggle).
KORRESPONDENZ_MAHNWESEN_AKTIV = os.environ.get(
    'KORRESPONDENZ_MAHNWESEN_AKTIV', 'False'
).strip().lower() in ('1', 'true', 'yes', 'ja', 'on')

# Arbeitsordner für per Graph abgerufene info@-Mails (MIME → .eml → Posteingang-
# Pipeline). Ephemer: die Mails landen anschließend im DMS, die Quelle bleibt
# das Postfach — deshalb ist kein persistentes Volume nötig.
MAIL_GRAPH_EINGANG = os.environ.get('MAIL_GRAPH_EINGANG', str(BASE_DIR / 'maileingang_graph'))

# Empfangsadresse für den Rechnungsrücklauf von Handwerkern (Hinweis im Mailtext).
RECHNUNG_EMPFANG_EMAIL = os.environ.get('RECHNUNG_EMPFANG_EMAIL', 'rechnung@demme-immobilien.de')
# Basis-URL des Frontends für Links in E-Mails (z.B. Auftragsbestätigung).
FRONTEND_BASE_URL = os.environ.get('FRONTEND_BASE_URL', 'http://localhost:3000')

# Celery
CELERY_BROKER_URL = os.environ.get('REDIS_URL', 'redis://localhost:6379/0')
CELERY_RESULT_BACKEND = os.environ.get('REDIS_URL', 'redis://localhost:6379/0')
CELERY_ACCEPT_CONTENT = ['json']
CELERY_TASK_SERIALIZER = 'json'
CELERY_RESULT_SERIALIZER = 'json'
CELERY_TIMEZONE = TIME_ZONE

# ---------------------------------------------------------------------------
# Cache (Phase C — Rate-Limiting für die ersten öffentlichen Endpunkte)
# ---------------------------------------------------------------------------
# Ohne diese Konfiguration greift Djangos Default 'LocMemCache' — der ist
# PRO PROZESS/Gunicorn-Worker, DRF-Throttling (das den Cache als Zähler-
# Backend nutzt) wäre damit bei mehreren Workern praktisch wirkungslos.
# Eigener Redis-DB-Index (1), NICHT der Celery-Broker-Index (0) oben —
# getrennte Nutzung, damit z.B. ein 'redis-cli FLUSHDB' auf dem Cache
# niemals die Celery-Queue mit trifft. Env-überschreibbar.
_redis_basis_url = os.environ.get('REDIS_URL', 'redis://localhost:6379/0')
_redis_cache_default_url = _redis_basis_url.rsplit('/', 1)[0] + '/1'
CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.redis.RedisCache',
        'LOCATION': os.environ.get('CACHE_REDIS_URL', _redis_cache_default_url),
    }
}

# Vier-Augen-Prinzip für Hausgeld-Sollstellungsläufe.
# Auf False setzen wenn nur ein Benutzer aktiv ist (Demo/Einzelbetrieb).
HAUSGELD_VIER_AUGEN_PFLICHT = os.environ.get('HAUSGELD_VIER_AUGEN_PFLICHT', 'False') == 'True'

# ---------------------------------------------------------------------------
# Auto-Pipeline Hausgeld-Sollstellung & SEPA-Lastschrift
# ---------------------------------------------------------------------------
# Master-Switch: auf 'false' setzen zum Deaktivieren (Notausschalter)
SEPA_AUTOPILOT_AKTIV = os.environ.get('SEPA_AUTOPILOT_AKTIV', 'true').lower() == 'true'
# Tag im Monat, an dem die Pipeline läuft (25 = genug Puffer für SEPA-Frist RCUR)
SEPA_AUTOPILOT_STICHTAG = int(os.environ.get('SEPA_AUTOPILOT_STICHTAG', '25'))
# Ablageordner für erzeugte pain.008-Dateien (UNC-Pfad wird unterstützt)
SEPA_OUTPUT_DIR = os.environ.get('SEPA_OUTPUT_DIR', str(BASE_DIR / 'sepa_output'))
SEPA_OUTPUT_ARCHIVE_DIR = os.environ.get('SEPA_OUTPUT_ARCHIVE_DIR', str(BASE_DIR / 'sepa_archive'))
# Vorlauf in Bankarbeitstagen vor Fälligkeit (RCUR-Mindest: 2 BD; empfohlen: 5)
SEPA_AUTOPILOT_VORLAUF_BD = int(os.environ.get('SEPA_AUTOPILOT_VORLAUF_BD', '5'))

# ---------------------------------------------------------------------------
# Wirtschaftsplan-Beschluss — Hausgeld-Import Feature-Flag
# ---------------------------------------------------------------------------
# Vor Go-Live: True (Massenimport darf quelle='import' setzen).
# Nach Initialimport: Admin schaltet auf False.
HAUSGELD_IMPORT_QUELLE_ERLAUBT = os.environ.get('HAUSGELD_IMPORT_QUELLE_ERLAUBT', 'True') == 'True'

# ---------------------------------------------------------------------------
# epostbox (SFTP-Postversand). Ein Upload löst SOFORT einen echten,
# kostenpflichtigen Brief aus. EPOSTBOX_UPLOAD_AB schützt den Altbestand:
# nur E-Post-Protokolle ab diesem Zeitpunkt werden übertragen.
# ---------------------------------------------------------------------------
EPOSTBOX_AKTIV = os.environ.get('EPOSTBOX_AKTIV', 'False') == 'True'
EPOSTBOX_UPLOAD_AB = os.environ.get('EPOSTBOX_UPLOAD_AB', '')
EPOSTBOX_SFTP_HOST = os.environ.get('EPOSTBOX_SFTP_HOST', 'printing.epostbox.de')
EPOSTBOX_SFTP_PORT = int(os.environ.get('EPOSTBOX_SFTP_PORT', '2222'))
EPOSTBOX_SFTP_USER = os.environ.get('EPOSTBOX_SFTP_USER', '')
EPOSTBOX_SFTP_PASSWORD = os.environ.get('EPOSTBOX_SFTP_PASSWORD', '')
EPOSTBOX_SFTP_KEY_FILE = os.environ.get('EPOSTBOX_SFTP_KEY_FILE', '')
EPOSTBOX_SFTP_HOSTKEY = os.environ.get('EPOSTBOX_SFTP_HOSTKEY', '')
EPOSTBOX_SFTP_VERZEICHNIS = os.environ.get('EPOSTBOX_SFTP_VERZEICHNIS', '/')
EPOSTBOX_RUECKLAUF_DATEI = os.environ.get('EPOSTBOX_RUECKLAUF_DATEI', 'import.csv')
EPOSTBOX_PROBLEM_ORDNER = os.environ.get('EPOSTBOX_PROBLEM_ORDNER', 'problems')
EPOSTBOX_RUECKMELDUNG_MINUTEN = int(os.environ.get('EPOSTBOX_RUECKMELDUNG_MINUTEN', '30'))

from celery.schedules import crontab  # noqa: E402

CELERY_BEAT_SCHEDULE = {
    # Intervall per Env überschreibbar (Sekunden). Default 7200 = alle 2 h.
    # Für Testphasen z.B. CAMT_SCAN_INTERVAL_SEC=180 (alle 3 min) setzen.
    'camt-ordner-scan-alle-2h': {
        'task': 'buchhaltung.camt_ordner_scan',
        'schedule': int(os.environ.get('CAMT_SCAN_INTERVAL_SEC', '7200')),
    },
    'rechnungen-ordner-scan-alle-5min': {
        'task': 'rechnungen.ordner_scan',
        'schedule': 300,
    },
    'dokumente-ordner-scan-alle-5min': {
        'task': 'dokumente.ordner_scan',
        'schedule': 300,
    },
    # Mail-Posteingang: laeuft nur, wenn eine ImportOrdnerEinstellung mit
    # bereich='mails' aktiv ist — sonst ist der Task ein No-op.
    'mail-ordner-scan-alle-5min': {
        'task': 'vorgaenge.mail_ordner_scan',
        'schedule': 300,
    },
    # Graph-Mailabruf info@: laeuft nur, wenn GraphMailAbruf.aktiv (Admin) UND
    # die MS_GRAPH_-Werte gesetzt sind — sonst ein No-op.
    'graph-mail-abruf-alle-5min': {
        'task': 'vorgaenge.graph_mail_abruf',
        'schedule': 300,
    },
    'wkz-ops-taeglich-03uhr': {
        'task': 'buchhaltung.erzeuge_faellige_wkz_ops',
        'schedule': celery_crontab(hour=3, minute=0) if celery_crontab else 86400,
    },
    'auto-hausgeld-pipeline': {
        'task': 'buchhaltung.auto_hausgeld_pipeline',
        'schedule': crontab(hour=2, minute=0),
    },
    'archiviere-alte-pain-dateien': {
        'task': 'buchhaltung.archiviere_alte_pain_dateien',
        'schedule': crontab(day_of_week=1, hour=3, minute=0),
    },
    # epostbox: No-op, solange EPOSTBOX_AKTIV nicht True ist.
    'epostbox-abgleich': {
        'task': 'epostbox.abgleich',
        'schedule': int(os.environ.get('EPOSTBOX_INTERVALL_SEC', '120')),
    },
    'vorgaenge-pruefe-wiedervorlagen-taeglich-06uhr': {
        'task': 'vorgaenge.pruefe_wiedervorlagen',
        'schedule': crontab(hour=6, minute=0),
    },
    # Portal-Postfach: eine Erinnerung je ungeöffnetem Dokument nach
    # PORTAL_ERINNERUNG_NACH_TAGEN; No-op ohne passende Zustellungen.
    'portal-erinnerung-taeglich-08uhr': {
        'task': 'portal.erinnere_ungeoeffnete',
        'schedule': crontab(hour=8, minute=0),
    },
}
