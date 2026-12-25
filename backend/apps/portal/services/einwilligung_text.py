"""
Versionierte Texte der Portal-Einwilligung (Spec Portal-Einwilligung, Kap. 3).

Die Texte stehen im Backend, damit der gespeicherte Text genau der angezeigte
ist (Muster ``sepa_mandat_text.py``). Wird ein Text geändert, MUSS
``TEXT_VERSION`` mitgezogen werden — die Version steht im Nachweis und löst
bei der Zustellungs-Zustimmung eine erneute Abfrage aus (R8).

Bewusst nicht enthalten (E6): Zugangsfiktion und Fristhinweis.
"""
import hashlib

TEXT_VERSION = '2026-12'
# Variante für Zustellungsbevollmächtigte (Architektur 10.6): Zusatzsatz, dass die
# Schreiben für die vertretenen Eigentümer an den Bevollmächtigten gehen.
TEXT_VERSION_BEVOLLMAECHTIGTER = '2026-12-bev'

ART_PORTAL_ZUSTELLUNG = 'portal_zustellung'
ART_ZUSATZKOPIE = 'zusatzkopie'
ART_WERBUNG_DEMME = 'werbung_demme'
ART_WERBUNG_MAURER = 'werbung_maurer'

ZUSTELLUNG_UEBERSCHRIFT = 'Zustellung über das Portal'
ZUSTELLUNG_HAKEN = 'Ich stimme der Zustellung über das Portal zu'
ZUSTELLUNG_ERLAEUTERUNG = (
    'Einladungen zur Eigentümerversammlung, Protokolle, Abrechnungen, '
    'Wirtschaftspläne, Mahnungen und andere Schreiben der Demme Immobilien '
    'Verwaltung GmbH werden mir im Portal bereitgestellt. Über jedes neue Dokument '
    'werde ich per E-Mail benachrichtigt.\n\n'
    'Die letzte Mahnung erhalte ich zusätzlich kostenlos per Post. Schreiben, für '
    'die das Gesetz eine andere Form verlangt, erhalte ich weiterhin per Post.\n\n'
    'Ich kann diese Zustimmung jederzeit unter „Meine Daten“ oder bei der '
    'Verwaltung widerrufen. Danach kann ich das Portal nicht mehr nutzen und '
    'erhalte meine Schreiben wieder per E-Mail oder Post.'
)
ZUSTELLUNG_HAKEN_BEVOLLMAECHTIGTER = (
    'Ich stimme der Zustellung über das Portal für mich und die von mir '
    'vertretenen Eigentümer {namen} zu'
)
ZUSTELLUNG_ZUSATZ_BEVOLLMAECHTIGTER = (
    'Schreiben der Verwaltung, die für die von mir vertretenen Eigentümer bestimmt '
    'sind, gehen an mich als Zustellungsbevollmächtigten und werden mir im Portal '
    'bereitgestellt.'
)
ZUSTELLUNG_HINWEIS_OHNE = (
    'Ohne Zustimmung zur Zustellung über das Portal können Sie das Portal nicht nutzen.'
)

ZUSATZKOPIE_UEBERSCHRIFT = 'Zusätzliche Kopie Ihrer Dokumente'
ZUSATZKOPIE_HINWEIS = 'Sie können Ihre Auswahl jederzeit unter „Meine Daten“ ändern.'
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
            'Porto zuzüglich 0,30 € je Seite inkl. MwSt. Beispiel: Einladung mit '
            '6 Seiten = Porto + 1,80 €. Die Kosten stellt Ihnen die Verwaltung in '
            'Rechnung.'
        ),
    },
]

WERBUNG_UEBERSCHRIFT = 'Informationen und Angebote'
WERBUNG_HINWEIS = (
    'Beide Einwilligungen sind freiwillig. Sie können sie jederzeit unter '
    '„Meine Daten“ widerrufen. '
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
        'text': (
            'Ich möchte Verkaufsangebote von Immobilien per E-Mail erhalten. Dafür '
            'darf die Demme Immobilien Verwaltung GmbH meinen Namen, meine Anschrift '
            'und meine E-Mail-Adresse an Maurer Immobilien Service weitergeben.'
        ),
    },
]

