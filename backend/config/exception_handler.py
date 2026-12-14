"""DRF-Exception-Handler: meldet die USt-Zeitraumsperre (Stufe 5a-2) als 400 statt als 500.

``Buchung.save`` wirft ``UStZeitraumGesperrt`` (eine Django-``ValidationError``), sobald in einen per
Umsatzsteuer-Voranmeldung abgeschlossenen Zeitraum steuerrelevant gebucht wird. Dieser Fehler kann aus jedem
Buchungspfad kommen (Sollstellung, Zahlung, E-Banking, manuelle Buchung, ...); Views, die ihn nicht selbst fangen,
wuerden sonst einen 500 liefern. Alles andere reicht der Handler unveraendert an DRF weiter.
"""
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import exception_handler, set_rollback


def api_exception_handler(exc, context):
    from apps.buchhaltung.services.ust_voranmeldung_sperre_service import UStZeitraumGesperrt

    if isinstance(exc, UStZeitraumGesperrt):
        set_rollback()
        return Response({'error': '\n'.join(exc.messages)}, status=status.HTTP_400_BAD_REQUEST)
    return exception_handler(exc, context)
