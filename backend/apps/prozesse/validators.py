import re
from datetime import date
from decimal import Decimal, InvalidOperation
from uuid import UUID


IBAN_RE = re.compile(r'^DE\d{20}$')


def _validate_iban(iban: str) -> bool:
    cleaned = iban.replace(' ', '').upper()
    return bool(IBAN_RE.match(cleaned))


VERSTEUERUNG_WERTE = ('ist', 'soll')


def _pruefe_steuerangaben(objekt_typ: str, data: dict) -> list:
    """Prüft die Umsatzsteuer-Angaben aus Schritt 1 (Objektanlage).

    ZH/SEV: `umsatzsteuer_pflichtig` muss explizit als bool vorliegen (keine
    stille Default-Annahme). WEG: ohne Angabe gültig (alte Clients/Entwürfe),
    mit True ungültig. `versteuerung` muss, falls angegeben, 'ist' oder 'soll' sein.
    """
    errors = []
    pflichtig = data.get('umsatzsteuer_pflichtig')
    if objekt_typ in ('ZH', 'SEV'):
        if not isinstance(pflichtig, bool):
            errors.append('Bitte wählen: Objekt mit Steuer oder ohne Steuer.')
    elif objekt_typ == 'WEG':
        if pflichtig is True:
            errors.append('WEG-Objekte können nicht umsatzsteuerpflichtig sein.')
    versteuerung = data.get('versteuerung')
    if versteuerung is not None and versteuerung not in VERSTEUERUNG_WERTE:
        errors.append("Versteuerungsart muss 'ist' oder 'soll' sein.")
    return errors


def ermittle_steuerfelder(step1: dict) -> tuple:
    """Liefert (umsatzsteuer_pflichtig, versteuerung) für `Objekt.objects.create`.

    Setzt voraus, dass `_pruefe_steuerangaben` fehlerfrei durchlief.
    WEG immer (False, 'ist'); ZH/SEV aus Schritt 1; Versteuerungsart nur bei
    pflichtig=True, sonst 'ist'.
    """
    if step1.get('objekt_typ') == 'WEG':
        return False, 'ist'
    pflichtig = step1.get('umsatzsteuer_pflichtig') is True
    versteuerung = step1.get('versteuerung') if pflichtig else None
    return pflichtig, (versteuerung if versteuerung in VERSTEUERUNG_WERTE else 'ist')


# ---------------------------------------------------------------------------
# Schritt 8 fuer ZH/SEV: Mietvertraege (Spec MODUL_MIETBUCHHALTUNG.md 9a)
# ---------------------------------------------------------------------------

#: Felder, die nur das Mietvertrags-Format kennt (das EV-Format hat sie nie).
MIETVERTRAG_FELDER = (
    'ende', 'kaltmiete', 'nebenkosten_vorauszahlung', 'kaution', 'umsatzsteuer_option',
    'ust_satz', 'vertragsabschluss', 'kuendigungsverzicht_bis', 'staffeln',
)

_MAX_BETRAG = Decimal('99999999.99')  # DecimalField(max_digits=10, decimal_places=2)


def lese_datum(wert):
    """ISO-Datum (YYYY-MM-DD) -> date; None bei leerem oder ungueltigem Wert."""
    if isinstance(wert, date):
        return wert
    if not isinstance(wert, str) or not wert.strip():
        return None
    try:
        return date.fromisoformat(wert.strip())
    except ValueError:
        return None


def lese_dezimal(wert):
    """Zahl oder Text ("500.00", "500,5") -> Decimal; None bei leerem oder ungueltigem Wert."""
    if wert is None or isinstance(wert, bool):
        return None
    text = str(wert).strip().replace(',', '.')
    if not text:
        return None
    try:
        zahl = Decimal(text)
    except InvalidOperation:
        return None
    return zahl if zahl.is_finite() else None


def einheit_nummern_aus_schritt5(step5: dict) -> set:
    """Einheitsnummern wie `abschliessen` sie anlegt (wohnungsbezeichnung, sonst laufende Nr.)."""
    einheiten = (step5 or {}).get('einheiten') or []
    return {e.get('wohnungsbezeichnung', str(seq)) for seq, e in enumerate(einheiten, start=1)}


def _betrag_fehler(wert, label: str, praefix: str, maximum=_MAX_BETRAG):
    """Prueft einen optionalen Betrag (>= 0, hoechstens 2 Nachkommastellen); None = in Ordnung."""
    if wert is None or (isinstance(wert, str) and not wert.strip()):
        return None
    zahl = lese_dezimal(wert)
    if zahl is None:
        return f'{praefix}{label} ist keine gültige Zahl.'
    if zahl < 0:
        return f'{praefix}{label} darf nicht negativ sein.'
    if zahl != zahl.quantize(Decimal('0.01')):
        return f'{praefix}{label} darf höchstens zwei Nachkommastellen haben.'
    if zahl > maximum:
        return f'{praefix}{label} ist zu groß.'
    return None


