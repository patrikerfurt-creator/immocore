"""
Saldo-Berechnung je Personenkonto (Debitorensicht).

Einzige Stelle, an der Soll (Nebenbuch: `HausgeldSollstellung`) und Haben
(Sachbuch: `Buchung`) für die Debitorenansicht zusammengeführt werden.
Sowohl die interne Ansicht (`PersonenkontoViewSet.mit_saldo`) als auch die
Portal-Endpunkte (`apps.portal.views_konto`) rufen ausschließlich diese
Funktion auf — eine zweite, eigene Rechnung würde früher oder später von
hier abweichen, und ein Eigentümer, der zwei unterschiedliche Salden sieht,
ruft an.

Extrahiert aus `PersonenkontoViewSet.mit_saldo` (reines Refactoring, keine
Verhaltensänderung): Filter und Gruppierung sind identisch geblieben, nur
`soll_je_typ` ist neu dazugekommen — dieselbe Query, zusätzlich nach
`sollstellungs_typ` gruppiert, damit eine Aufschlüsselung (Portal) exakt
dieselben Zahlen benutzt wie der Gesamtsaldo.
"""
from decimal import Decimal
from uuid import UUID

from django.db.models import Sum


def sollstellungen_fuer(personenkonto):
    """
    Zentrale Auflösung Personenkonto -> Sollstellungen (Nebenbuch).

    Eigentümerkonto: alle `HausgeldSollstellung` seines Eigentumsverhältnisses.
    Mieterkonto (`vertrag_id` ist None): alle `MietSollstellung` seines Mietvertrags
    (auch stornierte) — ein anderes Modell als beim Eigentümerkonto. Ein Filter
    `eigentumsverhaeltnis=None` würde zu `IS NULL` und damit zu falschen Treffern
    führen; deshalb gibt es nie Hausgeld-Zeilen für Mieterkonten.
    """
    from apps.buchhaltung.models import HausgeldSollstellung, MietSollstellung

    if personenkonto.vertrag_id:
        return HausgeldSollstellung.objects.filter(
            eigentumsverhaeltnis_id=personenkonto.vertrag_id
        )
    if personenkonto.mietvertrag_id:
        return MietSollstellung.objects.filter(mietvertrag_id=personenkonto.mietvertrag_id)
    return HausgeldSollstellung.objects.none()


def miet_sollstellung_detail(personenkonto, sollstellung_id) -> dict | None:
    """
    Detail einer Miet-Sollstellung eines Mieterkontos (Positionen netto/USt/brutto).

    Gibt None zurück, wenn die Sollstellung nicht zu diesem Konto gehört (oder die ID
    keine UUID ist) — die Ansicht macht daraus 404.
    """
    from apps.buchhaltung.models import MietSollstellung

    if not personenkonto.mietvertrag_id:
        return None
    try:
        ss_uuid = UUID(str(sollstellung_id))
    except ValueError:
        return None
    ss = (
        MietSollstellung.objects
        .filter(mietvertrag_id=personenkonto.mietvertrag_id, pk=ss_uuid)
        .prefetch_related('positionen__ba', 'positionen__erloeskonto')
        .first()
    )
    if ss is None:
        return None
    positionen = [{
        'id': str(p.id),
        'ba': p.ba.kuerzel,
        'ba_bezeichnung': p.ba.bezeichnung,
        'erloeskonto': p.erloeskonto.kontonummer,
        'erloeskonto_name': p.erloeskonto.kontoname,
        'netto': float(p.netto),
        'ust_satz': float(p.ust_satz) if p.ust_satz is not None else None,
        'ust_betrag': float(p.ust_betrag),
        'brutto': float(p.brutto),
        'betrag': float(p.brutto),
        'ist_betrag_split': float(p.ist_betrag_split),
    } for p in sorted(ss.positionen.all(), key=lambda p: p.ba.nr)]
    return {
        'opos_nr': ss.opos_nr,
        'sollstellungs_typ': ss.typ,
        'periode': str(ss.periode),
        'leistung_von': str(ss.leistung_von),
        'leistung_bis': str(ss.leistung_bis),
        'buchungsmethode': ss.buchungsmethode,
        'summe_netto': float(ss.summe_netto),
        'summe_ust': float(ss.summe_ust),
        'summe_brutto': float(ss.summe_brutto),
        'soll_betrag': float(ss.summe_brutto),
        'ist_betrag': float(ss.ist_betrag),
        'status': ss.status,
        'positionen': positionen,
    }


