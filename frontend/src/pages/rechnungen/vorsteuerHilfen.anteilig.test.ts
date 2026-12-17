import { describe, it, expect } from 'vitest'
import {
  GEMISCHT_HINWEIS, abziehbareVorsteuerCent, anteiligHinweisText, berechneAnteiligeVorsteuer, bewerteAnteiligOption,
  buchungsdatumFuerJahr, buchungsvorschau, formatQuote, istAusgleichSperre, istIsoDatum, hatVorsteuerabzug, jahrDesDatums, kannFreigabeStornieren, pruefeFreigabeEingaben,
  vorsteuerBadgeText,
} from './vorsteuerHilfen'
import type { SchluesselVorschau } from '../../api/vorsteuerSchluessel'

/** Stufe 5c-5a: Anzeige-Berechnung „anteilig“, Verfügbarkeit der Option, Buchungsvorschau, Badge, Storno-Bedingung. */

describe('abziehbareVorsteuerCent (ROUND_DOWN, auch bei Gutschrift)', () => {
  it('Beispiel 190,00 € USt bei 40 % = 76,00 €', () => {
    expect(abziehbareVorsteuerCent(19000, 4000)).toBe(7600)
  })

  it('rundet je Position ab (zugunsten des Fiskus)', () => {
    expect(abziehbareVorsteuerCent(7, 5000)).toBe(3)            // 3,5 Cent -> 3
    expect(abziehbareVorsteuerCent(1, 4000)).toBe(0)            // 0,4 Cent -> 0
    expect(abziehbareVorsteuerCent(1, 10000)).toBe(1)           // nie mehr als die USt
  })

  it('Vorzeichen der USt ändert die Rundung nicht (Gutschrift = Betrag der Rechnung)', () => {
    expect(abziehbareVorsteuerCent(-7, 5000)).toBe(3)
    expect(abziehbareVorsteuerCent(-1, 4000)).toBe(0)
  })

  it('Quote 0 und 100 %', () => {
    expect(abziehbareVorsteuerCent(19000, 0)).toBe(0)
    expect(abziehbareVorsteuerCent(19000, 10000)).toBe(19000)
    expect(abziehbareVorsteuerCent(19001, 10000)).toBe(19001)
  })

  it('exakt bei krummen Quoten (33,33 %): kein Gleitkomma-Rest', () => {
    expect(abziehbareVorsteuerCent(1900, 3333)).toBe(633)       // 633,27
    expect(abziehbareVorsteuerCent(10000, 5700)).toBe(5700)     // genau 57,00 €, nicht 56,99
    expect(abziehbareVorsteuerCent(29, 3500)).toBe(10)          // 10,15
  })
})