def _person_existiert(person_id) -> bool:
    from apps.personen.models import Person
    try:
        UUID(str(person_id))
    except ValueError:
        return False
    return Person.objects.filter(pk=person_id).exists()


def _pruefe_staffeln_eintrag(vdata: dict, beginn, praefix: str) -> list:
    staffeln = vdata.get('staffeln')
    if staffeln in (None, []):
        return []
    if not isinstance(staffeln, list):
        return [f'{praefix}Staffeln müssen als Liste übergeben werden.']
    from apps.personen.models import staffel_monatserster_fehler
    errors = []
    gesehen = set()
    for stufe in staffeln:
        if not isinstance(stufe, dict):
            errors.append(f'{praefix}Ungültiger Staffel-Eintrag.')
            continue
        ab = lese_datum(stufe.get('gueltig_ab'))
        if ab is None:
            errors.append(f'{praefix}Jede Staffel braucht ein gültiges Datum „gültig ab“.')
            continue
        if beginn is not None and ab <= beginn:
            errors.append(f'{praefix}Staffel ab {ab.isoformat()}: Die Stufe muss nach dem Vertragsbeginn liegen.')
        monatserster_fehler = staffel_monatserster_fehler(ab)
        if monatserster_fehler:
            errors.append(f'{praefix}{monatserster_fehler}')
        if ab in gesehen:
            errors.append(f'{praefix}Staffel ab {ab.isoformat()}: Das Datum ist mehrfach vergeben.')
        gesehen.add(ab)
        if stufe.get('kaltmiete') in (None, '') or (isinstance(stufe.get('kaltmiete'), str) and not stufe['kaltmiete'].strip()):
            errors.append(f'{praefix}Staffel ab {ab.isoformat()}: Die Kaltmiete fehlt.')
        else:
            fehler = _betrag_fehler(stufe.get('kaltmiete'), 'Die Staffel-Kaltmiete', f'{praefix}Staffel ab {ab.isoformat()}: ')
            if fehler:
                errors.append(fehler)
    return errors


def _pruefe_mietvertrag_eintrag(vdata, einheit_nrn: set, pflichtig: bool) -> list:
    """Prueft einen Schritt-8-Eintrag im Mietvertrags-Format (ZH/SEV)."""
    if not isinstance(vdata, dict):
        return ['Schritt 8: Ungültiger Mietvertrags-Eintrag.']
    nr = vdata.get('einheit_nr')
    praefix = f'Einheit {nr}: ' if nr else 'Mietvertrag: '
    if 'hausgeld_eintraege' in vdata:
        return [
            f'{praefix}Schritt 8 bitte als Mietverträge neu erfassen — das alte '
            'Eigentümer-/Hausgeld-Format wird für Mietobjekte (ZH/SEV) nicht mehr angenommen.'
        ]
    errors = []
    if not nr:
        errors.append('Mietvertrag: Die Einheit fehlt.')
    elif nr not in einheit_nrn:
        errors.append(f'{praefix}Die Einheit existiert in Schritt 5 nicht.')
    if not vdata.get('person_id'):
        errors.append(f'{praefix}Bitte einen Mieter wählen.')
    elif not _person_existiert(vdata['person_id']):
        errors.append(f'{praefix}Der gewählte Mieter existiert nicht.')

    beginn = lese_datum(vdata.get('beginn'))
    if not str(vdata.get('beginn') or '').strip():
        errors.append(f'{praefix}Bitte den Vertragsbeginn angeben.')
    elif beginn is None:
        errors.append(f'{praefix}Der Vertragsbeginn ist kein gültiges Datum.')

    if vdata.get('kaltmiete') in (None, '') or (isinstance(vdata['kaltmiete'], str) and not vdata['kaltmiete'].strip()):
        errors.append(f'{praefix}Bitte die Kaltmiete (Anfangsmiete) angeben.')
    else:
        fehler = _betrag_fehler(vdata['kaltmiete'], 'Die Kaltmiete', praefix)
        if fehler:
            errors.append(fehler)
    for feld, label in (('nebenkosten_vorauszahlung', 'Die NK-Vorauszahlung'), ('kaution', 'Die Kaution')):
        fehler = _betrag_fehler(vdata.get(feld), label, praefix)
        if fehler:
            errors.append(fehler)

    for feld, label in (
        ('ende', 'Das Vertragsende'), ('vertragsabschluss', 'Der Vertragsabschluss'),
        ('kuendigungsverzicht_bis', 'Das Ende des Kündigungsverzichts'),
    ):
        roh = vdata.get(feld)
        if roh not in (None, '') and lese_datum(roh) is None:
            errors.append(f'{praefix}{label} ist kein gültiges Datum.')
    ende = lese_datum(vdata.get('ende'))
    if beginn and ende and ende < beginn:
        errors.append(f'{praefix}Das Vertragsende darf nicht vor dem Vertragsbeginn liegen.')
    verzicht = lese_datum(vdata.get('kuendigungsverzicht_bis'))
    if beginn and verzicht and verzicht < beginn:
        errors.append(f'{praefix}Das Ende des Kündigungsverzichts darf nicht vor dem Vertragsbeginn liegen.')

    option = vdata.get('umsatzsteuer_option', False)
    if not isinstance(option, bool):
        errors.append(f'{praefix}Die Umsatzsteuer-Option muss ja oder nein sein.')
    elif option and not pflichtig:
        errors.append(
            f'{praefix}Umsatzsteuer-Option nur in einem umsatzsteuerpflichtigen Objekt '
            'zulässig (Objekt „ohne Steuer“).'
        )
    if vdata.get('ust_satz') not in (None, ''):
        satz = lese_dezimal(vdata['ust_satz'])
        if satz is None or not (0 <= satz <= 100) or satz != satz.quantize(Decimal('0.01')):
            errors.append(f'{praefix}Der USt-Satz muss eine Zahl zwischen 0 und 100 sein.')

    errors.extend(_pruefe_staffeln_eintrag(vdata, beginn, praefix))
    return errors