def _auszahlungen_je_mietvertrag(mv_ids, jahr: int | None) -> dict:
    """GA-3: Summe der AKTIVEN Guthaben-Auszahlungen je Mietvertrag (``MietGuthabenAuszahlung.betrag``), optional nur ``datum__year == jahr``."""
    from apps.buchhaltung.models import MietGuthabenAuszahlung

    qs = MietGuthabenAuszahlung.objects.filter(mietvertrag_id__in=mv_ids, status='aktiv')
    if jahr is not None:
        qs = qs.filter(datum__year=jahr)
    return dict(qs.values('mietvertrag_id').annotate(s=Sum('betrag')).values_list('mietvertrag_id', 's'))


def saldi_je_personenkonto(personenkonten, *, wirtschaftsjahr_id: str | None = None) -> dict[UUID, dict]:
    """
    Berechnet Soll, Haben und Saldo je Personenkonto.

    Soll  = Nebenbuch: Summe `HausgeldSollstellung.soll_betrag` je
            zugehörigem Eigentumsverhältnis, nicht stornierte Sollstellungen,
            optional auf ein Wirtschaftsjahr (über `periode__year`) eingegrenzt.
    Haben = Sachbuch: Summe `Buchung.betrag` je Personenkonto, nur
            Kopfbuchungen mit gesetztem `soll_konto` (Zahlungseingänge),
            ohne stornierte Buchungen, optional auf ein Wirtschaftsjahr
            eingegrenzt.

    Mieterkonten (Stufe 4a): Soll = Brutto der nicht stornierten `MietSollstellung`,
    Haben = Summe der aktiven `MietZahlung.betrag` (Filter nach Zahlungsdatum, nicht nach
    Periode). Eine Überzahlung (Guthaben) ist damit als positiver Saldo sichtbar. Eine Guthaben-
    Auszahlung an den Mieter (GA-3) wirkt im Soll (Summe der aktiven `MietGuthabenAuszahlung`,
    Filter `datum__year`; `soll_je_typ['guthaben_auszahlung']`): die Rueckzahlung baut das Guthaben ab.

    Vorzeichen aus Eigentümersicht (wie ein Bankkonto):
    saldo < 0 = Rückstand (weniger gezahlt als gefordert),
    saldo > 0 = Guthaben.

    Gibt `{personenkonto_id: {'soll', 'haben', 'saldo', 'soll_je_typ'}}` zurück.
    `soll_je_typ` ist `{sollstellungs_typ: Decimal}` — dieselbe Soll-Query,
    zusätzlich nach Typ gruppiert.
    """
    from apps.buchhaltung.models import Buchung, HausgeldSollstellung, MietSollstellung

    personenkonten = list(personenkonten)
    ev_ids = [pk.vertrag_id for pk in personenkonten if pk.vertrag_id]
    mv_ids = [pk.mietvertrag_id for pk in personenkonten if pk.mietvertrag_id]
    pk_ids = [pk.id for pk in personenkonten]

    # Soll aus Nebenbuch: Summe der nicht-stornierten Sollstellungen je EV
    ss_qs = (
        HausgeldSollstellung.objects
        .filter(eigentumsverhaeltnis_id__in=ev_ids, storniert_am__isnull=True)
    )
    if wirtschaftsjahr_id:
        from apps.objekte.models import Wirtschaftsjahr
        try:
            wj = Wirtschaftsjahr.objects.get(pk=wirtschaftsjahr_id)
            ss_qs = ss_qs.filter(periode__year=wj.jahr)
        except Wirtschaftsjahr.DoesNotExist:
            pass

    soll_per_ev = dict(
        ss_qs.values('eigentumsverhaeltnis_id')
        .annotate(s=Sum('soll_betrag'))
        .values_list('eigentumsverhaeltnis_id', 's')
    )

    soll_je_typ_per_ev: dict = {}
    for zeile in (
        ss_qs.values('eigentumsverhaeltnis_id', 'sollstellungs_typ')
        .annotate(s=Sum('soll_betrag'))
    ):
        soll_je_typ_per_ev.setdefault(zeile['eigentumsverhaeltnis_id'], {})[
            zeile['sollstellungs_typ']
        ] = zeile['s']

    # Mieterkonten (Stufe 4a, J3): Soll = Brutto der nicht stornierten Miet-Sollstellungen,
    # Haben = Summe der aktiven Mietzahlungen (inkl. Guthaben; WJ-Filter nach Zahlungsdatum,
    # nicht nach Periode). `ist_betrag` ist nur noch die OP-Zuordnung, nie das Haben.
    soll_per_mv: dict = {}
    haben_per_mv: dict = {}
    soll_je_typ_per_mv: dict = {}
    if mv_ids:
        from apps.buchhaltung.models import MietZahlung
        ms_qs = MietSollstellung.objects.filter(mietvertrag_id__in=mv_ids, storniert_am__isnull=True)
        mz_qs = MietZahlung.objects.filter(mietvertrag_id__in=mv_ids, status='aktiv')
        jahr_mv = None                                      # Wirtschaftsjahr fuer die Auszahlungen (datum__year); None = alle
        if wirtschaftsjahr_id:
            from apps.objekte.models import Wirtschaftsjahr
            try:
                wj_ms = Wirtschaftsjahr.objects.get(pk=wirtschaftsjahr_id)
                ms_qs = ms_qs.filter(periode__year=wj_ms.jahr)
                mz_qs = mz_qs.filter(zahlungsdatum__year=wj_ms.jahr)
                jahr_mv = wj_ms.jahr
            except Wirtschaftsjahr.DoesNotExist:
                pass
        for zeile in ms_qs.values('mietvertrag_id', 'typ').annotate(s=Sum('summe_brutto')):
            mv = zeile['mietvertrag_id']
            soll_per_mv[mv] = soll_per_mv.get(mv, Decimal('0')) + zeile['s']
            soll_je_typ_per_mv.setdefault(mv, {})[zeile['typ']] = zeile['s']
        for mv, summe in _auszahlungen_je_mietvertrag(mv_ids, jahr_mv).items():
            soll_per_mv[mv] = soll_per_mv.get(mv, Decimal('0')) + summe        # GA-3: Guthaben-Auszahlung wirkt im Soll (N48)
            soll_je_typ_per_mv.setdefault(mv, {})['guthaben_auszahlung'] = summe
        haben_per_mv = dict(
            mz_qs.values('mietvertrag_id').annotate(s=Sum('betrag')).values_list('mietvertrag_id', 's')
        )

    # Haben aus Buchungen (Zahlungseingänge). Buchungen mit `miet_sollstellung` (Sachbuchungen
    # und Storno-Gegenbuchungen einer Miet-Sollstellung) sind keine Zahlungen.
    haben_qs = (
        Buchung.objects
        .filter(personenkonto_id__in=pk_ids, soll_konto__isnull=False, parent_buchung__isnull=True,
                miet_sollstellung__isnull=True)
        .exclude(status='storniert')
    )
    if wirtschaftsjahr_id:
        haben_qs = haben_qs.filter(wirtschaftsjahr_id=wirtschaftsjahr_id)
    haben_per_pk = dict(
        haben_qs.values('personenkonto_id').annotate(s=Sum('betrag')).values_list('personenkonto_id', 's')
    )

    ergebnis: dict[UUID, dict] = {}
    for pk in personenkonten:
        if pk.mietvertrag_id and not pk.vertrag_id:
            soll = soll_per_mv.get(pk.mietvertrag_id) or Decimal('0')
            haben = haben_per_mv.get(pk.mietvertrag_id) or Decimal('0')
            ergebnis[pk.id] = {
                'soll': soll,
                'haben': haben,
                'saldo': haben - soll,
                'soll_je_typ': soll_je_typ_per_mv.get(pk.mietvertrag_id, {}),
            }
            continue
        soll  = soll_per_ev.get(pk.vertrag_id) or Decimal('0')
        haben = haben_per_pk.get(pk.id) or Decimal('0')
        ergebnis[pk.id] = {
            'soll': soll,
            'haben': haben,
            'saldo': haben - soll,
            'soll_je_typ': soll_je_typ_per_ev.get(pk.vertrag_id, {}),
        }
    return ergebnis


