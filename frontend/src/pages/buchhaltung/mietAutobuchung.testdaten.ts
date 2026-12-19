import type { AutobuchungEntscheid, AutobuchungLauf, AutobuchungStatus, ProbelaufQuote, ScharfVoraussetzung } from '../../api/mietAutobuchung'

/** Testdaten der Auto-Buchung Mieter (Stufe 4f-9c). */

export function quote(extra: Partial<ProbelaufQuote> = {}): ProbelaufQuote {
  return {
    gesamt_wuerde_buchen: 12, gleich: 12, anderes_konto: 0, anderer_betrag: 0, nicht_gebucht: 0, nicht_gebucht_abweichend: 0,
    abweichungen: 0, abweichungen_text: '', noch_nicht_verglichen: 0, bewertet: 12, quote_prozent: '100.0', monate: 3, spanne_tage: 70,
    mindestens_vergleiche: 10, seit: '2027-01-02T08:00:00Z', tage_im_probelauf: 70, ...extra,
  }
}

const UEBERSTEUERBAR = ['probelauf_dauer', 'probelauf_vergleiche', 'probelauf_zyklus']

/** Die Spanne (>= 28 Tage) gehört im Backend zum Code probelauf_zyklus; die Checkliste hat sieben Einträge. */
export function voraussetzungen(ok = true, extra: Record<string, boolean> = {}): ScharfVoraussetzung[] {
  const w = (code: string) => extra[code] ?? ok
  return mitAusnahmeFlag([
    { code: 'global_aktiv', ok: w('global_aktiv'), text: 'Der globale Schalter MIET_AUTOBUCHUNG_AKTIV ist eingeschaltet.' },
    { code: 'superuser', ok: w('superuser'), text: 'Die Scharfschaltung der Auto-Buchung ist nur Superusern vorbehalten.' },
    { code: 'im_probelauf', ok: w('im_probelauf'), text: 'Das Objekt muss im Modus „probelauf“ stehen.' },
    { code: 'probelauf_dauer', ok: w('probelauf_dauer'), text: 'Der Probelauf läuft seit mindestens 28 Tagen.' },
    { code: 'probelauf_vergleiche', ok: w('probelauf_vergleiche'), text: 'Mindestens 10 verglichene Probelauf-Umsätze.' },
    { code: 'probelauf_zyklus', ok: w('probelauf_zyklus'), text: 'Verglichene Zahlungen aus mindestens 2 Kalendermonaten.' },
    { code: 'probelauf_quote', ok: w('probelauf_quote'), text: 'Probelauf-Quote 100,0 % (12/12).' },
  ])
}

/** Setzt `ausnahme_moeglich` wie das Backend: true nur für die Mindest-Lauf-/Mengenhürden. */
function mitAusnahmeFlag(v: ScharfVoraussetzung[]): ScharfVoraussetzung[] {
  return v.map(x => ({ ...x, ausnahme_moeglich: UEBERSTEUERBAR.includes(x.code) }))
}

export function autoStatus(extra: Partial<AutobuchungStatus> = {}): AutobuchungStatus {
  const v = extra.scharf_voraussetzungen ?? voraussetzungen(true)
  const q = extra.probelauf_quote ?? quote()
  const offen = v.filter(x => !x.ok)
  // Spiegel des Backend-Flags: alle offenen Punkte übersteuerbar, >= 1 Vergleich, Quote ohne Abweichung (Superuser/Schalter sind dann ok).
  const mitAusnahme = offen.length > 0 && offen.every(x => x.ausnahme_moeglich === true) && q.bewertet >= 1 && q.abweichungen === 0
  return {
    objekt_id: 'o1', objekt_typ: 'ZH', modus: 'probelauf', seit: '2027-01-02T08:00:00Z', global_aktiv: true, ust_aktiv: false,
    scharf_voraussetzungen: v, scharf_verfuegbar: v.every(x => x.ok), scharf_mit_ausnahme_moeglich: mitAusnahme, ungeprueft: 0, moeglich: true, regel_version: 'v1',
    limits: { MAX_BETRAG: '5000.00', MAX_ANZAHL_TAG: '100' }, probelauf_quote: q, letzter_lauf: null, protokoll: [], ...extra,
  }
}

export function entscheid(extra: Partial<AutobuchungEntscheid> = {}): AutobuchungEntscheid {
  return {
    id: 'e1', kontoumsatz_id: 'ku1', objekt_id: 'o1', personenkonto_id: 'pk1', kontonummer: '5000', vertragsnummer: 'MV-1-0001', lauf_id: 'l1',
    betrag: '1190.00', buchungsdatum: '2027-03-01', auftraggeber_name: 'Max Mieter', verwendungszweck: 'Miete März MV-1-0001',
    modus: 'scharf', modus_text: 'Scharf', ergebnis: 'gebucht', ergebnis_text: 'Automatisch gebucht', gruende: [], gruende_texte: [],
    signale: ['iban', 'betrag_einzel'],
    plan: {
      betrag: '1190.00', zahlungsdatum: '2027-03-01', wirtschaftsjahr: 2027, vorlauf_bis: '2027-03-08', guthaben: '0.00', netto_summe: '1000.00',
      ust_summe: '190.00', steuerpflichtig: false,
      sollstellungen: [{
        sollstellung_id: 'ss1', opos_nr: 'OP-0001', typ: 'miete', periode: '2027-03-01', faellig_am: '2027-03-01', rest: '1190.00',
        vorgesehen: '1190.00', vollstaendig: true, buchungsmethode: 'ist', umsatzsteuer_option: false,
        positionen: [{ ba: '101', betrag: '1190.00', netto: '1000.00', ust: '190.00', erloeskonto: '4000', ust_konto: '1776' }],
      }],
    },
    regel_version: 'v1', miet_zahlung_id: 'z1', zuletzt_geprueft_am: '2027-03-02T07:00:00Z', anzahl_pruefungen: 1, geprueft_am: null,
    rueckgaengig_am: null, gesperrt: false, abgleich: '', abgleich_text: 'Noch nicht verglichen', abgleich_am: null, erstellt_am: '2027-03-02T07:00:00Z',
    geprueft_von_name: null, rueckgaengig_von_name: null, ungeprueft: true, zahlung_status: 'aktiv', ...extra,
  }
}

export function lauf(extra: Partial<AutobuchungLauf> = {}): AutobuchungLauf {
  return {
    id: 'l1', objekt_id: 'o1', ausloeser: 'import', ausloeser_text: 'Import', modus: 'scharf', regel_version: 'v1',
    gestartet_am: '2027-03-02T07:00:00Z', beendet_am: '2027-03-02T07:00:05Z', anzahl_geprueft: 4, anzahl_wuerde_buchen: 0, anzahl_gebucht: 3,
    anzahl_abgelehnt: 1, anzahl_fehler: 0, abgebrochen: false, abbruch_grund: '', ...extra,
  }
}

/** Axios-artiger Fehler mit HTTP-Status und Body (wie `apiFehler` ihn liest). */
export function apiFehlerMit(status: number, data: unknown): Error {
  return Object.assign(new Error(`Request failed with status code ${status}`), { response: { status, data } })
}