def pruefe_schritt8_mietvertraege(step1: dict, step5: dict, step8: dict) -> list:
    """Prueft Schritt 8 fuer ZH/SEV (Mietvertraege) bzw. weist das Format bei WEG ab.

    Unbekannter Objekttyp (Schritt 1 noch nicht gespeichert) -> keine Pruefung.
    WEG: unveraenderte Behandlung; nur Eintraege im Mietvertrags-Format werden abgewiesen.
    ZH/SEV: Pflichtfelder, Datums-/Betragslogik, Gate F2 (USt-Option nur im Objekt
    „mit Steuer“), hoechstens ein Vertrag je Einheit, EV-Format abgewiesen.
    """
    objekt_typ = (step1 or {}).get('objekt_typ')
    vertraege = step8.get('vertraege', []) if isinstance(step8, dict) else []
    if objekt_typ not in ('WEG', 'ZH', 'SEV'):
        return []
    if not isinstance(vertraege, list):
        return ['Schritt 8: Die Vertragsliste ist ungültig.']

    if objekt_typ == 'WEG':
        if any(isinstance(v, dict) and any(f in v for f in MIETVERTRAG_FELDER) for v in vertraege):
            return ['Schritt 8: Mietvertragsdaten sind nur für Mietobjekte (ZH/SEV) zulässig; '
                    'bitte die Eigentumsverhältnisse neu erfassen.']
        return []

    errors = []
    einheit_nrn = einheit_nummern_aus_schritt5(step5)
    pflichtig = (step1 or {}).get('umsatzsteuer_pflichtig') is True
    for vdata in vertraege:
        errors.extend(_pruefe_mietvertrag_eintrag(vdata, einheit_nrn, pflichtig))
    nummern = [v.get('einheit_nr') for v in vertraege if isinstance(v, dict) and v.get('einheit_nr')]
    for nr in sorted({n for n in nummern if nummern.count(n) > 1}):
        errors.append(f'Einheit {nr}: Je Einheit ist im Wizard höchstens ein Mietvertrag möglich '
                      '(weitere Verträge nach der Anlage erfassen).')
    return errors