def _bk_text(art: str, abrechnung, fallback_datum) -> str:
    """Kontoauszugs-Text zu einer BK-Abrechnung: 'BK-Nachzahlung 01.01.2027–31.12.2027' bzw. 'BK-Erstattung ...'; Korrekturversion mit Zusatz.

    Ohne zugehoerige Abrechnung (darf nicht vorkommen) steht nur das Datum.
    """
    if abrechnung is None:
        return f'{art} {fallback_datum:%d.%m.%Y}'
    korrektur = f' (Korrektur v{abrechnung.version})' if abrechnung.ersetzt_id is not None else ''
    return f'{art} {abrechnung.zeitraum_von:%d.%m.%Y}–{abrechnung.zeitraum_bis:%d.%m.%Y}{korrektur}'


def _miet_eintraege(ss_qs) -> list[dict]:
    """Kontoauszug-Zeilen eines Mieterkontos: je Miet-Sollstellung eine Zeile (Brutto im Soll).

    Die Zeile trägt zusätzlich Netto/USt/Brutto. `haben` ist leer: die Zahlungen stehen als
    eigene Zeilen (`_miet_zahlungs_eintraege`); der auf den Posten zugeordnete `ist_betrag`
    (Nebenbuch) ist nur die OP-Spalte und wirkt nicht auf den Saldo. Stornierte
    Sollstellungen werden mit `storniert=True` ausgeliefert und wirken nicht auf den Saldo.
    """
    from apps.buchhaltung.services.miet_sollstellung_service import (
        ist_nebenforderung, ist_saldovortrag, nebenforderung_text,
    )

    eintraege = []
    for ss in ss_qs:
        ist_storniert = ss.storniert_am is not None
        # Nebenforderungen (Mahngebuehr, Verzugszinsen, Ruecklastschriftgebuehr): Text und Datum
        # mit dem Entstehungsdatum statt der Periode.
        if ist_nebenforderung(ss):
            datum, text = ss.faellig_am, nebenforderung_text(ss.typ, ss.faellig_am)
        elif ist_saldovortrag(ss):
            # Saldovortrag (Altbestand, 4f-4a): Stichtag statt Periode, Referenz als Zusatz.
            datum = ss.faellig_am
            text = f'Saldovortrag (Altbestand) zum {ss.faellig_am:%d.%m.%Y}'
            if ss.vortrag_referenz:
                text += f' — {ss.vortrag_referenz}'
        elif ss.typ == 'bk_abrechnung':
            # BK-Nachzahlung (6c-4): Abrechnungsdatum (= leistung_von) statt Periode, Zeitraum der Abrechnung im Text.
            datum = ss.leistung_von
            ma = next(iter(ss.bk_mieterabrechnungen.all()), None)
            text = _bk_text('BK-Nachzahlung', ma.abrechnung if ma is not None else None, ss.leistung_von)
        else:
            datum, text = ss.periode, f"Miete {ss.periode.strftime('%m/%Y')}"
        eintraege.append({
            '_datum': datum,
            '_sort2': ss.erstellt_am,
            'id': str(ss.id),
            'typ': 'sollstellung',
            'sollstellungs_typ': ss.typ,
            'opos_nr': ss.opos_nr,
            'bu_nr': ss.opos_nr,
            'buchungsdatum': str(datum),
            'buchungstext': text,
            'soll': float(ss.summe_brutto),
            'haben': None,
            'netto': float(ss.summe_netto),
            'ust': float(ss.summe_ust),
            'brutto': float(ss.summe_brutto),
            'buchungsmethode': ss.buchungsmethode,
            'hat_detail': len(ss.positionen.all()) > 0,
            'status': 'storniert' if ist_storniert else ss.status,
            'ist_betrag': float(ss.ist_betrag),
            'storniert': ist_storniert,
            'storniert_am': ss.storniert_am.date().isoformat() if ist_storniert else None,
            'storniert_grund': ss.storniert_grund or None,
        })
    return eintraege


