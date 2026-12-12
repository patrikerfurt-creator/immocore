from decimal import Decimal

from django.core.exceptions import ObjectDoesNotExist
from rest_framework import viewsets, filters, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .models import Abrechnungsart, Konto, Personenkonto, Unterkonto
from .serializers import AbrechnungsartSerializer, KontoSerializer, PersonenkontoSerializer, UnterkontoSerializer
from .services import kontenrahmen_anlegen, musterkontenrahmen_lesen
from apps.personen.services.sepa_mandat import mandate_fuer_evs


class AbrechnungsartViewSet(viewsets.ModelViewSet):
    serializer_class   = AbrechnungsartSerializer
    permission_classes = [IsAuthenticated]
    filter_backends    = [filters.OrderingFilter]
    ordering           = ['code']

    def get_queryset(self):
        qs = Abrechnungsart.objects.select_related('objekt')
        if self.request.query_params.get('objekt'):
            qs = qs.filter(objekt_id=self.request.query_params['objekt'])
        return qs

    def perform_create(self, serializer):
        instance = serializer.save()
        # Für Rücklage II+ (912, 913 ...): passende Sachkonten automatisch anlegen
        code = instance.code
        if code.isdigit() and len(code) == 3:
            reihenfolge = int(code) - 910
            if reihenfolge >= 2:
                from .services import ruecklagen_konten_anlegen
                ruecklagen_konten_anlegen(
                    [{'reihenfolge': reihenfolge}],
                    objekt_id=str(instance.objekt_id),
                )


