import type { SchluesselVorschau, VorsteuerSchluessel } from '../../api/vorsteuerSchluessel'
import type {
  AusgleichBuchung, AusgleichPositionGespeichert, AusgleichVorschau, VorsteuerAusgleich, VorsteuerAusgleichListe,
} from '../../api/vorsteuerAusgleich'

/** Gemeinsame Testdaten der Tests der Seite „Vorsteuer-Aufteilung“ (Stufe 5c-5b); Form exakt wie die Backend-Antworten. */

export const JETZT = new Date().getFullYear()
/** Ein abgelaufenes Jahr (endgültiger Schlüssel und Ausgleich möglich). */
export const VORJAHR = JETZT - 1

export function schluessel(extra: Partial<VorsteuerSchluessel> = {}): VorsteuerSchluessel {
  return {
    id: 's1', objekt_id: 'o1', objekt_bezeichnung: 'Haus Test', jahr: JETZT, art: 'vorlaeufig', herkunft: 'auto', methode: 'flaeche',
    quote: '40.00', flaeche_steuerpflichtig_tage: '1000.0000', flaeche_gesamt_tage: '2500.0000',
    grundlage: {
      jahr: JETZT, berechnungsmodus: 'prognose', stichtag: `${JETZT}-02-10`, flaechenschluessel: { id: 'f1', schluessel: 'FL', bezeichnung: 'Wohnfläche' },
      einheiten: [{ einheit_id: 'e1', einheit_nr: 'EH1', flaechennummer: '101', flaeche: '50.00', flaeche_quelle: 'jahr', steuerpflichtige_tage: 365, tage: 365, vertrag_ids: ['v1'] }],
      hinweise: [],
    },
    begruendung: '', status: 'aktiv', ersetzt_id: null, storno_grund: '', festgestellt_am: `${JETZT}-01-05`,
    erstellt_von_name: 'Admin', erstellt_am: `${JETZT}-01-05T10:00:00Z`, storniert_von_name: null, storniert_am: null, ...extra,
  }
}

export function schluesselVorschau(extra: Partial<SchluesselVorschau> = {}): SchluesselVorschau {
  return {
    objekt_id: 'o1', jahr: JETZT, art: 'vorlaeufig',
    berechnung: {
      jahr: JETZT, modus: 'prognose', stichtag: `${JETZT}-02-10`, quote: '40.00', flaeche_steuerpflichtig_tage: '1000.0000',
      flaeche_gesamt_tage: '2500.0000', berechenbar: true, flaechenschluessel: { id: 'f1', schluessel: 'FL', bezeichnung: 'Wohnfläche' },
      einheiten: [
        { einheit_id: 'e1', einheit_nr: 'EH1', flaechennummer: '101', flaeche: '50.00', flaeche_quelle: 'jahr', steuerpflichtige_tage: 365, tage: 365, vertrag_ids: ['v1'] },
        { einheit_id: 'e2', einheit_nr: 'EH2', flaechennummer: '102', flaeche: '75.50', flaeche_quelle: 'zeitlos', steuerpflichtige_tage: 0, tage: 365, vertrag_ids: [] },
      ],
      hindernisse: [], hinweise: ['Einheit EH2 ist leerstehend.'],
    },
    vorschlag: { prognose_quote: '40.00', vorjahr_endquote: '35.00', vorschlag: '35.00' },
    aktiver_schluessel: null, feststellbar: true, feststellung_hindernisse: [], anteilig_freigeschaltet: true, ...extra,
  }
}

export function ausgleichVorschau(extra: Partial<AusgleichVorschau> = {}): AusgleichVorschau {
  return {
    objekt_id: 'o1', jahr: VORJAHR, endquote: '40.00', endquote_simuliert: false, schluessel_id: 's2', schluessel_quote: '40.00',
    summe_vst_gebucht: '100.00', summe_vst_soll: '120.00', summe_differenz: '20.00', anzahl_rechnungen: 2,
    positionen: [
      { rechnung_id: 'r1', rechnungsnummer: 'RE-100', split_id: null, position_index: 0, bewegung: 'freigabe', quote_jahr: VORJAHR, kontonummer: '50100', ust_satz: '19.00', basis_ust: '190.00', quote_snapshot: '30.00', quote_endgueltig: '40.00', vst_gebucht: '57.00', vst_soll: '76.00', differenz: '19.00' },
      { rechnung_id: 'r2', rechnungsnummer: 'RE-050', split_id: 3, position_index: 1, bewegung: 'skonto', quote_jahr: VORJAHR, kontonummer: '50200', ust_satz: '7.00', basis_ust: '-10.00', quote_snapshot: '30.00', quote_endgueltig: '40.00', vst_gebucht: '-3.00', vst_soll: '-4.00', differenz: '-1.00' },
    ],
    buendel: [
      { kontonummer: '50100', ust_satz: '19.00', differenz: '19.00', richtung: 'soll_1576', betrag: '19.00', anzahl_positionen: 1 },
      { kontonummer: '50200', ust_satz: '7.00', differenz: '-1.00', richtung: 'haben_1576', betrag: '1.00', anzahl_positionen: 1 },
    ],
    vorjahr_ausgleiche: [], algo_version: '5c-4/1', vorschau_hash: 'hash-a1', verbuchbar: true, hindernisse: [], hinweise: [], ...extra,
  }
}

export function ausgleichListe(extra: Partial<VorsteuerAusgleichListe> = {}): VorsteuerAusgleichListe {
  return {
    id: 'a1', objekt_id: 'o1', objekt_bezeichnung: 'Haus Test', jahr: VORJAHR, status: 'verbucht', schluessel_id: 's2',
    quote_endgueltig: '40.00', summe_vst_gebucht: '100.00', summe_vst_soll: '120.00', summe_differenz: '20.00',
    anzahl_rechnungen: 2, anzahl_positionen: 2, belegnr: `VSTA-${VORJAHR}-H1`, ersetzt_id: null, erstellt_von_name: 'Admin',
    erstellt_am: `${JETZT}-01-10T10:00:00Z`, storniert_von_name: null, storniert_am: null, storno_grund: '', ...extra,
  }
}

export function buchung(extra: Partial<AusgleichBuchung> = {}): AusgleichBuchung {
  return {
    id: 'b1', belegnr: `VSTA-${VORJAHR}-H1-01`, buchungsdatum: `${VORJAHR}-12-31`, betrag: '19.00', soll_konto: '1576', soll_konto_name: 'Abziehbare Vorsteuer',
    haben_konto: '50100', haben_konto_name: 'Instandhaltung', buchungstext: 'Vorsteuerberichtigung', status: 'gebucht', steuer_kz: 'vorsteuer',
    ust_satz: '19.00', storno_von_id: null, ist_storno: false, ...extra,
  }
}

export function ausgleichDetail(extra: Partial<VorsteuerAusgleich> = {}): VorsteuerAusgleich {
  const v = ausgleichVorschau()
  const positionen: AusgleichPositionGespeichert[] = v.positionen.map((p, i) => ({ ...p, id: `p${i}`, kontoname: 'Konto' }))
  return {
    ...ausgleichListe(), vorschau_hash: 'hash-a1', ergebnis: { ...v, hinweise: ['Hinweis beim Verbuchen'] }, positionen,
    buchungen: [
      buchung(),
      buchung({ id: 'b2', belegnr: `VSTA-${VORJAHR}-H1-02`, betrag: '1.00', soll_konto: '50200', soll_konto_name: 'Reparatur', haben_konto: '1576', haben_konto_name: 'Abziehbare Vorsteuer' }),
    ],
    ...extra,
  }
}
