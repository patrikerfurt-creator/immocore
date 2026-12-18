import csv
import io
import os
from datetime import date

from django.http import HttpResponse
from django.utils import timezone
from rest_framework import viewsets, filters, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.objekte.models import Wirtschaftsjahr, EinheitVerbrauch
from apps.konten.models import KontoVerteilerSchluessel
from .models import (
    Buchungsart, Buchung, Buchungsstapel, OffenerPosten, KreditorOP,
    CamtImportEinstellung, CamtImportLog, ImportOrdnerEinstellung, Kontoumsatz,
    BankMatchRegel,
    Mahnlauf, Mahnung, Mahnsperre,
    Forderungsfall, Basiszinssatz,
    RAPPosition, RAPAufloesung,
    BankImport, Jahresabrechnung, EinzelAbrechnung,
    LastschriftLauf,
    HausgeldSollstellungslauf, HausgeldSollstellung,
    MietSollstellungslauf, MietSollstellung, MietZahlung, MietRuecklastschriftHinweis,
    AutoLaufProtokoll,
    SepaZahlungslauf,
)
from .serializers import (
    BuchungsartSerializer,
    BuchungSerializer, BuchungListSerializer, BuchungsstapelSerializer,
    OffenerPostenSerializer,
    CamtImportEinstellungSerializer, CamtImportLogSerializer,
    ImportOrdnerEinstellungSerializer, KontoumsatzSerializer,
    BankBuchungSerializer, BankMatchRegelSerializer, KreditorOPSerializer,
    MahnlaufSerializer, MahnungSerializer, MahnsperreSerializer,
    ForderungsfallSerializer, BasiszinssatzSerializer,
    RAPPositionSerializer, RAPAufloesungSerializer,
    BankImportSerializer, JahresabrechnungSerializer, EinzelAbrechnungSerializer,
    LastschriftLaufSerializer,
    WirtschaftsjahrSerializer, KontoVerteilerSchluesselSerializer, EinheitVerbrauchSerializer,
    HausgeldSollstellungslaufSerializer,
    HausgeldSollstellungSerializer, HausgeldSollstellungListSerializer,
    ManuelleSollstellungCreateSerializer,
    MietSollstellungslaufSerializer, MietSollstellungSerializer, MietZahlungSerializer,
    MietRuecklastschriftHinweisSerializer,
    MietLastschriftLaufSerializer,
    AutoLaufProtokollSerializer,
    SepaZahlungslaufSerializer,
    UStVoranmeldungSerializer, UStFinanzamtZahlungSerializer,
)
from .services.camt053 import parse_camt053
from .services.buchungserkennung import erkenne_buchung, lerne_aus_buchung
from .services.ebanking_erkennungs_service import fuehre_erkennung_aus
from .services.sepa_export import exportiere_sepa
from .services.sepa_lastschrift import exportiere_lastschrift
from .services.mahnwesen import simuliere_mahnlauf, fuehre_mahnlauf_aus
from .services import miet_mahnwesen, miet_mahnlauf_status
from .services.zinsen import berechne_verzugszinsen


class BuchungsartViewSet(viewsets.ReadOnlyModelViewSet):
    """BA-Katalog — read-only für alle Nutzer."""
    serializer_class = BuchungsartSerializer
    permission_classes = [IsAuthenticated]
    queryset = Buchungsart.objects.filter(aktiv=True).order_by('nr')

    @action(detail=False, methods=['get'], url_path='manuell-waehlbar')
    def manuell_waehlbar(self, request):
        """
        Manuell wählbare BAs, optional gefiltert nach ?buchungstyp=sachkonto|personenkonto|kreditor.
        BA 99 (Saldovortrag) ist in jedem Modus wählbar — Vorträge gibt es für
        Personenkonten, Kreditoren und Sachkonten (z.B. Bank 18000 gegen 90000).
        """
        from django.db.models import Q
        qs = self.get_queryset().filter(system_buchungsart=False, aktiv=True)
        buchungstyp = request.query_params.get('buchungstyp')
        if buchungstyp:
            qs = qs.filter(Q(buchungstyp=buchungstyp) | Q(nr='99'))
        else:
            qs = qs.filter(Q(buchungstyp__isnull=False) | Q(nr='99'))
        return Response(BuchungsartSerializer(qs, many=True).data)


