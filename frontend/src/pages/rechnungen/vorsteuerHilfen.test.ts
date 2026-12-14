import { describe, it, expect } from 'vitest'
import { AxiosError } from 'axios'
import {
  buchungsvorschau, centZuText, formatCent, istKleinbetrag, istVorsteuerObjekt, kannFreigabeStornieren,
  nettoUstBrutto, normalisiereBetrag, pruefeFreigabeEingaben, rechnungFehler, satzLabel, ungueltigeVorsteuerEingabe, ustVorschlagKleinbetrag,
  vorsteuerBadgeText, zuCent, ZEITRAUM_GESPERRT_HINWEIS,
} from './vorsteuerHilfen'

function axiosFehler(status: number, data: unknown) {
  const e = new AxiosError('x')
  e.response = { status, data, statusText: '', headers: {}, config: {} as never }
  return e
}

describe('zuCent / centZuText / normalisiereBetrag', () => {
  it('parst Punkt- und Komma-Schreibweise ohne Gleitkomma', () => {
    expect(zuCent('190.00')).toBe(19000)
    expect(zuCent('190,5')).toBe(19050)
    expect(zuCent('1.190,00')).toBe(119000)
    expect(zuCent(' 0,07 € ')).toBe(7)
    expect(zuCent('19')).toBe(1900)
    expect(zuCent('-5,00')).toBe(-500)
    expect(zuCent('190.1000')).toBe(19010)   // überzählige Nullen sind unschädlich
  })

  it('leer, ungültig oder mehr als zwei echte Nachkommastellen -> null (nie runden)', () => {
    expect(zuCent('')).toBeNull()
    expect(zuCent(null)).toBeNull()
    expect(zuCent('abc')).toBeNull()
    expect(zuCent('1.190')).toBeNull()       // 3 Nachkommastellen: nicht raten
    expect(zuCent('0,005')).toBeNull()
    expect(zuCent('1,2,3')).toBeNull()
  })

  it('centZuText: Punkt, zwei Stellen, Vorzeichen', () => {
    expect(centZuText(19000)).toBe('190.00')
    expect(centZuText(5)).toBe('0.05')
    expect(centZuText(-250)).toBe('-2.50')
  })

  it('normalisiereBetrag: deutsche Eingabe -> API-Text', () => {
    expect(normalisiereBetrag('190,5')).toBe('190.50')
    expect(normalisiereBetrag('1.190,00')).toBe('1190.00')
    expect(normalisiereBetrag('x')).toBeNull()
  })

  it('formatCent / satzLabel', () => {
    expect(formatCent(119000)).toBe('1.190,00 €')
    expect(formatCent(null)).toBe('—')
    expect(satzLabel(1900)).toBe('19')
    expect(satzLabel(700)).toBe('7')
    expect(satzLabel(750)).toBe('7,5')
    expect(satzLabel(705)).toBe('7,05')
  })
})

