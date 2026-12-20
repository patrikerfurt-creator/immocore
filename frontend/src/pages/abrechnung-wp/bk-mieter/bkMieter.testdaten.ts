import type {
  BKAbrechnung, BKAbrechnungDetail, BKFristAmpelDaten, BKMieterabrechnung, BKSchalter, BKVerbuchungsvorschau, BKVersandMieter, BKVersandvorschau, BKVorschau,
} from '../../../api/mietBkAbrechnung'
import type {
  BKHinweis, BKKostenart, BKKostenzuordnung, BKObjektFelder, BKSchwere, BKStammdaten, BKVorbelegung,
} from '../../../api/mietBkStammdaten'
import type { Mietvertrag } from '../../../api/mietvertraege'

/** Testdaten der BK-Abrechnung Mieter (Stufe 6e). Fabriken mit Überschreibung; alle Beträge als String wie im Backend. */

export function abrechnung(o: Partial<BKAbrechnung> = {}): BKAbrechnung {
  return {
    id: 'ab1', objekt: 'o1', objekt_bezeichnung: 'Haus Eins', wirtschaftsjahr: 'wj1',
    zeitraum_von: '2026-01-01', zeitraum_bis: '2026-12-31', version: 1, ersetzt: null, ersetzt_durch: null, status: 'entwurf',
    abrechnungsdatum: null, frist_bis: '2027-12-31', frist_ausnahme_begruendung: '', frist_ausnahme_von: null, frist_ausnahme_am: null,
    kostenbasis_hash: '', vorschau_hash: '', summe_kosten: '0.00', summe_umgelegt: '0.00', summe_vermieteranteil: '0.00',
    summe_nicht_umlagefaehig: '0.00', aenderbar: true, erstellt_von: 1, erstellt_am: '2027-01-05T10:00:00Z', berechnet_am: null,
    geprueft_am: null, verbucht_von: null, verbucht_am: null, versendet_am: null, storniert_von: null, storniert_am: null, storno_grund: '',
    ...o,
  }
}

export function mieter(o: Partial<BKMieterabrechnung> = {}): BKMieterabrechnung {
  return {
    mietvertrag: 'mv1', vertragsnummer: 'MV-H1-0001', mieter_name: 'Max Mieter', einheit_nr: '1', personenkonto: 'pk1',
    von: '2026-01-01', bis: '2026-12-31', tage: 365, umsatzsteuer_option: false, ust_satz: '0.00', buchungsmethode: 'soll',
    mietverhaeltnis_art: 'wohnraum', kosten_netto: '1190.00', kosten_ust: '0.00', kosten_brutto: '1190.00',
    vz_soll_netto: '952.00', vz_soll_ust: '0.00', vz_bezahlt: '952.00', vz_offen: '0.00', vz_altsystem_netto: '0.00',
    vz_altsystem_ust: '0.00', vz_altsystem_begruendung: '', ergebnis_netto: '238.00', ergebnis_ust: '0.00', ergebnis_brutto: '238.00',
    vorher_verbucht_netto: '0.00', vorher_verbucht_ust: '0.00', vorher_verbucht_brutto: '0.00', buchung_netto: '238.00',
    buchung_ust: '0.00', buchung_brutto: '238.00', richtung: 'nachzahlung', positionen: [], ...o,
  }
}

export function detail(o: Partial<BKAbrechnungDetail> = {}): BKAbrechnungDetail {
  return {
    ...abrechnung(), kostenpositionen: [], nutzungsabschnitte: [], mieterabrechnungen: [], altsystem_vz: {}, hindernisse: [],
    warnungen: [], berechenbar: false, hinweise: [], abstimmung: [], ...o,
  }
}

export function vorschau(o: Partial<BKVorschau> = {}): BKVorschau {
  return {
    abrechnung: 'ab1', status: 'entwurf', vorschau_hash: 'h1', kostenbasis_hash: 'k1', vollstaendig: true, berechenbar: true,
    summen: { kosten: '1190.00', umgelegt: '1190.00', vermieteranteil: '0.00', vermieteranteil_netto: '0.00', nicht_umlagefaehig: '0.00' },
    kostenpositionen: [], mieterabrechnungen: [], vermieteranteil: [], hinweise: [], hindernisse: [], warnungen: [], ...o,
  }
}

export function schalter(o: Partial<BKSchalter> = {}): BKSchalter {
  return { aktiv: true, ust_aktiv: true, folgestellen_fertig: true, ust_noetig: false, frei: true, grund: null, ...o }
}

export function verbuchungsvorschau(o: Partial<BKVerbuchungsvorschau> = {}): BKVerbuchungsvorschau {
  return {
    abrechnung: 'ab1', status: 'geprueft', abrechnungsdatum: '2027-03-01', frist_bis: '2027-12-31', vorschau_hash: 'vh1', veraltet: false,
    schalter: schalter(), mieter: [], summen: { nachzahlung: '238.00', erstattung: '0.00' }, hindernisse: [], warnungen: [],
    verbuchbar: true, ...o,
  }
}

export function hinweis(code: string, schwere: BKSchwere = 'hindernis', o: Partial<BKHinweis> = {}): BKHinweis {
  return { code, schwere, konto: null, meldung: `Meldung zu ${code}`, ...o }
}

export function zuordnung(o: Partial<BKKostenzuordnung> = {}): BKKostenzuordnung {
  return {
    id: 'z1', objekt: 'o1', kontonummer: '50100', kostenart: 'ka1', kostenart_code: 'grundsteuer', kostenart_bezeichnung: 'Grundsteuer',
    verteilerschluessel: 'vs1', verteilerschluessel_bezeichnung: 'Wohnfläche', warnungen: [], schluessel_art: 'flaeche',
    gueltig_ab: '2025-01-01', umlegen: true, bemerkung: '', erstellt_von: 1, erstellt_am: '2026-01-05T10:00:00Z', ...o,
  }
}