_ZUSATZKOPIE_NACH_WERT = {o['wert']: o for o in ZUSATZKOPIE_OPTIONEN}
_WERBUNG_NACH_ART = {o['art']: o for o in WERBUNG_OPTIONEN}


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def text_version_fuer(vertretene_namen: list | None = None) -> str:
    """Textversion der Rolle: ``vertretene_namen`` ist ``None`` beim Eigentümer,
    sonst die Liste der vertretenen Namen (Bevollmächtigter)."""
    return TEXT_VERSION if vertretene_namen is None else TEXT_VERSION_BEVOLLMAECHTIGTER


def zustellung_haken(vertretene_namen: list | None = None) -> str:
    if vertretene_namen is None:
        return ZUSTELLUNG_HAKEN
    return ZUSTELLUNG_HAKEN_BEVOLLMAECHTIGTER.format(namen=', '.join(vertretene_namen))


def zustellung_erlaeuterung(vertretene_namen: list | None = None) -> str:
    if vertretene_namen is None:
        return ZUSTELLUNG_ERLAEUTERUNG
    return f'{ZUSTELLUNG_ERLAEUTERUNG}\n\n{ZUSTELLUNG_ZUSATZ_BEVOLLMAECHTIGTER}'


def pflichttext_zustellung(vertretene_namen: list | None = None) -> str:
    return (f'{zustellung_haken(vertretene_namen)}. '
            f'{zustellung_erlaeuterung(vertretene_namen)}')


def text_fuer(art: str, wert: str = '', vertretene_namen: list | None = None) -> str:
    """Der Text, der zu einer Einwilligungszeile gespeichert wird.

    Bei ``zusatzkopie`` hängt er vom gewählten Wert ab, sonst nur von der Art.
    """
    if art == ART_PORTAL_ZUSTELLUNG:
        return pflichttext_zustellung(vertretene_namen)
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


def text_mit_hash(
    art: str, wert: str = '', vertretene_namen: list | None = None,
) -> tuple[str, str, str]:
    """``(version, text, sha256)`` für eine zu speichernde Zeile."""
    text = text_fuer(art, wert, vertretene_namen)
    return text_version_fuer(vertretene_namen), text, sha256_hex(text)


def hole_texte(vertretene_namen: list | None = None) -> dict:
    """Alle Seitentexte samt Version und ``text_sha256`` für das Frontend."""
    zusatzkopie = [
        {**o, 'text_sha256': sha256_hex(text_fuer(ART_ZUSATZKOPIE, o['wert']))}
        for o in ZUSATZKOPIE_OPTIONEN
    ]
    werbung = [
        {**o, 'text_sha256': sha256_hex(text_fuer(o['art']))}
        for o in WERBUNG_OPTIONEN
    ]
    zustellung_text = pflichttext_zustellung(vertretene_namen)
    return {
        'version': text_version_fuer(vertretene_namen),
        'zustellung': {
            'art': ART_PORTAL_ZUSTELLUNG,
            'ueberschrift': ZUSTELLUNG_UEBERSCHRIFT,
            'pflicht': True,
            'haken': zustellung_haken(vertretene_namen),
            'erlaeuterung': zustellung_erlaeuterung(vertretene_namen),
            'hinweis_ohne_zustimmung': ZUSTELLUNG_HINWEIS_OHNE,
            'text_sha256': sha256_hex(zustellung_text),
        },
        'zusatzkopie': {
            'art': ART_ZUSATZKOPIE,
            'ueberschrift': ZUSATZKOPIE_UEBERSCHRIFT,
            'hinweis': ZUSATZKOPIE_HINWEIS,
            'vorgabe': 'keine',
            'optionen': zusatzkopie,
        },
        'werbung': {
            'ueberschrift': WERBUNG_UEBERSCHRIFT,
            'hinweis': WERBUNG_HINWEIS,
            'optionen': werbung,
        },
    }