describe('Kleinbetrag: ustVorschlagKleinbetrag (HALF_UP auf Cent)', () => {
  it('19 %: 119,00 -> 19,00 / Netto 100,00', () => {
    expect(ustVorschlagKleinbetrag('119.00', '19')).toEqual({ ust: '19.00', netto: '100.00' })
  })

  it('7 %: 107,00 -> 7,00 / Netto 100,00', () => {
    expect(ustVorschlagKleinbetrag('107,00', '7,00')).toEqual({ ust: '7.00', netto: '100.00' })
  })

  it('rundet kaufmännisch auf Cent: 250,00 bei 19 % (39,9159) -> 39,92; bei 7 % (16,3551) -> 16,36', () => {
    expect(ustVorschlagKleinbetrag('250.00', '19')).toEqual({ ust: '39.92', netto: '210.08' })
    expect(ustVorschlagKleinbetrag('250.00', '7')).toEqual({ ust: '16.36', netto: '233.64' })
  })

  it('weitere Werte: 12,99 @19 -> 2,07; 12,99 @7 -> 0,85; 99,99 @19 -> 15,96', () => {
    expect(ustVorschlagKleinbetrag('12.99', '19')?.ust).toBe('2.07')   // 12,99 × 19/119 = 2,0741
    expect(ustVorschlagKleinbetrag('12.99', '7')?.ust).toBe('0.85')    // 12,99 × 7/107 = 0,8498
    expect(ustVorschlagKleinbetrag('99.99', '19')?.ust).toBe('15.96')  // 15,9648
  })

  it('Grenzfälle: kleinster Betrag, exakte Halb-Cent-Rundung (100 % -> HALF_UP), Netto + USt = Brutto', () => {
    expect(ustVorschlagKleinbetrag('0.01', '19')).toEqual({ ust: '0.00', netto: '0.01' })     // 0,0016 -> 0
    expect(ustVorschlagKleinbetrag('0.50', '19')).toEqual({ ust: '0.08', netto: '0.42' })     // 0,0798 -> 0,08
    expect(ustVorschlagKleinbetrag('0.01', '100')).toEqual({ ust: '0.01', netto: '0.00' })    // 0,005 -> aufrunden
    expect(ustVorschlagKleinbetrag('0.03', '100')).toEqual({ ust: '0.02', netto: '0.01' })    // 0,015 -> aufrunden
    const v = ustVorschlagKleinbetrag('187.43', '19')!
    expect((zuCent(v.ust) ?? 0) + (zuCent(v.netto) ?? 0)).toBe(18743)
  })

  it('über 250,00 €, Brutto 0/ungültig, Satz fehlt/0/ungültig -> null', () => {
    expect(ustVorschlagKleinbetrag('250.01', '19')).toBeNull()
    expect(ustVorschlagKleinbetrag('0', '19')).toBeNull()
    expect(ustVorschlagKleinbetrag('-5', '19')).toBeNull()
    expect(ustVorschlagKleinbetrag('abc', '19')).toBeNull()
    expect(ustVorschlagKleinbetrag('100', '')).toBeNull()
    expect(ustVorschlagKleinbetrag('100', '0')).toBeNull()
    expect(ustVorschlagKleinbetrag('100', 'x')).toBeNull()
  })

  it('istKleinbetrag: Grenze 250,00 € einschließlich', () => {
    expect(istKleinbetrag('250.00')).toBe(true)
    expect(istKleinbetrag('250,00')).toBe(true)
    expect(istKleinbetrag('250.01')).toBe(false)
    expect(istKleinbetrag('0.01')).toBe(true)
    expect(istKleinbetrag('0')).toBe(false)
    expect(istKleinbetrag('')).toBe(false)
  })
})

describe('nettoUstBrutto (nur Anzeige-Differenz)', () => {
  it('konsistent, wenn brutto − netto = USt', () => {
    expect(nettoUstBrutto('100.00', '19.00', '119.00')).toMatchObject({ differenz: 1900, konsistent: true })
  })
  it('Abweichung -> konsistent=false mit Differenz', () => {
    expect(nettoUstBrutto('100.00', '18.00', '119.00')).toMatchObject({ differenz: 1900, ust: 1800, konsistent: false })
  })
  it('fehlende Werte -> nicht beurteilbar', () => {
    expect(nettoUstBrutto('', '19.00', '119.00').konsistent).toBeNull()
    expect(nettoUstBrutto('100.00', '', '119.00')).toMatchObject({ differenz: 1900, konsistent: null })
  })
})

describe('istVorsteuerObjekt / vorsteuerBadgeText / kannFreigabeStornieren', () => {
  it('nur ZH/SEV mit Umsatzsteuer', () => {
    expect(istVorsteuerObjekt('ZH', true)).toBe(true)
    expect(istVorsteuerObjekt('SEV', true)).toBe(true)
    expect(istVorsteuerObjekt('ZH', false)).toBe(false)
    expect(istVorsteuerObjekt('WEG', true)).toBe(false)
    expect(istVorsteuerObjekt(undefined, undefined)).toBe(false)
  })

  it('Badge-Text je Kennzeichen', () => {
    expect(vorsteuerBadgeText({ vorsteuer_kz: 'voll', vorsteuer_betrag: '190.00', ust_betrag: '190.00' })).toBe('Vorsteuer: voll (190,00 €)')
    expect(vorsteuerBadgeText({ vorsteuer_kz: 'voll', vorsteuer_betrag: null, ust_betrag: '19.00' })).toBe('Vorsteuer: voll (19,00 €)')
    expect(vorsteuerBadgeText({ vorsteuer_kz: 'nicht', vorsteuer_betrag: '0.00', ust_betrag: '19.00' })).toBe('Vorsteuer: nicht abziehbar')
    expect(vorsteuerBadgeText({ vorsteuer_kz: '', vorsteuer_betrag: null, ust_betrag: null })).toBeNull()
  })

  it('Storno nur bei freigegeben + voll', () => {
    expect(kannFreigabeStornieren({ status: 'freigegeben', vorsteuer_kz: 'voll' })).toBe(true)
    expect(kannFreigabeStornieren({ status: 'freigegeben', vorsteuer_kz: 'nicht' })).toBe(false)
    expect(kannFreigabeStornieren({ status: 'freigegeben', vorsteuer_kz: '' })).toBe(false)
    expect(kannFreigabeStornieren({ status: 'bezahlt', vorsteuer_kz: 'voll' })).toBe(false)
    expect(kannFreigabeStornieren({ status: 'teilbezahlt', vorsteuer_kz: 'voll' })).toBe(false)
    expect(kannFreigabeStornieren({ status: 'storniert', vorsteuer_kz: 'voll' })).toBe(false)
    expect(kannFreigabeStornieren({ status: 'zur_freigabe', vorsteuer_kz: 'voll' })).toBe(false)
  })
})