export function kostenart(o: Partial<BKKostenart> = {}): BKKostenart {
  return {
    id: 'ka1', code: 'grundsteuer', bezeichnung: 'Grundsteuer', betrkv_nr: 1, wohnraum_zulaessig: true, gewerbe_zusatz: false,
    heizkosten: false, haushaltsnah_35a: false, aktiv: true, sortierung: 10, hinweis: '', ...o,
  }
}

/** Zwei BetrKV-Arten und die Gewerbe-Zusatzart „Verwaltung“. */
export function kostenartenListe(): BKKostenart[] {
  return [
    kostenart(),
    kostenart({ id: 'ka2', code: 'wasser', bezeichnung: 'Wasserversorgung', betrkv_nr: 2, sortierung: 20 }),
    kostenart({ id: 'ka9', code: 'verwaltung', bezeichnung: 'Verwaltungskosten', betrkv_nr: null, wohnraum_zulaessig: false, gewerbe_zusatz: true, sortierung: 90 }),
  ]
}

export function objektFelder(o: Partial<BKObjektFelder> = {}): BKObjektFelder {
  return {
    id: 'o1', objektnummer: 'H1', objekt_typ: 'ZH', bk_kostenquelle: 'buchungen', bk_kostenquelle_empfehlung: 'buchungen',
    bk_faelligkeit_tage: 30, bk_leerstand_personen: 1, ...o,
  }
}

export function vorbelegung(o: Partial<BKVorbelegung> = {}): BKVorbelegung {
  return {
    kontonummer: '50200', kontoname: 'Wasser', kostenart_id: 'ka2', kostenart_code: 'wasser', kostenart_bezeichnung: 'Wasserversorgung',
    schluessel_art: 'flaeche', verteilerschluessel_id: 'vs1', verteilerschluessel_bezeichnung: 'Wohnfläche', umlegen: true, ...o,
  }
}

export function stammdaten(o: Partial<BKStammdaten> = {}): BKStammdaten {
  return { objekt: objektFelder(), zuordnungen: [], vorbelegung: [], hindernisse: [], ...o }
}

export function vertrag(o: Partial<Mietvertrag> = {}): Mietvertrag {
  return {
    id: 'mv1', einheit: 'e1', mieter: 'p1', beginn: '2025-01-01', ende: null, kaltmiete: '500.00', nebenkosten_vorauszahlung: '100.00',
    umsatzsteuer_option: false, ust_satz: '19.00', kaution: '0', status: 'aktiv', vertragsnummer: 'MV-H1-0001', vertragsabschluss: null,
    kuendigungsverzicht_bis: null, staffeln: [], warnungen: [], personenkonto_id: null, personenkonto_nr: null, mieter_name: 'Max Mieter',
    einheit_nr: '1', objekt_id: 'o1', objekt_bezeichnung: 'Haus Eins', objekt_nummer: 'H1',
    mietverhaeltnis_art: '', mietverhaeltnis_art_bestaetigt_am: null, mietverhaeltnis_art_bestaetigt_von: null,
    mietverhaeltnis_art_vorschlag: 'wohnraum', bk_umlage_modell: 'keine', bk_alle_betrkv: false, bk_kostenarten: [], ...o,
  }
}

// --- Ausgabe, Versand, Zugang, Frist (6e-4) --------------------------------

export function fristampelDaten(o: Partial<BKFristAmpelDaten> = {}): BKFristAmpelDaten {
  return { zustand: 'gruen', code: 'frist_offen', text: 'Die Frist endet am 31.12.2027.', frist_bis: '2027-12-31', tage_bis_frist: 200, zugang_am: null, ...o }
}

/** Verbuchte Mieterabrechnung mit der Detail-Form der Ausgabe-/Versandfelder (id gesetzt). */
export function mieterVerbucht(o: Partial<BKMieterabrechnung> = {}): BKMieterabrechnung {
  return mieter({
    id: 'ma1', buchungsstatus: 'nachzahlung', dokument: null, rechnungsnummer: null, schreiben: null, versandweg: '', versendet_am: null,
    zugang_am: null, zugang_art: '', zugang_nachweis: '', zugang_erfasst_am: null, zugang_vorschlag: null, fristampel: fristampelDaten(), ...o,
  })
}

export function versandMieter(o: Partial<BKVersandMieter> = {}): BKVersandMieter {
  return {
    mieterabrechnung: 'ma1', mietvertrag: 'mv1', vertragsnummer: 'MV-H1-0001', mieter_name: 'Max Mieter', empfaenger_name: 'Max Mieter',
    ergebnis_brutto: '238.00', buchung_brutto: '238.00', dokument: true, kanal: 'brief', kanal_hinweis: '', schreiben: null, versandweg: '',
    versendet_am: null, zugang_am: null, zugang_art: '', fristampel: fristampelDaten(), zustand: 'bereit', hindernisse: [], warnungen: [], ...o,
  }
}

export function versandvorschau(o: Partial<BKVersandvorschau> = {}): BKVersandvorschau {
  return {
    abrechnung: 'ab1', status: 'verbucht', frist_bis: '2027-12-31', heute: '2027-06-01',
    schalter: { aktiv: true, ust_aktiv: true, folgestellen_fertig: true, frei: true, grund: null }, mieter: [versandMieter()],
    versandstand: { gesamt: 1, mit_pdf: 1, versendet: 0, zugegangen: 0 }, hindernisse: [], warnungen: [], versandbereit: true, ...o,
  }
}