class BuchungViewSet(viewsets.ModelViewSet):
    permission_classes = [IsAuthenticated]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['belegnr', 'buchungstext', 'verwendungszweck']
    ordering_fields = ['buchungsdatum', 'betrag', 'status']
    ordering = ['-buchungsdatum']

    def get_queryset(self):
        qs = Buchung.objects.select_related(
            'objekt', 'soll_konto', 'haben_konto', 'unterkonto',
            'erstellt_von', 'buchungsart',
        )
        params = self.request.query_params
        if objekt_id := params.get('objekt'):
            qs = qs.filter(objekt_id=objekt_id)
        if s := params.get('status'):
            qs = qs.filter(status=s)
        if von := params.get('von'):
            qs = qs.filter(buchungsdatum__gte=von)
        if bis := params.get('bis'):
            qs = qs.filter(buchungsdatum__lte=bis)
        if konto := params.get('konto'):
            qs = qs.filter(soll_konto_id=konto) | qs.filter(haben_konto_id=konto)
        if ba := params.get('buchungsart'):
            qs = qs.filter(buchungsart__nr=ba)
        if jahr := params.get('wirtschaftsjahr'):
            qs = qs.filter(wirtschaftsjahr=jahr)
        return qs

    def get_serializer_class(self):
        if self.action == 'list':
            return BuchungListSerializer
        return BuchungSerializer

    def update(self, request, *args, **kwargs):
        """PUT/PATCH: Buchungen einer Miet-Sollstellung/Mietzahlung sind gesperrt, alle anderen unveraendert."""
        from django.core.exceptions import ValidationError as DjVE
        from .services.miet_sollstellung_service import pruefe_buchung_manuell_aenderbar
        from .services.ust_voranmeldung_sperre_service import pruefe_buchung_nicht_ust_verrechnung
        try:
            buchung = self.get_object()
            pruefe_buchung_manuell_aenderbar(buchung)
            pruefe_buchung_nicht_ust_verrechnung(buchung)
        except DjVE as e:
            return Response({'error': '\n'.join(e.messages)}, status=status.HTTP_400_BAD_REQUEST)
        return super().update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        from django.core.exceptions import ValidationError as DjVE
        from .services.miet_sollstellung_service import pruefe_buchung_manuell_aenderbar
        from .services.ust_voranmeldung_sperre_service import pruefe_buchung_nicht_ust_verrechnung
        try:
            buchung = self.get_object()
            pruefe_buchung_manuell_aenderbar(buchung)
            pruefe_buchung_nicht_ust_verrechnung(buchung)
        except DjVE as e:
            return Response({'error': '\n'.join(e.messages)}, status=status.HTTP_400_BAD_REQUEST)
        return super().destroy(request, *args, **kwargs)

    @action(detail=False, methods=['get'], url_path='export-csv')
    def export_csv(self, request):
        qs = self.filter_queryset(self.get_queryset())
        output = io.StringIO()
        writer = csv.writer(output, delimiter=';')
        writer.writerow([
            'Datum', 'Belegnr', 'Betrag', 'BA', 'Soll-Konto',
            'Haben-Konto', 'Buchungstext', 'Status',
        ])
        for b in qs:
            ba = b.buchungsart.kuerzel if b.buchungsart else ''
            writer.writerow([
                b.buchungsdatum,
                b.belegnr,
                str(b.betrag).replace('.', ','),
                ba,
                # Einseitige Buchungen (Saldovortrag, Miet-Sollstellung: Personenkonto-Bein
                # ohne Sachkonto) haben ein leeres Konto-Bein.
                f"{b.soll_konto.kontonummer} {b.soll_konto.kontoname}" if b.soll_konto else '',
                f"{b.haben_konto.kontonummer} {b.haben_konto.kontoname}" if b.haben_konto else '',
                b.buchungstext or b.verwendungszweck,
                b.status,
            ])
        response = HttpResponse(
            output.getvalue().encode('utf-8-sig'),
            content_type='text/csv; charset=utf-8-sig',
        )
        response['Content-Disposition'] = 'attachment; filename="buchungsjournal.csv"'
        return response

    @action(detail=True, methods=['post'], url_path='festschreiben')
    def festschreiben(self, request, pk=None):
        buchung = self.get_object()
        if buchung.status != 'entwurf':
            return Response(
                {'error': 'Nur Entwürfe können festgeschrieben werden'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        buchung.status = 'festgeschrieben'
        buchung.save(update_fields=['status'])
        return Response(BuchungSerializer(buchung, context={'request': request}).data)

    @action(detail=True, methods=['post'], url_path='stornieren')
    def stornieren(self, request, pk=None):
        original = self.get_object()
        if original.status == 'storniert':
            return Response(
                {'error': 'Buchung ist bereits storniert'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if original.miet_sollstellung_id:
            return Response(
                {'error': 'Buchungen einer Miet-Sollstellung können nur über das Storno der '
                          'Sollstellung storniert werden.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        from django.core.exceptions import ValidationError as DjVE
        from .services.miet_sollstellung_service import pruefe_buchung_nicht_miet_zahlung
        from .services.ust_voranmeldung_sperre_service import pruefe_buchung_nicht_ust_verrechnung
        try:
            pruefe_buchung_nicht_miet_zahlung(original)
            pruefe_buchung_nicht_ust_verrechnung(original)
        except DjVE as e:
            return Response({'error': '\n'.join(e.messages)}, status=status.HTTP_400_BAD_REQUEST)
        ba_sto = Buchungsart.objects.filter(kuerzel='STO').first()
        storno = Buchung.objects.create(
            objekt=original.objekt,
            buchungsart=ba_sto,
            betrag=original.betrag,
            soll_konto=original.haben_konto,
            haben_konto=original.soll_konto,
            unterkonto=original.unterkonto,
            buchungsdatum=date.today(),
            buchungstext=f'Storno zu Buchung {original.belegnr or str(original.id)[:8]}',
            wirtschaftsjahr=original.wirtschaftsjahr,
            storno_von=original,
            status='festgeschrieben',
            erstellt_von=request.user,
        )
        original.status = 'storniert'
        original.save(update_fields=['status'])
        if hasattr(original, 'offener_posten'):
            original.offener_posten.status = 'storniert'
            original.offener_posten.save(update_fields=['status'])
        return Response(BuchungSerializer(storno, context={'request': request}).data)

    @action(detail=True, methods=['post'], url_path='neu-buchen')
    def neu_buchen(self, request, pk=None):
        """
        Erstellt eine korrigierbare Entwurfs-Kopie einer stornoierten Buchung.
        Soll/Haben/Betrag/BA/Buchungstext werden übernommen; Datum = heute.
        Status der neuen Buchung: 'entwurf'.
        """
        original = self.get_object()
        from django.core.exceptions import ValidationError as DjVE
        from .services.miet_sollstellung_service import pruefe_buchung_manuell_aenderbar
        from .services.ust_voranmeldung_sperre_service import (
            pruefe_buchung_nicht_ust_verrechnung, pruefe_manuelle_buchung_nicht_auf_ust_verrechnungskonten,
        )
        try:
            pruefe_buchung_manuell_aenderbar(original)
            pruefe_buchung_nicht_ust_verrechnung(original)
            # F9/1780: auch die Entwurfs-Kopie ist eine manuelle Journalbuchung (Konten werden uebernommen)
            pruefe_manuelle_buchung_nicht_auf_ust_verrechnungskonten(
                original.objekt, original.soll_konto, original.haben_konto,
            )
            from .services.miet_kaution_sperre_service import pruefe_manuelle_buchung_nicht_auf_kautionskonto
            pruefe_manuelle_buchung_nicht_auf_kautionskonto(original.objekt, original.soll_konto, original.haben_konto)
        except DjVE as e:
            return Response({'error': '\n'.join(e.messages)}, status=status.HTTP_400_BAD_REQUEST)
        if original.status != 'storniert':
            return Response(
                {'error': 'Nur stornierte Buchungen können neu gebucht werden.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        neue_buchung = Buchung.objects.create(
            objekt=original.objekt,
            buchungsart=original.buchungsart,
            betrag=original.betrag,
            soll_konto=original.soll_konto,
            haben_konto=original.haben_konto,
            unterkonto=original.unterkonto,
            buchungsdatum=date.today(),
            buchungstext=original.buchungstext,
            verwendungszweck=original.verwendungszweck,
            beleg_referenz=original.beleg_referenz,
            kostenstelle=original.kostenstelle,
            wirtschaftsjahr=original.wirtschaftsjahr,
            status='entwurf',
            erstellt_von=request.user,
        )
        return Response(
            BuchungSerializer(neue_buchung, context={'request': request}).data,
            status=status.HTTP_201_CREATED,
        )


class OffenerPostenViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = OffenerPostenSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [filters.OrderingFilter]
    ordering = ['faellig_ab']

    def get_queryset(self):
        qs = OffenerPosten.objects.select_related(
            'buchung', 'personenkonto', 'personenkonto__eigentuemer',
            'personenkonto__vertrag__einheit',
        )
        params = self.request.query_params
        if objekt_id := params.get('objekt'):
            qs = qs.filter(personenkonto__objekt_id=objekt_id)
        if s := params.get('status'):
            qs = qs.filter(status=s)
        if pk_id := params.get('personenkonto'):
            qs = qs.filter(personenkonto_id=pk_id)
        return qs


class CamtImportEinstellungViewSet(viewsets.ModelViewSet):
    serializer_class = CamtImportEinstellungSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return CamtImportEinstellung.objects.all()

    @action(detail=True, methods=['post'], url_path='verbindung-testen')
    def verbindung_testen(self, request, pk=None):
        einstellung = self.get_object()
        ordner = einstellung.import_ordner
        if not ordner:
            return Response({'ok': False, 'fehler': 'Kein Import-Ordner konfiguriert'})

        import tempfile, pathlib
        p = pathlib.Path(ordner)
        if not p.exists():
            return Response({'ok': False, 'fehler': f'Ordner existiert nicht: {ordner}'})
        if not os.access(ordner, os.R_OK | os.W_OK):
            return Response({'ok': False, 'fehler': 'Keine Lese-/Schreibrechte'})

        test_datei = p / '.immocore_test'
        try:
            test_datei.write_text('test')
            test_datei.unlink()
        except Exception as e:
            return Response({'ok': False, 'fehler': str(e)})

        einstellung.zuletzt_geprueft_am = timezone.now()
        einstellung.save(update_fields=['zuletzt_geprueft_am'])
        return Response({'ok': True, 'ordner': ordner})

    @action(detail=True, methods=['post'], url_path='jetzt-importieren')
    def jetzt_importieren(self, request, pk=None):
        einstellung = self.get_object()
        if not einstellung.import_ordner:
            return Response({'error': 'Kein Import-Ordner konfiguriert'}, status=400)
        from .tasks import scan_camt_einstellung
        result = scan_camt_einstellung(einstellung)
        return Response(result)


class CamtImportLogViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = CamtImportLogSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = CamtImportLog.objects.select_related('einstellung').order_by('-zeitpunkt')
        limit = self.request.query_params.get('limit')
        if limit:
            qs = qs[:int(limit)]
        return qs


class ImportOrdnerEinstellungViewSet(viewsets.ModelViewSet):
    serializer_class = ImportOrdnerEinstellungSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = ImportOrdnerEinstellung.objects.all()
        if bereich := self.request.query_params.get('bereich'):
            qs = qs.filter(bereich=bereich)
        return qs

    @action(detail=True, methods=['post'], url_path='jetzt-importieren')
    def jetzt_importieren(self, request, pk=None):
        einstellung = self.get_object()
        if not einstellung.import_ordner:
            return Response({'error': 'Kein Import-Ordner konfiguriert'}, status=400)
        if einstellung.bereich == 'rechnungen':
            from apps.rechnungen.tasks import scan_rechnungen_einstellung
            result = scan_rechnungen_einstellung(einstellung)
        elif einstellung.bereich == 'dokumente':
            from apps.dokumente.tasks import scan_dokumente_einstellung
            result = scan_dokumente_einstellung(einstellung)
        else:
            return Response({'error': f'Unbekannter Bereich: {einstellung.bereich}'}, status=400)
        return Response(result)


class KontoumsatzViewSet(viewsets.ModelViewSet):
    serializer_class = KontoumsatzSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [filters.OrderingFilter]
    ordering = ['-buchungsdatum']

    def get_queryset(self):
        qs = Kontoumsatz.objects.select_related('objekt', 'bankkonto', 'buchung')
        params = self.request.query_params
        s = params.get('status')
        if s == 'unbekannt':
            return qs.filter(status='unbekannt')
        if objekt_id := params.get('objekt'):
            qs = qs.filter(objekt_id=objekt_id)
        if s:
            qs = qs.filter(status=s)
        return qs

    @action(detail=False, methods=['post'], url_path='iban-verknuepfen')
    def iban_verknuepfen(self, request):
        """
        Verknüpft alle Kontoumsätze mit bankkonto=NULL rückwirkend,
        sofern ein Bankkonto mit passender empfaenger_iban existiert.
        Einmalig nach nachträglicher IBAN-Anlage aufzurufen.
        """
        from apps.objekte.models import Bankkonto
        from django.db.models import Case, F, Value, When

        aktualisiert_gesamt = 0
        for bk in Bankkonto.objects.filter(iban__gt=''):
            qs = Kontoumsatz.objects.filter(empfaenger_iban=bk.iban, bankkonto__isnull=True)
            anzahl = qs.count()
            if anzahl:
                qs.update(
                    bankkonto=bk,
                    objekt=bk.objekt,
                    status=Case(
                        When(status='unbekannt', then=Value('importiert')),
                        default=F('status'),
                    ),
                )
                aktualisiert_gesamt += anzahl

        return Response({'aktualisiert': aktualisiert_gesamt})

    @action(detail=False, methods=['post'], url_path='camt-vorschau')
    def camt_vorschau(self, request):
        """
        CAMT-Datei parsen und Vorschau zurückgeben. Kein DB-Commit.
        Erkennt camt.054 und gibt entsprechendes Flag zurück.
        Body: multipart mit objekt (UUID) + datei (XML).
        """
        from .services.camt054_service import erkenne_camt_typ

        objekt_id = request.data.get('objekt')
        datei = request.FILES.get('datei')

        if not objekt_id or not datei:
            return Response(
                {'error': 'objekt und datei erforderlich'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        from apps.objekte.models import Objekt
        try:
            objekt = Objekt.objects.get(pk=objekt_id)
        except Objekt.DoesNotExist:
            return Response({'error': 'Objekt nicht gefunden'}, status=status.HTTP_404_NOT_FOUND)

        xml_bytes = datei.read()
        camt_typ = erkenne_camt_typ(xml_bytes)

        # camt.054 → Stub-Response (kein Parsen der Transaktionen)
        if camt_typ == 'camt054':
            return Response({
                'camt_typ':          'camt054',
                'transaktionen':     [],
                'neu_anzahl':        0,
                'duplikat_anzahl':   0,
                'gesamt':            0,
                'objekt':            str(objekt.id),
                'objekt_bezeichnung': objekt.bezeichnung,
                'import_datei':      datei.name,
                'hinweis': (
                    'camt.054-Datei erkannt. Diese Vorschau speichert nichts und importiert '
                    'keine Kontoumsätze. Die Datei wird im nächsten Schritt über camt054-upload '
                    'verarbeitet (Mieter-Rücklastschrift-Hinweise; es wird nichts gebucht).'
                ),
            })

        try:
            transaktionen_roh = parse_camt053(xml_bytes)
        except Exception as exc:
            return Response(
                {'error': f'Fehler beim Parsen: {exc}'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        vorschau = []
        for txn in transaktionen_roh:
            ist_duplikat = Kontoumsatz.objects.filter(sha256_hash=txn['sha256_hash']).exists()
            vorschau.append({**txn, 'status': 'duplikat' if ist_duplikat else 'neu'})

        neu_anzahl      = sum(1 for t in vorschau if t['status'] == 'neu')
        duplikat_anzahl = sum(1 for t in vorschau if t['status'] == 'duplikat')

        return Response({
            'camt_typ':          'camt053',
            'transaktionen':     vorschau,
            'neu_anzahl':        neu_anzahl,
            'duplikat_anzahl':   duplikat_anzahl,
            'gesamt':            len(vorschau),
            'objekt':            str(objekt.id),
            'objekt_bezeichnung': objekt.bezeichnung,
            'import_datei':      datei.name,
        })

    @action(detail=False, methods=['post'], url_path='camt-upload')
    def camt_upload(self, request):
        """
        Vorgeprüfte Transaktionen aus camt-vorschau importieren. Kein direkter Datei-Upload.
        Body: { objekt: UUID, transaktionen: [...], import_datei: str }
        Transaktionen mit status='duplikat' werden übersprungen.
        """
        objekt_id     = request.data.get('objekt')
        transaktionen = request.data.get('transaktionen')
        import_datei  = request.data.get('import_datei', '')

        if not objekt_id or not transaktionen:
            return Response(
                {'error': 'objekt und transaktionen fehlen — Datei zuerst mit camt-vorschau prüfen'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        from apps.objekte.models import Objekt, Bankkonto
        try:
            objekt = Objekt.objects.get(pk=objekt_id)
        except Objekt.DoesNotExist:
            return Response({'error': 'Objekt nicht gefunden'}, status=status.HTTP_404_NOT_FOUND)

        importiert = 0
        duplikate  = 0
        erkannt    = 0

        for txn in transaktionen:
            if txn.get('status') == 'duplikat':
                duplikate += 1
                continue
            # Nochmals gegen DB prüfen (Race-Condition-Schutz)
            if Kontoumsatz.objects.filter(sha256_hash=txn['sha256_hash']).exists():
                duplikate += 1
                continue

            empfaenger_iban = txn.get('empfaenger_iban', '')
            bankkonto = None
            if empfaenger_iban:
                bankkonto = Bankkonto.objects.filter(
                    objekt=objekt, iban=empfaenger_iban
                ).first()

            ku = Kontoumsatz.objects.create(
                objekt=objekt,
                bankkonto=bankkonto,
                sha256_hash=txn['sha256_hash'],
                betrag=txn['betrag'],
                buchungsdatum=txn['buchungsdatum'],
                wertstellungsdatum=txn.get('wertstellungsdatum'),
                auftraggeber_name=txn.get('auftraggeber_name', ''),
                auftraggeber_iban=txn.get('auftraggeber_iban', ''),
                empfaenger_iban=empfaenger_iban,
                verwendungszweck=txn.get('verwendungszweck', ''),
                end_to_end_id=txn.get('end_to_end_id', ''),
                import_datei=import_datei,
            )

            try:
                fuehre_erkennung_aus(ku)
            except Exception as exc:
                import logging
                logging.getLogger(__name__).error("E-Banking Erkennung Fehler: %s", exc)

            if ku.status not in ('importiert', 'unbekannt'):
                erkannt += 1
            importiert += 1

        if importiert:
            # Auto-Buchung Mieter (Stufe 4f-9a): Lauf nach dem Import planen (nur bei Schalter an UND Objekt-Modus ungleich aus).
            from .tasks import stosse_miet_autobuchung_an
            stosse_miet_autobuchung_an([objekt.pk])

        return Response({
            'importiert': importiert,
            'duplikate':  duplikate,
            'erkannt':    erkannt,
            'gesamt':     len(transaktionen),
        })

    @action(detail=False, methods=['post'], url_path='camt054-upload')
    def camt054_upload(self, request):
        """
        camt.054-Datei sicher speichern (STUB v1.0).
        Erzeugt CamtImportLog(typ='camt054', status='pending_mahnwesen_spec').
        Keine Buchung wird erzeugt.
        Body: multipart mit datei (XML).
        """
        from .services.camt054_service import verarbeite_camt054

        datei = request.FILES.get('datei')
        if not datei:
            return Response({'error': 'datei erforderlich'}, status=status.HTTP_400_BAD_REQUEST)

        xml_bytes = datei.read()
        log = CamtImportLog.objects.create(
            typ='camt054',
            import_ordner='',
            anzahl_dateien=1,
        )
        log._xml_inhalt = xml_bytes.decode('utf-8', errors='replace')
        verarbeite_camt054(log)

        return Response({
            'id':      str(log.id),
            'typ':     log.typ,
            'status':  log.status,
            'notiz':   log.notiz,
            'datei':   datei.name,
            # Stufe 4f-1: Mieter-Rücklastschrift-Hinweise (aus den Log-Feldern; 0/0 ohne Mieter-Treffer)
            'miet_hinweise': {'neu': log.anzahl_importiert, 'duplikate': log.anzahl_duplikate},
        }, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=['get'], url_path='camt054-liste')
    def camt054_liste(self, request):
        """Liste geparkter camt.054-Importe."""
        qs = CamtImportLog.objects.filter(typ='camt054').order_by('-zeitpunkt')
        serializer = CamtImportLogSerializer(qs, many=True)
        return Response(serializer.data)

    @action(detail=True, methods=['post'], url_path='zuordnen')
    def zuordnen(self, request, pk=None):
        ku = self.get_object()
        buchung_id = request.data.get('buchung')
        if not buchung_id:
            return Response({'error': 'buchung erforderlich'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            buchung = Buchung.objects.get(pk=buchung_id)
        except Buchung.DoesNotExist:
            return Response({'error': 'Buchung nicht gefunden'}, status=status.HTTP_404_NOT_FOUND)

        ku.buchung = buchung
        ku.status = 'manuell'
        ku.save(update_fields=['buchung', 'status'])
        return Response(KontoumsatzSerializer(ku).data)

    @action(detail=True, methods=['post'], url_path='buchen')
    def buchen(self, request, pk=None):
        from decimal import Decimal
        from django.db import transaction as db_transaction
        from apps.konten.models import Konto

        ku = self.get_object()

        if ku.status == 'gebucht':
            return Response({'error': 'Bereits gebucht'}, status=status.HTTP_400_BAD_REQUEST)

        buchungsart_id = request.data.get('buchungsart')
        buchungstext = request.data.get('buchungstext', '')
        betrag = abs(ku.betrag)
        ist_zugang = ku.betrag > 0

        buchungsart = None
        if buchungsart_id:
            buchungsart = Buchungsart.objects.filter(pk=buchungsart_id).first()

        bankkonto_sachkonto = Konto.objects.filter(
            objekt=ku.objekt, kontonummer='18000'
        ).first()

        if ist_zugang:
            # Zahlungseingang: Soll 18000 / Haben Personenkonto — OPOs ausgleichen
            opo_ids = request.data.get('offene_posten_ids', [])
            if not opo_ids:
                return Response(
                    {'error': 'Mindestens ein offener Posten erforderlich'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            opos = list(OffenerPosten.objects.filter(
                id__in=opo_ids,
                personenkonto__objekt=ku.objekt,
                status__in=['offen', 'teilverrechnet'],
            ).select_related('personenkonto'))

            if len(opos) != len(opo_ids):
                return Response(
                    {'error': 'Ungültige oder bereits verrechnete offene Posten'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            if len({op.personenkonto_id for op in opos}) > 1:
                return Response(
                    {'error': 'Alle offenen Posten müssen zum gleichen Personenkonto gehören'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            summe = sum(op.betrag_offen for op in opos)
            if abs(summe - betrag) > Decimal('0.01'):
                return Response(
                    {'error': f'Summe der OPOs ({summe:.2f} €) stimmt nicht mit Transaktionsbetrag ({betrag:.2f} €) überein'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            with db_transaction.atomic():
                buchung = Buchung.objects.create(
                    objekt=ku.objekt,
                    buchungsart=buchungsart,
                    betrag=betrag,
                    soll_konto=bankkonto_sachkonto,
                    personenkonto=opos[0].personenkonto,
                    buchungsdatum=ku.buchungsdatum,
                    buchungstext=buchungstext or ku.verwendungszweck,
                    belegnr=f'ZE-{ku.buchungsdatum.strftime("%Y%m%d")}-{str(ku.id)[:8].upper()}',
                    erstellt_von=request.user,
                )
                for op in opos:
                    op.betrag_offen = Decimal('0')
                    op.status = 'verrechnet'
                    op.save(update_fields=['betrag_offen', 'status'])
                ku.buchung = buchung
                ku.status = 'gebucht'
                ku.save(update_fields=['buchung', 'status'])

        else:
            # Zahlungsausgang: Soll Sachkonto / Haben 18000
            soll_konto_id = request.data.get('soll_konto_id')
            if not soll_konto_id:
                return Response(
                    {'error': 'Sachkonto (soll_konto_id) erforderlich'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            soll_konto = Konto.objects.filter(
                pk=soll_konto_id, objekt=ku.objekt
            ).first()
            if not soll_konto:
                return Response(
                    {'error': 'Sachkonto nicht gefunden'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            # Stufe 4f-8a: nur abgesichert (der Endpunkt scheitert vorher am bekannten Alt-Fehler ``Konto.objekt``, nicht repariert).
            from django.core.exceptions import ValidationError as DjVE_kaution
            from .services.miet_kaution_sperre_service import pruefe_manuelle_buchung_nicht_auf_kautionskonto
            try:
                pruefe_manuelle_buchung_nicht_auf_kautionskonto(ku.objekt, soll_konto, bankkonto_sachkonto)
            except DjVE_kaution as exc:
                return Response({'error': ' '.join(exc.messages)}, status=status.HTTP_400_BAD_REQUEST)

            with db_transaction.atomic():
                buchung = Buchung.objects.create(
                    objekt=ku.objekt,
                    buchungsart=buchungsart,
                    betrag=betrag,
                    soll_konto=soll_konto,
                    haben_konto=bankkonto_sachkonto,
                    buchungsdatum=ku.buchungsdatum,
                    buchungstext=buchungstext or ku.verwendungszweck,
                    belegnr=f'ZA-{ku.buchungsdatum.strftime("%Y%m%d")}-{str(ku.id)[:8].upper()}',
                    erstellt_von=request.user,
                )
                ku.buchung = buchung
                ku.status = 'gebucht'
                ku.save(update_fields=['buchung', 'status'])

        return Response(KontoumsatzSerializer(ku).data)


def _fehler_400(exc) -> Response:
    """Einheitliche Fehlerform {"error": Text} mit HTTP 400 (Django-ValidationError oder ValueError)."""
    from django.core.exceptions import ValidationError as DjangoValidationError
    text = exc.messages[0] if isinstance(exc, DjangoValidationError) else str(exc)
    return Response({'error': text}, status=status.HTTP_400_BAD_REQUEST)


def _objekt_oder_none(objekt_id):
    from django.core.exceptions import ValidationError as DjangoValidationError
    from apps.objekte.models import Objekt
    try:
        return Objekt.objects.filter(pk=objekt_id).first()
    except (DjangoValidationError, ValueError):
        return None


def _mahnlauf_quelle(pk):
    """Quelle ('weg'/'miete') des Mahnlaufs oder None (unbekannt/ungueltige Id: WEG-Pfad entscheidet wie bisher)."""
    from django.core.exceptions import ValidationError as DjangoValidationError
    try:
        return Mahnlauf.objects.filter(pk=pk).values_list('quelle', flat=True).first()
    except (DjangoValidationError, ValueError):
        return None


class MahnlaufViewSet(viewsets.ModelViewSet):
    serializer_class = MahnlaufSerializer
    permission_classes = [IsAuthenticated]
    ordering = ['-erstellt_am']

    def get_queryset(self):
        qs = Mahnlauf.objects.select_related('objekt', 'ausgefuehrt_von')
        if objekt_id := self.request.query_params.get('objekt'):
            qs = qs.filter(objekt_id=objekt_id)
        if quelle := self.request.query_params.get('quelle'):
            qs = qs.filter(quelle=quelle)
        return qs

    @action(detail=False, methods=['post'], url_path='simulieren')
    def simulieren(self, request):
        objekt_id = request.data.get('objekt')
        if not objekt_id:
            return Response({'error': 'objekt erforderlich'}, status=status.HTTP_400_BAD_REQUEST)
        objekt = _objekt_oder_none(objekt_id)
        if objekt is not None and objekt.objekt_typ in miet_mahnwesen.MIETOBJEKT_TYPEN:
            return self._simuliere_miete(request, objekt)
        try:
            vorschau = simuliere_mahnlauf(objekt_id)
        except ValueError as e:
            return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(vorschau)

    @staticmethod
    def _simuliere_miete(request, objekt):
        """Miet-Mahnlauf (ZH/SEV): legt den Mahnlauf (Status simulation) an; ``stichtag`` (ISO) optional, Default heute."""
        from django.core.exceptions import ValidationError as DjangoValidationError
        roh = request.data.get('stichtag')
        try:
            stichtag = date.fromisoformat(str(roh)) if roh else miet_mahnwesen.heute()
            lauf = miet_mahnwesen.simuliere(objekt, stichtag, request.user)
        except ValueError as exc:      # ungueltiges Datum, MahnKonfigFehlt
            return _fehler_400(exc)
        except DjangoValidationError as exc:
            return _fehler_400(exc)
        return Response(miet_mahnwesen.simulationsergebnis(lauf))

    @action(detail=True, methods=['post'], url_path='ausfuehren')
    def ausfuehren(self, request, pk=None):
        from django.core.exceptions import ValidationError as DjangoValidationError
        if _mahnlauf_quelle(pk) == miet_mahnwesen.QUELLE_MIETE:
            try:
                return Response(miet_mahnwesen.fuehre_aus(self.get_object(), request.user))
            except (ValueError, DjangoValidationError) as exc:
                return _fehler_400(exc)
        try:
            ergebnis = fuehre_mahnlauf_aus(pk, request.user)
        except ValueError as e:
            return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(ergebnis)

    @action(detail=True, methods=['post'], url_path='freigeben')
    def freigeben(self, request, pk=None):
        from django.core.exceptions import ValidationError as DjangoValidationError
        lauf = self.get_object()
        if lauf.quelle == miet_mahnwesen.QUELLE_MIETE:
            try:
                lauf = miet_mahnwesen.gebe_frei(
                    lauf, request.user,
                    abgewaehlte_personenkonto_ids=request.data.get('abgewaehlte_personenkonto_ids'),
                    abgewaehlte_posten_ids=request.data.get('abgewaehlte_posten_ids'),
                )
            except (ValueError, DjangoValidationError) as exc:
                return _fehler_400(exc)
            return Response({
                **MahnlaufSerializer(lauf, context={'request': request}).data,
                **miet_mahnwesen.simulationsergebnis(lauf),
            })
        if lauf.status != 'simulation':
            return Response({'error': 'Nur Simulationen können freigegeben werden'})
        lauf.status = 'freigegeben'
        lauf.freigabe_user = request.user
        lauf.freigabe_am = timezone.now()
        lauf.save(update_fields=['status', 'freigabe_user', 'freigabe_am'])
        return Response(MahnlaufSerializer(lauf, context={'request': request}).data)

    @action(detail=True, methods=['post'], url_path='verwerfen')
    def verwerfen(self, request, pk=None):
        """Nur Miet-Mahnlaeufe: Simulation/Freigabe verwerfen (gibt die Mieterkonten frei)."""
        from django.core.exceptions import ValidationError as DjangoValidationError
        lauf = self.get_object()
        try:
            lauf = miet_mahnwesen.verwirf(lauf, request.user, request.data.get('grund', ''))
        except (ValueError, DjangoValidationError) as exc:
            return _fehler_400(exc)
        return Response(MahnlaufSerializer(lauf, context={'request': request}).data)


class MietMahnlaufStatusView(APIView):
    """GET /miet-mahnlaeufe/status/ - rein lesender Bereitschaftsstatus des Miet-Mahnwesens (Stufe 4f-0)."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(miet_mahnlauf_status.ermittle_status())


class MahnungViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = MahnungSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = Mahnung.objects.select_related('lauf', 'personenkonto', 'personenkonto__eigentuemer')
        if lauf_id := self.request.query_params.get('lauf'):
            qs = qs.filter(lauf_id=lauf_id)
        if pk_id := self.request.query_params.get('personenkonto'):
            qs = qs.filter(personenkonto_id=pk_id)
        return qs

    @action(detail=True, methods=['post'], url_path='stornieren')
    def stornieren(self, request, pk=None):
        """Nur Miet-Mahnungen: Mahnung samt Gebuehr/Zinsen stornieren. Body: {"grund": Text}."""
        from django.core.exceptions import ValidationError as DjangoValidationError
        mahnung = self.get_object()
        try:
            mahnung = miet_mahnwesen.storniere_miet_mahnung(mahnung, request.data.get('grund', ''), request.user)
        except (ValueError, DjangoValidationError) as exc:
            return _fehler_400(exc)
        return Response(MahnungSerializer(mahnung, context={'request': request}).data)


class MahnsperreViewSet(viewsets.ModelViewSet):
    serializer_class = MahnsperreSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = Mahnsperre.objects.select_related('personenkonto', 'gesetzt_von')
        if pk_id := self.request.query_params.get('personenkonto'):
            qs = qs.filter(personenkonto_id=pk_id)
        if objekt_id := self.request.query_params.get('objekt'):
            qs = qs.filter(personenkonto__objekt_id=objekt_id)
        return qs

    @action(detail=True, methods=['post'], url_path='aufheben')
    def aufheben(self, request, pk=None):
        sperre = self.get_object()
        if sperre.aufgehoben_am:
            return Response({'error': 'Sperre ist bereits aufgehoben'})
        sperre.aufgehoben_am = timezone.now()
        sperre.aufgehoben_von = request.user
        sperre.save(update_fields=['aufgehoben_am', 'aufgehoben_von'])
        return Response(MahnsperreSerializer(sperre, context={'request': request}).data)


class ForderungsfallViewSet(viewsets.ModelViewSet):
    serializer_class = ForderungsfallSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = Forderungsfall.objects.select_related(
            'personenkonto', 'personenkonto__eigentuemer', 'objekt'
        )
        params = self.request.query_params
        if objekt_id := params.get('objekt'):
            qs = qs.filter(objekt_id=objekt_id)
        if s := params.get('status'):
            qs = qs.filter(status=s)
        return qs

    @action(detail=True, methods=['post'], url_path='status-wechsel')
    def status_wechsel(self, request, pk=None):
        fall = self.get_object()
        neuer_status = request.data.get('status')
        erlaubte = dict(Forderungsfall.STATUS_CHOICES).keys()
        if neuer_status not in erlaubte:
            return Response(
                {'error': f'Ungültiger Status. Erlaubt: {list(erlaubte)}'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if neuer_status in ('uneinbringlich', 'abschreibung') and not request.data.get('beschluss_referenz'):
            return Response(
                {'error': 'Beschluss-Referenz Pflicht für Abschreibung'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        fall.status = neuer_status
        if request.data.get('beschluss_referenz'):
            fall.beschluss_referenz = request.data['beschluss_referenz']
        if neuer_status in ('erfolgreich', 'uneinbringlich', 'abschreibung'):
            from datetime import date
            fall.abgeschlossen_am = date.today()
        fall.save()
        return Response(ForderungsfallSerializer(fall, context={'request': request}).data)


class BasiszinssatzViewSet(viewsets.ModelViewSet):
    serializer_class = BasiszinssatzSerializer
    permission_classes = [IsAuthenticated]
    queryset = Basiszinssatz.objects.all()

    @action(detail=False, methods=['get'], url_path='aktuell')
    def aktuell(self, request):
        from .services.zinsen import get_basiszinssatz
        satz = get_basiszinssatz(date.today())
        return Response({'satz': str(satz), 'stichtag': str(date.today())})

    @action(detail=False, methods=['post'], url_path='zinsen-berechnen')
    def zinsen_berechnen(self, request):
        betrag = request.data.get('betrag')
        faellig_ab = request.data.get('faellig_ab')
        bis_datum = request.data.get('bis_datum')
        schuldner_typ = request.data.get('schuldner_typ', 'verbraucher')

        if not all([betrag, faellig_ab, bis_datum]):
            return Response({'error': 'betrag, faellig_ab, bis_datum erforderlich'})

        from decimal import Decimal
        from datetime import date as _date
        zinsen = berechne_verzugszinsen(
            Decimal(str(betrag)),
            _date.fromisoformat(faellig_ab),
            _date.fromisoformat(bis_datum),
            schuldner_typ,
        )
        return Response({'zinsen': str(zinsen)})


class RAPPositionViewSet(viewsets.ModelViewSet):
    serializer_class = RAPPositionSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = RAPPosition.objects.select_related('objekt', 'soll_konto', 'haben_konto')
        if objekt_id := self.request.query_params.get('objekt'):
            qs = qs.filter(objekt_id=objekt_id)
        if s := self.request.query_params.get('status'):
            qs = qs.filter(status=s)
        return qs


class RAPAufloesungViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = RAPAufloesungSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = RAPAufloesung.objects.select_related('position')
        if position_id := self.request.query_params.get('position'):
            qs = qs.filter(position_id=position_id)
        return qs


# ---------------------------------------------------------------------------
# Legacy ViewSets (BankImport, Jahresabrechnung, EinzelAbrechnung)
# ---------------------------------------------------------------------------

class BankImportViewSet(viewsets.ModelViewSet):
    serializer_class = BankImportSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [filters.OrderingFilter]
    ordering = ['-buchungsdatum']

    def get_queryset(self):
        qs = BankImport.objects.select_related('objekt', 'buchung')
        if objekt_id := self.request.query_params.get('objekt'):
            qs = qs.filter(objekt_id=objekt_id)
        if s := self.request.query_params.get('status'):
            qs = qs.filter(status=s)
        return qs

    @action(detail=False, methods=['post'], url_path='camt053-vorschau')
    def camt053_vorschau(self, request):
        """
        CAMT.053-Datei parsen und Vorschau zurückgeben (Legacy BankImport). Kein DB-Commit.
        Body: multipart mit objekt (UUID) + datei (XML).
        """
        objekt_id = request.data.get('objekt')
        datei = request.FILES.get('datei')

        if not objekt_id or not datei:
            return Response(
                {'error': 'objekt und datei erforderlich'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        from apps.objekte.models import Objekt
        try:
            objekt = Objekt.objects.get(pk=objekt_id)
        except Objekt.DoesNotExist:
            return Response({'error': 'Objekt nicht gefunden'}, status=status.HTTP_404_NOT_FOUND)

        try:
            transaktionen_roh = parse_camt053(datei.read())
        except Exception as exc:
            return Response({'error': f'Fehler beim Parsen: {exc}'}, status=status.HTTP_400_BAD_REQUEST)

        vorschau = []
        for txn in transaktionen_roh:
            ist_duplikat = BankImport.objects.filter(sha256_hash=txn['sha256_hash']).exists()
            vorschau.append({**txn, 'status': 'duplikat' if ist_duplikat else 'neu'})

        neu_anzahl      = sum(1 for t in vorschau if t['status'] == 'neu')
        duplikat_anzahl = sum(1 for t in vorschau if t['status'] == 'duplikat')

        return Response({
            'transaktionen':      vorschau,
            'neu_anzahl':         neu_anzahl,
            'duplikat_anzahl':    duplikat_anzahl,
            'gesamt':             len(vorschau),
            'objekt':             str(objekt.id),
            'objekt_bezeichnung': objekt.bezeichnung,
        })

    @action(detail=False, methods=['post'], url_path='camt053-upload')
    def camt053_upload(self, request):
        """
        Vorgeprüfte Transaktionen aus camt053-vorschau importieren (Legacy BankImport).
        Body: { objekt: UUID, transaktionen: [...] }
        """
        objekt_id     = request.data.get('objekt')
        transaktionen = request.data.get('transaktionen')

        if not objekt_id or not transaktionen:
            return Response(
                {'error': 'objekt und transaktionen fehlen — Datei zuerst mit camt053-vorschau prüfen'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        from apps.objekte.models import Objekt
        try:
            objekt = Objekt.objects.get(pk=objekt_id)
        except Objekt.DoesNotExist:
            return Response({'error': 'Objekt nicht gefunden'}, status=status.HTTP_404_NOT_FOUND)

        importiert = 0
        duplikate  = 0
        ki_erkannt = 0

        for txn in transaktionen:
            if txn.get('status') == 'duplikat':
                duplikate += 1
                continue
            if BankImport.objects.filter(sha256_hash=txn['sha256_hash']).exists():
                duplikate += 1
                continue

            bi = BankImport.objects.create(
                objekt=objekt,
                sha256_hash=txn['sha256_hash'],
                auftraggeber_name=txn.get('auftraggeber_name', ''),
                auftraggeber_iban=txn.get('auftraggeber_iban', ''),
                betrag=txn['betrag'],
                buchungsdatum=txn['buchungsdatum'],
                wertstellungsdatum=txn.get('wertstellungsdatum'),
                verwendungszweck=txn.get('verwendungszweck', ''),
            )

            vorschlag = erkenne_buchung(bi)
            if vorschlag:
                bi.ki_vorschlag = vorschlag
                bi.status = 'erkannt'
                bi.save(update_fields=['ki_vorschlag', 'status'])
                ki_erkannt += 1

            importiert += 1

        return Response({
            'importiert':          importiert,
            'duplikate':           duplikate,
            'ki_erkannt':          ki_erkannt,
            'gesamt_transaktionen': len(transaktionen),
        })

    @action(detail=True, methods=['post'], url_path='bestaetigen')
    def bestaetigen(self, request, pk=None):
        bank_import = self.get_object()
        buchung_id = request.data.get('buchung')
        if not buchung_id:
            return Response({'error': 'buchung erforderlich'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            buchung = Buchung.objects.get(pk=buchung_id)
        except Buchung.DoesNotExist:
            return Response({'error': 'Buchung nicht gefunden'}, status=status.HTTP_404_NOT_FOUND)

        bank_import.buchung = buchung
        bank_import.status = 'manuell'
        bank_import.save(update_fields=['buchung', 'status'])
        lerne_aus_buchung(bank_import)
        return Response(BankImportSerializer(bank_import).data)

    @action(detail=False, methods=['post'], url_path='sepa-export')
    def sepa_export(self, request):
        objekt_id = request.data.get('objekt')
        buchung_ids = request.data.get('buchung_ids', [])
        bankkonto_id = request.data.get('auftraggeber_bankkonto')

        if not objekt_id or not buchung_ids or not bankkonto_id:
            return Response(
                {'error': 'objekt, buchung_ids und auftraggeber_bankkonto erforderlich'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        from apps.objekte.models import Bankkonto
        try:
            bankkonto = Bankkonto.objects.get(pk=bankkonto_id)
        except Bankkonto.DoesNotExist:
            return Response({'error': 'Bankkonto nicht gefunden'}, status=status.HTTP_404_NOT_FOUND)

        buchungen = Buchung.objects.filter(
            id__in=buchung_ids,
            objekt_id=objekt_id,
            status='festgeschrieben',
        ).select_related('unterkonto__personenkonto__eigentuemer')

        if not buchungen.exists():
            return Response({'error': 'Keine buchbaren Buchungen gefunden'}, status=status.HTTP_404_NOT_FOUND)

        auftraggeber = {
            'name': bankkonto.kontoinhaber,
            'iban': bankkonto.iban,
            'bic': bankkonto.bic or 'NOTPROVIDED',
            'bank_bezeichnung': bankkonto.bezeichnung,
        }

        zahlungen = []
        for b in buchungen:
            if not b.unterkonto:
                continue
            ev = b.unterkonto.personenkonto.vertrag
            person = ev.person
            empfaenger_ibans = person.ibans or []
            if not empfaenger_ibans:
                continue
            zahlungen.append({
                'betrag': abs(b.betrag),
                'empfaenger_name': person.name,
                'empfaenger_iban': empfaenger_ibans[0],
                'empfaenger_bic': '',
                'verwendungszweck': b.buchungstext or b.verwendungszweck or f'Hausgeld {b.buchungsdatum.year}',
                'faelligkeitsdatum': b.wertstellungsdatum or date.today(),
                'end_to_end_id': str(b.id)[:35],
            })

        if not zahlungen:
            return Response({'error': 'Keine Zahlungen mit gültiger Empfänger-IBAN'}, status=status.HTTP_400_BAD_REQUEST)

        xml_bytes = exportiere_sepa(zahlungen, auftraggeber)
        response = HttpResponse(xml_bytes, content_type='application/xml')
        response['Content-Disposition'] = f'attachment; filename="sepa_export_{date.today().isoformat()}.xml"'
        return response


def _weg_guard(objekt):
    """HGA-Spec Kap. 9: Jahresabrechnung ist WEG-spezifisch → 501 für ZH/SEV."""
    if objekt.objekt_typ != 'WEG':
        return Response(
            {'error': 'Jahresabrechnung ist nur für WEG-Objekte verfügbar.'},
            status=status.HTTP_501_NOT_IMPLEMENTED,
        )
    return None


class JahresabrechnungViewSet(viewsets.ModelViewSet):
    """Wizard-API Jahresabrechnung (HGA-Spec v1.0 Kap. 9). 8 Schritte."""
    serializer_class = JahresabrechnungSerializer
    permission_classes = [IsAuthenticated]
    http_method_names = ['get', 'post', 'patch', 'delete', 'head', 'options']

    def get_queryset(self):
        qs = Jahresabrechnung.objects.select_related(
            'objekt', 'wirtschaftsjahr', 'prozess', 'erstellt_von',
        ).order_by('-wirtschaftsjahr__jahr')
        if objekt_id := self.request.query_params.get('objekt'):
            qs = qs.filter(objekt_id=objekt_id)
        if s := self.request.query_params.get('status'):
            qs = qs.filter(status=s)
        return qs

    # -- Schritt 1: Anlage --------------------------------------------------

    def create(self, request, *args, **kwargs):
        from django.core.exceptions import ValidationError as DjangoValidationError
        from apps.objekte.models import Objekt
        from .services.jahresabrechnung import wizard_service

        try:
            objekt = Objekt.objects.get(pk=request.data.get('objekt'))
            wj = Wirtschaftsjahr.objects.get(pk=request.data.get('wirtschaftsjahr'))
        except (Objekt.DoesNotExist, Wirtschaftsjahr.DoesNotExist):
            return Response(
                {'error': 'Objekt oder Wirtschaftsjahr nicht gefunden.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if guard := _weg_guard(objekt):
            return guard
        try:
            ja = wizard_service.erstelle_jahresabrechnung(objekt, wj, request.user)
        except DjangoValidationError as exc:
            return Response({'error': exc.messages[0]}, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            JahresabrechnungSerializer(ja).data, status=status.HTTP_201_CREATED,
        )

    def destroy(self, request, *args, **kwargs):
        """Fehlerhafter Entwurf wird gelöscht (Kap. 3.1) — gesperrte nie."""
        ja = self.get_object()
        if ja.status != 'entwurf':
            return Response(
                {'error': 'Nur Entwürfe können gelöscht werden (Korrekturabrechnung: eigene Folgespec).'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        prozess = ja.prozess
        ja.delete()
        prozess.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    # -- Wizard-Navigation ---------------------------------------------------

    @action(detail=True, methods=['get', 'patch'], url_path='schritt/(?P<nr>[1-8])')
    def schritt(self, request, pk=None, nr=None):
        from django.core.exceptions import ValidationError as DjangoValidationError
        from .services.jahresabrechnung import wizard_service

        ja = self.get_object()
        nr = int(nr)
        if request.method == 'PATCH':
            try:
                wizard_service.setze_schritt(ja, nr, request.data.get('daten'))
            except DjangoValidationError as exc:
                return Response({'error': exc.messages[0]}, status=status.HTTP_400_BAD_REQUEST)

        daten = {}
        if nr == 1:
            daten['eigentuemerwechsel'] = wizard_service.eigentuemerwechsel_im_wj(
                ja.objekt, ja.wirtschaftsjahr)
        elif nr == 2:
            daten = wizard_service.buchungspruefung(ja.objekt, ja.wirtschaftsjahr)
        return Response({
            'jahresabrechnung': JahresabrechnungSerializer(ja).data,
            'schritt': nr,
            'current_step': ja.prozess.current_step,
            'steps_data': (ja.prozess.steps_data or {}).get(str(nr)),
            'daten': daten,
        })

    # -- Schritt 2: Saldovortrag offener Kreditor-OPs ins Folgejahr ------------

    @action(detail=True, methods=['post'], url_path='kreditor-vortrag')
    def kreditor_vortrag(self, request, pk=None):
        """
        Trägt die übergebenen offenen Kreditor-OPs ins Folgejahr vor, damit
        Schritt 2 nicht mehr blockiert. Body: {"op_nummern": [26000063, ...]}
        """
        from django.core.exceptions import ValidationError as DjangoValidationError
        from .services.jahresabrechnung import kreditor_vortrag_service, wizard_service

        ja = self.get_object()
        if guard := _weg_guard(ja.objekt):
            return guard
        op_nummern = request.data.get('op_nummern') or []
        try:
            ergebnis = kreditor_vortrag_service.vortrage_kreditor_ops(
                ja, op_nummern, request.user)
        except DjangoValidationError as exc:
            return Response({'error': exc.messages[0]}, status=status.HTTP_400_BAD_REQUEST)
        ergebnis['pruefung'] = wizard_service.buchungspruefung(ja.objekt, ja.wirtschaftsjahr)
        return Response(ergebnis)

    # -- Schritt 3: Kostenstellen ---------------------------------------------

    @action(detail=True, methods=['get'], url_path='kostenstellen')
    def kostenstellen(self, request, pk=None):
        from .services.jahresabrechnung import kostenstellen_service
        ja = self.get_object()
        daten = kostenstellen_service.kostenstellen_uebersicht(ja.objekt, ja.wirtschaftsjahr)
        daten['positionen'] = [
            {**p, 'ist': str(p['ist']),
             'plan': str(p['plan']) if p['plan'] is not None else None,
             'abweichung': str(p['abweichung']) if p['abweichung'] is not None else None,
             'abweichung_prozent': str(p['abweichung_prozent']) if p['abweichung_prozent'] is not None else None}
            for p in daten['positionen']
        ]
        daten['summe_ist'] = str(daten['summe_ist'])
        daten['summe_plan'] = str(daten['summe_plan']) if daten['summe_plan'] is not None else None
        return Response(daten)

    # -- Schritt 4: Umlageschlüssel --------------------------------------------

    @action(detail=True, methods=['get', 'patch'], url_path='umlageschluessel')
    def umlageschluessel(self, request, pk=None):
        from django.core.exceptions import ValidationError as DjangoValidationError
        from .services.jahresabrechnung import wizard_service, verteilerschluessel_service

        ja = self.get_object()
        if request.method == 'PATCH':
            try:
                wizard_service.korrigiere_umlageschluessel(
                    ja, request.data.get('konto_id'), request.data.get('vs_code'))
            except DjangoValidationError as exc:
                return Response({'error': exc.messages[0]}, status=status.HTTP_400_BAD_REQUEST)

        from apps.konten.models import Konto
        zeilen = []
        # Standard- UND Summierungskonten (z.B. 50299 Heiz-/Wasserkosten) zeigen —
        # Summierungskonten tragen den VS für die Verbrauchsverteilung.
        for konto in Konto.objects.filter(
            wirtschaftsjahr=ja.wirtschaftsjahr, kontoart__in=['standard', 'summierung'], aktiv=True,
        ).order_by('kontonummer'):
            try:
                vs_code = verteilerschluessel_service.aktiver_vs_code(
                    konto, stichtag=ja.wirtschaftsjahr.ende_datum)
            except verteilerschluessel_service.VerteilerschluesselFehler:
                vs_code = None
            zeilen.append({
                'konto_id': str(konto.id),
                'kontonummer': konto.kontonummer,
                'kontoname': konto.kontoname,
                'vs_code': vs_code,
            })
        from apps.objekte.models import Verteilerschluessel
        vs_optionen = [
            {'code': v.schluessel, 'label': f"{v.schluessel} — {v.bezeichnung}"}
            for v in Verteilerschluessel.objects.filter(objekt=ja.objekt, aktiv=True)
            .exclude(schluessel='').order_by('schluessel')
        ]
        return Response({'konten': zeilen, 'vs_optionen': vs_optionen})

    @action(detail=True, methods=['post'], url_path='umlageschluessel-neu-einlesen')
    def umlageschluessel_neu_einlesen(self, request, pk=None):
        """Schritt 4: VS-Zuordnung je Konto neu aus dem Kontenrahmen einlesen."""
        from django.core.exceptions import ValidationError as DjangoValidationError
        from .services.jahresabrechnung import wizard_service
        ja = self.get_object()
        try:
            res = wizard_service.vs_zuordnung_neu_einlesen(ja)
        except DjangoValidationError as exc:
            return Response({'error': exc.messages[0]}, status=status.HTTP_400_BAD_REQUEST)
        return Response(res)

    # -- Schritt 5: Rücklagen ---------------------------------------------------

    @action(detail=True, methods=['get'], url_path='ruecklagen')
    def ruecklagen(self, request, pk=None):
        from .services.jahresabrechnung import ruecklagen_service
        ja = self.get_object()
        rows = ruecklagen_service.ruecklagen_uebersicht(ja.objekt, ja.wirtschaftsjahr)
        for r in rows:
            for feld in ('anfangsbestand', 'zufuehrungen', 'entnahmen',
                         'endbestand_berechnet', 'endbestand_bank', 'abweichung'):
                r[feld] = str(r[feld])
            r['zufuehrung_plan'] = None if r['zufuehrung_plan'] is None else str(r['zufuehrung_plan'])
        return Response({
            'ruecklagen': rows,
            # Schritt 5 sperrt NICHT mehr: Rücklagen-Abweichungen zum Bankauszug
            # sind nur ein Hinweis (Klärungsfall), kein Blocker für Wizard/Freigabe.
            'blockiert': False,
            'klaerungsfaelle': sum(1 for r in rows if r['klaerungsfall']),
        })

    @action(detail=True, methods=['patch'], url_path='ruecklagen-plan')
    def ruecklagen_plan(self, request, pk=None):
        """Setzt/löscht den fixen Wirtschaftsplan-Wert der Rücklagenzuführung
        je Rücklagen-BA (Schritt 5). Leerer Betrag → Planwert entfernen."""
        from decimal import Decimal, InvalidOperation
        from apps.buchhaltung.models import WirtschaftsplanRuecklage
        ja = self.get_object()
        ba_nr = (request.data.get('ba_nr') or '').strip()
        if not ba_nr:
            return Response({'error': 'ba_nr erforderlich'}, status=status.HTTP_400_BAD_REQUEST)
        betrag = request.data.get('betrag')
        if betrag in (None, ''):
            WirtschaftsplanRuecklage.objects.filter(
                wirtschaftsjahr=ja.wirtschaftsjahr, ba_nr=ba_nr).delete()
            return Response({'ok': True, 'ba_nr': ba_nr, 'betrag': None})
        try:
            wert = Decimal(str(betrag))
        except (InvalidOperation, ValueError):
            return Response({'error': 'Ungültiger Betrag.'}, status=status.HTTP_400_BAD_REQUEST)
        WirtschaftsplanRuecklage.objects.update_or_create(
            wirtschaftsjahr=ja.wirtschaftsjahr, ba_nr=ba_nr,
            defaults={'betrag': wert, 'erfasst_von': request.user},
        )
        return Response({'ok': True, 'ba_nr': ba_nr, 'betrag': str(wert)})

    # -- Schritt 6: Einzelabrechnungen -------------------------------------------

    @action(detail=True, methods=['post'], url_path='einzelabrechnungen/berechnen')
    def einzelabrechnungen_berechnen(self, request, pk=None):
        from django.core.exceptions import ValidationError as DjangoValidationError
        from .services.jahresabrechnung import einzelabrechnung_service
        ja = self.get_object()
        try:
            eas = einzelabrechnung_service.berechne_alle_einzelabrechnungen(ja)
        except DjangoValidationError as exc:
            return Response({'error': exc.messages[0]}, status=status.HTTP_400_BAD_REQUEST)
        return Response(EinzelAbrechnungSerializer(eas, many=True).data)

    @action(detail=True, methods=['get'], url_path='einzelabrechnungen')
    def einzelabrechnungen(self, request, pk=None):
        ja = self.get_object()
        eas = ja.einzelabrechnungen.select_related('einheit', 'eigentuemer').order_by('einheit__einheit_nr')
        return Response(EinzelAbrechnungSerializer(eas, many=True).data)

    @action(
        detail=True, methods=['get', 'patch'],
        url_path='einzelabrechnungen/(?P<einheit_id>[0-9a-f-]{36})',
    )
    def einzelabrechnung_detail(self, request, pk=None, einheit_id=None):
        from django.core.exceptions import ValidationError as DjangoValidationError
        from .services.jahresabrechnung import wizard_service
        ja = self.get_object()
        try:
            ea = ja.einzelabrechnungen.select_related('einheit', 'eigentuemer').get(einheit_id=einheit_id)
        except EinzelAbrechnung.DoesNotExist:
            return Response({'error': 'Einzelabrechnung nicht gefunden.'}, status=status.HTTP_404_NOT_FOUND)
        if request.method == 'PATCH':
            try:
                ea = wizard_service.korrigiere_einzelabrechnung(
                    ea,
                    positionen=request.data.get('positionen') or [],
                    grund=request.data.get('grund') or '',
                    user=request.user,
                )
            except DjangoValidationError as exc:
                return Response({'error': exc.messages[0]}, status=status.HTTP_400_BAD_REQUEST)
        return Response(EinzelAbrechnungSerializer(ea).data)

    # -- Schritt 7: PDF-Vorschau ---------------------------------------------------

    @action(detail=True, methods=['get'], url_path='pdf-vorschau')
    def pdf_vorschau(self, request, pk=None):
        from .services.jahresabrechnung import pdf_service
        ja = self.get_object()
        einheit_id = request.query_params.get('einheit')
        if not einheit_id:
            return Response({'error': 'Query-Parameter ?einheit=<id> fehlt.'},
                            status=status.HTTP_400_BAD_REQUEST)
        try:
            ea = ja.einzelabrechnungen.get(einheit_id=einheit_id)
        except EinzelAbrechnung.DoesNotExist:
            return Response({'error': 'Einzelabrechnung nicht gefunden.'}, status=status.HTTP_404_NOT_FOUND)
        pdf = pdf_service.render_einzelabrechnung_pdf(ea, entwurf=(ja.status == 'entwurf'))
        response = HttpResponse(pdf, content_type='application/pdf')
        response['Content-Disposition'] = (
            f'inline; filename="JA_{ja.objekt.objektnummer}_'
            f'{ea.einheit.einheit_nr}_{ja.wirtschaftsjahr.jahr}.pdf"'
        )
        return response

    # -- Schritt 8: Freigabe --------------------------------------------------------

    @action(detail=True, methods=['post'], url_path='freigeben')
    def freigeben(self, request, pk=None):
        from django.core.exceptions import ValidationError as DjangoValidationError
        from .services.jahresabrechnung import freigabe_service, wizard_service
        ja = self.get_object()
        if guard := _weg_guard(ja.objekt):
            return guard
        pruefung = wizard_service.buchungspruefung(ja.objekt, ja.wirtschaftsjahr)
        if pruefung['blockiert']:
            return Response(
                {'error': 'Offene Kreditoren-OPs vorhanden — Freigabe gesperrt (Schritt 2).'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        # Schritt 5 (Rücklagen-Abweichung zum Bankauszug) sperrt die Freigabe
        # NICHT mehr — Abweichungen sind nur ein Hinweis, kein Blocker.
        try:
            ja = freigabe_service.freigebe_jahresabrechnung(ja, request.user)
        except DjangoValidationError as exc:
            return Response({'error': exc.messages[0]}, status=status.HTTP_400_BAD_REQUEST)
        guthaben = ja.einzelabrechnungen.filter(abrechnungsergebnis__lt=0).count()
        return Response({
            'jahresabrechnung': JahresabrechnungSerializer(ja).data,
            # Kap. 6.4: Hinweis, KEIN Direkt-Link zum Auszahlungslauf
            'guthaben_einheiten': guthaben,
            'hinweis': (
                f"Jahresabrechnung {ja.objekt.bezeichnung} / WJ {ja.wirtschaftsjahr.jahr} "
                f"freigegeben und gesperrt. {guthaben} Einheit(en) mit Guthaben — "
                f"Auszahlungslauf kann unter „Zahlungen → Auszahlungen“ manuell gestartet werden."
            ),
        })


class EinzelAbrechnungViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = EinzelAbrechnungSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = EinzelAbrechnung.objects.select_related('jahresabrechnung', 'einheit', 'eigentuemer')
        if ja_id := self.request.query_params.get('jahresabrechnung'):
            qs = qs.filter(jahresabrechnung_id=ja_id)
        return qs


# ---------------------------------------------------------------------------
# Buchungsstapel
# ---------------------------------------------------------------------------

class BuchungsstapelViewSet(viewsets.ModelViewSet):
    serializer_class = BuchungsstapelSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = Buchungsstapel.objects.select_related('erstellt_von', 'ausgebucht_von', 'objekt')
        if objekt_id := self.request.query_params.get('objekt'):
            qs = qs.filter(objekt_id=objekt_id)
        if status_filter := self.request.query_params.get('status'):
            qs = qs.filter(status=status_filter)
        return qs

    @action(detail=True, methods=['post'], url_path='ausbuchen')
    def ausbuchen(self, request, pk=None):
        from django.utils import timezone
        stapel = self.get_object()
        if stapel.status != 'offen':
            return Response(
                {'error': 'Nur offene Stapel können ausgebucht werden.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        anzahl = stapel.buchungen.filter(status='entwurf').update(status='festgeschrieben')
        stapel.status = 'ausgebucht'
        stapel.ausgebucht_von = request.user
        stapel.ausgebucht_am = timezone.now()
        stapel.save(update_fields=['status', 'ausgebucht_von', 'ausgebucht_am'])
        return Response({
            'ausgebucht': anzahl,
            'stapel': BuchungsstapelSerializer(stapel, context={'request': request}).data,
        })


class LastschriftLaufViewSet(viewsets.ModelViewSet):
    """Lastschrift-Läufe: Erstellung + SEPA pain.008 Export."""
    serializer_class = LastschriftLaufSerializer
    permission_classes = [IsAuthenticated]
    http_method_names = ['get', 'post', 'patch', 'head', 'options']

    def get_queryset(self):
        # Mieter-Laeufe (quelle='miete') haben eigene Endpunkte (miet-lastschriftlaeufe).
        qs = LastschriftLauf.objects.filter(quelle='hausgeld').select_related(
            'objekt', 'hausgeld_sollstellungslauf', 'erstellt_von'
        )
        if objekt_id := self.request.query_params.get('objekt'):
            qs = qs.filter(objekt_id=objekt_id)
        return qs

    def create(self, request, *args, **kwargs):
        from decimal import Decimal
        from datetime import datetime
        from apps.objekte.models import Objekt

        objekt_id             = request.data.get('objekt_id')
        hg_lauf_id            = request.data.get('hg_lauf_id')
        faelligkeitsdatum_str = request.data.get('faelligkeitsdatum')
        bezeichnung           = request.data.get('bezeichnung', '')

        if not objekt_id:
            return Response({'error': 'Objekt fehlt'}, status=status.HTTP_400_BAD_REQUEST)
        if not faelligkeitsdatum_str:
            return Response({'error': 'Fälligkeitsdatum fehlt'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            faelligkeitsdatum = datetime.strptime(faelligkeitsdatum_str, '%Y-%m-%d').date()
        except ValueError:
            return Response({'error': 'Ungültiges Fälligkeitsdatum'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            objekt = Objekt.objects.prefetch_related('bankkonten').get(id=objekt_id)
        except Objekt.DoesNotExist:
            return Response({'error': 'Objekt nicht gefunden'}, status=status.HTTP_400_BAD_REQUEST)

        if not objekt.glaeubiger_id:
            return Response({'error': 'Kein Gläubiger-ID am Objekt hinterlegt'}, status=status.HTTP_400_BAD_REQUEST)

        positionen = []
        ohne_mandat = []
        hg_lauf = None

        # ── Hausgeld-Nebenbuch ─────────────────────────────────────────
        if hg_lauf_id:
            from .models import HausgeldSollstellungslauf
            from apps.personen.services.sepa_mandat import mandate_fuer_evs
            try:
                hg_lauf = HausgeldSollstellungslauf.objects.prefetch_related(
                    'sollstellungen__splits__bankkonto_ziel',
                    'sollstellungen__eigentumsverhaeltnis__person',
                    'sollstellungen__eigentumsverhaeltnis__einheit',
                ).get(id=hg_lauf_id, objekt=objekt)
            except HausgeldSollstellungslauf.DoesNotExist:
                return Response({'error': 'Hausgeld-Lauf nicht gefunden'}, status=status.HTTP_400_BAD_REQUEST)

            if hg_lauf.status != 'commited':
                return Response(
                    {'error': f'Hausgeld-Lauf hat Status "{hg_lauf.status}" — nur "commited" erlaubt'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            # Bewirtschaftungskonto als einziges Zielkonto
            hauptkonto = objekt.bankkonten.filter(konto_typ='bewirtschaftung', aktiv=True).first()
            if not hauptkonto:
                return Response(
                    {'error': 'Kein aktives Bewirtschaftungs-Bankkonto am Objekt hinterlegt'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            periode_str = faelligkeitsdatum.strftime('%m/%Y')

            # Gruppierung nach EV: alle OPOS einer Person → ein Einzug
            ev_map: dict = {}
            offene_sollstellungen = list(hg_lauf.sollstellungen.filter(
                status_cached__in=('offen', 'teilbezahlt'), storniert_am__isnull=True
            ).select_related(
                'eigentumsverhaeltnis__person',
                'eigentumsverhaeltnis__einheit', 'objekt',
            ).prefetch_related('splits__bankkonto_ziel'))
            mandate = mandate_fuer_evs(
                [ss.eigentumsverhaeltnis for ss in offene_sollstellungen]
            )
            for ss in offene_sollstellungen:
                person = ss.eigentumsverhaeltnis.person
                mandat = mandate.get(ss.eigentumsverhaeltnis_id)
                if not mandat:
                    ohne_mandat.append({'sollstellung_id': str(ss.id), 'grund': 'Kein aktives SEPA-Mandat'})
                    continue

                ev_id = str(ss.eigentumsverhaeltnis_id)
                if ev_id not in ev_map:
                    try:
                        _pk = ss.eigentumsverhaeltnis.personenkonto
                        pk_id, pk_nummer = str(_pk.id), _pk.kontonummer
                    except Exception:
                        pk_id, pk_nummer = None, ''
                    ev_map[ev_id] = {
                        'betrag':           0.0,
                        'sollstellung_ids': [],
                        'primary_opos_nr':  ss.opos_nr,
                        'schuldner_name':   person.name,
                        'schuldner_iban':   mandat.iban,
                        'schuldner_bic':    mandat.bic or 'NOTPROVIDED',
                        'mandatsreferenz':  mandat.mandatsreferenz,
                        'mandat_datum':     str(mandat.unterzeichnet_am),
                        'personenkonto_id': pk_id,
                        'pk_nummer':        pk_nummer,
                        'einheit_nr':       ss.eigentumsverhaeltnis.einheit.einheit_nr,
                    }

                if ss.sollstellungs_typ == 'hausgeld':
                    betrag = float(sum(
                        s.betrag for s in ss.splits.all() if s.bankkonto_ziel is not None
                    ))
                else:
                    betrag = float(ss.soll_betrag)

                ev_map[ev_id]['betrag'] += betrag
                ev_map[ev_id]['sollstellung_ids'].append(str(ss.id))

            for ev_id, data in ev_map.items():
                if data['betrag'] <= 0:
                    continue
                # Verwendungszweck: „Hausgeld 01/2025 - Wohnung 1 - 0007".
                # Die Personenkontonummer statt der Objekt-Kurzbezeichnung —
                # sie identifiziert den Zahler eindeutig und steht so auch im
                # Kontoauszug der Jahresabrechnung. Fehlt das Personenkonto,
                # entfällt der dritte Teil, statt leer zu enden.
                vz_teile = [f"Hausgeld {periode_str}", data['einheit_nr']]
                if data['pk_nummer']:
                    vz_teile.append(data['pk_nummer'])
                positionen.append({
                    'sollstellung_ids':   data['sollstellung_ids'],
                    'sollstellung_id':    data['sollstellung_ids'][0],
                    'end_to_end_id':      data['primary_opos_nr'],
                    'betrag':             data['betrag'],
                    'schuldner_name':     data['schuldner_name'],
                    'schuldner_iban':     data['schuldner_iban'],
                    'schuldner_bic':      data['schuldner_bic'],
                    'mandatsreferenz':    data['mandatsreferenz'],
                    'mandat_datum':       data['mandat_datum'],
                    'verwendungszweck':   ' - '.join(vz_teile),
                    'faelligkeitsdatum':  str(faelligkeitsdatum),
                    'seq_typ':            'RCUR',
                    'kreditorkonto_iban': hauptkonto.iban,
                    'kreditorkonto_bic':  hauptkonto.bic or 'NOTPROVIDED',
                    'personenkonto_id':   data['personenkonto_id'],
                })

        if not positionen:
            return Response(
                {
                    'error': 'Keine Lastschrift-Positionen — alle Eigentümer ohne SEPA-Mandat?' if ohne_mandat else 'Keine Sollstellungen vorhanden',
                    'ohne_mandat': ohne_mandat,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        gesamt = sum(Decimal(str(p['betrag'])) for p in positionen)

        lauf = LastschriftLauf.objects.create(
            objekt=objekt,
            hausgeld_sollstellungslauf=hg_lauf,
            bezeichnung=bezeichnung or f"Lastschrift {faelligkeitsdatum.strftime('%m/%Y')}",
            faelligkeitsdatum=faelligkeitsdatum,
            erstellt_von=request.user,
            anzahl_positionen=len(positionen),
            gesamt_summe=gesamt,
            positionen=positionen,
            ohne_mandat=ohne_mandat,
        )

        return Response(
            LastschriftLaufSerializer(lauf, context={'request': request}).data,
            status=status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=['get'], url_path='xml')
    def xml(self, request, pk=None):
        """SEPA pain.008 XML herunterladen + beim ersten Abruf Buchungen erstellen."""
        from decimal import Decimal
        from datetime import datetime
        from apps.buchhaltung.services.sepa_lastschrift import erstelle_lastschrift_buchungen

        lauf = self.get_object()
        objekt = lauf.objekt

        if not lauf.positionen:
            return Response({'error': 'Keine Positionen vorhanden'}, status=status.HTTP_400_BAD_REQUEST)

        bankkonto = objekt.bankkonten.filter(aktiv=True, konto_typ='bewirtschaftung').first()
        if not bankkonto:
            return Response({'error': 'Kein Bewirtschaftungs-Bankkonto gefunden'}, status=status.HTTP_400_BAD_REQUEST)

        # Buchungen beim ersten XML-Abruf erstellen (via Service — idempotent)
        if not lauf.buchungen_erstellt:
            try:
                erstelle_lastschrift_buchungen(lauf, request.user)
            except ValueError as exc:
                return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
            lauf.refresh_from_db()  # positionen + status neu laden

        # SEPA XML generieren
        glaeubiger = {
            'name': bankkonto.kontoinhaber or objekt.bezeichnung,
            'iban': bankkonto.iban,
            'bic': bankkonto.bic,
            'glaeubiger_id': objekt.glaeubiger_id,
        }

        lastschriften = []
        for p in lauf.positionen:
            entry = {
                'betrag': Decimal(str(p['betrag'])),
                'schuldner_name': p['schuldner_name'],
                'schuldner_iban': p['schuldner_iban'],
                'schuldner_bic': p.get('schuldner_bic', 'NOTPROVIDED'),
                'mandatsreferenz': p['mandatsreferenz'],
                'mandat_datum': datetime.strptime(p['mandat_datum'], '%Y-%m-%d').date(),
                'verwendungszweck': p.get('verwendungszweck', ''),
                'faelligkeitsdatum': lauf.faelligkeitsdatum,
                'seq_typ': p.get('seq_typ', 'RCUR'),
            }
            if p.get('end_to_end_id'):
                entry['end_to_end_id'] = p['end_to_end_id']
            if p.get('kreditorkonto_iban'):
                entry['kreditorkonto_iban'] = p['kreditorkonto_iban']
                entry['kreditorkonto_bic'] = p.get('kreditorkonto_bic', 'NOTPROVIDED')
            lastschriften.append(entry)

        xml_bytes = exportiere_lastschrift(lastschriften, glaeubiger)
        dateiname = f"lastschrift_{lauf.faelligkeitsdatum.strftime('%Y%m%d')}_{objekt.objektnummer}.xml"
        response = HttpResponse(xml_bytes, content_type='application/xml')
        response['Content-Disposition'] = f'attachment; filename="{dateiname}"'
        return response


# ---------------------------------------------------------------------------
# Wirtschaftsjahr — Liste, Detail, Folgejahr-Eröffnung
# ---------------------------------------------------------------------------

class WirtschaftsjahrViewSet(viewsets.ReadOnlyModelViewSet):
    """Wirtschaftsjahre — read-only Basis; Folgejahr via dedizierte Actions."""
    serializer_class   = WirtschaftsjahrSerializer
    permission_classes = [IsAuthenticated]
    filter_backends    = [filters.OrderingFilter]
    ordering           = ['objekt__bezeichnung', 'jahr']

    def get_queryset(self):
        qs = Wirtschaftsjahr.objects.select_related('objekt', 'vorjahr')
        p  = self.request.query_params
        if p.get('objekt'):
            qs = qs.filter(objekt_id=p['objekt'])
        if p.get('status'):
            qs = qs.filter(status=p['status'])
        return qs

    @action(detail=False, methods=['post'], url_path='folgejahr/preview')
    def folgejahr_preview(self, request):
        """Vorschau: prüft je Objekt, ob Folgejahr angelegt werden kann."""
        from .services.wirtschaftsjahr import folgejahr_preview
        objekt_ids = request.data.get('objekt_ids', [])
        if not objekt_ids:
            return Response({'error': 'objekt_ids erforderlich'}, status=status.HTTP_400_BAD_REQUEST)
        ergebnisse = folgejahr_preview(objekt_ids)
        return Response({'ergebnisse': ergebnisse})

    @action(detail=False, methods=['post'], url_path='folgejahr/commit')
    def folgejahr_commit(self, request):
        """Folgejahr für mehrere Objekte atomisch anlegen."""
        from .services.wirtschaftsjahr import folgejahr_eroeffnen_batch
        objekt_ids = request.data.get('objekt_ids', [])
        if not objekt_ids:
            return Response({'error': 'objekt_ids erforderlich'}, status=status.HTTP_400_BAD_REQUEST)
        ergebnisse = folgejahr_eroeffnen_batch(objekt_ids, request.user)
        return Response({'ergebnisse': ergebnisse})


# ---------------------------------------------------------------------------
# Hausgeld-Nebenbuch ViewSets
# ---------------------------------------------------------------------------

class HausgeldSollstellungslaufViewSet(viewsets.ModelViewSet):
    """Hausgeld-Massenlauf: Vorschau, Commit, Storno."""
    serializer_class   = HausgeldSollstellungslaufSerializer
    permission_classes = [IsAuthenticated]
    http_method_names  = ['get', 'post', 'head', 'options']

    def get_queryset(self):
        qs = HausgeldSollstellungslauf.objects.select_related('objekt', 'erstellt_von')
        if objekt_id := self.request.query_params.get('objekt'):
            qs = qs.filter(objekt_id=objekt_id)
        if typ := self.request.query_params.get('typ'):
            qs = qs.filter(typ=typ)
        return qs.order_by('-periode')

    def perform_create(self, serializer):
        serializer.save(erstellt_von=self.request.user)

    def _parse_periode(self, periode_str):
        """Akzeptiert 'YYYY-MM' oder 'YYYY-MM-DD', gibt date(year, month, 1) zurück."""
        from datetime import datetime
        if not periode_str:
            raise ValueError("periode fehlt")
        if len(periode_str) == 7:
            periode_str = periode_str + '-01'
        return datetime.strptime(periode_str, '%Y-%m-%d').date()

    @action(detail=False, methods=['post'], url_path='simulieren')
    def simulieren(self, request):
        """Vorschau ohne DB-Commit."""
        from .services.sollstellungslauf_service import simuliere_hausgeld_monat
        from apps.objekte.models import Objekt, Wirtschaftsjahr
        from django.core.exceptions import ValidationError as DjVE
        try:
            objekt  = Objekt.objects.get(pk=request.data.get('objekt_id'))
            periode = self._parse_periode(request.data.get('periode'))
        except (Objekt.DoesNotExist, ValueError) as e:
            return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        wj = None
        if wj_id := request.data.get('wirtschaftsjahr_id'):
            try:
                wj = Wirtschaftsjahr.objects.get(pk=wj_id, objekt=objekt)
            except Wirtschaftsjahr.DoesNotExist:
                return Response({'error': 'Wirtschaftsjahr nicht gefunden'}, status=status.HTTP_400_BAD_REQUEST)
        vorschau = simuliere_hausgeld_monat(objekt, periode)
        if wj:
            vorschau['wirtschaftsjahr_id'] = str(wj.pk)
            vorschau['wirtschaftsjahr_jahr'] = wj.jahr
        return Response(vorschau)

    @action(detail=False, methods=['post'], url_path='erstellen')
    def erstellen(self, request):
        """Lauf-Datensatz mit Status 'vorschau' anlegen."""
        from .services.sollstellungslauf_service import erstelle_lauf_aus_vorschau
        from apps.objekte.models import Objekt, Wirtschaftsjahr
        from django.core.exceptions import ValidationError as DjVE
        try:
            objekt  = Objekt.objects.get(pk=request.data.get('objekt_id'))
            periode = self._parse_periode(request.data.get('periode'))
        except (Objekt.DoesNotExist, ValueError) as e:
            return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        wj = None
        if wj_id := request.data.get('wirtschaftsjahr_id'):
            try:
                wj = Wirtschaftsjahr.objects.get(pk=wj_id, objekt=objekt)
            except Wirtschaftsjahr.DoesNotExist:
                return Response({'error': 'Wirtschaftsjahr nicht gefunden'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            lauf = erstelle_lauf_aus_vorschau(objekt, periode, request.user, wirtschaftsjahr=wj)
        except DjVE as e:
            return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(HausgeldSollstellungslaufSerializer(lauf).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'], url_path='freigeben')
    def freigeben(self, request, pk=None):
        """vorschau → freigegeben (Vier-Augen)."""
        from .services.sollstellungslauf_service import freigeben_lauf
        from django.core.exceptions import ValidationError as DjVE
        lauf = self.get_object()
        try:
            lauf = freigeben_lauf(lauf, request.user)
        except DjVE as e:
            return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(HausgeldSollstellungslaufSerializer(lauf).data)

    @action(detail=True, methods=['post'], url_path='commiten')
    def commiten(self, request, pk=None):
        """freigegeben → commited — erzeugt alle Sollstellungen."""
        from .services.sollstellungslauf_service import commiten_lauf
        from django.core.exceptions import ValidationError as DjVE
        lauf = self.get_object()
        try:
            lauf = commiten_lauf(lauf, request.user)
        except DjVE as e:
            return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(HausgeldSollstellungslaufSerializer(lauf).data)

    @action(detail=False, methods=['post'], url_path='hausgeld-lauf-starten')
    def hausgeld_lauf_starten(self, request):
        """Legacy-Direktcommit (rückwärtskompatibel, wird in Phase D entfernt)."""
        from .services.sollstellungslauf_service import run_hausgeld_monat
        from apps.objekte.models import Objekt
        from django.core.exceptions import ValidationError as DjVE

        objekt_id = request.data.get('objekt')
        periode_str = request.data.get('periode')
        if not objekt_id or not periode_str:
            return Response({'error': 'objekt und periode erforderlich'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            objekt  = Objekt.objects.get(pk=objekt_id)
            periode = self._parse_periode(periode_str)
        except (Objekt.DoesNotExist, ValueError) as e:
            return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        try:
            lauf = run_hausgeld_monat(objekt, periode, request.user)
        except DjVE as e:
            return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(HausgeldSollstellungslaufSerializer(lauf).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'], url_path='stornieren')
    def stornieren(self, request, pk=None):
        from .services.sollstellungslauf_service import storniere_lauf
        from django.core.exceptions import ValidationError as DjVE
        lauf  = self.get_object()
        grund = request.data.get('grund', '')
        try:
            storniere_lauf(lauf, grund, request.user)
        except DjVE as e:
            return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(HausgeldSollstellungslaufSerializer(lauf).data)


class HausgeldSollstellungViewSet(viewsets.ReadOnlyModelViewSet):
    """Lese-Zugriff + Storno für einzelne Hausgeld-Sollstellungen."""
    permission_classes = [IsAuthenticated]

    def get_serializer_class(self):
        if self.action == 'retrieve':
            return HausgeldSollstellungSerializer
        return HausgeldSollstellungListSerializer

    def get_queryset(self):
        qs = HausgeldSollstellung.objects.select_related(
            'objekt', 'eigentumsverhaeltnis__person',
            'eigentumsverhaeltnis__einheit', 'eigentumsverhaeltnis__personenkonto',
            'ba', 'sollstellungslauf',
        ).prefetch_related('splits__ba', 'splits__bankkonto_ziel')
        p = self.request.query_params
        if objekt_id := p.get('objekt'):
            qs = qs.filter(objekt_id=objekt_id)
        if ev_id := p.get('eigentumsverhaeltnis'):
            qs = qs.filter(eigentumsverhaeltnis_id=ev_id)
        if pk_id := p.get('personenkonto'):
            qs = qs.filter(eigentumsverhaeltnis__personenkonto_id=pk_id)
        if s := p.get('status'):
            qs = qs.filter(status_cached=s)
        if typ := p.get('typ'):
            qs = qs.filter(sollstellungs_typ=typ)
        if lauf_id := p.get('lauf'):
            qs = qs.filter(sollstellungslauf_id=lauf_id)
        return qs.order_by('-periode')

    @action(detail=True, methods=['post'], url_path='stornieren')
    def stornieren(self, request, pk=None):
        from .services.sollstellung_service import storniere_sollstellung
        from django.core.exceptions import ValidationError as DjVE
        ss    = self.get_object()
        grund = request.data.get('grund', '')
        try:
            storniere_sollstellung(ss, grund, request.user)
        except DjVE as e:
            return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(HausgeldSollstellungSerializer(ss).data)

    @action(detail=False, methods=['get'], url_path='verfuegbare-forderungsarten')
    def verfuegbare_forderungsarten(self, request):
        """Im Objekt auflösbare 9xx-Forderungsarten (Befüllung des Split-Editors).

        ?objekt=<id> (Pflicht), ?periode=YYYY-MM-DD (optional, steuert das WJ).
        """
        from apps.objekte.models import Objekt
        from .services.sollstellung_service import _erloeskonto_fuer_ba
        objekt_id = request.query_params.get('objekt')
        if not objekt_id:
            return Response({'error': 'Query-Parameter objekt fehlt.'}, status=status.HTTP_400_BAD_REQUEST)
        objekt = Objekt.objects.filter(pk=objekt_id).first()
        if objekt is None:
            return Response({'error': 'Objekt nicht gefunden.'}, status=status.HTTP_400_BAD_REQUEST)
        periode = request.query_params.get('periode')
        jahr = None
        if periode:
            try:
                jahr = int(str(periode)[:4])
            except ValueError:
                jahr = None
        # Forderungsarten der 9xx-Reihe: 3-stellige Nummer + im Objekt auflösbares
        # Erlöskonto. Bewusst NICHT nach system_buchungsart gefiltert — dieses Flag
        # ist im Realdatenbestand nicht zuverlässig gesetzt.
        result = []
        for ba in Buchungsart.objects.filter(
            nr__startswith='9', aktiv=True,
        ).order_by('nr'):
            if len(ba.nr) != 3:
                continue
            erloeskonto = _erloeskonto_fuer_ba(ba, objekt, jahr=jahr)
            if erloeskonto is None:
                continue
            result.append({
                'ba_nr':               ba.nr,
                'kuerzel':             ba.kuerzel,
                'bezeichnung':         ba.bezeichnung,
                'erloeskonto':         erloeskonto.kontonummer,
                'ruecklagen_relevant': ba.ruecklagen_relevant,
            })
        return Response(result)

    @action(detail=False, methods=['post'], url_path='manuell-anlegen')
    def manuell_anlegen(self, request):
        """Manuelle Sollstellung für ein Personenkonto anlegen (Phase 3)."""
        from django.core.exceptions import ValidationError as DjVE
        from apps.personen.models import EigentumsVerhaeltnis
        from .services.sollstellung_service import lege_manuelle_sollstellung_an

        ser = ManuelleSollstellungCreateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        v = ser.validated_data

        ev = (
            EigentumsVerhaeltnis.objects
            .select_related('einheit__objekt')
            .filter(pk=v['ev_id']).first()
        )
        if ev is None:
            return Response(
                {'error': 'Personenkonto (EigentumsVerhaeltnis) nicht gefunden.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        betraege_je_ba = {}
        for s in v['splits']:
            ba = Buchungsart.objects.filter(nr=s['ba_nr']).first()
            if ba is None:
                return Response(
                    {'error': f"Buchungsart {s['ba_nr']} nicht gefunden."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            betraege_je_ba[ba] = s['betrag']

        try:
            ss = lege_manuelle_sollstellung_an(
                ev,
                periode=v['periode'],
                faellig_am=v['faellig_am'],
                betraege_je_ba=betraege_je_ba,
                richtung=v['richtung'],
                grund=v.get('grund', ''),
                user=request.user,
            )
        except DjVE as e:
            msg = '; '.join(e.messages) if hasattr(e, 'messages') else str(e)
            return Response({'error': msg}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            HausgeldSollstellungSerializer(ss).data,
            status=status.HTTP_201_CREATED,
        )


# ---------------------------------------------------------------------------
# Miet-Sollstellung (ZH/SEV, Stufe 3d) — duenne REST-Schicht ueber den Services
# ---------------------------------------------------------------------------

def _miet_periode(wert):
    """'YYYY-MM' oder 'YYYY-MM-DD' -> Monatserster. Ungueltig/fehlend: DRF-ValidationError (400)."""
    from datetime import datetime
    from rest_framework.exceptions import ValidationError as DRFValidationError
    if not isinstance(wert, str) or not wert.strip():
        raise DRFValidationError({'error': 'periode fehlt (Format YYYY-MM oder YYYY-MM-DD).'})
    text = wert.strip()
    for fmt in ('%Y-%m', '%Y-%m-%d'):
        try:
            tag = datetime.strptime(text, fmt).date()
        except ValueError:
            continue
        return tag.replace(day=1)
    raise DRFValidationError({'error': f'Ungültige Periode „{wert}“ (Format YYYY-MM oder YYYY-MM-DD).'})


def _miet_uuid(wert, name):
    import uuid
    from rest_framework.exceptions import ValidationError as DRFValidationError
    try:
        return uuid.UUID(str(wert))
    except (ValueError, AttributeError, TypeError):
        raise DRFValidationError({'error': f'{name}: ungültige ID.'})


def _miet_objekt(data):
    """Objekt aus dem Request-Body ('objekt' oder 'objekt_id'); fehlt/unbekannt: 400."""
    from rest_framework.exceptions import ValidationError as DRFValidationError
    from apps.objekte.models import Objekt
    roh = data.get('objekt') or data.get('objekt_id')
    if not roh:
        raise DRFValidationError({'error': 'objekt erforderlich.'})
    objekt = Objekt.objects.filter(pk=_miet_uuid(roh, 'objekt')).first()
    if objekt is None:
        raise DRFValidationError({'error': 'Objekt nicht gefunden.'})
    return objekt


def _miet_heute():
    """Heutiges Datum ueber den Miet-Service (dort zentral fuer Tests verschiebbar)."""
    from .services.miet_sollstellung_service import _heute
    return _heute()


def _miet_datum(wert, name, default=None):
    """'YYYY-MM-DD' -> date. Leer: ``default`` (sonst 400). Ungueltig: DRF-ValidationError (400)."""
    from datetime import datetime
    from rest_framework.exceptions import ValidationError as DRFValidationError
    if wert is None or (isinstance(wert, str) and not wert.strip()):
        if default is not None:
            return default
        raise DRFValidationError({'error': f'{name} fehlt (Format YYYY-MM-DD).'})
    try:
        return datetime.strptime(str(wert).strip(), '%Y-%m-%d').date()
    except ValueError:
        raise DRFValidationError({'error': f'{name}: ungültiges Datum „{wert}“ (Format YYYY-MM-DD).'})


def _miet_grund(data, zweck='das Storno'):
    """Storno-/Rueckbuchungs-Begruendung (Pflicht, nicht leer)."""
    from rest_framework.exceptions import ValidationError as DRFValidationError
    grund = data.get('grund')
    grund = grund.strip() if isinstance(grund, str) else ''
    if not grund:
        raise DRFValidationError({'error': f'Für {zweck} ist eine Begründung (grund) erforderlich.'})
    return grund


def _dezimal_als_text(wert):
    """Decimal -> String (wie die Serializer-Felder), rekursiv; der DRF-Encoder wuerde Floats liefern."""
    from decimal import Decimal
    if isinstance(wert, Decimal):
        return str(wert)
    if isinstance(wert, dict):
        return {k: _dezimal_als_text(v) for k, v in wert.items()}
    if isinstance(wert, (list, tuple)):
        return [_dezimal_als_text(v) for v in wert]
    return wert


def _miet_fehlertext(exc):
    return '\n'.join(exc.messages)


_MIET_SS_STATUS = ('offen', 'teilbezahlt', 'ausgeglichen', 'ueberzahlt', 'storniert')


def _miet_ss_status_filter(qs, status_wert):
    """Filtert nach dem abgeleiteten Status (siehe MietSollstellung.status), nicht nach status_cached."""
    from django.db.models import F
    from rest_framework.exceptions import ValidationError as DRFValidationError
    if status_wert not in _MIET_SS_STATUS:
        raise DRFValidationError({'error': f'status muss einer von {", ".join(_MIET_SS_STATUS)} sein.'})
    if status_wert == 'storniert':
        return qs.filter(storniert_am__isnull=False)
    aktiv = qs.filter(storniert_am__isnull=True)
    if status_wert == 'offen':
        return aktiv.filter(ist_betrag=0)
    if status_wert == 'ausgeglichen':
        return aktiv.filter(ist_betrag=F('summe_brutto')).exclude(ist_betrag=0)
    if status_wert == 'teilbezahlt':
        return aktiv.filter(ist_betrag__gt=0, ist_betrag__lt=F('summe_brutto'))
    return aktiv.filter(ist_betrag__gt=F('summe_brutto'))


class MietSollstellungslaufViewSet(viewsets.ReadOnlyModelViewSet):
    """Miet-Sollstellungslauf (ZH/SEV): Liste/Detail, Vorschau, Ausfuehrung, Storno."""
    serializer_class   = MietSollstellungslaufSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        from rest_framework.exceptions import ValidationError as DRFValidationError
        qs = MietSollstellungslauf.objects.select_related('objekt', 'erstellt_von', 'storniert_von')
        p = self.request.query_params
        if objekt_id := p.get('objekt'):
            qs = qs.filter(objekt_id=_miet_uuid(objekt_id, 'objekt'))
        if periode := p.get('periode'):
            qs = qs.filter(periode=_miet_periode(periode))
        if s := p.get('status'):
            if s not in dict(MietSollstellungslauf.STATUS_CHOICES):
                raise DRFValidationError({'error': 'status muss commited oder storniert sein.'})
            qs = qs.filter(status=s)
        return qs.order_by('-periode', '-erstellt_am')

    @action(detail=False, methods=['post'], url_path='simulieren')
    def simulieren(self, request):
        """Vorschau ohne Schreiben. Body: {objekt, periode}. Antwort: Dict des Services."""
        from django.core.exceptions import ValidationError as DjVE
        from .services.miet_sollstellungslauf_service import simuliere
        objekt = _miet_objekt(request.data)
        periode = _miet_periode(request.data.get('periode'))
        try:
            return Response(_dezimal_als_text(simuliere(objekt, periode)))
        except DjVE as e:
            return Response({'error': _miet_fehlertext(e)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=False, methods=['post'], url_path='ausfuehren')
    def ausfuehren(self, request):
        """Lauf ausfuehren. Body: {objekt, periode}. 200 auch bei Teilfehlern (Fehler in der Antwort)."""
        from django.core.exceptions import ValidationError as DjVE
        from .services.miet_sollstellungslauf_service import fuehre_aus
        objekt = _miet_objekt(request.data)
        periode = _miet_periode(request.data.get('periode'))
        try:
            ergebnis = fuehre_aus(objekt, periode, request.user)
        except DjVE as e:
            return Response({'error': _miet_fehlertext(e)}, status=status.HTTP_400_BAD_REQUEST)
        lauf = ergebnis['lauf']
        return Response({
            'lauf': MietSollstellungslaufSerializer(lauf).data if lauf is not None else None,
            'erzeugt': len(ergebnis['erzeugt']),
            'fehler': ergebnis['fehler'],
            'hinweise': ergebnis['hinweise'],
        })

    @action(detail=True, methods=['post'], url_path='stornieren')
    def stornieren(self, request, pk=None):
        """Lauf samt Sollstellungen stornieren. Body: {grund} (Pflicht)."""
        from django.core.exceptions import ValidationError as DjVE
        from .services.miet_sollstellungslauf_service import storniere_lauf
        lauf = self.get_object()
        grund = _miet_grund(request.data)
        try:
            storniere_lauf(lauf, request.user, grund)
        except DjVE as e:
            return Response({'error': _miet_fehlertext(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(MietSollstellungslaufSerializer(self.get_queryset().get(pk=lauf.pk)).data)


class MietSollstellungViewSet(viewsets.ReadOnlyModelViewSet):
    """Lese-Zugriff + Storno fuer einzelne Miet-Sollstellungen."""
    serializer_class   = MietSollstellungSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = MietSollstellung.objects.select_related(
            'mietvertrag__einheit', 'mietvertrag__mieter', 'storniert_von',
        ).prefetch_related('positionen__ba', 'positionen__erloeskonto')
        p = self.request.query_params
        if v := p.get('objekt'):
            qs = qs.filter(objekt_id=_miet_uuid(v, 'objekt'))
        if v := p.get('mietvertrag'):
            qs = qs.filter(mietvertrag_id=_miet_uuid(v, 'mietvertrag'))
        if v := p.get('personenkonto'):
            qs = qs.filter(personenkonto_id=_miet_uuid(v, 'personenkonto'))
        if v := p.get('lauf'):
            qs = qs.filter(lauf_id=_miet_uuid(v, 'lauf'))
        if v := p.get('periode'):
            qs = qs.filter(periode=_miet_periode(v))
        if v := p.get('status'):
            qs = _miet_ss_status_filter(qs, v)
        return qs.order_by('-periode', 'mietvertrag__vertragsnummer')

    @action(detail=True, methods=['post'], url_path='stornieren')
    def stornieren(self, request, pk=None):
        """Sollstellung stornieren. Body: {grund} (Pflicht)."""
        from django.core.exceptions import ValidationError as DjVE
        from .services.miet_sollstellung_service import storniere_miet_sollstellung
        ss = self.get_object()
        grund = _miet_grund(request.data)
        try:
            storniere_miet_sollstellung(ss, request.user, grund)
        except DjVE as e:
            return Response({'error': _miet_fehlertext(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(MietSollstellungSerializer(self.get_queryset().get(pk=ss.pk)).data)

    def _offene_posten_ergebnis(self, request):
        from .services.miet_op_service import offene_posten_miete
        p = request.query_params
        objekt = _miet_objekt({'objekt': p.get('objekt')})
        stichtag = _miet_datum(p.get('stichtag'), 'stichtag', default=_miet_heute())
        flag = (p.get('nur_ueberfaellig') or '').strip().lower()
        if flag not in ('', 'true', 'false', '1', '0'):
            from rest_framework.exceptions import ValidationError as DRFValidationError
            raise DRFValidationError({'error': 'nur_ueberfaellig muss true oder false sein.'})
        nur_ueberfaellig = flag in ('true', '1')
        return objekt, stichtag, nur_ueberfaellig, offene_posten_miete(objekt, stichtag, nur_ueberfaellig)

    @action(detail=False, methods=['get'], url_path='offene-posten')
    def offene_posten(self, request):
        """Mieter-OP-Liste. Query: objekt (Pflicht), stichtag (Default heute), nur_ueberfaellig."""
        objekt, stichtag, nur_ueberfaellig, ergebnis = self._offene_posten_ergebnis(request)
        return Response(_dezimal_als_text({
            'objekt_id': objekt.id, 'stichtag': stichtag, 'nur_ueberfaellig': nur_ueberfaellig, **ergebnis,
        }))

    @action(detail=False, methods=['get'], url_path='offene-posten-export')
    def offene_posten_export(self, request):
        """CSV der Mieter-OP-Liste (Semikolon, UTF-8 mit BOM, Betraege mit Komma). Query wie offene-posten."""
        from .services.miet_op_service import offene_posten_csv
        _objekt, stichtag, _nur, ergebnis = self._offene_posten_ergebnis(request)
        response = HttpResponse(
            offene_posten_csv(ergebnis).encode('utf-8-sig'),
            content_type='text/csv; charset=utf-8-sig',
        )
        response['Content-Disposition'] = f'attachment; filename="mieter-offene-posten-{stichtag:%Y-%m-%d}.csv"'
        return response


class MietSaldovortragViewSet(viewsets.ReadOnlyModelViewSet):
    """Saldovortraege der Mieter (ZH/SEV, Stufe 4f-4a): Liste mit Abstimmung, Vorschau, Anlage.

    Storno ueber den vorhandenen Endpunkt ``miet-sollstellungen/<id>/stornieren/`` (Grund Pflicht).
    Steuerfreie Vertraege immer; steuerpflichtige Vertraege (Stufe 4f-5a) nur bei eingeschaltetem Schalter
    ``MIET_SALDOVORTRAG_UST_AKTIV`` (Listenfeld ``ust_vortrag_aktiv``). Kein Guthaben-Vortrag, kein CSV-Import.
    """
    serializer_class   = MietSollstellungSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = MietSollstellung.objects.filter(typ='saldovortrag').select_related(
            'mietvertrag__einheit', 'mietvertrag__mieter', 'storniert_von',
        ).prefetch_related('positionen__ba', 'positionen__erloeskonto')
        p = self.request.query_params
        if v := p.get('objekt'):
            qs = qs.filter(objekt_id=_miet_uuid(v, 'objekt'))
        if v := p.get('mietvertrag'):
            qs = qs.filter(mietvertrag_id=_miet_uuid(v, 'mietvertrag'))
        if v := p.get('status'):
            qs = _miet_ss_status_filter(qs, v)
        return qs.order_by('mietvertrag__vertragsnummer', '-periode')

    def list(self, request, *args, **kwargs):
        """Liste (unpaginiert) + Abstimmung der aktiven Vortraege. Query: objekt, mietvertrag, status."""
        from apps.objekte.models import Objekt
        from .services.miet_saldovortrag_service import abstimmung_miet_saldovortraege, ust_vortrag_aktiv
        objekt = None
        if v := request.query_params.get('objekt'):
            objekt = Objekt.objects.filter(pk=_miet_uuid(v, 'objekt')).first()
            if objekt is None:
                return Response({'error': 'Objekt nicht gefunden.'}, status=status.HTTP_400_BAD_REQUEST)
        return Response({
            'abstimmung': _dezimal_als_text(abstimmung_miet_saldovortraege(objekt)),
            'saldovortraege': self.get_serializer(self.get_queryset(), many=True).data,
            'ust_vortrag_aktiv': ust_vortrag_aktiv(),
        })

    def _eingabe(self, request):
        """Validierte Eingabe -> (Mietvertrag, Stichtag, Betrag Miete, Betrag NK, Referenz, Text, USt-Angaben)."""
        from rest_framework.exceptions import ValidationError as DRFValidationError
        from apps.personen.models import Mietvertrag
        from .serializers import MietSaldovortragEingabeSerializer
        eingabe = MietSaldovortragEingabeSerializer(data=request.data)
        eingabe.is_valid(raise_exception=True)
        d = eingabe.validated_data
        mv = Mietvertrag.objects.select_related('einheit__objekt', 'mieter').filter(pk=d['mietvertrag']).first()
        if mv is None:
            raise DRFValidationError({'error': 'Mietvertrag nicht gefunden.'})
        ust = {
            'ust_satz': d['ust_satz'], 'ust_miete': d['ust_miete'], 'ust_nk': d['ust_nk'],
            'bestaetigung_ust': d['bestaetigung_ust'], 'bestaetigung_behandlung': d['bestaetigung_behandlung'],
        }
        return mv, d['stichtag'], d['betrag_miete'], d['betrag_nk'], d['referenz'], d['text'], ust

    @action(detail=False, methods=['post'], url_path='vorschau')
    def vorschau(self, request):
        """Vorschau ohne Schreiben. Body: {mietvertrag, stichtag, betrag_miete, betrag_nk?, text?, ust_satz?, ust_miete?, ust_nk?}."""
        from django.core.exceptions import ValidationError as DjVE
        from .services.miet_saldovortrag_service import plane_miet_saldovortrag
        mv, stichtag, miete, nk, _referenz, text, ust = self._eingabe(request)
        try:
            plan = plane_miet_saldovortrag(
                mv, stichtag, miete, nk, ust_satz=ust['ust_satz'], ust_miete=ust['ust_miete'], ust_nk=ust['ust_nk'],
            )
        except DjVE as e:
            return Response({'error': _miet_fehlertext(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(_dezimal_als_text(plan.als_dict(text)))

    def create(self, request, *args, **kwargs):
        """Saldovortrag anlegen (201). Body: {mietvertrag, stichtag, betrag_miete, betrag_nk?, referenz?, text?,
        ust_satz?, ust_miete?, ust_nk?, bestaetigung_ust? + bestaetigung_behandlung? (beide Pflicht bei steuerpflichtigem Vertrag)}."""
        from django.core.exceptions import ValidationError as DjVE
        from .services.miet_saldovortrag_service import lege_miet_saldovortrag_an
        mv, stichtag, miete, nk, referenz, text, ust = self._eingabe(request)
        try:
            ss = lege_miet_saldovortrag_an(
                mv, stichtag, miete, nk, request.user, referenz=referenz, text=text, **ust,
            )
        except DjVE as e:
            return Response({'error': _miet_fehlertext(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            MietSollstellungSerializer(self.get_queryset().get(pk=ss.pk)).data, status=status.HTTP_201_CREATED,
        )


_MIET_ZAHLUNG_STATUS = ('aktiv', 'storniert', 'zurueckgegeben')


class MietZahlungViewSet(viewsets.ReadOnlyModelViewSet):
    """Mietzahlungen (ZH/SEV): Liste/Detail, Storno, Zuordnung aufheben, Guthaben verrechnen, Guthaben-Uebersicht."""
    serializer_class   = MietZahlungSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        from rest_framework.exceptions import ValidationError as DRFValidationError
        qs = MietZahlungSerializer.mit_relationen(MietZahlung.objects.all())
        p = self.request.query_params
        if v := p.get('objekt'):
            qs = qs.filter(objekt_id=_miet_uuid(v, 'objekt'))
        if v := p.get('personenkonto'):
            qs = qs.filter(personenkonto_id=_miet_uuid(v, 'personenkonto'))
        if v := p.get('mietvertrag'):
            qs = qs.filter(mietvertrag_id=_miet_uuid(v, 'mietvertrag'))
        if v := p.get('status'):
            if v not in _MIET_ZAHLUNG_STATUS:
                raise DRFValidationError({'error': f'status muss einer von {", ".join(_MIET_ZAHLUNG_STATUS)} sein.'})
            qs = qs.filter(status=v)
        if v := p.get('von'):
            qs = qs.filter(zahlungsdatum__gte=_miet_datum(v, 'von'))
        if v := p.get('bis'):
            qs = qs.filter(zahlungsdatum__lte=_miet_datum(v, 'bis'))
        return qs.order_by('-zahlungsdatum', '-erstellt_am')

    def _antwort(self, zahlung):
        return Response(MietZahlungSerializer(self.get_queryset().get(pk=zahlung.pk)).data)

    @action(detail=True, methods=['post'], url_path='stornieren')
    def stornieren(self, request, pk=None):
        """Zahlung vollstaendig stornieren. Body: {grund} (Pflicht)."""
        from django.core.exceptions import ValidationError as DjVE
        from .services.miet_zahlung_service import storniere_miet_zahlung
        zahlung = self.get_object()
        grund = _miet_grund(request.data)
        try:
            storniere_miet_zahlung(zahlung, grund, request.user)
        except DjVE as e:
            return Response({'error': _miet_fehlertext(e)}, status=status.HTTP_400_BAD_REQUEST)
        return self._antwort(zahlung)

    @action(detail=True, methods=['post'], url_path='zuordnung-aufheben')
    def zuordnung_aufheben(self, request, pk=None):
        """Zuordnung aufheben (Betrag wird Guthaben). Body: {grund} (Pflicht)."""
        from django.core.exceptions import ValidationError as DjVE
        from .services.miet_zahlung_service import hebe_zuordnung_auf
        zahlung = self.get_object()
        grund = _miet_grund(request.data)
        try:
            hebe_zuordnung_auf(zahlung, grund, request.user)
        except DjVE as e:
            return Response({'error': _miet_fehlertext(e)}, status=status.HTTP_400_BAD_REQUEST)
        return self._antwort(zahlung)

    @action(detail=True, methods=['post'], url_path='verrechnen')
    def verrechnen(self, request, pk=None):
        """Guthaben verrechnen. Body: {verrechnungsdatum?, sollstellungs_ids?}."""
        from django.core.exceptions import ValidationError as DjVE
        from rest_framework.exceptions import ValidationError as DRFValidationError
        from .services.miet_zahlung_service import verrechne_guthaben
        zahlung = self.get_object()
        datum = request.data.get('verrechnungsdatum') or None
        datum = _miet_datum(datum, 'verrechnungsdatum') if datum else None
        ids = request.data.get('sollstellungs_ids') or None
        if ids is not None and not isinstance(ids, list):
            raise DRFValidationError({'error': 'sollstellungs_ids muss eine Liste sein.'})
        try:
            verrechne_guthaben(zahlung, request.user, verrechnungsdatum=datum, sollstellungs_ids=ids)
        except DjVE as e:
            return Response({'error': _miet_fehlertext(e)}, status=status.HTTP_400_BAD_REQUEST)
        return self._antwort(zahlung)

    @action(detail=True, methods=['post'], url_path='ruecklastschrift')
    def ruecklastschrift(self, request, pk=None):
        """Ruecklastschrift einer Lastschrift-Zahlung buchen. Body: {grund (Pflicht), datum?, bank_sachkonto_id, kontoumsatz_id?}.

        datum (YYYY-MM-DD) Default heute; nur quelle 'lastschrift' + status 'aktiv'. Antwort 200: die MietZahlung
        (status 'zurueckgegeben'); Fehler 400 {"error": Text}.
        """
        from django.core.exceptions import ValidationError as DjVE
        from apps.konten.models import Konto
        from .services.miet_zahlung_service import ruecklastschrift_miet_zahlung
        from rest_framework.exceptions import ValidationError as DRFValidationError
        zahlung = self.get_object()
        grund = _miet_grund(request.data, 'die Rücklastschrift')
        datum = _miet_datum(request.data.get('datum'), 'datum', default=_miet_heute())
        bank_id = request.data.get('bank_sachkonto_id')
        if not bank_id:
            raise DRFValidationError({'error': 'bank_sachkonto_id erforderlich.'})
        bank = Konto.objects.select_related('wirtschaftsjahr').filter(pk=_miet_uuid(bank_id, 'bank_sachkonto_id')).first()
        if bank is None:
            raise DRFValidationError({'error': 'Bank-Sachkonto nicht gefunden.'})
        ku = None
        if ku_id := request.data.get('kontoumsatz_id'):
            ku = Kontoumsatz.objects.filter(pk=_miet_uuid(ku_id, 'kontoumsatz_id')).first()
            if ku is None:
                raise DRFValidationError({'error': 'Kontoumsatz nicht gefunden.'})
        try:
            ruecklastschrift_miet_zahlung(zahlung, request.user, grund, datum, bank, kontoumsatz=ku)
        except DjVE as e:
            return Response({'error': _miet_fehlertext(e)}, status=status.HTTP_400_BAD_REQUEST)
        return self._antwort(zahlung)

    @action(detail=True, methods=['post'], url_path='ruecklastschrift-gebuehr')
    def ruecklastschrift_gebuehr(self, request, pk=None):
        """Bankgebuehr einer Ruecklastschrift an den Mieter weiterbelasten (Nebenforderung).

        Body: {betrag, grund_code (Pflicht), datum? (Default heute), kontoumsatz_id? | beleg_hinweis}.
        Nur bei quelle 'lastschrift' + status 'zurueckgegeben', hoechstens einmal je Zahlung, betrag <= tatsaechlich
        belastete Bankgebuehr (kontoumsatz_id: negativer Bankumsatz; ohne ihn ist beleg_hinweis Pflicht), kein Aufschlag.
        Nur zulaessig, wenn der Mieter die Rueckgabe zu vertreten hat (nicht bei Vermieterfehler wie falschem Betrag,
        fehlendem Mandat oder Einzug vor Faelligkeit/Vorankuendigung). grund_code: keine_deckung | widerspruch_unberechtigt
        | konto_erloschen | sonstiges_vom_mieter_zu_vertreten. Antwort 201: die neue Miet-Sollstellung (typ
        'ruecklastschriftgebuehr'); Fehler 400 {"error": Text}.
        """
        from decimal import Decimal, InvalidOperation
        from django.core.exceptions import ValidationError as DjVE
        from rest_framework.exceptions import ValidationError as DRFValidationError
        from .services.miet_zahlung_service import belaste_ruecklastschriftgebuehr
        zahlung = self.get_object()
        betrag_roh = request.data.get('betrag')
        if betrag_roh is None or str(betrag_roh).strip() == '':
            raise DRFValidationError({'error': 'betrag erforderlich.'})
        try:
            betrag = Decimal(str(betrag_roh).strip())
        except InvalidOperation:
            raise DRFValidationError({'error': 'Ungültiger Betrag.'})
        datum = _miet_datum(request.data.get('datum'), 'datum', default=_miet_heute())
        ku = None
        if ku_id := request.data.get('kontoumsatz_id'):
            ku = Kontoumsatz.objects.filter(pk=_miet_uuid(ku_id, 'kontoumsatz_id')).first()
            if ku is None:
                raise DRFValidationError({'error': 'Kontoumsatz nicht gefunden.'})
        hinweis = request.data.get('beleg_hinweis')
        try:
            ss = belaste_ruecklastschriftgebuehr(
                zahlung, betrag, datum, request.data.get('grund_code') or '', request.user,
                gebuehr_kontoumsatz=ku, beleg_hinweis=hinweis if isinstance(hinweis, str) else '',
            )
        except DjVE as e:
            return Response({'error': _miet_fehlertext(e)}, status=status.HTTP_400_BAD_REQUEST)
        ss = MietSollstellung.objects.select_related(
            'mietvertrag__einheit', 'mietvertrag__mieter', 'storniert_von',
        ).prefetch_related('positionen__ba', 'positionen__erloeskonto').get(pk=ss.pk)
        return Response(MietSollstellungSerializer(ss).data, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=['get'], url_path='guthaben-uebersicht')
    def guthaben_uebersicht(self, request):
        """Guthaben auf USt-pflichtigen Vertraegen. Query: objekt (Pflicht), stichtag (Default heute)."""
        from decimal import Decimal
        from .services.miet_zahlung_service import miet_guthaben_uebersicht
        p = request.query_params
        objekt = _miet_objekt({'objekt': p.get('objekt')})
        stichtag = _miet_datum(p.get('stichtag'), 'stichtag', default=_miet_heute())
        zeilen = [{
            'zahlung_id': g.zahlung_id, 'personenkonto_id': g.personenkonto_id, 'kontonummer': g.kontonummer,
            'mietvertrag_id': g.mietvertrag_id, 'vertragsnummer': g.vertragsnummer, 'mieter_name': g.mieter,
            'zahlungsdatum': g.zahlungsdatum, 'betrag': g.betrag, 'guthaben': g.guthaben,
            'ust_satz': g.ust_satz, 'buchungsmethode': g.buchungsmethode,
        } for g in miet_guthaben_uebersicht(objekt, stichtag)]
        return Response(_dezimal_als_text({
            'objekt_id': objekt.id, 'stichtag': stichtag, 'guthaben': zeilen,
            'summe_guthaben': sum((z['guthaben'] for z in zeilen), Decimal('0.00')),
        }))


class MietLastschriftLaufViewSet(viewsets.ReadOnlyModelViewSet):
    """Mieter-Lastschriftlaeufe (ZH/SEV, quelle='miete'): Liste/Detail, Kandidaten, Erstellen (+Verbuchung), pain.008."""
    serializer_class   = MietLastschriftLaufSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = LastschriftLauf.objects.filter(quelle='miete').select_related('objekt', 'erstellt_von')
        p = self.request.query_params
        if v := p.get('objekt'):
            qs = qs.filter(objekt_id=_miet_uuid(v, 'objekt'))
        if v := p.get('von'):
            qs = qs.filter(faelligkeitsdatum__gte=_miet_datum(v, 'von'))
        if v := p.get('bis'):
            qs = qs.filter(faelligkeitsdatum__lte=_miet_datum(v, 'bis'))
        return qs.order_by('-faelligkeitsdatum', '-erstellt_am')

    @action(detail=False, methods=['get'], url_path='kandidaten')
    def kandidaten(self, request):
        """Vorschau. Query: objekt, einzugsdatum (beide Pflicht), mietvertrag_ids (kommagetrennt, optional)."""
        from django.core.exceptions import ValidationError as DjVE
        from .services.miet_lastschrift_service import kandidaten
        p = request.query_params
        objekt = _miet_objekt({'objekt': p.get('objekt')})
        einzug = _miet_datum(p.get('einzugsdatum'), 'einzugsdatum')
        roh = p.get('mietvertrag_ids')
        ids = [i.strip() for i in roh.split(',') if i.strip()] if roh else None
        try:
            ergebnis = kandidaten(objekt, einzug, ids)
        except DjVE as e:
            return Response({'error': _miet_fehlertext(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(_dezimal_als_text({
            'objekt_id': objekt.id, 'einzugsdatum': einzug, **ergebnis.als_dict(),
        }))

    @action(detail=False, methods=['post'], url_path='erstellen')
    def erstellen(self, request):
        """Lauf bilden und sofort verbuchen. Body: {objekt, einzugsdatum, mietvertrag_ids?}. 201: {lauf, ergebnis}."""
        from django.core.exceptions import ValidationError as DjVE
        from rest_framework.exceptions import ValidationError as DRFValidationError
        from .services.miet_lastschrift_service import KeineEinziehbarenPositionen, erstelle_miet_lastschriftlauf
        objekt = _miet_objekt(request.data)
        einzug = _miet_datum(request.data.get('einzugsdatum'), 'einzugsdatum')
        ids = request.data.get('mietvertrag_ids') or None
        if ids is not None and not isinstance(ids, list):
            raise DRFValidationError({'error': 'mietvertrag_ids muss eine Liste sein.'})
        try:
            lauf = erstelle_miet_lastschriftlauf(objekt, einzug, request.user, mietvertrag_ids=ids)
        except KeineEinziehbarenPositionen as e:
            return Response({
                'error': _miet_fehlertext(e), 'ohne_mandat': e.ohne_mandat, 'ausgeschlossen': e.ausgeschlossen,
            }, status=status.HTTP_400_BAD_REQUEST)
        except DjVE as e:
            return Response({'error': _miet_fehlertext(e)}, status=status.HTTP_400_BAD_REQUEST)
        lauf = self.get_queryset().get(pk=lauf.pk)
        return Response({
            'lauf': MietLastschriftLaufSerializer(lauf).data,
            'ergebnis': {
                'anzahl_positionen': lauf.anzahl_positionen, 'summe': str(lauf.gesamt_summe),
                'ohne_mandat': lauf.ohne_mandat, 'ausgeschlossen': lauf.ausgeschlossen,
            },
        }, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['get'], url_path='xml')
    def xml(self, request, pk=None):
        """pain.008 als Download (nur verbuchte Positionen); setzt den Lauf auf 'exportiert'."""
        from django.core.exceptions import ValidationError as DjVE
        from .services.miet_lastschrift_service import exportiere_lauf, lauf_dateiname
        lauf = self.get_object()
        try:
            xml_bytes = exportiere_lauf(lauf)
        except DjVE as e:
            return Response({'error': _miet_fehlertext(e)}, status=status.HTTP_400_BAD_REQUEST)
        response = HttpResponse(xml_bytes, content_type='application/xml')
        response['Content-Disposition'] = f'attachment; filename="{lauf_dateiname(lauf)}"'
        return response


class AutoLaufProtokollViewSet(viewsets.ReadOnlyModelViewSet):
    """Auto-Pipeline-Protokolle — read-only + Einstellungen + Datei-Download."""
    serializer_class   = AutoLaufProtokollSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = AutoLaufProtokoll.objects.select_related('objekt')
        if objekt_id := self.request.query_params.get('objekt'):
            qs = qs.filter(objekt_id=objekt_id)
        return qs.order_by('-ausgefuehrt_am')

    def list(self, request, *args, **kwargs):
        """Liste limitiert auf 100 Einträge."""
        from rest_framework.response import Response as DRFResponse
        qs = self.filter_queryset(self.get_queryset())[:100]
        serializer = self.get_serializer(qs, many=True)
        return DRFResponse(serializer.data)

    @action(detail=False, methods=['get'], url_path='einstellungen')
    def einstellungen(self, request):
        """Gibt SEPA_AUTOPILOT_AKTIV, nächsten Lauf und Objekt-Anzahl zurück."""
        from datetime import date as dt_date
        from django.conf import settings as dj_settings
        from apps.objekte.models import Objekt as ObjektModel

        heute = timezone.localdate()
        stichtag = dj_settings.SEPA_AUTOPILOT_STICHTAG
        if heute.day < stichtag:
            naechster_lauf = dt_date(heute.year, heute.month, stichtag)
        elif heute.month == 12:
            naechster_lauf = dt_date(heute.year + 1, 1, stichtag)
        else:
            naechster_lauf = dt_date(heute.year, heute.month + 1, stichtag)

        aktive_objekte = ObjektModel.objects.filter(
            auto_pipeline_aktiv=True, status='aktiv'
        ).count()

        return Response({
            'aktiv':           dj_settings.SEPA_AUTOPILOT_AKTIV,
            'stichtag':        stichtag,
            'naechster_lauf':  naechster_lauf,
            'aktive_objekte':  aktive_objekte,
            'sepa_output_dir': dj_settings.SEPA_OUTPUT_DIR,
            'vorlauf_bd':      dj_settings.SEPA_AUTOPILOT_VORLAUF_BD,
        })

    @action(detail=True, methods=['get'], url_path='download-pain008')
    def download_pain008(self, request, pk=None):
        """Lädt die pain.008-Datei des Protokoll-Eintrags herunter."""
        import os
        from django.http import FileResponse

        protokoll = self.get_object()
        if not protokoll.datei_pfad:
            return Response({'error': 'Kein Dateipfad hinterlegt.'}, status=status.HTTP_404_NOT_FOUND)
        if not os.path.exists(protokoll.datei_pfad):
            return Response(
                {'error': f'Datei nicht gefunden: {protokoll.datei_pfad}'},
                status=status.HTTP_404_NOT_FOUND,
            )
        filename = os.path.basename(protokoll.datei_pfad)
        response = FileResponse(open(protokoll.datei_pfad, 'rb'))
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        response['Content-Type'] = 'application/xml'
        return response


# ---------------------------------------------------------------------------
# E-Banking Phase E — neue Endpunkte
# ---------------------------------------------------------------------------

class EBankingBuchungViewSet(viewsets.ModelViewSet):
    """
    Kontoumsätze mit E-Banking-spezifischen Aktionen und erweitertem Serializer.
    Registriert unter e-banking/bank-buchungen/.
    """
    serializer_class = BankBuchungSerializer
    permission_classes = [IsAuthenticated]
    http_method_names = ['get', 'post', 'patch', 'head', 'options']

    def get_queryset(self):
        qs = Kontoumsatz.objects.select_related(
            'objekt', 'bankkonto', 'buchung',
            'erkannt_gegenkonto', 'erkannt_kreditor',
            'erkannt_eigentumsverhaeltnis__einheit',
            'erkannt_eigentumsverhaeltnis__person',
            'verbucht_von', 'match_regel',
            'buchung__personenkonto__eigentuemer',
            'buchung__personenkonto__vertrag__einheit',
            # Stufe 4b-2: Mieter-Vorschlag (Konto, Vertrag, Mieter, Einheit) ohne N+1
            'erkannt_personenkonto__eigentuemer',
            'erkannt_personenkonto__mietvertrag__mieter',
            'erkannt_personenkonto__mietvertrag__einheit',
        ).prefetch_related('erkennungs_logs')
        p = self.request.query_params

        if objekt_id := p.get('objekt'):
            qs = qs.filter(objekt_id=objekt_id)
        if bankkonto_id := p.get('bankkonto'):
            qs = qs.filter(bankkonto_id=bankkonto_id)

        # Status-Filter: kommagetrennte Liste oder einzelner Wert
        status_param = p.get('status')
        if status_param:
            werte = [s.strip() for s in status_param.split(',') if s.strip()]
            if werte:
                qs = qs.filter(status__in=werte)

        # Stufe 4b-2: offene Umsaetze mit Mieter-Vorschlag (Konto vorgeschlagen, noch nicht verbucht)
        if p.get('mieter_vorschlag') in ('1', 'true', 'True'):
            qs = qs.filter(erkannt_personenkonto__isnull=False, status__in=['erkannt', 'vorschlag'])

        if datum_von := p.get('datum_von'):
            qs = qs.filter(buchungsdatum__gte=datum_von)
        if datum_bis := p.get('datum_bis'):
            qs = qs.filter(buchungsdatum__lte=datum_bis)
        if betrag_min := p.get('betrag_min'):
            qs = qs.filter(betrag__gte=betrag_min)
        if betrag_max := p.get('betrag_max'):
            qs = qs.filter(betrag__lte=betrag_max)
        if suche := p.get('suche'):
            from django.db.models import Q
            qs = qs.filter(
                Q(auftraggeber_name__icontains=suche)
                | Q(auftraggeber_iban__icontains=suche)
                | Q(verwendungszweck__icontains=suche)
            )
        return qs.order_by('-buchungsdatum')

    @action(detail=True, methods=['post'], url_path='verbuchen')
    def verbuchen(self, request, pk=None):
        from decimal import Decimal
        from django.core.exceptions import ValidationError as DjValidationError
        from django.db import transaction as db_tx
        from django.utils import timezone as tz
        from apps.konten.models import Konto
        from apps.personen.models import Person, EigentumsVerhaeltnis
        from .services.ebanking_buchungs_service import verbuche
        from .services.ebanking_erkennungs_service import regel_anlegen_oder_aktualisieren

        ku = self.get_object()
        if ku.status == 'verbucht':
            return Response({'error': 'Kontoumsatz ist bereits verbucht.'}, status=status.HTTP_400_BAD_REQUEST)
        if ku.status == 'storniert':
            return Response({'error': 'Kontoumsatz ist storniert.'}, status=status.HTTP_400_BAD_REQUEST)

        buchungs_typ   = request.data.get('buchungs_typ', 'sachkonto')
        notiz          = request.data.get('notiz', '')
        opt_out_lernen = bool(request.data.get('opt_out_lernen', False))

        # ── Debitorische Buchung (Hausgeld-Zahlungseingang) ──────────────────
        if buchungs_typ == 'debitor':
            from apps.konten.models import Personenkonto
            from apps.objekte.models import Wirtschaftsjahr
            from .services.zahlungs_zuordnung_service import verrechne_eingang_manuell
            from .services.ebanking_buchungs_service import _ermittle_bank_sachkonto

            pk_id = request.data.get('personenkonto_id')
            if not pk_id:
                return Response(
                    {'error': 'personenkonto_id ist erforderlich.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            try:
                personenkonto = Personenkonto.objects.get(pk=pk_id, objekt=ku.objekt)
            except Personenkonto.DoesNotExist:
                return Response(
                    {'error': 'Personenkonto nicht gefunden oder gehört nicht zum Objekt.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            # Stufe 4a-3: Mieterkonten laufen ueber den Miet-Zahlungs-Service (eigener Zweig,
            # der WEG-Zweig darunter bleibt unveraendert).
            if personenkonto.ist_mieterkonto:
                return self._verbuche_mieterzahlung(request, ku, personenkonto, notiz)
            # Stufe 1: Mieterkonten sind reine Stammdaten — vor jeder Datenänderung abweisen.
            if personenkonto.vertrag_id is None:
                return Response(
                    {'error': 'Mieterkonten: Diese Buchung ist nicht möglich. Zahlungseingänge werden über die Mietzahlung gebucht; Abgang und Saldovortrag sind für Mieterkonten gesperrt. Saldovortrag für Mieter unter Mieterkonto → Saldovortrag.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            bank_konto = _ermittle_bank_sachkonto(ku)
            if not bank_konto:
                return Response({'error': 'Kein Bank-Sachkonto (18xxx) im Wirtschaftsjahr des Umsatzdatums gefunden.'}, status=status.HTTP_400_BAD_REQUEST)

            # Bankumsätze werden immer am Datum aus der Datei gebucht —
            # das WJ ergibt sich strikt aus dem Umsatzdatum, nie ein anderes.
            wj = None
            if ku.buchungsdatum:
                wj = Wirtschaftsjahr.objects.filter(objekt=ku.objekt, jahr=ku.buchungsdatum.year).first()
            if not wj:
                return Response(
                    {'error': f'Kein Wirtschaftsjahr {ku.buchungsdatum.year if ku.buchungsdatum else "?"} vorhanden — '
                              f'Bankumsatz vom {ku.buchungsdatum} kann nicht in ein anderes WJ gebucht werden.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            with db_tx.atomic():
                try:
                    b = verrechne_eingang_manuell(
                        personenkonto=personenkonto,
                        bank_sachkonto=bank_konto,
                        betrag=abs(ku.betrag),
                        buchungsdatum=ku.buchungsdatum,
                        buchungstext=ku.verwendungszweck or 'E-Banking Zahlungseingang',
                        wirtschaftsjahr=wj,
                        user=request.user,
                    )
                except Exception as exc:
                    return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
                ku.buchung      = b
                ku.status       = 'verbucht'
                ku.verbucht_am  = tz.now()
                ku.verbucht_von = request.user
                if notiz:
                    ku.notiz = notiz
                ku.save()
            ku.refresh_from_db()
            return Response(BankBuchungSerializer(ku, context={'request': request}).data)

        # ── Mietkaution: Eingang der Kaution eines Mieters (Stufe 4f-8a), VOR dem Sachkonto-Zweig ──────
        if buchungs_typ == 'mietkaution':
            return self._verbuche_mietkaution(request, ku, notiz)

        # ── Zahlung ans / Erstattung vom Finanzamt (Stufe 5a-2b) ─────────────
        if buchungs_typ == 'ust_finanzamt':
            return self._verbuche_ust_finanzamt(request, ku, notiz)

        # ── Sachkonto- / Kreditorische Buchung ───────────────────────────────
        gegenkonto_id  = request.data.get('gegenkonto_id')
        kreditor_id    = request.data.get('kreditor_id')
        ev_id          = request.data.get('eigentumsverhaeltnis_id')
        kreditor_op_id = request.data.get('kreditor_op_id') or None

        gegenkonto = None
        if gegenkonto_id:
            try:
                gegenkonto = Konto.objects.get(pk=gegenkonto_id)
            except Konto.DoesNotExist:
                return Response({'error': 'Gegenkonto nicht gefunden'}, status=status.HTTP_400_BAD_REQUEST)

        kreditor = Person.objects.filter(pk=kreditor_id).first() if kreditor_id else None
        ev       = EigentumsVerhaeltnis.objects.filter(pk=ev_id).first() if ev_id else None

        try:
            verbuche(
                ku,
                verbucht_von=request.user,
                gegenkonto=gegenkonto,
                eigentumsverhaeltnis=ev,
                kreditor=kreditor,
                notiz=notiz,
                kreditor_op_id=kreditor_op_id,
            )
        except DjValidationError as e:
            return Response(
                {'error': e.messages[0] if e.messages else str(e)},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not opt_out_lernen:
            gk_final = gegenkonto or ku.erkannt_gegenkonto
            if gk_final:
                try:
                    regel_anlegen_oder_aktualisieren(ku, gk_final, 'bestaetigung', request.user)
                except Exception as exc:
                    import logging as _log
                    _log.getLogger(__name__).warning("Regel-Lernen fehlgeschlagen: %s", exc)

        ku.refresh_from_db()
        return Response(BankBuchungSerializer(ku, context={'request': request}).data)

    def _verbuche_mietkaution(self, request, ku, notiz):
        """Kontoumsatz -> Kautionsbewegung (Stufe 4f-8a/8b, Muster ``ust_finanzamt``). Es wird nichts gelernt.

        Body: ``art`` (optional; Standard: Eingang bei Betrag > 0, Rueckzahlung bei Betrag < 0):

        * ``eingang``          Kautionseingang (Betrag <= Soll - Bestand); ``mietvertrag_id`` Pflicht.
        * ``split``            Eingang teilen in Kautionsanteil und Mietanteil; ``mietvertrag_id``, ``kaution_betrag``, optional ``sollstellungs_ids``;
                               ``vorschau_hash`` Pflicht.
        * ``zins``             Einzel-Zinsgutschrift; ``mietvertrag_id``, optional ``kapest_info``.
        * ``zins_verteilung``  Zins-Kontoumsatz auf mehrere Kautionen verteilen; ``zinszeitraum_von``/``zinszeitraum_bis``, optional ``kaution_ids``,
                               ``kapest_info``; ``vorschau_hash`` und ``bestaetigt`` Pflicht (kein ``mietvertrag_id``).
        * ``rueckzahlung``     Rueckzahlung (Ausgang an den Mieter); ``mietvertrag_id``.

        Optional ``vorschau_hash`` (bei split/zins_verteilung Pflicht). Fachfehler 400, Zustandskonflikt (Schalter aus, Kontoumsatz bereits
        verbucht, veraltete Vorschau) 409. ``mietvertrag_id`` wird gegen das Objekt des Umsatzes geprueft; die Kaution muss existieren.
        """
        from django.core.exceptions import ValidationError as DjValidationError
        from .models import MietKaution
        from .services import miet_kaution_service as kaution_service
        from .services import miet_kaution_split_service as split_service
        from .services import miet_kaution_zins_service as zins_service

        def fehler(exc):
            code = status.HTTP_409_CONFLICT if isinstance(exc, kaution_service.MietKautionKonflikt) else status.HTTP_400_BAD_REQUEST
            return Response({'error': _miet_fehlertext(exc)}, status=code)

        try:
            kaution_service.pruefe_schalter()
        except DjValidationError as exc:
            return Response({'error': _miet_fehlertext(exc)}, status=status.HTTP_409_CONFLICT)
        if ku.objekt is None:
            return Response({'error': 'Der Kontoumsatz ist keinem Objekt zugeordnet.'}, status=status.HTTP_400_BAD_REQUEST)
        daten = request.data
        art = (daten.get('art') or ('rueckzahlung' if ku.betrag < 0 else 'eingang')).strip()
        if art not in ('eingang', 'split', 'zins', 'zins_verteilung', 'rueckzahlung'):
            return Response({'error': f'Unbekannte Art „{art}“ für die Mietkaution.'}, status=status.HTTP_400_BAD_REQUEST)
        if art == 'rueckzahlung' and ku.betrag >= 0:
            return Response({'error': kaution_service.MSG_EINGANG_KEINE_RUECKZAHLUNG}, status=status.HTTP_400_BAD_REQUEST)
        if art != 'rueckzahlung' and ku.betrag < 0:
            return Response({'error': kaution_service.MSG_AUSGANG_ALS_RUECKZAHLUNG}, status=status.HTTP_400_BAD_REQUEST)
        vorschau_hash = daten.get('vorschau_hash') or None

        if art == 'zins_verteilung':
            try:
                zins_service.erfasse_zins_verteilung(
                    ku, daten.get('zinszeitraum_von') and _miet_datum(daten.get('zinszeitraum_von'), 'zinszeitraum_von'),
                    daten.get('zinszeitraum_bis') and _miet_datum(daten.get('zinszeitraum_bis'), 'zinszeitraum_bis'), request.user,
                    vorschau_hash=vorschau_hash, bestaetigt=daten.get('bestaetigt') is True,
                    kaution_ids=[_miet_uuid(i, 'kaution_ids') for i in (daten.get('kaution_ids') or [])] or None,
                    kapest_info=daten.get('kapest_info') or '',
                )
            except DjValidationError as exc:
                return fehler(exc)
            ku.refresh_from_db()
            if notiz:
                ku.notiz = notiz
                ku.save(update_fields=['notiz'])
            return Response(BankBuchungSerializer(ku, context={'request': request}).data)

        roh = daten.get('mietvertrag_id') or daten.get('mietvertrag')
        if not roh:
            return Response(
                {'error': 'mietvertrag_id erforderlich (Pflichtauswahl des Mietvertrags, zu dessen Kaution der Umsatz gehört).'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        kaution = MietKaution.objects.filter(mietvertrag_id=_miet_uuid(roh, 'mietvertrag_id'), objekt_id=ku.objekt_id).first()
        if kaution is None:
            return Response(
                {'error': 'Für diesen Mietvertrag existiert in diesem Objekt keine Mietkaution (zuerst die Kaution anlegen).'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            if art == 'eingang':
                kaution_service.erfasse_eingang(kaution, None, None, request.user, kontoumsatz=ku, vorschau_hash=vorschau_hash)
            elif art == 'zins':
                kaution_service.erfasse_zins(
                    kaution, None, None, request.user, kontoumsatz=ku, kapest_info=daten.get('kapest_info') or '', vorschau_hash=vorschau_hash,
                )
            elif art == 'rueckzahlung':
                kaution_service.erfasse_rueckzahlung(kaution, None, None, request.user, kontoumsatz=ku, vorschau_hash=vorschau_hash)
            else:
                from decimal import Decimal, InvalidOperation
                try:
                    kaution_betrag = Decimal(str(daten.get('kaution_betrag')).strip())
                except (InvalidOperation, ValueError):
                    return Response({'error': 'kaution_betrag erforderlich (Kautionsanteil des Umsatzes, Dezimalzahl).'}, status=status.HTTP_400_BAD_REQUEST)
                split_service.erfasse_split(
                    kaution, ku, kaution_betrag, request.user, vorschau_hash=vorschau_hash,
                    sollstellungs_ids=[_miet_uuid(i, 'sollstellungs_ids') for i in (daten.get('sollstellungs_ids') or [])] or None,
                )
        except DjValidationError as exc:
            return fehler(exc)
        ku.refresh_from_db()
        if notiz:
            ku.notiz = notiz
            ku.save(update_fields=['notiz'])
        return Response(BankBuchungSerializer(ku, context={'request': request}).data)

    def _verbuche_ust_finanzamt(self, request, ku, notiz):
        """Kontoumsatz -> Zahlung ans/Erstattung vom Finanzamt zu einem Voranmeldungszeitraum (Stufe 5a-2b).

        Body: ``zeitraum_von`` (Pflicht, Beginn des Voranmeldungszeitraums), ``objekt`` (optional; wenn angegeben,
        muss es das Objekt des Kontoumsatzes sein). Sperre des Kontoumsatzes und alle Pruefungen liegen im Service.
        Fachfehler 400, Zustandskonflikt (Kontoumsatz bereits verbucht) 409; es wird nichts gelernt.
        """
        from django.core.exceptions import ValidationError as DjValidationError
        from rest_framework.exceptions import ValidationError as DRFValidationError
        from .services.ust_finanzamt_zahlung_service import verbuche_finanzamt_zahlung
        from .services.ust_voranmeldung_verbuchen_service import UStVoranmeldungKonflikt

        if ku.objekt is None:
            return Response({'error': 'Der Kontoumsatz ist keinem Objekt zugeordnet.'}, status=status.HTTP_400_BAD_REQUEST)
        angegeben = request.data.get('objekt') or request.data.get('objekt_id')
        if angegeben and _miet_uuid(angegeben, 'objekt') != ku.objekt_id:
            raise DRFValidationError({'error': 'Der Kontoumsatz gehört nicht zum angegebenen Objekt.'})
        zeitraum_von = _miet_datum(request.data.get('zeitraum_von'), 'zeitraum_von')
        try:
            verbuche_finanzamt_zahlung(ku, ku.objekt, zeitraum_von, request.user)
        except DjValidationError as exc:
            code = status.HTTP_409_CONFLICT if isinstance(exc, UStVoranmeldungKonflikt) else status.HTTP_400_BAD_REQUEST
            return Response({'error': _miet_fehlertext(exc)}, status=code)
        ku.refresh_from_db()
        if notiz:
            ku.notiz = notiz
            ku.save(update_fields=['notiz'])
        return Response(BankBuchungSerializer(ku, context={'request': request}).data)

    def _verbuche_mieterzahlung(self, request, ku, personenkonto, notiz):
        """Debitor-Verbuchung auf ein Mieterkonto: Kontoumsatz -> MietZahlung (quelle 'ebanking').

        Die Sperre des Kontoumsatzes (select_for_update) und die Statuspruefung unter Sperre liegen
        im Service, damit die Sperrreihenfolge Personenkonto -> Kontoumsatz gewahrt bleibt.
        """
        from django.core.exceptions import ValidationError as DjValidationError
        from django.db import transaction as db_tx
        from .services.ebanking_buchungs_service import _ermittle_bank_sachkonto
        from .services.miet_zahlung_service import erfasse_miet_zahlung

        if ku.erkennungs_quelle == 'miet_kaution':
            return Response(
                {'error': 'Der Verwendungszweck nennt eine Kaution (Erkennung „Mieter: Kaution“): bitte die Art „Mietkaution“ wählen '
                          '(Eingang oder Aufteilung in Kaution + Miete); als reine Mietzahlung wird dieser Umsatz nicht gebucht.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        bank_konto = _ermittle_bank_sachkonto(ku)
        if not bank_konto:
            return Response(
                {'error': 'Kein Bank-Sachkonto (18xxx) im Wirtschaftsjahr des Umsatzdatums gefunden.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            with db_tx.atomic():
                erfasse_miet_zahlung(
                    personenkonto, bank_konto, ku.betrag, ku.buchungsdatum, request.user,
                    buchungstext=ku.verwendungszweck or 'E-Banking Zahlungseingang',
                    kontoumsatz=ku, quelle='ebanking',
                )
                if notiz:
                    ku.refresh_from_db()
                    ku.notiz = notiz
                    ku.save(update_fields=['notiz'])
        except DjValidationError as exc:
            return Response({'error': _miet_fehlertext(exc)}, status=status.HTTP_400_BAD_REQUEST)
        # Auto-Buchung Mieter (4f-9b): Abgleich eines Probelauf-Entscheids zu diesem Umsatz aktualisieren (ohne Entscheid ein No-op,
        # Fehler werden nur geloggt und beeintraechtigen die Buchung nie).
        from .services.miet_autobuchung_service import abgleich_nach_manueller_buchung
        abgleich_nach_manueller_buchung(ku)
        ku.refresh_from_db()
        return Response(BankBuchungSerializer(ku, context={'request': request}).data)

    @action(detail=True, methods=['post'], url_path='speichern')
    def speichern(self, request, pk=None):
        """Felder speichern ohne Verbuchung — kein Lerneffekt, kein Status-Wechsel."""
        from apps.konten.models import Konto
        from apps.personen.models import Person, EigentumsVerhaeltnis

        ku = self.get_object()

        update_fields = []
        if 'gegenkonto_id' in request.data:
            gk = Konto.objects.filter(pk=request.data['gegenkonto_id']).first() if request.data['gegenkonto_id'] else None
            ku.erkannt_gegenkonto = gk
            update_fields.append('erkannt_gegenkonto')
        if 'kreditor_id' in request.data:
            kr = Person.objects.filter(pk=request.data['kreditor_id']).first() if request.data['kreditor_id'] else None
            ku.erkannt_kreditor = kr
            update_fields.append('erkannt_kreditor')
        if 'eigentumsverhaeltnis_id' in request.data:
            ev = EigentumsVerhaeltnis.objects.filter(pk=request.data['eigentumsverhaeltnis_id']).first() if request.data['eigentumsverhaeltnis_id'] else None
            ku.erkannt_eigentumsverhaeltnis = ev
            update_fields.append('erkannt_eigentumsverhaeltnis')
        if 'notiz' in request.data:
            ku.notiz = request.data['notiz']
            update_fields.append('notiz')

        if update_fields:
            ku.save(update_fields=update_fields)

        ku.refresh_from_db()
        return Response(BankBuchungSerializer(ku, context={'request': request}).data)

    @action(detail=True, methods=['post'], url_path='erkennung-neu')
    def erkennung_neu(self, request, pk=None):
        """Erkennungs-Pipeline erneut ausführen."""
        from .services.ebanking_erkennungs_service import fuehre_erkennung_aus

        ku = self.get_object()
        if ku.status in ('verbucht', 'storniert'):
            return Response(
                {'error': 'Erneute Erkennung für verbuchte/stornierte Buchungen nicht möglich.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        fuehre_erkennung_aus(ku)
        ku.refresh_from_db()
        return Response(BankBuchungSerializer(ku, context={'request': request}).data)

    @action(detail=True, methods=['post'], url_path='storno')
    def storno(self, request, pk=None):
        from django.core.exceptions import ValidationError as DjValidationError
        from .services.ebanking_buchungs_service import storniere

        ku = self.get_object()
        begruendung = request.data.get('begruendung', '')
        if not begruendung:
            return Response(
                {'error': 'Begründung ist Pflichtfeld.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        from .services.miet_kaution_service import MietKautionKonflikt
        try:
            storniere(ku, begruendung, request.user)
        except DjValidationError as e:
            return Response(
                {'error': e.messages[0] if e.messages else str(e)},
                # Zustandskonflikt der Mietkaution (Schalter aus, Bewegung bereits storniert) -> 409, sonst wie bisher 400
                status=status.HTTP_409_CONFLICT if isinstance(e, MietKautionKonflikt) else status.HTTP_400_BAD_REQUEST,
            )
        ku.refresh_from_db()
        return Response(BankBuchungSerializer(ku, context={'request': request}).data)

    @action(detail=False, methods=['get'], url_path='objekt-uebersicht')
    def objekt_uebersicht(self, request):
        """
        Objektuebergreifende Uebersicht der noch nicht verbuchten Kontoumsaetze.

        Bewusst NICHT objektgefiltert - die Seite soll zeigen, bei welchem
        Objekt noch Arbeit liegt. Umsaetze ohne Objektzuordnung
        (objekt_id IS NULL) kommen als eigene Zeile mit objekt_id=None.
        Optionale Filter: datum_von, datum_bis.
        """
        from django.db.models import (
            Case, Count, DecimalField, Max, Min, Q, Sum, Value, When,
        )
        from django.db.models.functions import Coalesce

        offene_status = ['importiert', 'erkannt', 'vorschlag', 'unklar', 'unbekannt']

        qs = Kontoumsatz.objects.filter(status__in=offene_status)
        p = self.request.query_params
        if datum_von := p.get('datum_von'):
            qs = qs.filter(buchungsdatum__gte=datum_von)
        if datum_bis := p.get('datum_bis'):
            qs = qs.filter(buchungsdatum__lte=datum_bis)

        null_betrag = Value(0, output_field=DecimalField(max_digits=14, decimal_places=2))

        zeilen = (
            qs.values('objekt_id', 'objekt__objektnummer', 'objekt__bezeichnung')
              .annotate(
                  anzahl_gesamt=Count('id'),
                  anzahl_erkannt=Count('id', filter=Q(status='erkannt')),
                  anzahl_vorschlag=Count('id', filter=Q(status='vorschlag')),
                  anzahl_unklar=Count('id', filter=Q(status__in=['unklar', 'unbekannt'])),
                  anzahl_importiert=Count('id', filter=Q(status='importiert')),
                  summe_eingang=Coalesce(
                      Sum(Case(When(betrag__gt=0, then='betrag'))), null_betrag
                  ),
                  summe_ausgang=Coalesce(
                      Sum(Case(When(betrag__lt=0, then='betrag'))), null_betrag
                  ),
                  aeltestes_datum=Min('buchungsdatum'),
                  neuestes_datum=Max('buchungsdatum'),
              )
              .order_by('-anzahl_gesamt')
        )

        ergebnis = [
            {
                'objekt_id':          str(z['objekt_id']) if z['objekt_id'] else None,
                'objektnummer':       z['objekt__objektnummer'] or '',
                'bezeichnung':        z['objekt__bezeichnung'] or 'Ohne Objektzuordnung',
                'anzahl_gesamt':      z['anzahl_gesamt'],
                'anzahl_erkannt':     z['anzahl_erkannt'],
                'anzahl_vorschlag':   z['anzahl_vorschlag'],
                'anzahl_unklar':      z['anzahl_unklar'],
                'anzahl_importiert':  z['anzahl_importiert'],
                'summe_eingang':      str(z['summe_eingang']),
                'summe_ausgang':      str(z['summe_ausgang']),
                'aeltestes_datum':    z['aeltestes_datum'],
                'neuestes_datum':     z['neuestes_datum'],
            }
            for z in zeilen
        ]
        return Response({
            'objekte':            ergebnis,
            'summe_offen':        sum(z['anzahl_gesamt'] for z in ergebnis),
            'objekte_mit_offenen': len(ergebnis),
        })


class BankMatchRegelViewSet(viewsets.ModelViewSet):
    """
    Verwaltung der BankMatchRegel-Einträge.
    Registriert unter e-banking/bank-match-regeln/.
    Nur PATCH (status → 'veraltet') und GET erlaubt; keine POST/DELETE.
    """
    serializer_class = BankMatchRegelSerializer
    permission_classes = [IsAuthenticated]
    http_method_names = ['get', 'patch', 'head', 'options']

    def get_queryset(self):
        qs = BankMatchRegel.objects.select_related(
            'bankkonto', 'gegenkonto', 'kreditor', 'eigentumsverhaeltnis',
            'erstellt_von',
        )
        p = self.request.query_params
        if bankkonto_id := p.get('bankkonto'):
            qs = qs.filter(bankkonto_id=bankkonto_id)
        if objekt_id := p.get('objekt'):
            qs = qs.filter(bankkonto__objekt_id=objekt_id)
        if status_p := p.get('status'):
            qs = qs.filter(status=status_p)
        if erstellt_aus := p.get('erstellt_aus'):
            qs = qs.filter(erstellt_aus=erstellt_aus)
        return qs.order_by('-erstellt_am')

    def partial_update(self, request, *args, **kwargs):
        regel = self.get_object()
        new_status = request.data.get('status')
        if new_status != 'veraltet':
            return Response(
                {'error': "Nur status='veraltet' ist zulässig."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        regel.status = 'veraltet'
        regel.save(update_fields=['status'])
        return Response(BankMatchRegelSerializer(regel, context={'request': request}).data)


class KreditorOPViewSet(viewsets.ReadOnlyModelViewSet):
    """
    Offene Kreditor-OPs für E-Banking-Verbuchung (Kreditorische Buchung).
    Registriert unter e-banking/kreditor-ops/.
    """
    serializer_class = KreditorOPSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = KreditorOP.objects.select_related('kreditor', 'rechnung')
        p = self.request.query_params
        if objekt_id := p.get('objekt'):
            qs = qs.filter(objekt_id=objekt_id)
        # Dialogbuchhaltung: offene Posten des gewählten Kreditors
        if kreditor_id := p.get('kreditor'):
            qs = qs.filter(kreditor_id=kreditor_id)
        status_p = p.get('status')
        if status_p:
            qs = qs.filter(status=status_p)
        else:
            qs = qs.filter(status__in=['offen', 'teilbezahlt'])
        return qs.order_by('faellig_ab')

    @action(detail=False, methods=['post'], url_path='ausbuchen')
    def ausbuchen(self, request):
        """
        Bucht offene Kreditor-Posten gegen ein Gegenkonto aus (BA 056).
        Body: {"objekt": <id>, "op_nummern": [..], "gegenkonto": <id>,
               "buchungsdatum": "YYYY-MM-DD", "buchungstext": "optional"}
        """
        from django.core.exceptions import ValidationError as DjangoValidationError
        from apps.konten.models import Konto
        from apps.objekte.models import Objekt
        from .services import kreditor_ausbuchung_service

        objekt = Objekt.objects.filter(pk=request.data.get('objekt')).first()
        if objekt is None:
            return Response({'error': 'Objekt nicht gefunden.'},
                            status=status.HTTP_400_BAD_REQUEST)
        gegenkonto = Konto.objects.filter(pk=request.data.get('gegenkonto')).first()
        if gegenkonto is None:
            return Response({'error': 'Gegenkonto nicht gefunden.'},
                            status=status.HTTP_400_BAD_REQUEST)
        try:
            ergebnis = kreditor_ausbuchung_service.ausbuchen(
                objekt=objekt,
                op_nummern=request.data.get('op_nummern') or [],
                gegenkonto=gegenkonto,
                buchungsdatum=request.data.get('buchungsdatum'),
                user=request.user,
                buchungstext=request.data.get('buchungstext') or '',
            )
        except DjangoValidationError as exc:
            return Response({'error': exc.messages[0]},
                            status=status.HTTP_400_BAD_REQUEST)
        except (TypeError, ValueError):
            return Response({'error': 'Ungültiges Buchungsdatum.'},
                            status=status.HTTP_400_BAD_REQUEST)
        return Response(ergebnis)


class SepaZahlungslaufViewSet(viewsets.ReadOnlyModelViewSet):
    """SEPA-Zahlungslauf-Protokolle (Ausgangsüberweisungen pain.001) — read-only."""
    serializer_class   = SepaZahlungslaufSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return SepaZahlungslauf.objects.select_related('erstellt_von').order_by('-erstellt_am')[:200]


class MietRuecklastschriftHinweisViewSet(viewsets.ReadOnlyModelViewSet):
    """Hinweise auf Mieter-Rücklastschriften aus der camt.054: Liste/Detail, Verwerfen (4f-1c), Bestätigen (4f-2a).

    Gebucht wird NUR durch den ausdrücklichen Aufruf ``POST <id>/bestaetigen/`` (Klick des Benutzers);
    Liste, Detail, Verwerfen und ``GET <id>/bestaetigen-vorschau/`` buchen nichts.
    """
    serializer_class   = MietRuecklastschriftHinweisSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        from rest_framework.exceptions import ValidationError as DRFValidationError
        qs = MietRuecklastschriftHinweisSerializer.mit_relationen(MietRuecklastschriftHinweis.objects.all())
        p = self.request.query_params
        if v := p.get('objekt'):
            qs = qs.filter(objekt_id=_miet_uuid(v, 'objekt'))
        if v := p.get('import_log'):
            qs = qs.filter(import_log_id=_miet_uuid(v, 'import_log'))
        if v := p.get('status'):
            erlaubt = [c[0] for c in MietRuecklastschriftHinweis.STATUS_CHOICES]
            if v not in erlaubt:
                raise DRFValidationError({'error': f'status muss einer von {", ".join(erlaubt)} sein.'})
            qs = qs.filter(status=v)
        if v := p.get('ergebnis'):
            erlaubt = [c[0] for c in MietRuecklastschriftHinweis.ERGEBNIS_CHOICES]
            if v not in erlaubt:
                raise DRFValidationError({'error': f'ergebnis muss einer von {", ".join(erlaubt)} sein.'})
            qs = qs.filter(ergebnis=v)
        return qs.order_by('-buchungsdatum', '-erstellt_am', 'id')

    @action(detail=True, methods=['post'], url_path='verwerfen')
    def verwerfen(self, request, pk=None):
        """Offenen Hinweis verwerfen. Body: {grund} (Pflicht). Bucht nichts. 409, wenn nicht mehr 'offen'."""
        from django.core.exceptions import ValidationError as DjVE
        from .services.miet_ruecklastschrift_hinweis_verwerfen_service import (
            HinweisNichtOffenFehler, verwerfe_hinweis,
        )
        hinweis = self.get_object()
        grund = _miet_grund(request.data, 'das Verwerfen')
        try:
            verwerfe_hinweis(hinweis, request.user, grund)
        except HinweisNichtOffenFehler as e:
            return Response({'error': _miet_fehlertext(e)}, status=status.HTTP_409_CONFLICT)
        except DjVE as e:
            return Response({'error': _miet_fehlertext(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(MietRuecklastschriftHinweisSerializer(self.get_queryset().get(pk=hinweis.pk)).data)

    @action(detail=True, methods=['get'], url_path='bestaetigen-vorschau')
    def bestaetigen_vorschau(self, request, pk=None):
        """Rein lesende Vorschau zum Bestätigen. Query (optional): zahlung_id (bei mehrdeutigem Hinweis), kontoumsatz_id.

        Antwort 200: Buchungszeilen, wieder offene Sollstellungen, Kontoumsatz-Kandidaten, Gebühr-/Grund-Vorbelegung,
        Mandatssperre, ``sperrgruende``, ``kann_bestaetigen``. Schreibt nichts.
        """
        from rest_framework.exceptions import ValidationError as DRFValidationError
        from .services.miet_ruecklastschrift_hinweis_bestaetigen_service import bestaetigen_vorschau
        hinweis = self.get_object()
        p = request.query_params
        zahlung_id = _miet_uuid(p['zahlung_id'], 'zahlung_id') if p.get('zahlung_id') else None
        ku = None
        if ku_id := p.get('kontoumsatz_id'):
            ku = Kontoumsatz.objects.select_related('bankkonto').filter(pk=_miet_uuid(ku_id, 'kontoumsatz_id')).first()
            if ku is None:
                raise DRFValidationError({'error': 'Kontoumsatz nicht gefunden.'})
        return Response(_dezimal_als_text(bestaetigen_vorschau(hinweis, zahlung_id=zahlung_id, kontoumsatz=ku)))

    @action(detail=True, methods=['post'], url_path='bestaetigen')
    def bestaetigen(self, request, pk=None):
        """Offenen Hinweis bestätigen — BUCHT (modus 'buchen') bzw. verknüpft nur (modus 'nur_verknuepfen').

        Body: {modus (Pflicht), zahlung_id? (Pflicht bei mehrdeutig), kontoumsatz_id? | ohne_kontoumsatz_grund?
        (bei 'buchen' eines von beiden), grund (Pflicht bei 'buchen'), datum? (nur ohne Datum im Hinweis),
        gebuehr?: {betrag, grund_code, beleg_hinweis?}}. Antwort 200: der Hinweis plus ``modus``, ``mandat_gesperrt``
        (bool) und ``mandat_referenz``. 409: Hinweis nicht mehr offen / Zahlung storniert / Zahlung schon vergeben
        (Antwort enthält den aktuellen Hinweis); 400: fachlicher Fehler. Kein Undo.
        """
        from django.core.exceptions import ValidationError as DjVE
        from rest_framework.exceptions import ValidationError as DRFValidationError
        from .services.miet_ruecklastschrift_hinweis_bestaetigen_service import (
            BestaetigenKonfliktFehler, bestaetige_hinweis,
        )
        from .services.miet_ruecklastschrift_hinweis_verwerfen_service import HinweisNichtOffenFehler
        hinweis = self.get_object()
        d = request.data
        modus = d.get('modus')
        if not isinstance(modus, str) or not modus.strip():
            raise DRFValidationError({'error': "modus erforderlich ('buchen' oder 'nur_verknuepfen')."})
        zahlung_id = _miet_uuid(d['zahlung_id'], 'zahlung_id') if d.get('zahlung_id') else None
        ku = None
        if ku_id := d.get('kontoumsatz_id'):
            ku = Kontoumsatz.objects.filter(pk=_miet_uuid(ku_id, 'kontoumsatz_id')).first()
            if ku is None:
                raise DRFValidationError({'error': 'Kontoumsatz nicht gefunden.'})
        datum = _miet_datum(d['datum'], 'datum') if d.get('datum') else None
        gebuehr = self._gebuehr_aus_body(d.get('gebuehr'))
        grund = d.get('grund')
        ohne_grund = d.get('ohne_kontoumsatz_grund')
        try:
            ergebnis = bestaetige_hinweis(
                hinweis, request.user, modus=modus.strip(), zahlung_id=zahlung_id, kontoumsatz=ku,
                ohne_kontoumsatz_grund=ohne_grund if isinstance(ohne_grund, str) else '',
                grund=grund if isinstance(grund, str) else '', gebuehr=gebuehr, datum=datum,
            )
        except (HinweisNichtOffenFehler, BestaetigenKonfliktFehler) as e:
            aktuell = self.get_queryset().get(pk=hinweis.pk)
            return Response(
                {'error': _miet_fehlertext(e), 'hinweis': MietRuecklastschriftHinweisSerializer(aktuell).data},
                status=status.HTTP_409_CONFLICT,
            )
        except DjVE as e:
            return Response({'error': _miet_fehlertext(e)}, status=status.HTTP_400_BAD_REQUEST)
        daten = dict(MietRuecklastschriftHinweisSerializer(self.get_queryset().get(pk=hinweis.pk)).data)
        daten.update({
            'modus': ergebnis.modus, 'mandat_gesperrt': ergebnis.mandat_gesperrt,
            'mandat_referenz': ergebnis.mandat_referenz or None,
        })
        return Response(daten)

    @staticmethod
    def _gebuehr_aus_body(roh):
        """Gebührenblock aus dem Body (None = keine Gebühr). Betrag als Decimal; sonst 400."""
        from decimal import Decimal, InvalidOperation
        from rest_framework.exceptions import ValidationError as DRFValidationError
        if roh is None:
            return None
        if not isinstance(roh, dict):
            raise DRFValidationError({'error': 'gebuehr muss ein Objekt {betrag, grund_code, beleg_hinweis} sein.'})
        betrag = roh.get('betrag')
        if betrag is None or str(betrag).strip() == '':
            raise DRFValidationError({'error': 'gebuehr.betrag erforderlich.'})
        try:
            betrag = Decimal(str(betrag).strip())
        except InvalidOperation:
            raise DRFValidationError({'error': 'gebuehr.betrag: ungültiger Betrag.'})
        return {'betrag': betrag, 'grund_code': roh.get('grund_code') or '', 'beleg_hinweis': roh.get('beleg_hinweis') or ''}


class UStVoranmeldungViewSet(viewsets.ViewSet):
    """Umsatzsteuer-Voranmeldung ZH/SEV: Auswertung (5a-1, lesend) und Verbuchen/Storno/Berichtigung (5a-2a).

    GET auswertung/?objekt=<id>[&objekt=<id>…]&von=YYYY-MM-DD&bis=YYYY-MM-DD  (JSON)
    GET auswertung-export/  (gleiche Query; CSV, UTF-8 mit BOM)
    Mehrere Objekte werden nur summiert. WEG-Objekte, falsche Zeiträume o. Ä.: 400 mit {'error': Meldung}.

    GET  /                  Liste der Voranmeldungen (Query: objekt, status)
    GET  <id>/              eine Voranmeldung
    GET  vorschau/?objekt=&von=&bis=   Auswertung + Verrechnungsbeträge + vorschau_hash + Hindernisse (schreibt nichts)
    POST /                  verbuchen: {objekt, von, bis, vorschau_hash[, berichtigung]} -> 201
    POST <id>/stornieren/   {grund} (Pflicht)
    POST <id>/berichtigen/  {grund, vorschau_hash}: Storno + Neuverbuchung atomar -> 201 (die neue Voranmeldung)
    Fehler: 400 {'error': Meldung} (Voraussetzung/Validierung), 409 (bereits verbucht/überschneidend, veralteter Hash,
    schon storniert). Schreibende Aktionen sind wie die Miet-Sollstellung-Aktionen nur für angemeldete Nutzer
    (IsAuthenticated) freigegeben; es gibt keine feinere Rollenprüfung im Projekt.
    """
    permission_classes = [IsAuthenticated]

    @staticmethod
    def _queryset():
        from .models import UStVoranmeldung
        return UStVoranmeldung.objects.select_related('objekt', 'erstellt_von', 'storniert_von')

    def list(self, request):
        qs = self._queryset()
        if v := request.query_params.get('objekt'):
            qs = qs.filter(objekt_id=_miet_uuid(v, 'objekt'))
        if v := request.query_params.get('status'):
            qs = qs.filter(status=v)
        return Response(_dezimal_als_text(UStVoranmeldungSerializer(qs.order_by('-zeitraum_von', '-erstellt_am'), many=True).data))

    def retrieve(self, request, pk=None):
        va = self._queryset().filter(pk=_miet_uuid(pk, 'id')).first()
        if va is None:
            return Response({'error': 'Voranmeldung nicht gefunden.'}, status=status.HTTP_404_NOT_FOUND)
        return Response(UStVoranmeldungSerializer(va).data)

    @staticmethod
    def _fehlerantwort(exc):
        """409 bei Zustandskonflikt, sonst 400; Meldung als {'error': ...}."""
        from .services.ust_voranmeldung_verbuchen_service import UStVoranmeldungKonflikt
        code = status.HTTP_409_CONFLICT if isinstance(exc, UStVoranmeldungKonflikt) else status.HTTP_400_BAD_REQUEST
        return Response({'error': _miet_fehlertext(exc)}, status=code)

    @action(detail=False, methods=['get'], url_path='vorschau')
    def vorschau(self, request):
        """Vorschau der Verbuchung für genau ein Objekt (schreibt nichts)."""
        from django.core.exceptions import ValidationError as DjVE
        from rest_framework.exceptions import ValidationError as DRFValidationError
        from .services.ust_voranmeldung_verbuchen_service import vorschau
        objekte = self._objekte(request)
        if len(objekte) != 1:
            raise DRFValidationError({'error': 'Die Vorschau gilt für genau ein Objekt.'})
        von = _miet_datum(request.query_params.get('von'), 'von')
        bis = _miet_datum(request.query_params.get('bis'), 'bis')
        try:
            ergebnis = vorschau(objekte[0], von, bis)
        except DjVE as e:
            return self._fehlerantwort(e)
        return Response(_dezimal_als_text(ergebnis.als_dict()))

    def create(self, request):
        """Verbuchen (201). Body: {objekt, von, bis, vorschau_hash, berichtigung?}."""
        from django.core.exceptions import ValidationError as DjVE
        from rest_framework.exceptions import ValidationError as DRFValidationError
        from .services.ust_voranmeldung_verbuchen_service import verbuche_voranmeldung
        objekt = _miet_objekt(request.data)
        von = _miet_datum(request.data.get('von'), 'von')
        bis = _miet_datum(request.data.get('bis'), 'bis')
        vorschau_hash = request.data.get('vorschau_hash')
        if not isinstance(vorschau_hash, str) or not vorschau_hash.strip():
            raise DRFValidationError({'error': 'vorschau_hash erforderlich (zuerst die Vorschau abrufen).'})
        berichtigung = request.data.get('berichtigung', False)
        if not isinstance(berichtigung, bool):
            raise DRFValidationError({'error': 'berichtigung muss true oder false sein.'})
        try:
            va = verbuche_voranmeldung(
                objekt, von, bis, vorschau_hash.strip(), request.user, berichtigung=berichtigung,
            )
        except DjVE as e:
            return self._fehlerantwort(e)
        return Response(UStVoranmeldungSerializer(self._queryset().get(pk=va.pk)).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'], url_path='stornieren')
    def stornieren(self, request, pk=None):
        """Voranmeldung stornieren. Body: {grund} (Pflicht)."""
        from django.core.exceptions import ValidationError as DjVE
        from .services.ust_voranmeldung_verbuchen_service import storniere_voranmeldung
        va = self._queryset().filter(pk=_miet_uuid(pk, 'id')).first()
        if va is None:
            return Response({'error': 'Voranmeldung nicht gefunden.'}, status=status.HTTP_404_NOT_FOUND)
        grund = _miet_grund(request.data)
        try:
            storniere_voranmeldung(va, request.user, grund)
        except DjVE as e:
            return self._fehlerantwort(e)
        daten = dict(UStVoranmeldungSerializer(self._queryset().get(pk=va.pk)).data)
        hinweise = self._hinweise_nach_storno(va)
        if hinweise:
            daten['hinweise'] = hinweise
        return Response(daten)

    @staticmethod
    def _hinweise_nach_storno(va) -> list:
        """Warnung, wenn zum Zeitraum noch aktive Finanzamt-Zahlungen existieren (sie bleiben am Zeitraum bestehen)."""
        from decimal import Decimal
        from .services.ust_finanzamt_zahlung_service import aktive_zahlungen
        zahlungen = aktive_zahlungen(va.objekt_id, va.zeitraum_von, va.zeitraum_bis)
        if not zahlungen:
            return []
        summe = sum((z.betrag for z in zahlungen), Decimal('0.00'))
        return [
            f'Zu diesem Zeitraum bestehen {len(zahlungen)} aktive Zahlung(en) ans/vom Finanzamt (Summe {summe} €). '
            'Sie bleiben am Zeitraum bestehen und werden nicht storniert; bei einer neuen Verbuchung gelten sie als '
            'bereits gezahlt. Bitte prüfen und ggf. separat stornieren.'
        ]

    @action(detail=True, methods=['post'], url_path='berichtigen')
    def berichtigen(self, request, pk=None):
        """Berichtigung = Storno + Neuverbuchung atomar. Body: {grund, vorschau_hash}."""
        from django.core.exceptions import ValidationError as DjVE
        from rest_framework.exceptions import ValidationError as DRFValidationError
        from .services.ust_voranmeldung_verbuchen_service import berichtige_voranmeldung
        va = self._queryset().filter(pk=_miet_uuid(pk, 'id')).first()
        if va is None:
            return Response({'error': 'Voranmeldung nicht gefunden.'}, status=status.HTTP_404_NOT_FOUND)
        grund = _miet_grund(request.data, 'die Berichtigung')
        vorschau_hash = request.data.get('vorschau_hash')
        if not isinstance(vorschau_hash, str) or not vorschau_hash.strip():
            raise DRFValidationError({'error': 'vorschau_hash erforderlich (zuerst die Vorschau abrufen).'})
        try:
            neu = berichtige_voranmeldung(va, request.user, grund, vorschau_hash.strip())
        except DjVE as e:
            return self._fehlerantwort(e)
        return Response(UStVoranmeldungSerializer(self._queryset().get(pk=neu.pk)).data, status=status.HTTP_201_CREATED)

    @staticmethod
    def _objekte(request) -> list:
        from apps.objekte.models import Objekt
        from rest_framework.exceptions import ValidationError as DRFValidationError
        roh = request.query_params.getlist('objekt') or request.query_params.getlist('objekt_id')
        if not roh:
            raise DRFValidationError({'error': 'objekt erforderlich.'})
        ids = {_miet_uuid(wert, 'objekt') for wert in roh}
        objekte = list(Objekt.objects.filter(pk__in=ids))
        if len(objekte) != len(ids):
            raise DRFValidationError({'error': 'Objekt nicht gefunden.'})
        return objekte

    def _auswertung(self, request):
        """(Auswertung, None) oder (None, 400-Response); Eingabefehler als DRF-400, Fachfehler als {'error': ...}."""
        from django.core.exceptions import ValidationError as DjVE
        from .services.ust_voranmeldung_service import werte_aus
        objekte = self._objekte(request)
        von = _miet_datum(request.query_params.get('von'), 'von')
        bis = _miet_datum(request.query_params.get('bis'), 'bis')
        try:
            return werte_aus(objekte, von, bis), None
        except DjVE as e:
            return None, Response({'error': _miet_fehlertext(e)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=False, methods=['get'], url_path='auswertung')
    def auswertung(self, request):
        ergebnis, fehler = self._auswertung(request)
        if fehler is not None:
            return fehler
        return Response(_dezimal_als_text(ergebnis.als_dict()))

    @action(detail=False, methods=['get'], url_path='auswertung-export')
    def auswertung_export(self, request):
        from .services.ust_voranmeldung_service import ust_voranmeldung_csv
        ergebnis, fehler = self._auswertung(request)
        if fehler is not None:
            return fehler
        response = HttpResponse(
            ust_voranmeldung_csv(ergebnis).encode('utf-8-sig'),
            content_type='text/csv; charset=utf-8-sig',
        )
        response['Content-Disposition'] = (
            f'attachment; filename="ust-voranmeldung-{ergebnis.von:%Y-%m-%d}-{ergebnis.bis:%Y-%m-%d}.csv"'
        )
        return response


class UStFinanzamtZahlungViewSet(viewsets.ViewSet):
    """Zahlungen ans / Erstattungen vom Finanzamt zu USt-Voranmeldungen (Stufe 5a-2b).

    GET  /                  Liste (Query: objekt, zeitraum_von, status)
    GET  <id>/              eine Zahlung
    POST <id>/stornieren/   {grund} (Pflicht): Gegenbuchung zum Originaldatum, Kontoumsatz wieder buchbar

    Angelegt wird eine Zahlung ausschliesslich über den E-Banking-Zweig (``buchungs_typ='ust_finanzamt'``).
    Fehler: 400 {'error': Meldung}, 409 (bereits storniert), 404.
    """
    permission_classes = [IsAuthenticated]

    @staticmethod
    def _queryset():
        from .models import UStFinanzamtZahlung
        return UStFinanzamtZahlung.objects.select_related('objekt', 'erstellt_von', 'storniert_von')

    def list(self, request):
        qs = self._queryset()
        if v := request.query_params.get('objekt'):
            qs = qs.filter(objekt_id=_miet_uuid(v, 'objekt'))
        if v := request.query_params.get('zeitraum_von'):
            qs = qs.filter(zeitraum_von=_miet_datum(v, 'zeitraum_von'))
        if v := request.query_params.get('status'):
            qs = qs.filter(status=v)
        return Response(UStFinanzamtZahlungSerializer(qs.order_by('-datum', '-erstellt_am'), many=True).data)

    def retrieve(self, request, pk=None):
        z = self._queryset().filter(pk=_miet_uuid(pk, 'id')).first()
        if z is None:
            return Response({'error': 'Zahlung nicht gefunden.'}, status=status.HTTP_404_NOT_FOUND)
        return Response(UStFinanzamtZahlungSerializer(z).data)

    @action(detail=True, methods=['post'], url_path='stornieren')
    def stornieren(self, request, pk=None):
        """Finanzamt-Zahlung stornieren. Body: {grund} (Pflicht)."""
        from django.core.exceptions import ValidationError as DjVE
        from .services.ust_finanzamt_zahlung_service import storniere_finanzamt_zahlung
        from .services.ust_voranmeldung_verbuchen_service import UStVoranmeldungKonflikt
        z = self._queryset().filter(pk=_miet_uuid(pk, 'id')).first()
        if z is None:
            return Response({'error': 'Zahlung nicht gefunden.'}, status=status.HTTP_404_NOT_FOUND)
        grund = _miet_grund(request.data)
        try:
            storniere_finanzamt_zahlung(z, request.user, grund)
        except DjVE as e:
            code = status.HTTP_409_CONFLICT if isinstance(e, UStVoranmeldungKonflikt) else status.HTTP_400_BAD_REQUEST
            return Response({'error': _miet_fehlertext(e)}, status=code)
        return Response(UStFinanzamtZahlungSerializer(self._queryset().get(pk=z.pk)).data)