describe('pruefeFreigabeEingaben (Vorprüfung, nur UX)', () => {
  const basis = { kz: 'voll' as const, netto: '1000.00', brutto: '1190.00', ust: '190.00', satz: '19.00', splits: [] }

  it('ohne Wahl: Pflichtwahl-Hinweis', () => {
    const f = pruefeFreigabeEingaben({ ...basis, kz: '' })
    expect(f).toHaveLength(1)
    expect(f[0]).toMatch(/voll abziehbar.*nicht abziehbar/)
  })

  it('„nicht“: keine weiteren Pflichten', () => {
    expect(pruefeFreigabeEingaben({ ...basis, kz: 'nicht', ust: '', netto: '' })).toEqual([])
  })

  it('„voll“ vollständig: kein Einwand', () => {
    expect(pruefeFreigabeEingaben(basis)).toEqual([])
  })

  it('„voll“: USt fehlt / 0 / Netto fehlt / Satz fehlt', () => {
    expect(pruefeFreigabeEingaben({ ...basis, ust: '' }).join(' ')).toMatch(/USt-Betrag laut Rechnung angeben/)
    expect(pruefeFreigabeEingaben({ ...basis, ust: '0,00', netto: '1190.00' }).join(' ')).toMatch(/größer 0/)
    expect(pruefeFreigabeEingaben({ ...basis, netto: '' }).join(' ')).toMatch(/Nettobetrag/)
    expect(pruefeFreigabeEingaben({ ...basis, satz: '' }).join(' ')).toMatch(/Steuersatz/)
  })

  it('„voll“: Brutto ≠ Netto + USt wird benannt', () => {
    const f = pruefeFreigabeEingaben({ ...basis, ust: '180,00' })
    expect(f).toHaveLength(1)
    expect(f[0]).toContain('Brutto (1.190,00 €) muss Netto (1.000,00 €) + USt (180,00 €) entsprechen')
  })

  it('Splits: Satz+USt je Position Pflicht, Summe = USt der Rechnung', () => {
    const splits = [
      { betrag: '595.00', satz: '19.00', ust: '95.00' },
      { betrag: '595.00', satz: '19.00', ust: '95.00' },
    ]
    expect(pruefeFreigabeEingaben({ ...basis, satz: '', splits })).toEqual([])
    expect(pruefeFreigabeEingaben({ ...basis, splits: [splits[0], { betrag: '595.00', satz: '', ust: '' }] }).join(' '))
      .toMatch(/Split-Position 2: Steuersatz und USt-Betrag sind Pflicht/)
    expect(pruefeFreigabeEingaben({ ...basis, splits: [splits[0], { ...splits[1], ust: '90.00' }] }).join(' '))
      .toMatch(/Summe der Split-USt \(185,00.€\) entspricht nicht dem USt-Betrag der Rechnung \(190,00.€\)/)
    expect(pruefeFreigabeEingaben({ ...basis, splits: [splits[0], { ...splits[1], ust: '700.00' }] }).join(' '))
      .toMatch(/Split-Position 2: Die USt muss zwischen 0 und dem Positionsbetrag liegen/)
  })
})

