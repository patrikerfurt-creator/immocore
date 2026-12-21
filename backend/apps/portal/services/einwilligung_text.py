"""
Versionierte Texte der Portal-Einwilligung (Spec Portal-Einwilligung, Kap. 3).

Die Texte stehen im Backend, damit der gespeicherte Text genau der angezeigte
ist (Muster ``sepa_mandat_text.py``). Wird ein Text geändert, MUSS
``TEXT_VERSION`` mitgezogen werden — die Version steht im Nachweis und löst
bei der Zustellungs-Zustimmung eine erneute Abfrage aus (R8).

Bewusst nicht enthalten (E6): Zugangsfiktion und Fristhinweis.
"""
import hashlib

TEXT_VERSION = 'entwurf-1'

ART_PORTAL_ZUSTELLUNG = 'portal_zustellung'
ART_ZUSATZKOPIE = 'zusatzkopie'
ART_WERBUNG_DEMME = 'werbung_demme'
ART_WERBUNG_MAURER = 'werbung_maurer'

ZUSTELLUNG_UEBERSCHRIFT = 'Zustellung über das Portal'
ZUSTELLUNG_HAKEN = 'Ich stimme der Zustellung über das Portal zu'
ZUSTELLUNG_ERLAEUTERUNG = (
    'Einladungen zur Eigentümerversammlung, Protokolle, Abrechnungen, Mahnungen '
    'und andere Schreiben der Verwaltung werden mir im Portal bereitgestellt. '
    'Über jedes neue Dokument werde ich per E-Mail benachrichtigt. Gerichtliche '
    'und förmliche Zustellungen erfolgen weiterhin per Post.'
)
ZUSTELLUNG_HINWEIS_OHNE = (
    'Ohne Zustimmung zur Zustellung über das Portal können Sie das Portal nicht nutzen.'
)

ZUSATZKOPIE_UEBERSCHRIFT = 'Zusätzliche Kopie Ihrer Dokumente'
ZUSATZKOPIE_OPTIONEN = [
    {
        'wert': 'keine',
        'bezeichnung': 'Nur im Portal',
        'preis': 'kostenlos',
        'beschreibung': (
            'Sie erhalten nur die Benachrichtigung per E-Mail, das Dokument '
            'öffnen Sie im Portal.'
        ),
    },
    {
        'wert': 'email',
        'bezeichnung': 'Zusätzlich als PDF per E-Mail',
        'preis': 'kostenlos',
        'beschreibung': 'Das Dokument wird der Benachrichtigung als Anhang beigefügt.',
    },
    {
        'wert': 'post',
        'bezeichnung': 'Zusätzlich per Post',
        'preis': 'kostenpflichtig',
        'beschreibung': (
            'Porto zzgl. 0,30 € je Seite. Beispiel: Einladung mit 6 Seiten = '
            'Porto + 1,80 €. Die Kosten werden Ihnen gesondert berechnet.'
        ),
    },
]

WERBUNG_UEBERSCHRIFT = 'Informationen und Angebote'
WERBUNG_HINWEIS = (
    'Sie können die Einwilligung jederzeit unter „Meine Daten“ widerrufen. '
    'Ohne Haken nutzen Sie das Portal ganz normal.'
)
WERBUNG_OPTIONEN = [
    {
        'art': ART_WERBUNG_DEMME,
        'firma': 'Demme Immobilien Verwaltung GmbH',
        'text': (
            'Ich möchte Informationen rund um das Thema Wohnungseigentum '
            'per E-Mail erhalten.'
        ),
    },
    {
        'art': ART_WERBUNG_MAURER,
        'firma': 'Maurer Immobilien Service',
        'text': 'Ich möchte Verkaufsangebote von Immobilien per Mail erhalten.',
    },
]

_ZUSATZKOPIE_NACH_WERT = {o['wert']: o for o in ZUSATZKOPIE_OPTIONEN}
_WERBUNG_NACH_ART = {o['art']: o for o in WERBUNG_OPTIONEN}


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def pflichttext_zustellung() -> str:
    return f'{ZUSTELLUNG_HAKEN}. {ZUSTELLUNG_ERLAEUTERUNG}'


def text_fuer(art: str, wert: str = '') -> str:
    """Der Text, der zu einer Einwilligungszeile gespeichert wird.

    Bei ``zusatzkopie`` hängt er vom gewählten Wert ab, sonst nur von der Art.
    """
    if art == ART_PORTAL_ZUSTELLUNG:
        return pflichttext_zustellung()
    if art == ART_ZUSATZKOPIE:
        option = _ZUSATZKOPIE_NACH_WERT[wert]
        return (
            f'{ZUSATZKOPIE_UEBERSCHRIFT}: {option["bezeichnung"]} '
            f'({option["preis"]}). {option["beschreibung"]}'
        )
    if art in _WERBUNG_NACH_ART:
        option = _WERBUNG_NACH_ART[art]
        return f'{option["firma"]}: {option["text"]}'
    raise KeyError(art)


def text_mit_hash(art: str, wert: str = '') -> tuple[str, str, str]:
    """``(version, text, sha256)`` für eine zu speichernde Zeile."""
    text = text_fuer(art, wert)
    return TEXT_VERSION, text, sha256_hex(text)


def hole_texte() -> dict:
    """Alle Seitentexte samt Version und ``text_sha256`` für das Frontend."""
    zusatzkopie = [
        {**o, 'text_sha256': sha256_hex(text_fuer(ART_ZUSATZKOPIE, o['wert']))}
        for o in ZUSATZKOPIE_OPTIONEN
    ]
    werbung = [
        {**o, 'text_sha256': sha256_hex(text_fuer(o['art']))}
        for o in WERBUNG_OPTIONEN
    ]
    zustellung_text = pflichttext_zustellung()
    return {
        'version': TEXT_VERSION,
        'zustellung': {
            'art': ART_PORTAL_ZUSTELLUNG,
            'ueberschrift': ZUSTELLUNG_UEBERSCHRIFT,
            'pflicht': True,
            'haken': ZUSTELLUNG_HAKEN,
            'erlaeuterung': ZUSTELLUNG_ERLAEUTERUNG,
            'hinweis_ohne_zustimmung': ZUSTELLUNG_HINWEIS_OHNE,
            'text_sha256': sha256_hex(zustellung_text),
        },
        'zusatzkopie': {
            'art': ART_ZUSATZKOPIE,
            'ueberschrift': ZUSATZKOPIE_UEBERSCHRIFT,
            'vorgabe': 'keine',
            'optionen': zusatzkopie,
        },
        'werbung': {
            'ueberschrift': WERBUNG_UEBERSCHRIFT,
            'hinweis': WERBUNG_HINWEIS,
            'optionen': werbung,
        },
    }