def _miet_zahlungs_eintraege(pk_obj, wj_jahr: int | None) -> list[dict]:
    """Kontoauszug-Zeilen der Mietzahlungen eines Mieterkontos (Haben = gesamter Eingang inkl. Guthaben).

    Regel fuer stornierte Zahlungen: sie bleiben als Zeile sichtbar (`storniert=True`, `status`
    'storniert'/'zurueckgegeben'), wirken aber nicht auf den Saldo — wie stornierte Sollstellungen.
    Nur aktive Zahlungen zaehlen. Die Zeile tragt die ID der Kopfbuchung (`id`, `typ='buchung'`, damit
    die Buchungsdetail-Ansicht greift) und `zahlung_id`, `guthaben`, `betrag_zugeordnet` sowie die
    Herkunft `quelle` (manuell/ebanking/lastschrift) und `lastschrift_lauf_id` (String oder None).
    """
    from apps.buchhaltung.models import MietZahlung

    qs = MietZahlung.objects.filter(personenkonto=pk_obj).select_related('buchung').prefetch_related('bk_mieterabrechnungen_gs__abrechnung')
    if wj_jahr is not None:
        qs = qs.filter(zahlungsdatum__year=wj_jahr)
    eintraege = []
    for z in qs.order_by('zahlungsdatum', 'erstellt_am'):
        aktiv = z.status == 'aktiv'
        text = z.buchung.buchungstext or ''
        if z.quelle == 'bk_erstattung':
            # Gutschrift aus der BK-Abrechnung (6c-4): Guthaben des Mieters (Haben = Bruttobetrag ``z.betrag``; die Kopfbuchung traegt bei USt nur den Netto-Anteil).
            ma = next(iter(z.bk_mieterabrechnungen_gs.all()), None)
            zahlungstext = _bk_text('BK-Erstattung', ma.abrechnung if ma is not None else None, z.zahlungsdatum)
        else:
            zahlungstext = f'Zahlung {text}'.strip() if text and text != 'Mietzahlung' else 'Zahlung'
        eintraege.append({
            '_datum': z.zahlungsdatum,
            '_sort2': z.erstellt_am,
            'id': str(z.buchung_id),
            'typ': 'buchung',
            'opos_nr': None,
            'bu_nr': z.buchung.belegnr or f'BU-{str(z.buchung_id)[:8].upper()}',
            'buchungsdatum': str(z.zahlungsdatum),
            'buchungstext': zahlungstext,
            'soll': None,
            'haben': float(z.betrag),
            'hat_detail': z.zuordnungen.exists(),
            'status': z.status,
            'ist_betrag': None,
            'storniert': not aktiv,
            'storniert_am': z.storniert_am.date().isoformat() if z.storniert_am else None,
            'storniert_grund': z.storniert_grund or None,
            'zahlung_id': str(z.id),
            'guthaben': float(z.guthaben),
            'betrag_zugeordnet': float(z.betrag_zugeordnet),
            'betrag_ausgezahlt': float(z.betrag_ausgezahlt),
            'quelle': z.quelle,
            'lastschrift_lauf_id': str(z.lastschrift_lauf_id) if z.lastschrift_lauf_id else None,
        })
    return eintraege