describe('buchungsvorschau (reine Anzeige)', () => {
  it('„voll“: Netto-Buchung und 1576-Bein, Soll/Haben wie im Backend', () => {
    const z = buchungsvorschau({ kz: 'voll', brutto: '1190.00', ust: '190.00' })!
    expect(z).toHaveLength(2)
    expect(z[0]).toMatchObject({ soll: '15900 Schwebende Eingangsrechnungen', haben: 'Kreditor (70xxx)', betrag: '1.000,00 €' })
    expect(z[1]).toMatchObject({ soll: '1576 Vorsteuer', haben: 'Kreditor (70xxx)', betrag: '190,00 €' })
  })

  it('Gutschrift: alle Beine vertauscht', () => {
    const z = buchungsvorschau({ kz: 'voll', brutto: '119.00', ust: '19.00', istGutschrift: true })!
    expect(z[0]).toMatchObject({ soll: 'Kreditor (70xxx)', haben: '15900 Schwebende Eingangsrechnungen' })
    expect(z[1]).toMatchObject({ soll: 'Kreditor (70xxx)', haben: '1576 Vorsteuer' })
  })

  it('Splits: je Steuersatz ein 1576-Bein (Reihenfolge des ersten Auftretens), Sätze ohne USt entfallen', () => {
    const z = buchungsvorschau({
      kz: 'voll', brutto: '321.00', ust: '40.00',
      splits: [
        { satz: '19', ust: '19.00' }, { satz: '7', ust: '7.00' }, { satz: '19', ust: '14.00' }, { satz: '0', ust: '0.00' },
      ],
    })!
    expect(z.map(x => x.betrag)).toEqual(['281,00 €', '33,00 €', '7,00 €'])
    expect(z[1].text).toBe('Umsatzsteuer 19 % (Vorsteuer)')
    expect(z[2].text).toBe('Umsatzsteuer 7 % (Vorsteuer)')
  })

  it('„nicht“: eine Buchung über Brutto', () => {
    const z = buchungsvorschau({ kz: 'nicht', brutto: '119.00', ust: '19.00' })!
    expect(z).toHaveLength(1)
    expect(z[0].betrag).toBe('119,00 €')
  })

  it('unvollständige Werte -> null', () => {
    expect(buchungsvorschau({ kz: 'voll', brutto: '', ust: '19.00' })).toBeNull()
    expect(buchungsvorschau({ kz: 'voll', brutto: '119.00', ust: '' })).toBeNull()
    expect(buchungsvorschau({ kz: 'voll', brutto: '10.00', ust: '19.00' })).toBeNull()
  })
})

describe('rechnungFehler', () => {
  it('liest {error} als Text', () => {
    expect(rechnungFehler(axiosFehler(400, { error: 'Der USt-Betrag darf nicht negativ sein.' }), 'x'))
      .toBe('Der USt-Betrag darf nicht negativ sein.')
  })

  it('error als Feld-Dict (Modellvalidierung) wird zusammengefasst', () => {
    expect(rechnungFehler(axiosFehler(400, { error: { betrag_brutto: ['Pflicht.'], rechnungsnummer: ['Doppelt.'] } }), 'x'))
      .toBe('Pflicht. Doppelt.')
  })

  it('Zeitraumsperre bekommt einen Handlungshinweis', () => {
    const t = rechnungFehler(axiosFehler(400, {
      error: 'Der Zeitraum 01.01.2027–31.03.2027 ist per Umsatzsteuer-Voranmeldung abgeschlossen: Es darf nichts …',
    }), 'x')
    expect(t).toContain('ist per Umsatzsteuer-Voranmeldung abgeschlossen')
    expect(t).toContain(ZEITRAUM_GESPERRT_HINWEIS)
  })

  it('ohne Body: Fallback bzw. Fehlermeldung', () => {
    expect(rechnungFehler({}, 'Fallback')).toBe('Fallback')
  })
})

describe('ungueltigeVorsteuerEingabe (Erfassung)', () => {
  it('leer und lesbar sind erlaubt', () => {
    expect(ungueltigeVorsteuerEingabe('', null)).toBeNull()
    expect(ungueltigeVorsteuerEingabe('190,00', null)).toBeNull()
    expect(ungueltigeVorsteuerEingabe('', [{ ust_satz: '', ust_betrag: '' }, { ust_satz: '19', ust_betrag: '95.00' }])).toBeNull()
  })

  it('unlesbarer USt-Betrag oder Split-Wert wird benannt (das Backend würde ihn still leeren)', () => {
    expect(ungueltigeVorsteuerEingabe('abc', null)).toMatch(/USt-Betrag ist keine gültige Zahl/)
    expect(ungueltigeVorsteuerEingabe('1.190', null)).toMatch(/keine gültige Zahl/)   // mehrdeutig
    expect(ungueltigeVorsteuerEingabe('', [{ ust_satz: '19', ust_betrag: '' }, { ust_satz: 'x', ust_betrag: '' }]))
      .toMatch(/Split-Position 2: Der Steuersatz/)
    expect(ungueltigeVorsteuerEingabe('', [{ ust_satz: '19', ust_betrag: '9,5,5' }]))
      .toMatch(/Split-Position 1: Der USt-Betrag/)
  })
})
