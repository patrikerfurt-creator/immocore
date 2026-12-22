from pathlib import Path
from datetime import timedelta
from decimal import Decimal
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
    # USt-Zeitraumsperre (Stufe 5a-2): Buchung.save wirft UStZeitraumGesperrt -> 400 statt 500.
    'EXCEPTION_HANDLER': 'config.exception_handler.api_exception_handler',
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

# Miet-Mahnwesen (ZH/SEV, Stufe 4d): Gate bis zur Steuerberater-/Anwalts-Freigabe (Design M13).
# Solange False, lehnen Simulation, Freigabe und Ausfuehrung des Miet-Mahnlaufs mit einer klaren
# Meldung ab (WEG-Mahnwesen unberuehrt). Gleiche Konvention wie KORRESPONDENZ_MAHNWESEN_AKTIV:
# nur per Umgebungsvariable schaltbar, Default AUS.
MIET_MAHNWESEN_AKTIV = os.environ.get(
    'MIET_MAHNWESEN_AKTIV', 'False'
).strip().lower() in ('1', 'true', 'yes', 'ja', 'on')

# Saldovortrag Mieter fuer STEUERPFLICHTIGE Vertraege (USt-Option, Stufe 4f-5): Solange False, lehnen Vorschau und Anlage
# eines Saldovortrags fuer Vertraege mit USt-Option mit einer klaren Meldung ab (steuerfreie Vertraege unberuehrt).
# Einschalten erst nach Steuerberater-Abstimmung (SB1/SB2, S7) und je Instanz separat. Gleiche Konvention wie
# MIET_MAHNWESEN_AKTIV: nur per Umgebungsvariable schaltbar, Default AUS.
MIET_SALDOVORTRAG_UST_AKTIV = os.environ.get(
    'MIET_SALDOVORTRAG_UST_AKTIV', 'False'
).strip().lower() in ('1', 'true', 'yes', 'ja', 'on')

# Mietkaution ZH/SEV (§ 551 BGB, Stufe 4f-8): Solange False, lehnt jede SCHREIBENDE Funktion/jeder schreibende Endpunkt der
# Mietkaution (Anlegen/Aendern, Eingang, Eroeffnungsbestand, Storno, E-Banking-Zweig 'mietkaution') mit einer klaren Meldung
# (409) ab; lesende Endpunkte (Liste, Detail, Vorschauen, Abstimmung, Kautionsliste) bleiben offen. Der Riegel auf Konto 1650
# (Buchung.save/bulk_create, E-Banking, Journal, ...) gilt UNABHAENGIG vom Schalter. Einschalten erst nach Anwalt/Steuerberater
# (RA1/RA2, N-Fragen) und je Instanz separat. Gleiche Konvention wie MIET_SALDOVORTRAG_UST_AKTIV: nur per Umgebungsvariable
# (.env), Default AUS.
MIET_KAUTION_AKTIV = os.environ.get(
    'MIET_KAUTION_AKTIV', 'False'
).strip().lower() in ('1', 'true', 'yes', 'ja', 'on')

# Mietkaution, Stufe 4f-8b: Verrechnung/Einbehalt der Kaution gegen offene Mieten STEUERPFLICHTIGER Vertraege (USt-Option). Offene
# Steuerberater-Frage SB2 (entsteht bei der Ist-Versteuerung die USt im Verrechnungsmonat?): solange False, lehnt der Service die
# Verrechnung bei steuerpflichtigen Vertraegen mit 409 ab. Steuerfreie Vertraege (§ 4 Nr. 12 UStG) sind davon nicht betroffen
# (sie haengen nur an MIET_KAUTION_AKTIV). Nur per Umgebungsvariable schaltbar, Default AUS.
MIET_KAUTION_VERRECHNUNG_UST_AKTIV = os.environ.get(
    'MIET_KAUTION_VERRECHNUNG_UST_AKTIV', 'False'
).strip().lower() in ('1', 'true', 'yes', 'ja', 'on')

# Auto-Buchung Mieterzahlungen ZH/SEV (Stufe 4f-9): eigenes Opt-in, mehrstufig (Design 4f-9). Dieser globale Schalter ist die erste Ebene:
# solange False, wird nach einem Kontoauszug-Import KEIN Lauf angestossen (keine Task, keine Abfrage) und der Nachzuegler ist ein No-op;
# das Verhalten ist exakt das bisherige. Weitere Ebenen: Objekt-Modus (aus|probelauf|scharf), Vertrags-Opt-out. In 4f-9a wird NIE gebucht
# (nur Probelauf). Nur per Umgebungsvariable schaltbar, Default AUS; je Instanz separat (Prod erst nach Steuerberater/Anwalt).
def _env_bool(name, default='False'):
    return os.environ.get(name, default).strip().lower() in ('1', 'true', 'yes', 'ja', 'on')