describe('berechneAnteiligeVorsteuer', () => {
  it('Beispiel 1000 netto + 190 USt, 40 %: abziehbar 76,00, nicht abziehbar 114,00', () => {
    const r = berechneAnteiligeVorsteuer({ ust: '190.00', quote: '40.00' })!
    expect(r.abziehbar).toBe(7600)
    expect(r.nichtAbziehbar).toBe(11400)
    expect(r.ustGesamt).toBe(19000)
    expect(r.positionen).toHaveLength(1)
  })

  it('Splits 19 % / 7 %: je Split abgerundet, Summe der Positionen (Restcent bleibt im Aufwand)', () => {
    const r = berechneAnteiligeVorsteuer({
      ust: '19.77', quote: '33.33', splits: [{ satz: '19', ust: '19.07' }, { satz: '7', ust: '0.70' }],
    })!
    // 19,07 × 33,33 % = 6,3559… -> 6,35;  0,70 × 33,33 % = 0,2333 -> 0,23
    expect(r.positionen.map(p => p.abziehbar)).toEqual([635, 23])
    expect(r.abziehbar).toBe(658)
    expect(r.nichtAbziehbar).toBe(1977 - 658)
  })

  it('Rundung je Split, nicht auf der Gesamtsumme (0,07 + 0,07 bei 50 %)', () => {
    const splits = [{ satz: '19', ust: '0.07' }, { satz: '19', ust: '0.07' }]
    const r = berechneAnteiligeVorsteuer({ ust: '0.14', quote: '50', splits })!
    expect(r.abziehbar).toBe(6)                                 // 3 + 3
    expect(berechneAnteiligeVorsteuer({ ust: '0.14', quote: '50' })!.abziehbar).toBe(7)   // gesamt: 7
  })

  it('Quote 0: nichts abziehbar; Quote 100: alles', () => {
    expect(berechneAnteiligeVorsteuer({ ust: '190.00', quote: '0.00' })).toMatchObject({ abziehbar: 0, nichtAbziehbar: 19000 })
    expect(berechneAnteiligeVorsteuer({ ust: '190.00', quote: '100.00' })).toMatchObject({ abziehbar: 19000, nichtAbziehbar: 0 })
  })

  it('Rechnung und gleich hohe Gutschrift ergeben gleiche abziehbare Beträge (beide ROUND_DOWN, je Position)', () => {
    const splits = [{ satz: '19', ust: '0.07' }, { satz: '19', ust: '0.07' }]
    const rechnung = berechneAnteiligeVorsteuer({ ust: '0.14', quote: '50', splits })!
    const gutschrift = berechneAnteiligeVorsteuer({ ust: '0.14', quote: '50', splits })!   // Gutschrift: gleiche Beträge, nur andere Buchungsrichtung
    expect(gutschrift.abziehbar).toBe(rechnung.abziehbar)
    expect(gutschrift.abziehbar).toBe(6)                        // 3 + 3, nicht 4 + 4
    const vr = buchungsvorschau({ kz: 'anteilig', brutto: '1.00', ust: '0.07', quote: '50' })!
    const vg = buchungsvorschau({ kz: 'anteilig', brutto: '1.00', ust: '0.07', quote: '50', istGutschrift: true })!
    expect(vg.map(z => z.betrag)).toEqual(vr.map(z => z.betrag))   // gleiche Beträge in der Vorschau
    expect(vr[1]).toMatchObject({ soll: '1576 Vorsteuer' })
    expect(vg[1]).toMatchObject({ haben: '1576 Vorsteuer' })
    expect(vr[1].betrag).toMatch(/^0,03\s€$/)
    expect(vg[1].betrag).toMatch(/^0,03\s€$/)
  })

  it('USt 0,01 bei 40 %: 0,00 abziehbar, auch bei Gutschrift', () => {
    expect(berechneAnteiligeVorsteuer({ ust: '0.01', quote: '40.00' })).toMatchObject({ abziehbar: 0, nichtAbziehbar: 1 })
  })

  it('ungültige Quote oder USt -> null (keine Anzeige, kein Raten)', () => {
    expect(berechneAnteiligeVorsteuer({ ust: '190.00', quote: '' })).toBeNull()
    expect(berechneAnteiligeVorsteuer({ ust: '190.00', quote: '120.00' })).toBeNull()
    expect(berechneAnteiligeVorsteuer({ ust: '190.00', quote: '-1' })).toBeNull()
    expect(berechneAnteiligeVorsteuer({ ust: 'abc', quote: '40.00' })).toBeNull()
    expect(berechneAnteiligeVorsteuer({ ust: '1', quote: '40.00', splits: [{ satz: '19', ust: '' }] })).toBeNull()
  })
})