class KontoViewSet(viewsets.ModelViewSet):
    serializer_class   = KontoSerializer
    permission_classes = [IsAuthenticated]
    filter_backends    = [filters.SearchFilter, filters.OrderingFilter]
    search_fields      = ['kontonummer', 'kontoname']
    ordering_fields    = ['kontonummer', 'kontoart', 'abrechnungsart']
    ordering           = ['kontonummer']

    def get_queryset(self):
        qs = Konto.objects.select_related('wirtschaftsjahr__objekt')
        p = self.request.query_params
        if p.get('wirtschaftsjahr'):
            qs = qs.filter(wirtschaftsjahr_id=p['wirtschaftsjahr'])
        elif p.get('objekt'):
            from apps.objekte.models import Wirtschaftsjahr
            # Konten sind jahresgebunden. Für einen Beleg zählt das Wirtschafts-
            # jahr seines Datums — ohne `jahr` bekäme der Aufrufer die Konten des
            # aktuell offenen Jahres, und eine Vorkontierung aus einem früheren
            # Jahr hätte in der Auswahlliste keine passende Option.
            wj = None
            if p.get('jahr'):
                wj = Wirtschaftsjahr.objects.filter(
                    objekt_id=p['objekt'], jahr=p['jahr'],
                ).first()
            wj = wj or (
                Wirtschaftsjahr.objects.filter(objekt_id=p['objekt'], status='offen')
                .order_by('-jahr').first()
                or Wirtschaftsjahr.objects.filter(objekt_id=p['objekt'])
                .order_by('-jahr').first()
            )
            qs = qs.filter(wirtschaftsjahr=wj) if wj else qs.filter(wirtschaftsjahr__objekt_id=p['objekt'])
        if p.get('kontoart'):
            qs = qs.filter(kontoart=p['kontoart'])
        if p.get('abrechnungsart'):
            qs = qs.filter(abrechnungsart=p['abrechnungsart'])
        if p.get('aktiv') is not None:
            qs = qs.filter(aktiv=p['aktiv'] == 'true')
        return qs

    @action(detail=False, methods=['post'], url_path='weg-vorlage')
    def weg_vorlage(self, request):
        """Lädt Musterkontenrahmen WEG (70 Konten) für ein WJ oder Objekt nach."""
        wj_id     = request.data.get('wirtschaftsjahr') or request.query_params.get('wirtschaftsjahr')
        objekt_id = request.data.get('objekt') or request.query_params.get('objekt')
        if not wj_id and not objekt_id:
            return Response({'error': 'wirtschaftsjahr oder objekt erforderlich'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            result = kontenrahmen_anlegen(wirtschaftsjahr_id=wj_id, objekt_id=objekt_id)
            return Response(result)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=False, methods=['get'], url_path='musterkontenrahmen')
    def musterkontenrahmen(self, request):
        """Liest den Musterkontenrahmen eines Objekttyps (WEG | ZH | SEV) aus der Vorlage-CSV."""
        objekt_typ = request.query_params.get('objekt_typ')
        if objekt_typ not in ('WEG', 'ZH', 'SEV'):
            return Response({'error': 'objekt_typ erforderlich (WEG, ZH oder SEV)'}, status=status.HTTP_400_BAD_REQUEST)
        return Response([
            {
                'kontonummer':         row['kontonummer'],
                'kontoname':           row['kontoname'],
                'abrechnungsart':      row['abrechnungsart'],
                'direktes_buchen':     row['direktes_buchen'] == 'ja',
                'verteilerschluessel': row['verteilerschluessel'],
                'kontoart':            row['kontoart'],
                'arge_konto':          row['arge_konto'] == 'ja',
            }
            for row in musterkontenrahmen_lesen(objekt_typ)
        ])

    @action(detail=False, methods=['get'], url_path='bebuchte')
    def bebuchte(self, request):
        """
        Alle Sachkonten eines Objekts mit mindestens einer Buchung,
        inkl. Soll-/Haben-Summen und Saldo.
        """
        from django.db.models import Q, Sum
        from apps.buchhaltung.models import Buchung

        objekt_id = request.query_params.get('objekt')
        if not objekt_id:
            return Response({'error': 'objekt erforderlich'}, status=status.HTTP_400_BAD_REQUEST)

        # Konten-IDs die in Buchungen vorkommen (soll oder haben)
        buchungen = Buchung.objects.filter(objekt_id=objekt_id)
        if wj_id := request.query_params.get('wirtschaftsjahr'):
            buchungen = buchungen.filter(wirtschaftsjahr_id=wj_id)
        # Stornierte Buchungen bleiben enthalten: Original (Status 'storniert')
        # UND Storno-Gegenbuchung heben sich im Saldo auf. Würde nur das
        # Original ausgeblendet, bliebe die Storno-Hälfte stehen und der Saldo
        # wäre um den Stornobetrag falsch.

        soll_ids = set(
            buchungen.exclude(soll_konto__isnull=True)
            .values_list('soll_konto_id', flat=True)
        )
        haben_ids = set(
            buchungen.exclude(haben_konto__isnull=True)
            .values_list('haben_konto_id', flat=True)
        )
        alle_ids = soll_ids | haben_ids

        if not alle_ids:
            return Response([])

        konten = Konto.objects.filter(id__in=alle_ids).order_by('kontonummer')

        # Pro Kontonummer nur einen Eintrag ausgeben (neuestes WJ gewinnt).
        # Mehrere Konto-Instanzen mit gleicher Nummer entstehen, wenn der
        # Kontenrahmen für mehrere Wirtschaftsjahre desselben Objekts angelegt wurde.
        seen: dict[str, dict] = {}
        for k in konten:
            soll_summe = (
                buchungen.filter(soll_konto=k)
                .aggregate(s=Sum('betrag'))['s'] or Decimal('0.00')
            )
            haben_summe = (
                buchungen.filter(haben_konto=k)
                .aggregate(s=Sum('betrag'))['s'] or Decimal('0.00')
            )
            if k.kontonummer in seen:
                seen[k.kontonummer]['soll_summe'] += float(soll_summe)
                seen[k.kontonummer]['haben_summe'] += float(haben_summe)
                seen[k.kontonummer]['saldo'] = (
                    seen[k.kontonummer]['soll_summe'] - seen[k.kontonummer]['haben_summe']
                )
            else:
                seen[k.kontonummer] = {
                    'id': str(k.id),
                    'kontonummer': k.kontonummer,
                    'kontoname': k.kontoname,
                    'kontoart': k.kontoart,
                    'abrechnungsart': k.abrechnungsart or '',
                    'soll_summe': float(soll_summe),
                    'haben_summe': float(haben_summe),
                    'saldo': float(soll_summe - haben_summe),
                }
        result = list(seen.values())

        return Response(result)

    @action(detail=True, methods=['get'], url_path='kontoauszug')
    def kontoauszug(self, request, pk=None):
        """
        Buchungen eines Sachkontos chronologisch mit laufendem Saldo.
        Soll-Buchungen: dieses Konto auf Soll-Seite (Belastung).
        Haben-Buchungen: dieses Konto auf Haben-Seite (Gutschrift).
        """
        from django.db.models import Q
        from apps.buchhaltung.models import Buchung

        konto = self.get_object()

        # Stornierte Buchungen bleiben enthalten: Original (Status 'storniert')
        # und Storno-Gegenbuchung gehören beide ins Kontoblatt und saldieren
        # auf null. Nur das Original auszublenden würde die Storno-Hälfte stehen
        # lassen und den Saldo um den Stornobetrag verfälschen.
        qs = Buchung.objects.filter(
            Q(soll_konto=konto) | Q(haben_konto=konto),
            objekt=konto.objekt,
        )
        if wj_id := request.query_params.get('wirtschaftsjahr'):
            qs = qs.filter(wirtschaftsjahr_id=wj_id)
        buchungen = qs.select_related(
            'soll_konto', 'haben_konto',
            'soll_unterkonto', 'personenkonto',
            'buchungsart',
        ).order_by('buchungsdatum', 'erstellt_am')

        saldo = Decimal('0.00')
        positionen = []
        for b in buchungen:
            ist_soll = b.soll_konto_id == konto.pk
            if ist_soll:
                soll = b.betrag
                haben = Decimal('0.00')
                # Gegenkonto: haben_konto, Personenkonto oder Unterkonto
                if b.haben_konto:
                    gegenkonto = f"{b.haben_konto.kontonummer} {b.haben_konto.kontoname}"
                elif b.personenkonto:
                    gegenkonto = f"{b.personenkonto.kontonummer} {b.personenkonto.eigentuemer.name}"
                else:
                    gegenkonto = '—'
            else:
                soll = Decimal('0.00')
                haben = b.betrag
                # Gegenkonto: soll_konto oder soll_unterkonto
                if b.soll_unterkonto:
                    uk = b.soll_unterkonto
                    gegenkonto = f"{uk.volle_kontonummer} {uk.bezeichnung}"
                elif b.soll_konto:
                    gegenkonto = f"{b.soll_konto.kontonummer} {b.soll_konto.kontoname}"
                elif b.personenkonto:
                    gegenkonto = f"{b.personenkonto.kontonummer} {b.personenkonto.eigentuemer.name}"
                else:
                    gegenkonto = '—'

            saldo += soll - haben
            bu_nr = b.belegnr or f'BU-{str(b.id)[:8].upper()}'
            positionen.append({
                'id': str(b.id),
                'bu_nr': bu_nr,
                'buchungsdatum': str(b.buchungsdatum),
                'buchungstext': b.buchungstext,
                'gegenkonto': gegenkonto,
                'soll': float(soll) if soll else None,
                'haben': float(haben) if haben else None,
                'saldo': float(saldo),
                # Für die Frontend-Kennzeichnung stornierter Buchungen
                # (Original) bzw. Storno-Gegenbuchungen im Kontoblatt.
                'status': b.status,
                'ist_storno': b.storno_von_id is not None,
            })

        return Response({
            'konto': {
                'id': str(konto.id),
                'kontonummer': konto.kontonummer,
                'kontoname': konto.kontoname,
            },
            'saldo_gesamt': float(saldo),
            'positionen': positionen,
        })


def _sepa_mandat_data(mandat):
    if not mandat:
        return None
    return {
        'id': str(mandat.id),
        'mandatsreferenz': mandat.mandatsreferenz,
        'iban': mandat.iban,
        'bic': mandat.bic,
        'unterzeichnet_am': str(mandat.unterzeichnet_am),
        'aktiv': mandat.aktiv,
    }


MIETERKONTO_NICHT_BEBUCHBAR = 'Mieterkonten: Diese Buchung ist nicht möglich. Zahlungseingänge werden über die Mietzahlung gebucht; Abgang und Saldovortrag sind für Mieterkonten gesperrt. Saldovortrag für Mieter unter Mieterkonto → Saldovortrag.'


def _mieterkonto_sperre(pk_obj):
    """
    Sperre für Buchungswege, die Mieterkonten nicht kennen (Abgang, Saldovortrag; Zahlungseingang läuft seit 4a über den Miet-Zahlungs-Service).

    Gibt eine 400-Response zurück, wenn das Konto ein Mieterkonto ist
    (kein Eigentumsverhältnis-Anker), sonst None. Wird VOR jeder
    Datenänderung aufgerufen.
    """
    if pk_obj.vertrag_id is None:
        return Response(
            {'error': MIETERKONTO_NICHT_BEBUCHBAR},
            status=status.HTTP_400_BAD_REQUEST,
        )
    return None


def _mieter_zahlungseingang(request, pk_obj):
    """
    Zahlungseingang auf einem Mieterkonto (Stufe 4a-3): leitet auf den Miet-Zahlungs-Service um.

    Body wie beim Eigentuemer: { bank_sachkonto_id, betrag, buchungsdatum, buchungstext?,
    sollstellungs_ids? (MietSollstellung-UUIDs), idempotenz_schluessel? }. ``wirtschaftsjahr_id`` entfaellt
    (das Wirtschaftsjahr ergibt sich strikt aus dem Datum). Antwort: die MietZahlung (201).
    """
    from datetime import date
    from decimal import Decimal, InvalidOperation
    from django.core.exceptions import ValidationError as DjValidationError
    from apps.buchhaltung.models import MietZahlung
    from apps.buchhaltung.serializers import MietZahlungSerializer
    from apps.buchhaltung.services.miet_zahlung_service import erfasse_miet_zahlung
    from apps.konten.models import Konto

    bank_konto_id = request.data.get('bank_sachkonto_id')
    betrag_raw = request.data.get('betrag')
    datum_raw = request.data.get('buchungsdatum')
    if not bank_konto_id or not betrag_raw or not datum_raw:
        return Response(
            {'error': 'bank_sachkonto_id, betrag und buchungsdatum sind erforderlich'},
            status=status.HTTP_400_BAD_REQUEST,
        )
    try:
        betrag = Decimal(str(betrag_raw))
        if not betrag.is_finite() or betrag <= 0:
            raise ValueError
    except (ValueError, InvalidOperation):
        return Response({'error': 'Ungültiger Betrag'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        datum = date.fromisoformat(str(datum_raw).strip()[:10])
    except ValueError:
        return Response({'error': 'Ungültiges Buchungsdatum (Format YYYY-MM-DD).'}, status=status.HTTP_400_BAD_REQUEST)
    ids = request.data.get('sollstellungs_ids') or None
    if ids is not None and not isinstance(ids, list):
        return Response({'error': 'sollstellungs_ids muss eine Liste sein.'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        bank_konto = Konto.objects.get(pk=bank_konto_id)
    except (Konto.DoesNotExist, ValueError, DjValidationError):
        return Response({'error': 'Sachkonto nicht gefunden'}, status=status.HTTP_404_NOT_FOUND)

    try:
        zahlung = erfasse_miet_zahlung(
            personenkonto=pk_obj, bank_sachkonto=bank_konto, betrag=betrag, zahlungsdatum=datum,
            user=request.user, buchungstext=request.data.get('buchungstext', '') or '',
            sollstellungs_ids=ids, idempotenz_schluessel=request.data.get('idempotenz_schluessel') or None,
            quelle='manuell',
        )
    except DjValidationError as exc:
        return Response({'error': ' '.join(exc.messages)}, status=status.HTTP_400_BAD_REQUEST)
    zahlung = MietZahlungSerializer.mit_relationen(MietZahlung.objects.all()).get(pk=zahlung.pk)
    return Response(MietZahlungSerializer(zahlung).data, status=status.HTTP_201_CREATED)


def _filter_debitor(qs, params):
    """
    Optionale Filter `debitor_typ=eigentuemer|mieter` und `ust=true|false`.

    `ust` wirkt nur auf Mieterkonten (mietvertrag__umsatzsteuer_option);
    Eigentümerkonten werden dadurch ausgeschlossen. Ohne Parameter bleibt
    das QuerySet unverändert.
    """
    if params.get('debitor_typ'):
        qs = qs.filter(debitor_typ=params['debitor_typ'])
    ust = params.get('ust')
    if ust is not None and ust != '':
        qs = qs.filter(mietvertrag__umsatzsteuer_option=ust.lower() in ('true', '1', 'ja'))
    return qs


class PersonenkontoViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class   = PersonenkontoSerializer
    permission_classes = [IsAuthenticated]
    filter_backends    = [filters.OrderingFilter]
    ordering           = ['kontonummer']

    def get_queryset(self):
        qs = Personenkonto.objects.select_related(
            'objekt', 'eigentuemer', 'vertrag', 'mietvertrag'
        ).prefetch_related('unterkonten')
        p = self.request.query_params
        if p.get('objekt'):
            qs = qs.filter(objekt_id=p['objekt'])
        if p.get('status'):
            qs = qs.filter(status=p['status'])
        return _filter_debitor(qs, p)

    @action(detail=False, methods=['get'], url_path='mit-saldo')
    def mit_saldo(self, request):
        """
        Gibt alle Personenkonten eines Objekts zurück inkl. Saldo.
        Soll = Nebenbuch (HausgeldSollstellung.soll_betrag, nicht storniert).
        Haben = Zahlungseingänge (Buchung mit soll_konto gesetzt, verknüpft via Personenkonto).

        Vorzeichen aus Eigentümersicht (wie ein Bankkonto):
        saldo_offen < 0 = Rückstand (weniger gezahlt als gefordert),
        saldo_offen > 0 = Guthaben.
        """
        from .services.personenkonto_service import saldi_je_personenkonto

        objekt_id = request.query_params.get('objekt')
        if not objekt_id:
            return Response({'error': 'objekt erforderlich'}, status=status.HTTP_400_BAD_REQUEST)

        pks = (
            Personenkonto.objects
            .filter(objekt_id=objekt_id)
            .select_related(
                'eigentuemer', 'vertrag__person', 'vertrag__einheit',
                'mietvertrag__einheit', 'mietvertrag__mieter',
            )
            .order_by('kontonummer')
        )
        pks = _filter_debitor(pks, request.query_params)

        wj_id = request.query_params.get('wirtschaftsjahr')
        salden = saldi_je_personenkonto(pks, wirtschaftsjahr_id=wj_id)
        # Mandate gibt es nur für Eigentumsverhältnisse; Mieterkonten haben keins.
        mandate = mandate_fuer_evs([pk.vertrag for pk in pks if pk.vertrag_id])

        result = []
        for pk in pks:
            saldo = salden[pk.id]['saldo']
            einheit_nr = ''
            try:
                einheit_nr = pk.einheit.einheit_nr
            except Exception:
                pass
            result.append({
                'id': str(pk.id),
                'vertrag_id': str(pk.vertrag_id) if pk.vertrag_id else None,
                'kontonummer': pk.kontonummer,
                'eigentuemer_id': str(pk.eigentuemer.id),
                'eigentuemer_name': pk.eigentuemer.name,
                'eigentuemer_ibans': pk.eigentuemer.ibans or [],
                'einheit_nr': einheit_nr,
                'status': pk.status,
                'saldo_offen': float(saldo),
                'sepa_mandat': _sepa_mandat_data(mandate.get(pk.vertrag_id)) if pk.vertrag_id else None,
                'debitor_typ': pk.debitor_typ,
                'mietvertrag_id': str(pk.mietvertrag_id) if pk.mietvertrag_id else None,
                'umsatzsteuer_option': pk.mietvertrag.umsatzsteuer_option if pk.mietvertrag_id else None,
            })

        return Response(result)

    @action(detail=True, methods=['get'], url_path='kontoauszug')
    def kontoauszug(self, request, pk=None):
        """
        Kontoauszug eines Personenkontos (Debitorensicht).
        Soll  = Forderungen aus dem Nebenbuch (HausgeldSollstellung).
        Haben = Zahlungseingänge (Buchung, verknüpft via Personenkonto oder SollstellungZahlung).
        Beide Listen werden nach Datum gemischt und chronologisch sortiert.

        Stornierte Sollstellungen werden mit ausgeliefert (storniert=True) —
        ohne Saldowirkung, aber nachvollziehbar (z.B. Storni aus einem
        Eigentümerwechsel). Der Saldo bleibt dadurch unverändert.

        Vorzeichen aus Eigentümersicht: negativer Saldo = Rückstand,
        positiver Saldo = Guthaben.
        """
        from .services.personenkonto_service import baue_kontoauszug

        return Response(baue_kontoauszug(
            self.get_object(),
            wirtschaftsjahr_id=request.query_params.get('wirtschaftsjahr'),
        ))

    @action(detail=True, methods=['get'], url_path='buchung-detail')
    def buchung_detail(self, request, pk=None):
        """
        Gibt die Teilbuchungen einer Gesamt-Buchung zurück (Abrechnungsarten-Aufschlüsselung).
        Query-Parameter: buchung_id=<UUID der Gesamt-Buchung>
        """
        from apps.buchhaltung.models import Buchung

        buchung_id = request.query_params.get('buchung_id')
        if not buchung_id:
            return Response({'error': 'buchung_id erforderlich'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            gesamt = Buchung.objects.get(pk=buchung_id, parent_buchung__isnull=True)
        except Buchung.DoesNotExist:
            return Response({'error': 'Buchung nicht gefunden'}, status=status.HTTP_404_NOT_FOUND)

        teilbuchungen = (
            gesamt.teilbuchungen
            .select_related('haben_konto', 'soll_unterkonto', 'buchungsart')
            .order_by('soll_unterkonto__suffix')
        )

        # Getilgten offenen Posten je Teilbuchung ermitteln.
        # SollstellungZahlung hängt an der Kopfbuchung, nicht an den einzelnen
        # Teilbuchungen — über Abrechnungsart + Betrag ist die Zuordnung aber
        # eindeutig. Ohne diese Angabe sind mehrere Teilbuchungen auf dasselbe
        # Erlöskonto (z.B. laufender Monat + Nachtilgung eines Vormonats) in der
        # Oberfläche nicht unterscheidbar.
        from apps.buchhaltung.models import SollstellungZahlung
        from .services import ordne_zahlungen_teilbuchungen_zu

        teilbuchungen = list(teilbuchungen)
        zahlungen = list(
            SollstellungZahlung.objects
            .filter(buchung=gesamt)
            .select_related('sollstellung', 'split')
        )
        op_je_teilbuchung = ordne_zahlungen_teilbuchungen_zu(teilbuchungen, zahlungen)

        positionen = []
        for t in teilbuchungen:
            uk = t.soll_unterkonto
            zahlung = op_je_teilbuchung.get(t.id)
            ss = zahlung.sollstellung if zahlung else None
            positionen.append({
                'id': str(t.id),
                'soll_unterkonto': uk.volle_kontonummer if uk else None,
                'soll_unterkonto_bezeichnung': uk.bezeichnung if uk else '',
                'haben_konto': t.haben_konto.kontonummer if t.haben_konto else '',
                'haben_konto_name': t.haben_konto.kontoname if t.haben_konto else '',
                'ba': t.buchungsart.kuerzel if t.buchungsart else '',
                'betrag': float(t.betrag),
                'op_nummer': ss.opos_nr if ss else None,
                'op_periode': str(ss.periode) if ss else None,
                'op_status': ss.status_cached if ss else None,
            })

        return Response({
            'bu_nr': gesamt.belegnr,
            'buchungsdatum': str(gesamt.buchungsdatum),
            'gesamt_betrag': float(gesamt.betrag),
            'positionen': positionen,
        })

    @action(detail=True, methods=['get'], url_path='sollstellung-detail')
    def sollstellung_detail(self, request, pk=None):
        """
        Gibt die Abrechnungsarten-Aufteilung (SollstellungSplit) einer
        Hausgeld-Sollstellung zurück — die Soll-Seite des Kontoauszugs.
        Je Split: Abrechnungsart (900/911/912…), Erlöskonto, Soll-Betrag und
        der darauf bereits getilgte Ist-Betrag.
        Query-Parameter: sollstellung_id=<UUID der HausgeldSollstellung>
        """
        from .services.personenkonto_service import miet_sollstellung_detail, sollstellungen_fuer

        ss_id = request.query_params.get('sollstellung_id')
        if not ss_id:
            return Response({'error': 'sollstellung_id erforderlich'}, status=status.HTTP_400_BAD_REQUEST)

        pk_obj = self.get_object()
        if pk_obj.vertrag_id is None:
            # Mieterkonto: Detail einer MietSollstellung (Positionen netto/USt/brutto)
            detail = miet_sollstellung_detail(pk_obj, ss_id)
            if detail is None:
                return Response({'error': 'Sollstellung nicht gefunden'}, status=status.HTTP_404_NOT_FOUND)
            return Response(detail)
        try:
            ss = (
                sollstellungen_fuer(pk_obj)
                .select_related('eigentumsverhaeltnis')
                .prefetch_related('splits__ba', 'splits__erloeskonto')
                .get(pk=ss_id)
            )
        except ObjectDoesNotExist:
            return Response({'error': 'Sollstellung nicht gefunden'}, status=status.HTTP_404_NOT_FOUND)

        splits = sorted(ss.splits.all(), key=lambda s: (s.ba.kuerzel if s.ba else ''))
        positionen = [{
            'id': str(s.id),
            'ba': s.ba.kuerzel if s.ba else '',
            'ba_bezeichnung': s.ba.bezeichnung if s.ba else '',
            'erloeskonto': s.erloeskonto.kontonummer if s.erloeskonto else '',
            'erloeskonto_name': s.erloeskonto.kontoname if s.erloeskonto else '',
            'betrag': float(s.betrag),
            'ist_betrag_split': float(s.ist_betrag_split),
        } for s in splits]

        return Response({
            'opos_nr': ss.opos_nr,
            'periode': str(ss.periode),
            'soll_betrag': float(ss.soll_betrag),
            'ist_betrag': float(ss.ist_betrag),
            'status': 'storniert' if ss.storniert_am is not None else ss.status_cached,
            'positionen': positionen,
        })


    @action(detail=True, methods=['post'], url_path='zahlungseingang')
    def zahlungseingang(self, request, pk=None):
        """
        Bucht einen manuellen Zahlungseingang gegen offene Sollstellungen im Nebenbuch.
        Body: { bank_sachkonto_id, betrag, buchungsdatum, buchungstext?, wirtschaftsjahr_id? }
        """
        from decimal import Decimal
        from apps.buchhaltung.services.zahlungs_zuordnung_service import verrechne_eingang_manuell
        from apps.konten.models import Konto
        from apps.objekte.models import Wirtschaftsjahr

        pk_obj = self.get_object()
        if pk_obj.ist_mieterkonto:
            return _mieter_zahlungseingang(request, pk_obj)
        if (sperre := _mieterkonto_sperre(pk_obj)) is not None:
            return sperre

        bank_konto_id      = request.data.get('bank_sachkonto_id')
        betrag_raw         = request.data.get('betrag')
        buchungsdatum      = request.data.get('buchungsdatum')
        buchungstext       = request.data.get('buchungstext', '')
        wj_id              = request.data.get('wirtschaftsjahr_id')
        sollstellungs_ids  = request.data.get('sollstellungs_ids') or None

        if not bank_konto_id or not betrag_raw or not buchungsdatum:
            return Response(
                {'error': 'bank_sachkonto_id, betrag und buchungsdatum sind erforderlich'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            betrag = Decimal(str(betrag_raw))
            if betrag <= 0:
                raise ValueError
        except (ValueError, Exception):
            return Response({'error': 'Ungültiger Betrag'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            bank_konto = Konto.objects.get(pk=bank_konto_id)
        except Konto.DoesNotExist:
            return Response({'error': 'Sachkonto nicht gefunden'}, status=status.HTTP_404_NOT_FOUND)

        wj = None
        if wj_id:
            wj = Wirtschaftsjahr.objects.filter(pk=wj_id).first()
        if not wj:
            # Strikt aus dem Buchungsdatum. Ein Fallback auf das neueste offene
            # Wirtschaftsjahr würde Zahlungen aus einem Vorjahr im laufenden Jahr
            # verbuchen — die Kontoblätter des Buchungsjahres blieben unvollständig.
            jahr = str(buchungsdatum)[:4]
            wj = Wirtschaftsjahr.objects.filter(objekt=pk_obj.objekt, jahr=jahr).first()
        if not wj:
            return Response(
                {'error': f'Kein Wirtschaftsjahr {str(buchungsdatum)[:4]} am Objekt — '
                          f'Zahlung vom {buchungsdatum} kann nicht in ein anderes WJ gebucht werden.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            buchung = verrechne_eingang_manuell(
                personenkonto=pk_obj,
                bank_sachkonto=bank_konto,
                betrag=betrag,
                buchungsdatum=buchungsdatum,
                buchungstext=buchungstext,
                wirtschaftsjahr=wj,
                user=request.user,
                sollstellungs_ids=sollstellungs_ids,
            )
        except Exception as exc:
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response({
            'buchung_id': str(buchung.id),
            'betrag': float(buchung.betrag),
            'nachricht': f'Zahlungseingang {float(betrag):.2f} EUR erfolgreich gebucht.',
        }, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'], url_path='abgang')
    def abgang(self, request, pk=None):
        """
        Bucht einen Abgang (Erstattung/Rückzahlung) auf ein Personenkonto.
        Buchungssatz: Soll Bankkonto (18xxx) / Haben Personenkonto
        Body: { bank_sachkonto_id, betrag, buchungsdatum, buchungstext?, buchungsart_id? }
        """
        from decimal import Decimal
        from apps.buchhaltung.models import Buchung, Buchungsart
        from apps.konten.models import Konto
        from apps.objekte.models import Wirtschaftsjahr

        pk_obj        = self.get_object()
        if (sperre := _mieterkonto_sperre(pk_obj)) is not None:
            return sperre
        bank_konto_id = request.data.get('bank_sachkonto_id')
        betrag_raw    = request.data.get('betrag')
        buchungsdatum = request.data.get('buchungsdatum')
        buchungstext  = request.data.get('buchungstext', '')
        ba_id         = request.data.get('buchungsart_id')

        if not bank_konto_id or not betrag_raw or not buchungsdatum:
            return Response(
                {'error': 'bank_sachkonto_id, betrag und buchungsdatum sind erforderlich'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            betrag = Decimal(str(betrag_raw))
            if betrag <= 0:
                raise ValueError
        except (ValueError, Exception):
            return Response({'error': 'Ungültiger Betrag'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            bank_konto = Konto.objects.get(pk=bank_konto_id)
        except Konto.DoesNotExist:
            return Response({'error': 'Sachkonto nicht gefunden'}, status=status.HTTP_404_NOT_FOUND)

        ba = Buchungsart.objects.filter(pk=ba_id).first() if ba_id else None

        obj = pk_obj.objekt
        wj = (
            Wirtschaftsjahr.objects.filter(objekt=obj, status='offen').order_by('-jahr').first()
            or Wirtschaftsjahr.objects.filter(objekt=obj).order_by('-jahr').first()
        )

        try:
            buchung = Buchung.objects.create(
                objekt=obj,
                buchungsart=ba,
                betrag=betrag,
                soll_konto=bank_konto,
                haben_konto=None,
                personenkonto=pk_obj,
                buchungsdatum=buchungsdatum,
                belegdatum=buchungsdatum,
                buchungstext=buchungstext or 'Abgang / Erstattung',
                wirtschaftsjahr=wj,
                status='festgeschrieben',
                erstellt_von=request.user,
            )
        except Exception as exc:
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response({
            'buchung_id': str(buchung.id),
            'betrag': float(buchung.betrag),
            'nachricht': f'Abgang {float(betrag):.2f} EUR erfolgreich gebucht.',
        }, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'], url_path='saldovortrag')
    def saldovortrag(self, request, pk=None):
        """
        Bucht einen Saldovortrag (Debitoren-Anfangssaldo) auf ein Personenkonto.
        Erzeugt offenen Posten (typ='saldovortrag', BA 99) + Sachkontenbuchung je
        Abrechnungsart gegen 90080. richtung='soll' (Nachforderung) | 'haben' (Guthaben).
        Body: { richtung, buchungsdatum, buchungstext?, wirtschaftsjahr_id?,
                zeilen: [{ ba_nr, betrag }, ...] }
        """
        from django.core.exceptions import ValidationError
        from apps.buchhaltung.services.saldovortrag_service import buche_saldovortrag
        from apps.objekte.models import Wirtschaftsjahr

        pk_obj        = self.get_object()
        if (sperre := _mieterkonto_sperre(pk_obj)) is not None:
            return sperre
        richtung      = request.data.get('richtung')
        buchungsdatum = request.data.get('buchungsdatum')
        buchungstext  = request.data.get('buchungstext', '')
        wj_id         = request.data.get('wirtschaftsjahr_id')
        zeilen        = request.data.get('zeilen') or []

        if not richtung or not buchungsdatum or not zeilen:
            return Response(
                {'error': 'richtung, buchungsdatum und mindestens eine Zeile sind erforderlich'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        wj = Wirtschaftsjahr.objects.filter(pk=wj_id).first() if wj_id else None

        try:
            ergebnis = buche_saldovortrag(
                personenkonto=pk_obj,
                stichtag=buchungsdatum,
                richtung=richtung,
                zeilen=zeilen,
                user=request.user,
                wirtschaftsjahr=wj,
                buchungstext=buchungstext,
            )
        except ValidationError as exc:
            return Response({'error': '; '.join(exc.messages)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as exc:
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response({
            **ergebnis,
            'soll_betrag': float(ergebnis['soll_betrag']),
            'nachricht': f'Saldovortrag ({richtung}) gebucht — OPOS {ergebnis["opos_nr"]}, '
                         f'{ergebnis["anzahl_buchungen"]} Buchung(en) gegen 90080.',
        }, status=status.HTTP_201_CREATED)


class UnterkontoViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class   = UnterkontoSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = Unterkonto.objects.select_related('personenkonto')
        if self.request.query_params.get('personenkonto'):
            qs = qs.filter(personenkonto_id=self.request.query_params['personenkonto'])
        return qs
