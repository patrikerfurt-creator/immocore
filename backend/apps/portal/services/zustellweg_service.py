"""
Entscheidung „geht dieses Schreiben ins Portal-Postfach?“ (Architektur 4, 10.5).

Wird von Korrespondenz und Versammlung genutzt (P4); hier nur die Regel.
Aufrufer übergeben immer den Zusteller (``empfaenger.zustell_adressat()``), nie
den Eigentümer, dessen Schreiben ein Bevollmächtigter bekommt.
"""
from django.conf import settings

from . import einwilligung_service, zugang_service

PORTAL_ZUSTELLER_TYPEN = ('100', '500')


def zugang_fuer_empfaenger(empfaenger):
    """Portal-Zugang des Zustellers eines Empfängers, sonst ``None``."""
    return _zugang_von(empfaenger.zustell_adressat())


def _zugang_von(person):
    from ..models import PortalZugang

    return PortalZugang.objects.select_related('person').filter(person=person).first()


def portal_moeglich(zusteller) -> bool:
    """Schalter an, Typ 100/500, Zugang aktiv (nicht ruhend, nicht gesperrt, angenommen),
    gültige Portal-Zustimmung und eine Login-Adresse vorhanden."""
    if not settings.PORTAL_ZUSTELLUNG_AKTIV:
        return False
    return ablehnungsgrund(zusteller) is None


def ablehnungsgrund(zusteller) -> str | None:
    """Warum der Zusteller nicht über das Portal beliefert werden kann (Text für
    die Verwaltung), ``None`` wenn möglich. Berücksichtigt den Schalter nicht."""
    if zusteller.person_typ not in PORTAL_ZUSTELLER_TYPEN:
        return 'Die Person ist weder Eigentümer noch Zustellungsbevollmächtigter.'
    zugang = _zugang_von(zusteller)
    if zugang is None:
        return 'Die Person hat keinen Portal-Zugang.'
    status = zugang.status
    if status == 'ruht':
        return 'Der Portal-Zugang ruht.'
    if status != 'aktiv':
        return 'Der Portal-Zugang ist nicht aktiv.'
    if not einwilligung_service.zustellung_gueltig(zugang):
        return 'Die Zustimmung zur Zustellung über das Portal fehlt.'
    if not zugang_service.person_email(zusteller):
        return 'Es ist keine Login-E-Mail-Adresse hinterlegt.'
    return None