def _miet_auszahlungs_eintraege(pk_obj, wj_jahr: int | None) -> list[dict]:
    """GA-3: Kontoauszug-Zeilen der Guthaben-Auszahlungen eines Mieterkontos (Soll = ausgezahlter Betrag, baut das Guthaben ab).

    Je Auszahlung EINE Zeile (`typ='buchung'`, `id` = Buchung der Auszahlung, damit die Buchungsdetail-Ansicht greift). Eine stornierte Auszahlung bleibt
    sichtbar (`storniert=True`, `status='storniert'`), wirkt aber nicht auf den Saldo; ihre Storno-Gegenbuchung erscheint NICHT als eigene Zeile
    (sonst wuerde sie doppelt gezaehlt). Filter wie der Saldo: `datum__year`.
    """
    from apps.buchhaltung.models import MietGuthabenAuszahlung

    qs = MietGuthabenAuszahlung.objects.filter(personenkonto=pk_obj).select_related('buchung')
    if wj_jahr is not None:
        qs = qs.filter(datum__year=wj_jahr)
    eintraege = []
    for a in qs.order_by('datum', 'erstellt_am'):
        aktiv = a.status == 'aktiv'
        text = f'Guthaben-Auszahlung (IBAN …{a.empfaenger_iban[-4:]})' if a.empfaenger_iban else 'Guthaben-Auszahlung'
        eintraege.append({
            '_datum': a.datum,
            '_sort2': a.erstellt_am,
            'id': str(a.buchung_id),
            'typ': 'buchung',
            'opos_nr': None,
            'bu_nr': a.buchung.belegnr or f'BU-{str(a.buchung_id)[:8].upper()}',
            'buchungsdatum': str(a.datum),
            'buchungstext': text,
            'soll': float(a.betrag),
            'haben': None,
            'hat_detail': False,
            'status': a.status,
            'ist_betrag': None,
            'storniert': not aktiv,
            'storniert_am': a.storniert_am.date().isoformat() if a.storniert_am else None,
            'storniert_grund': a.storno_grund or None,
            'auszahlung_id': str(a.pk),
        })
    return eintraege