describe('formatQuote / jahrDesDatums / hatVorsteuerabzug', () => {
  it('Quote als „40,00 %“', () => {
    expect(formatQuote('40.00')).toBe('40,00 %')
    expect(formatQuote('33.3')).toBe('33,30 %')
    expect(formatQuote('0')).toBe('0,00 %')
    expect(formatQuote(null)).toBe('—')
  })

  it('Jahr des Datums, sonst das laufende Jahr (wie das Backend: Rechnungsdatum, sonst heute)', () => {
    expect(jahrDesDatums('2027-12-31')).toBe(2027)
    expect(jahrDesDatums('', new Date('2031-03-01'))).toBe(2031)
    expect(jahrDesDatums(null, new Date('2031-03-01'))).toBe(2031)
    expect(jahrDesDatums('kaputt', new Date('2031-03-01'))).toBe(2031)
  })

  it('buchungsdatumFuerJahr: Buchungsdatum, sonst Rechnungsdatum, sonst null (dann laufendes Jahr)', () => {
    expect(buchungsdatumFuerJahr('2028-01-01', '2027-12-15')).toBe('2028-01-01')
    expect(buchungsdatumFuerJahr('', '2027-12-15')).toBe('2027-12-15')
    expect(buchungsdatumFuerJahr(null, '2027-12-15T00:00:00')).toBe('2027-12-15T00:00:00')
    expect(buchungsdatumFuerJahr('20281-01-01', '2027-12-15')).toBe('2027-12-15')      // unvollständig/unlesbar = nicht gesetzt
    expect(buchungsdatumFuerJahr('', null)).toBeNull()
    expect(jahrDesDatums(buchungsdatumFuerJahr('', null), new Date('2031-03-01'))).toBe(2031)
  })

  it('istIsoDatum und istAusgleichSperre', () => {
    expect(istIsoDatum('2028-01-01')).toBe(true)
    expect(istIsoDatum('')).toBe(false)
    expect(istIsoDatum('2028-1-1')).toBe(false)
    expect(istAusgleichSperre('… ist ein Vorsteuer-Jahresausgleich verbucht und das Buchungsdatum …')).toBe(true)
    expect(istAusgleichSperre('Freigabe fehlgeschlagen.')).toBe(false)
  })

  it('Vorsteuerabzug bei voll und anteilig', () => {
    expect(hatVorsteuerabzug('voll')).toBe(true)
    expect(hatVorsteuerabzug('anteilig')).toBe(true)
    expect(hatVorsteuerabzug('nicht')).toBe(false)
    expect(hatVorsteuerabzug('')).toBe(false)
  })
})

function vorschau(extra: Partial<SchluesselVorschau> = {}): SchluesselVorschau {
  return {
    objekt_id: 'o1', jahr: 2027, art: 'vorlaeufig', anteilig_freigeschaltet: true, feststellbar: true, feststellung_hindernisse: [],
    aktiver_schluessel: { quote: '40.00', id: 's1' } as never, berechnung: {} as never, vorschlag: {} as never, ...extra,
  }
}

describe('bewerteAnteiligOption', () => {
  const basis = { jahr: 2027, hatKostenverursacher: false, vorschau: null, fehler: null, laedt: false }

  it('verfügbar mit Quote des aktiven Schlüssels', () => {
    expect(bewerteAnteiligOption({ ...basis, vorschau: vorschau() })).toEqual({ art: 'verfuegbar', jahr: 2027, quote: '40.00' })
  })

  it('Kostenverursacher: nur Gemeinkosten (hat Vorrang, auch ohne Vorschau)', () => {
    const s = bewerteAnteiligOption({ ...basis, hatKostenverursacher: true, vorschau: vorschau(), laedt: false })
    expect(s.art).toBe('kostenverursacher')
    expect(anteiligHinweisText(s)).toMatch(/nur für Gemeinkosten/)
  })

  it('Flag aus -> „noch nicht freigeschaltet“ (vor der Schlüsselprüfung)', () => {
    const s = bewerteAnteiligOption({ ...basis, vorschau: vorschau({ anteilig_freigeschaltet: false, aktiver_schluessel: null }) })
    expect(s.art).toBe('flag_aus')
    expect(anteiligHinweisText(s)).toBe('Vorsteuer-Aufteilung noch nicht freigeschaltet.')
  })

  it('kein aktiver vorläufiger Schlüssel des Jahres -> Hinweis mit Jahr', () => {
    const s = bewerteAnteiligOption({ ...basis, jahr: 2028, vorschau: vorschau({ aktiver_schluessel: null }) })
    expect(s).toEqual({ art: 'kein_schluessel', jahr: 2028 })
    expect(anteiligHinweisText(s)).toMatch(/^Für 2028 ist noch kein vorläufiger Vorsteuerschlüssel festgestellt — bitte unter Buchhaltung → Vorsteuer-Aufteilung feststellen/)
  })

  it('lädt / Fehler', () => {
    expect(bewerteAnteiligOption({ ...basis, laedt: true }).art).toBe('laedt')
    expect(bewerteAnteiligOption({ ...basis }).art).toBe('laedt')           // noch keine Antwort
    const f = bewerteAnteiligOption({ ...basis, fehler: 'Netzwerkfehler' })
    expect(f).toEqual({ art: 'fehler', jahr: 2027, text: 'Netzwerkfehler' })
    expect(anteiligHinweisText(f)).toMatch(/konnte nicht geprüft werden: Netzwerkfehler/)
    expect(anteiligHinweisText({ art: 'verfuegbar', jahr: 2027, quote: '40.00' })).toBeNull()
  })
})