MIET_AUTOBUCHUNG_AKTIV = _env_bool('MIET_AUTOBUCHUNG_AKTIV')
# Steuerpflichtige Vertraege (USt-Option) werden nur automatisch gebucht, wenn dieser Schalter an ist (Steuerberater-Frage SB-A). Default AUS.
MIET_AUTOBUCHUNG_UST_AKTIV = _env_bool('MIET_AUTOBUCHUNG_UST_AKTIV')
# Limits (Design 4f-9, N7): Betrag je Umsatz (EUR), Anzahl und Summe je Objekt und Tag, Hoechstalter des Umsatzes (Tage ab Buchungsdatum),
# Vorlauf (Tage): eine Sollstellung darf bis zu so viele Tage NACH dem Zahlungsdatum faellig werden (nur bei steuerfreien Vertraegen).
MIET_AUTOBUCHUNG_MAX_BETRAG = Decimal(os.environ.get('MIET_AUTOBUCHUNG_MAX_BETRAG', '5000'))
MIET_AUTOBUCHUNG_MAX_ANZAHL_TAG = int(os.environ.get('MIET_AUTOBUCHUNG_MAX_ANZAHL_TAG', '100'))
MIET_AUTOBUCHUNG_MAX_SUMME_TAG = Decimal(os.environ.get('MIET_AUTOBUCHUNG_MAX_SUMME_TAG', '50000'))
MIET_AUTOBUCHUNG_MAX_ALTER_TAGE = int(os.environ.get('MIET_AUTOBUCHUNG_MAX_ALTER_TAGE', '45'))
MIET_AUTOBUCHUNG_VORLAUF_TAGE = int(os.environ.get('MIET_AUTOBUCHUNG_VORLAUF_TAGE', '7'))
# Scharfschaltung: Mindestzahl verglichener Probelauf-Umsaetze (zusaetzlich zu 28 Tagen, 2 Kalendermonaten und Quote 100 %).
MIET_AUTOBUCHUNG_SCHARF_MIN_VERGLEICHE = int(os.environ.get('MIET_AUTOBUCHUNG_SCHARF_MIN_VERGLEICHE', '10'))
# Version des Regelwerks; wird in jedem Entscheid protokolliert (bei fachlicher Aenderung der Kriterien erhoehen).
MIET_AUTOBUCHUNG_REGEL_VERSION = os.environ.get('MIET_AUTOBUCHUNG_REGEL_VERSION', '1')

# Betriebskostenabrechnung Mieter (Phase 6c): Berechnen, Vorschau, Pruefen und Korrekturentwurf sind IMMER erlaubt; nur das VERBUCHEN und das
# STORNIEREN einer verbuchten Abrechnung haengen an MIET_BK_ABRECHNUNG_AKTIV (Default AUS). Steuerpflichtige Mieterabrechnungen (USt-Option, Betrag <> 0)
# werden zusaetzlich nur bei MIET_BK_ABRECHNUNG_UST_AKTIV verbucht (Steuerberater-/Anwaltsfragen offen, Default AUS). Nur per Umgebungsvariable schaltbar,
# je Instanz separat (Prod erst nach Klaerung). Lesen ueber ``bk_verbuchung_service.bk_aktiv()``/``bk_ust_aktiv()``.
MIET_BK_ABRECHNUNG_AKTIV = _env_bool('MIET_BK_ABRECHNUNG_AKTIV')
MIET_BK_ABRECHNUNG_UST_AKTIV = _env_bool('MIET_BK_ABRECHNUNG_UST_AKTIV')

# Guthaben-Auszahlung an Mieter ZH/SEV (Stufe GA): Vorschau, Liste und Kandidaten sind IMMER erlaubt; nur das ERFASSEN und STORNIEREN einer Auszahlung haengt an
# MIET_GUTHABEN_AUSZAHLUNG_AKTIV (Default AUS) UND an der harten Code-Konstante ``miet_guthaben_auszahlung_service._GUTHABEN_AUSZAHLUNG_FREIGEGEBEN``
# (ueber Umgebungsvariablen nicht aenderbar). Guthaben aus Zahlungen auf Vertraegen mit USt-Option (ausser BK-Gutschriften) zusaetzlich nur bei
# MIET_GUTHABEN_AUSZAHLUNG_UST_AKTIV (Steuerberater-Frage SB-A, Default AUS). Nur per Umgebungsvariable schaltbar, je Instanz separat.
MIET_GUTHABEN_AUSZAHLUNG_AKTIV = _env_bool('MIET_GUTHABEN_AUSZAHLUNG_AKTIV')
MIET_GUTHABEN_AUSZAHLUNG_UST_AKTIV = _env_bool('MIET_GUTHABEN_AUSZAHLUNG_UST_AKTIV')

# Vorsteuer-Aufteilung ZH/SEV (§ 15 Abs. 4 UStG, Stufe 5c): Solange False, darf je Objekt/Jahr nur eine Vorsteuer-Quote
# von 0,00 % festgestellt werden (= bisheriges Verhalten 'kein Abzug auf Gemeinkosten'); jede Quote > 0 wird abgelehnt.
# Die reine Vorschau/Berechnung bleibt immer erlaubt. Gleiche Konvention wie MIET_MAHNWESEN_AKTIV:
# nur per Umgebungsvariable schaltbar, Default AUS (Prod, bis die Steuerberater-Fragen A1-A12 geklaert sind).
VORSTEUER_ANTEILIG_AKTIV = os.environ.get(
    'VORSTEUER_ANTEILIG_AKTIV', 'False'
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
    # Auto-Buchung Mieterzahlungen (Stufe 4f-9a): Nachzuegler fuer Umsaetze, die beim Import-Lauf nicht verarbeitet wurden (Objekt gesperrt,
    # Celery-Ausfall, neu erkannte Sollstellungen). No-op ohne MIET_AUTOBUCHUNG_AKTIV bzw. ohne Objekt im Modus probelauf/scharf.
    'miet-autobuchung-nachzuegler-alle-30min': {
        'task': 'buchhaltung.miet_autobuchung',
        'schedule': 1800,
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
