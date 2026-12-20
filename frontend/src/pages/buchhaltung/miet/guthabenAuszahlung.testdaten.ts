import type {
  AuszahlungHinweis, AuszahlungSchalter, AuszahlungVorschau, MietGuthabenAuszahlung,
} from '../../../api/mietGuthabenAuszahlung'
import type { BankBuchung, KontoauszugPosition, PersonenkontoSaldo } from '../../../types'

export const SCHALTER_FREI: AuszahlungSchalter = { aktiv: true, ust_aktiv: false, freigegeben: true, frei: true, grund: null }
export const SCHALTER_AUS: AuszahlungSchalter = {
  aktiv: false, ust_aktiv: false, freigegeben: false, frei: false,
  grund: 'Die Guthaben-Auszahlung ist auf diesem System nicht freigeschaltet (Einstellung MIET_GUTHABEN_AUSZAHLUNG_AKTIV ist aus). Vorschau und Liste sind weiterhin möglich.',
}
export const SCHALTER_CODE_GESPERRT: AuszahlungSchalter = {
  aktiv: true, ust_aktiv: false, freigegeben: false, frei: false, grund: 'Die Guthaben-Auszahlung ist bis zur ausdrücklichen Freigabe technisch gesperrt.',
}

export function hinweis(code: string, meldung: string, art: 'hindernis' | 'warnung' = 'hindernis'): AuszahlungHinweis {
  return { code, schwere: art, art, konto: null, meldung }
}

/** Ausführbare Vorschau: 50,00 EUR aus einer Überzahlung, Ausgang per Kontoumsatz. */
export function vorschau(extra: Partial<AuszahlungVorschau> = {}): AuszahlungVorschau {
  return {
    personenkonto_id: 'pk1', kontonummer: '5000', objekt_id: 'o1', mietvertrag_id: 'mv1', vertragsnummer: 'MV-1', mieter_name: 'Max Mieter',
    betrag: '50.00', datum: '2026-12-10', wirtschaftsjahr: 2026, kontoumsatz_id: 'ku1', ohne_kontoumsatz_grund: '', bank_konto: '18000 Bank Giro',
    teile: [{
      zahlung_id: 'z1', zahlungsdatum: '2026-12-01', quelle: 'ebanking', belegnr: 'MZ-2026-000001',
      guthaben_vorher: '50.00', betrag: '50.00', guthaben_nachher: '0.00',
    }],
    auszahlbar_gesamt: '50.00', offene_posten_faellig: '0.00',
    buchungszeilen: [{
      soll: 'Personenkonto 5000 Max Mieter', haben: '18000 Bank Giro', betrag: '50.00', buchungsart: '019', steuer_kz: '',
      buchungsdatum: '2026-12-10', text: 'Guthaben-Auszahlung MV-1 Max Mieter',
    }],
    empfaenger: { iban: 'DE02120300000000202051', name: 'Max Mieter', verwendungszweck_vorschlag: 'Guthaben-Auszahlung MV-1 Max Mieter', abweichend: false },
    ust_noetig: false, trotz_offener_posten: false, hindernisse: [], warnungen: [], ausfuehrbar: true,
    schalter: SCHALTER_FREI, vorschau_hash: 'hash-1', ...extra,
  }
}

export function auszahlung(extra: Partial<MietGuthabenAuszahlung> = {}): MietGuthabenAuszahlung {
  return {
    id: 'a1', objekt_id: 'o1', personenkonto_id: 'pk1', kontonummer: '5000', mietvertrag_id: 'mv1', vertragsnummer: 'MV-1', mieter_name: 'Max Mieter',
    betrag: '50.00', datum: '2026-12-10', kontoumsatz_id: 'ku1', ohne_kontoumsatz_grund: '', empfaenger_iban: 'DE02120300000000202051',
    empfaenger_name: 'Max Mieter', verwendungszweck: 'Guthaben-Auszahlung MV-1', abweichender_empfaenger_begruendung: '', trotz_offener_posten: false,
    buchung_id: 'bu9', belegnr: 'MZ-2026-000009', status: 'aktiv', storniert_am: null, storno_grund: '', storno_buchung_id: null,
    ruecklauf_kontoumsatz_id: null, idempotenz_schluessel: null, erstellt_am: '2026-12-10T10:00:00Z', erstellt_von_name: 'Admin',
    storniert_von_name: null, teile: [], ...extra,
  }
}

export function konto(extra: Partial<PersonenkontoSaldo> = {}): PersonenkontoSaldo {
  return {
    id: 'pk1', vertrag_id: null, debitor_typ: 'mieter', mietvertrag_id: 'mv1', umsatzsteuer_option: false,
    kontonummer: '5000', eigentuemer_id: 'p1', eigentuemer_name: 'Max Mieter', eigentuemer_ibans: ['DE02 1203 0000 0000 2020 51'],
    einheit_nr: '1', status: 'aktiv', saldo_offen: 0, sepa_mandat: null, ...extra,
  }
}

/** Kontoumsatz (Standard: offener Ausgang −50,00 an die IBAN des Mieters). */
export function umsatz(extra: Partial<BankBuchung> = {}): BankBuchung {
  return {
    id: 'ku1', objekt: 'o1', betrag: '-50.00', buchungsdatum: '2026-12-10', auftraggeber_name: 'Max Mieter',
    auftraggeber_iban: 'DE02120300000000202051', verwendungszweck: 'Rückzahlung Guthaben', end_to_end_id: '', status: 'importiert',
    erkannt_gegenkonto: null, erkannt_gegenkonto_detail: null, erkannt_personenkonto: null, erkannt_personenkonto_detail: null,
    mieter_alternativen: [], mieter_tilgungsvorschau: null, erkennungs_quelle: 'keine', erkennungs_konfidenz: null, erkennungs_begruendung: '',
    verbucht_personenkonto_detail: null, notiz: '', ...extra,
  } as unknown as BankBuchung
}

export function zahlungsZeile(extra: Partial<KontoauszugPosition> = {}): KontoauszugPosition {
  return {
    id: 'bu1', typ: 'buchung', opos_nr: null, bu_nr: 'MZ-0001', buchungsdatum: '2026-12-05', buchungstext: 'Zahlung', soll: null, haben: 850,
    hat_detail: true, status: 'aktiv', ist_betrag: null, storniert: false, storniert_am: null, storniert_grund: null, zahlung_id: 'z1',
    guthaben: 50, betrag_zugeordnet: 800, betrag_ausgezahlt: 0, quelle: 'manuell', lastschrift_lauf_id: null, saldo: 50, ...extra,
  } as KontoauszugPosition
}

export function auszahlungsZeile(extra: Partial<KontoauszugPosition> = {}): KontoauszugPosition {
  return {
    id: 'bu9', typ: 'buchung', opos_nr: null, bu_nr: 'MZ-2026-000009', buchungsdatum: '2026-12-10', buchungstext: 'Guthaben-Auszahlung (IBAN …2051)',
    soll: 50, haben: null, hat_detail: false, status: 'aktiv', ist_betrag: null, storniert: false, storniert_am: null, storniert_grund: null,
    auszahlung_id: 'a1', saldo: 0, ...extra,
  } as KontoauszugPosition
}

export function apiFehlerMit(status: number, data: unknown): Error {
  return Object.assign(new Error(`Request failed with status code ${status}`), { response: { status, data } })
}