def baue_kontoauszug(pk_obj, *, wirtschaftsjahr_id: str | None = None) -> dict:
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

    Mieterkonten: je `MietSollstellung` eine Zeile mit Netto/USt/Brutto (Soll = Brutto,
    `ist_betrag` als OP-Spalte, `haben` leer) PLUS je `MietZahlung` eine Zahlungszeile
    (Haben = gesamter Eingang inkl. Guthaben, Stufe 4a). Stornierte Sollstellungen und
    Zahlungen bleiben als Zeile sichtbar, zaehlen aber nicht im Saldo. Zeilen und Saldo kommen
    nie aus den Sachbuchungen der Sollstellung/Zahlung. Guthaben-Auszahlungen (GA-3) stehen als Soll-Zeile
    (`_miet_auszahlungs_eintraege`); storniert sichtbar ohne Saldowirkung.

    Extrahiert aus `PersonenkontoViewSet.kontoauszug` (reines Refactoring, keine
    Verhaltensänderung): die Ansicht liefert exakt dieses Dict, und der
    Mahnschreiben-Kontoauszug (`apps.korrespondenz`) nutzt dieselben Daten
    statt einer zweiten Saldo-Rechnung.
    """
    from apps.buchhaltung.models import Buchung

    wj_id = wirtschaftsjahr_id
    ist_mieter = bool(pk_obj.mietvertrag_id) and not pk_obj.vertrag_id

    # --- Soll-Seite: Sollstellungen aus Nebenbuch (inkl. Storni) ---
    ss_qs = sollstellungen_fuer(pk_obj)
    if ist_mieter:
        ss_qs = ss_qs.prefetch_related('positionen', 'bk_mieterabrechnungen__abrechnung').order_by('periode', 'erstellt_am')
    else:
        ss_qs = (
            ss_qs
            .select_related('sollstellungslauf')
            .prefetch_related('splits')
            .order_by('periode', 'erstellt_am')
        )
    if wj_id:
        from apps.objekte.models import Wirtschaftsjahr
        try:
            wj = Wirtschaftsjahr.objects.get(pk=wj_id)
            ss_qs = ss_qs.filter(periode__year=wj.jahr)
        except Wirtschaftsjahr.DoesNotExist:
            pass

    # --- Haben-Seite: Zahlungseingänge (Buchungen) ---
    # Buchungen mit `miet_sollstellung` (Sachbuchungen/Storno-Gegenbuchungen einer
    # Miet-Sollstellung) sind keine Zahlungen. Mieterkonten: die Haben-Seite sind die aktiven
    # `MietZahlung`-Zeilen (`_miet_zahlungs_eintraege`), nicht die Sachbuchungen.
    if ist_mieter:
        haben_qs = Buchung.objects.none()
    else:
        haben_qs = (
            Buchung.objects
            .filter(personenkonto=pk_obj, soll_konto__isnull=False, parent_buchung__isnull=True,
                    miet_sollstellung__isnull=True)
            .exclude(status='storniert')
        )
        if wj_id:
            haben_qs = haben_qs.filter(wirtschaftsjahr_id=wj_id)
        haben_qs = haben_qs.order_by('buchungsdatum', 'erstellt_am')

    # Einträge zusammenführen und chronologisch sortieren
    eintraege = _miet_eintraege(ss_qs) if ist_mieter else []
    if ist_mieter:
        wj_jahr = None
        if wj_id:
            from apps.objekte.models import Wirtschaftsjahr
            wj_jahr = Wirtschaftsjahr.objects.filter(pk=wj_id).values_list('jahr', flat=True).first()
        eintraege += _miet_zahlungs_eintraege(pk_obj, wj_jahr)
        eintraege += _miet_auszahlungs_eintraege(pk_obj, wj_jahr)
    hausgeld_ss = [] if ist_mieter else ss_qs
    for ss in hausgeld_ss:
        typ_label = {'hausgeld': 'Hausgeld', 'sonderumlage': 'Sonderumlage', 'abrechnungsergebnis': 'Abrechnung'}.get(ss.sollstellungs_typ, ss.sollstellungs_typ)
        ist_storniert = ss.storniert_am is not None
        eintraege.append({
            '_datum': ss.periode,
            '_sort2': ss.erstellt_am,
            'id': str(ss.id),
            'typ': 'sollstellung',
            'opos_nr': ss.opos_nr,
            'bu_nr': ss.opos_nr,
            'buchungsdatum': str(ss.periode),
            'buchungstext': f"{typ_label} {ss.periode.strftime('%m/%Y')}",
            'soll': float(ss.soll_betrag) if ss.soll_betrag > 0 else None,
            'haben': float(abs(ss.soll_betrag)) if ss.soll_betrag < 0 else None,
            # Aufschlüsselung nach Abrechnungsart (SollstellungSplit, z.B. 900/911/912)
            # ist über das Sollstellungs-Detail abrufbar, sobald Splits existieren.
            'hat_detail': len(ss.splits.all()) > 0,
            'status': 'storniert' if ist_storniert else ss.status_cached,
            'ist_betrag': float(ss.ist_betrag),
            'storniert': ist_storniert,
            'storniert_am': ss.storniert_am.date().isoformat() if ist_storniert else None,
            'storniert_grund': ss.storniert_grund or None,
        })
    for b in haben_qs:
        eintraege.append({
            '_datum': b.buchungsdatum,
            '_sort2': b.erstellt_am,
            'id': str(b.id),
            'typ': 'buchung',
            'opos_nr': None,
            'bu_nr': b.belegnr or f'BU-{str(b.id)[:8].upper()}',
            'buchungsdatum': str(b.buchungsdatum),
            'buchungstext': b.buchungstext,
            'soll': None,
            'haben': float(b.betrag),
            'hat_detail': b.teilbuchungen.exists(),
            'status': None,
            'ist_betrag': None,
            'storniert': False,
            'storniert_am': None,
            'storniert_grund': None,
        })

    eintraege.sort(key=lambda x: (x['_datum'], x['_sort2'] or ''))

    saldo = Decimal('0.00')
    positionen = []
    for e in eintraege:
        # Stornierte Positionen werden angezeigt, wirken aber nicht auf den Saldo.
        if e['storniert']:
            soll_val = haben_val = Decimal('0')
        else:
            soll_val  = Decimal(str(e['soll']))  if e['soll']  is not None else Decimal('0')
            haben_val = Decimal(str(e['haben'])) if e['haben'] is not None else Decimal('0')
        saldo += haben_val - soll_val
        e['saldo'] = float(saldo)
        e.pop('_datum')
        e.pop('_sort2')
        positionen.append(e)

    einheit_nr = ''
    try:
        einheit_nr = pk_obj.einheit.einheit_nr
    except Exception:
        pass

    return {
        'personenkonto': {
            'id': str(pk_obj.id),
            'kontonummer': pk_obj.kontonummer,
            'eigentuemer_name': pk_obj.eigentuemer.name,
            'einheit_nr': einheit_nr,
            'status': pk_obj.status,
        },
        'saldo_gesamt': float(saldo),
        'positionen': positionen,
    }