describe('buchungsvorschau bei „anteilig“', () => {
  it('Beispiel 1000 + 190, 40 %: Soll 15900 1.114,00; Soll 1576 76,00; je Haben Kreditor', () => {
    const z = buchungsvorschau({ kz: 'anteilig', brutto: '1190.00', ust: '190.00', quote: '40.00' })!
    expect(z).toHaveLength(2)
    expect(z[0]).toMatchObject({ soll: '15900 Schwebende Eingangsrechnungen', haben: 'Kreditor (70xxx)', betrag: '1.114,00 €' })
    expect(z[1]).toMatchObject({ soll: '1576 Vorsteuer', haben: 'Kreditor (70xxx)', betrag: '76,00 €' })
    // Summe der Beine = Brutto (Kreditor-OP 1.190,00)
    expect(1114_00 + 76_00).toBe(1190_00)
  })

  it('Splits: je Steuersatz ein 1576-Bein, Aufwand = brutto − Summe abziehbar', () => {
    const z = buchungsvorschau({
      kz: 'anteilig', brutto: '129.70', ust: '19.77', quote: '33.33',
      splits: [{ satz: '19', ust: '19.07' }, { satz: '7', ust: '0.70' }],
    })!
    expect(z.map(x => x.betrag)).toEqual(['123,12 €', '6,35 €', '0,23 €'])
    expect(z[1].text).toMatch(/19 %/)
    expect(z[2].text).toMatch(/7 %/)
  })

  it('Quote 0: nur die Aufwandsbuchung, kein 1576-Bein', () => {
    const z = buchungsvorschau({ kz: 'anteilig', brutto: '1190.00', ust: '190.00', quote: '0.00' })!
    expect(z).toHaveLength(1)
    expect(z[0].betrag).toBe('1.190,00 €')
  })

  it('Gutschrift: alle Beine vertauscht', () => {
    const z = buchungsvorschau({ kz: 'anteilig', brutto: '1190.00', ust: '190.00', quote: '40.00', istGutschrift: true })!
    expect(z[0]).toMatchObject({ soll: 'Kreditor (70xxx)', haben: '15900 Schwebende Eingangsrechnungen' })
    expect(z[1]).toMatchObject({ soll: 'Kreditor (70xxx)', haben: '1576 Vorsteuer', betrag: '76,00 €' })
  })

  it('ohne Quote oder mit USt über Brutto: keine Vorschau', () => {
    expect(buchungsvorschau({ kz: 'anteilig', brutto: '1190.00', ust: '190.00' })).toBeNull()
    expect(buchungsvorschau({ kz: 'anteilig', brutto: '100.00', ust: '190.00', quote: '40' })).toBeNull()
  })

  it('„voll“ und „nicht“ bleiben unverändert', () => {
    expect(buchungsvorschau({ kz: 'voll', brutto: '1190.00', ust: '190.00' })!.map(z => z.betrag)).toEqual(['1.000,00 €', '190,00 €'])
    expect(buchungsvorschau({ kz: 'nicht', brutto: '1190.00', ust: '190.00' })!.map(z => z.betrag)).toEqual(['1.190,00 €'])
  })
})

