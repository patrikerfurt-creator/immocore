import type {
  KautionBewegung, KautionVorschau, KautionZinsVerteilungVorschau, MietKaution, MietKautionDetail,
} from '../../api/mietKaution'
import type { PersonenkontoSaldo } from '../../types'

/** Testdaten der Mietkaution (Stufe 4f-8c). */

export function kautionBewegung(extra: Partial<KautionBewegung> = {}): KautionBewegung {
  return {
    id: 'b1', typ: 'eingang', typ_text: 'Eingang (Zahlung des Mieters)', betrag: '1000.00', datum: '2027-01-05',
    kontoumsatz_id: null, ohne_kontoumsatz_grund: 'Barzahlung Quittung 12', miet_zahlung_id: null, split_miet_zahlung_id: null,
    storno_von_id: null, storniert_am: null, grund: '', kapest_info: '', bestaetigt_am: null, erstellt_am: '2027-01-05T10:00:00Z',
    erstellt_von_name: 'admin', buchung_ids: ['bu1'], ...extra,
  }
}

export function kautionDetail(extra: Partial<MietKautionDetail> = {}): MietKautionDetail {
  return {
    id: 'k1', mietvertrag_id: 'mv1', objekt_id: 'o1', vertragsnummer: 'MV-1-0001', mieter_name: 'Max Mieter', einheit_nr: '1',
    soll_betrag: '3000.00', wohnraum: true, anlageart: 'bar_treuhand_sammel', anlage_bank_sachkonto_id: 'kto-18100',
    anlage_bank_sachkonto_nr: '18100', anlage_iban: 'DE02100100100006820101', anlage_institut: 'Sparkasse', anlage_kontonr_text: '',
    phase: 'laufend', soll_aenderung_grund: '', bestand: '1000.00', offen: '2000.00', zahlstatus: 'teilweise',
    zinsen_kumuliert: '12.34', erstellt_am: '2027-01-01T10:00:00Z',
    raten: [
      { id: 'r1', nr: 1, faellig_am: '2020-01-01', betrag: '1000.00' },
      { id: 'r2', nr: 2, faellig_am: '2020-02-01', betrag: '1000.00' },
      { id: 'r3', nr: 3, faellig_am: '2999-03-01', betrag: '1000.00' },
    ],
    bewegungen: [kautionBewegung()],
    warnungen: [], phasen_hinweise: [], kaution_aktiv: true, verrechnung_ust_aktiv: false, ...extra,
  }
}

export function kautionZeile(extra: Partial<MietKaution> = {}): MietKaution {
  const { raten: _r, bewegungen: _b, warnungen: _w, phasen_hinweise: _p, kaution_aktiv: _a, verrechnung_ust_aktiv: _v, ...zeile } = kautionDetail()
  return { ...zeile, ...extra }
}

export function kautionVorschau(extra: Partial<KautionVorschau> = {}): KautionVorschau {
  return {
    kaution_id: 'k1', mietvertrag_id: 'mv1', vertragsnummer: 'MV-1-0001', mieter_name: 'Max Mieter', betrag: '500.00',
    datum: '2027-03-01', bestand_vorher: '1000.00', bestand_nachher: '1500.00', soll_betrag: '3000.00', offen_nachher: '1500.00',
    buchungszeilen: [{
      soll: '18100 Kautionskonto', haben: '1650 Erhaltene Mietkautionen', betrag: '500.00', buchungsart: '048', steuer_kz: '',
      buchungsdatum: '2027-03-01', text: 'Mietkaution Eingang MV-1-0001',
    }],
    hinweise: ['Kein Personenkonto-Bein, kein Steuerschlüssel.'], warnungen: [], vorschau_hash: 'hash-1', ...extra,
  }
}

export function zinsVerteilungVorschau(extra: Partial<KautionZinsVerteilungVorschau> = {}): KautionZinsVerteilungVorschau {
  return {
    kontoumsatz_id: 'ku1', betrag: '10.00', datum: '2027-12-31', zinszeitraum_von: '2027-01-01', zinszeitraum_bis: '2027-12-31',
    tage: 365, wirtschaftsjahr: 2027, kapest_info: '', anteile: [
      {
        kaution_id: 'k1', mietvertrag_id: 'mv1', vertragsnummer: 'MV-1-0001', mieter_name: 'Max Mieter', phase: 'laufend',
        bestand: '3000.00', euro_tage: '1095000', betrag: '6.00',
        buchungszeile: {
          soll: '18100 Kautionskonto', haben: '1650 Erhaltene Mietkautionen', betrag: '6.00', buchungsart: '049', steuer_kz: '',
          buchungsdatum: '2027-12-31', text: 'Zinsen MV-1-0001',
        },
      },
      {
        kaution_id: 'k2', mietvertrag_id: 'mv2', vertragsnummer: 'MV-1-0002', mieter_name: 'Erika Muster', phase: 'laufend',
        bestand: '2000.00', euro_tage: '730000', betrag: '4.00',
        buchungszeile: {
          soll: '18100 Kautionskonto', haben: '1650 Erhaltene Mietkautionen', betrag: '4.00', buchungsart: '049', steuer_kz: '',
          buchungsdatum: '2027-12-31', text: 'Zinsen MV-1-0002',
        },
      },
    ],
    summe_anteile: '10.00', ausgeschlossen: [], hinweise: ['Je Kaution eine Zinsbewegung, alle am selben Kontoumsatz.'],
    bestaetigung_text: 'Ich bestätige: Die Zinsgutschrift wird nach Tagesbestand verteilt.', vorschau_hash: 'hash-zins', ...extra,
  }
}

export function mieterKonto(extra: Partial<PersonenkontoSaldo> = {}): PersonenkontoSaldo {
  return {
    id: 'pk1', vertrag_id: null, debitor_typ: 'mieter', mietvertrag_id: 'mv1', umsatzsteuer_option: false,
    kontonummer: '5000', eigentuemer_id: 'p1', eigentuemer_name: 'Max Mieter', eigentuemer_ibans: [],
    einheit_nr: '1', status: 'aktiv', saldo_offen: 0, sepa_mandat: null, ...extra,
  }
}

/** Axios-artiger Fehler mit HTTP-Status und Body (wie `apiFehler` ihn liest). */
export function apiFehlerMit(status: number, data: unknown): Error {
  return Object.assign(new Error(`Request failed with status code ${status}`), { response: { status, data } })
}