class ObjektAnlageValidator:
    """Validates individual wizard steps for the objekt_anlegen process (10 steps).

    Die Schrittnummern entsprechen SCHRITT_DEFINITIONEN['objekt_anlegen'] in
    prozesse/views.py und dem Frontend-Wizard:
      1 Objekttyp · 2 Stammdaten · 3 Eingänge · 4 Wirtschaftsjahr · 5 Einheiten ·
      6 Bankkonten · 7 Kontenrahmen · 8 Verträge (ZH/SEV: Mietverträge) · 9 Freigabelimits · 10 Review
    """

    def validate_step(self, nr: int, data: dict, steps_data: dict | None = None) -> list:
        """`steps_data` (alle bisherigen Schritte) wird nur von Schritt 8 benoetigt."""
        if nr == 8:
            return self._step_8(data, steps_data or {})
        method = getattr(self, f'_step_{nr}', None)
        if method is None:
            return []
        return method(data)

    def _step_1(self, data: dict) -> list:
        errors = []
        objekt_typ = data.get('objekt_typ', '')
        if not objekt_typ:
            errors.append('Objekttyp ist erforderlich.')
        elif objekt_typ not in ('WEG', 'ZH', 'SEV'):
            errors.append(f'Objekttyp muss WEG, ZH oder SEV sein (erhalten: {objekt_typ}).')
        errors.extend(_pruefe_steuerangaben(objekt_typ, data))
        return errors

    def _step_2(self, data: dict) -> list:
        errors = []
        for field, label in [
            ('bezeichnung', 'Bezeichnung'), ('strasse', 'Straße'), ('plz', 'PLZ'),
            ('ort', 'Ort'), ('verwaltung_seit', 'Verwaltung seit'),
            ('wirtschaftsjahr_start', 'Wirtschaftsjahr-Start'),
        ]:
            if not str(data.get(field, '') or '').strip():
                errors.append(f'{label} ist erforderlich.')
        return errors

    def _step_3(self, data: dict) -> list:
        errors = []
        eingaenge = data.get('eingaenge', [])
        if not eingaenge:
            errors.append('Mindestens ein Eingang ist erforderlich.')
            return errors
        if sum(1 for e in eingaenge if e.get('ist_hauptadresse')) != 1:
            errors.append('Genau ein Eingang muss als Hauptadresse markiert sein.')
        return errors

    # Step 4 — Wirtschaftsjahr
    def _step_4(self, data: dict) -> list:
        errors = []
        jahr = data.get('jahr')
        try:
            jahr_int = int(jahr)
        except (TypeError, ValueError):
            errors.append('Wirtschaftsjahr ist erforderlich.')
            return errors
        max_jahr = date.today().year + 1
        if jahr_int < 2000 or jahr_int > max_jahr:
            errors.append(f'Wirtschaftsjahr muss zwischen 2000 und {max_jahr} liegen (erhalten: {jahr_int}).')
        return errors

    # Step 5 — Einheiten (Wohnungsbezeichnungen eindeutig)
    def _step_5(self, data: dict) -> list:
        errors = []
        seen: set = set()
        for e in data.get('einheiten', []):
            bez = e.get('wohnungsbezeichnung', '')
            if bez and bez in seen:
                errors.append(f'Wohnungsbezeichnung "{bez}" ist doppelt vorhanden.')
            seen.add(bez)
        return errors

    # Step 6 — Bankkonten (IBAN/BIC/Kontoinhaber optional, nur Bezeichnung Pflicht)
    def _step_6(self, data: dict) -> list:
        errors = []
        bankkonten = data.get('bankkonten', [])
        bew = [b for b in bankkonten if b.get('konto_typ') == 'bewirtschaftung']
        if len(bew) != 1:
            errors.append(f'Genau ein Bewirtschaftungskonto ist erforderlich (aktuell: {len(bew)}).')
        elif not str(bew[0].get('bezeichnung', '') or '').strip():
            errors.append('Bezeichnung des Bewirtschaftungskontos ist erforderlich.')
        for b in bankkonten:
            if b.get('konto_typ') == 'ruecklage' and not str(b.get('bezeichnung', '') or '').strip():
                errors.append('Bezeichnung jedes Rücklagenkontos ist erforderlich.')
        # IBAN nur validieren wenn angegeben
        ibans_seen: set = set()
        for b in bankkonten:
            iban = (b.get('iban', '') or '').replace(' ', '').upper()
            if iban:
                if not _validate_iban(iban):
                    errors.append(f'IBAN ungültig: {iban}')
                elif iban in ibans_seen:
                    errors.append(f'IBAN {iban} ist doppelt vorhanden.')
                else:
                    ibans_seen.add(iban)
        return errors

    # Step 7 — Kontenrahmen (immer gültig)
    def _step_7(self, data: dict) -> list:
        return []

    # Step 8 — Verträge (optional). WEG: Eigentumsverhältnisse, ZH/SEV: Mietverträge.
    def _step_8(self, data: dict, steps_data: dict | None = None) -> list:
        steps_data = steps_data or {}
        return pruefe_schritt8_mietvertraege(steps_data.get('1', {}), steps_data.get('5', {}), data)

    # Step 9 — Freigabelimits
    def _step_9(self, data: dict) -> list:
        errors = []
        if not data.get('grenzen'):
            errors.append('Mindestens eine Freigabegrenze ist erforderlich.')
        return errors

    # Step 10 — Review & Aktivierung (immer gültig)
    def _step_10(self, data: dict) -> list:
        return []