describe('pruefeFreigabeEingaben bei „anteilig“', () => {
  const ok = { kz: 'anteilig' as const, netto: '1000.00', brutto: '1190.00', ust: '190.00', satz: '19', splits: [] }

  it('wie „voll“: USt > 0, brutto = netto + USt, Steuersatz', () => {
    expect(pruefeFreigabeEingaben(ok)).toEqual([])
    expect(pruefeFreigabeEingaben({ ...ok, ust: '0' })[0]).toMatch(/größer 0/)
    expect(pruefeFreigabeEingaben({ ...ok, ust: '180.00' })[0]).toMatch(/muss Netto/)
    expect(pruefeFreigabeEingaben({ ...ok, satz: '' })[0]).toMatch(/Steuersatz/)
  })

  it('ohne Wahl: Pflichttext nennt alle drei Optionen', () => {
    const t = pruefeFreigabeEingaben({ ...ok, kz: '' })[0]
    expect(t).toMatch(/voll abziehbar/)
    expect(t).toMatch(/anteilig abziehbar/)
    expect(t).toMatch(/nicht abziehbar/)
  })
})

describe('Badge und Storno-Bedingung', () => {
  const r = { vorsteuer_kz: 'anteilig' as const, vorsteuer_betrag: '76.00', vorsteuer_quote: '40.00', ust_betrag: '190.00' }

  it('Badge „Vorsteuer: anteilig 40,00 % (76,00 €)“', () => {
    expect(vorsteuerBadgeText(r)).toBe('Vorsteuer: anteilig 40,00 % (76,00 €)')
    expect(vorsteuerBadgeText({ ...r, vorsteuer_betrag: '0.00', vorsteuer_quote: '0.00' })).toBe('Vorsteuer: anteilig 0,00 % (0,00 €)')
  })

  it('Badge ohne Quote/Betrag fällt zurück; voll und nicht unverändert', () => {
    expect(vorsteuerBadgeText({ ...r, vorsteuer_betrag: null, vorsteuer_quote: null })).toBe('Vorsteuer: anteilig')
    expect(vorsteuerBadgeText({ vorsteuer_kz: 'voll', vorsteuer_betrag: '190.00', ust_betrag: '190.00' })).toBe('Vorsteuer: voll (190,00 €)')
    expect(vorsteuerBadgeText({ vorsteuer_kz: 'nicht', vorsteuer_betrag: null, ust_betrag: null })).toBe('Vorsteuer: nicht abziehbar')
    expect(vorsteuerBadgeText({ vorsteuer_kz: '', vorsteuer_betrag: null, ust_betrag: null })).toBeNull()
  })

  it('Freigabe-Storno: freigegeben (unbezahlt) mit voll ODER anteilig', () => {
    expect(kannFreigabeStornieren({ status: 'freigegeben', vorsteuer_kz: 'anteilig' })).toBe(true)
    expect(kannFreigabeStornieren({ status: 'freigegeben', vorsteuer_kz: 'voll' })).toBe(true)
    expect(kannFreigabeStornieren({ status: 'freigegeben', vorsteuer_kz: 'nicht' })).toBe(false)
    expect(kannFreigabeStornieren({ status: 'freigegeben', vorsteuer_kz: '' })).toBe(false)
    for (const status of ['teilbezahlt', 'bezahlt', 'storniert', 'zur_freigabe'] as const) {
      expect(kannFreigabeStornieren({ status, vorsteuer_kz: 'anteilig' })).toBe(false)
    }
  })
})

describe('veraltete Texte', () => {
  it('Gemischt-Hinweis nennt den aktuellen Stand, nicht mehr „Stufe 5c“', () => {
    expect(GEMISCHT_HINWEIS).not.toMatch(/Stufe 5c/)
    expect(GEMISCHT_HINWEIS).not.toMatch(/Gemeinkosten = nicht abziehbar/)
    expect(GEMISCHT_HINWEIS).toMatch(/Einheiten mit steuerpflichtigem Mietvertrag/)
    expect(GEMISCHT_HINWEIS).toMatch(/alle Einheiten des Objekts steuerpflichtig vermietet sind/)
    expect(GEMISCHT_HINWEIS).toMatch(/„Kein Vorsteuerabzug“ oder — bei Gemeinkosten, nach Freischaltung — „anteilig“/)
  })
})
