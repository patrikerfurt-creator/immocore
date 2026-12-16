import { describe, it, expect } from 'vitest'
import {
  begruendungAusreichend, begruendungLaenge, bewegungLabel, buchungsBuendel, buendelText, formatDifferenz, formatZahl, istNullausgleich,
  jahrAbgelaufen, jahrGueltig, normalisiereQuote, richtungText,
} from './vorsteuerAufteilungHilfen'
import type { AusgleichBuendel } from '../../api/vorsteuerAusgleich'

const B = (extra: Partial<AusgleichBuendel>): AusgleichBuendel => ({
  kontonummer: '50100', ust_satz: '19.00', differenz: '0.00', richtung: null, betrag: '0.00', anzahl_positionen: 1, ...extra,
})

describe('Jahr', () => {
  it('jahrAbgelaufen: nur Jahre vor dem laufenden Jahr', () => {
    const heute = new Date('2027-03-01T10:00:00')
    expect(jahrAbgelaufen(2026, heute)).toBe(true)
    expect(jahrAbgelaufen(2027, heute)).toBe(false)
    expect(jahrAbgelaufen(2028, heute)).toBe(false)
  })
  it('jahrGueltig: 2000..2100, ganzzahlig', () => {
    expect(jahrGueltig(2026)).toBe(true)
    expect(jahrGueltig(1999)).toBe(false)
    expect(jahrGueltig(2101)).toBe(false)
    expect(jahrGueltig(NaN)).toBe(false)
    expect(jahrGueltig(2026.5)).toBe(false)
  })
})

describe('normalisiereQuote', () => {
  it('nimmt deutsche und englische Schreibweise, liefert API-Text mit zwei Nachkommastellen', () => {
    expect(normalisiereQuote('40')).toBe('40.00')
    expect(normalisiereQuote('40,5')).toBe('40.50')
    expect(normalisiereQuote('0')).toBe('0.00')
    expect(normalisiereQuote('100,00')).toBe('100.00')
  })
  it('lehnt leer, > 100, negativ, mehr als zwei Nachkommastellen und Text ab (nie runden)', () => {
    for (const x of ['', '  ', '100,01', '-1', '40,123', 'abc']) expect(normalisiereQuote(x)).toBeNull()
  })
})

describe('Begründung', () => {
  it('zählt nach trim; ab 20 Zeichen ausreichend', () => {
    expect(begruendungLaenge('  abc  ')).toBe(3)
    expect(begruendungAusreichend('x'.repeat(19))).toBe(false)
    expect(begruendungAusreichend(`  ${'x'.repeat(20)}  `)).toBe(true)
  })
})

describe('Formate', () => {
  it('formatZahl: deutsch, mind. 2, höchstens 4 Nachkommastellen, ohne Runden', () => {
    expect(formatZahl('1000.0000')).toBe('1.000,00')
    expect(formatZahl('75.5')).toBe('75,50')
    expect(formatZahl('2500.1234')).toBe('2.500,1234')
    expect(formatZahl('2500.12345')).toBe('2.500,1234')
    expect(formatZahl(null)).toBe('—')
    expect(formatZahl('abc')).toBe('—')
    expect(formatZahl(365)).toBe('365,00')
  })
  it('formatDifferenz: Pluszeichen nur bei positiven Werten', () => {
    expect(formatDifferenz('19.00')).toBe('+19,00 €')
    expect(formatDifferenz('-1.00')).toBe('-1,00 €')
    expect(formatDifferenz('0.00')).toBe('0,00 €')
    expect(formatDifferenz(null)).toBe('—')
  })
  it('bewegungLabel: bekannte Bewegungen deutsch, unbekannte unverändert', () => {
    expect(bewegungLabel('freigabe')).toBe('Freigabe')
    expect(bewegungLabel('skonto')).toBe('Skonto')
    expect(bewegungLabel('sonstwas')).toBe('sonstwas')
  })
})

describe('Buchungsrichtung', () => {
  it('Klartext je Richtung', () => {
    expect(richtungText('soll_1576', '50100')).toBe('Soll 1576 / Haben 50100')
    expect(richtungText('haben_1576', '50100')).toBe('Soll 50100 / Haben 1576')
    expect(richtungText(null, '50100')).toBe('keine Buchung')
  })
  it('buendelText nennt Buchungssatz und Betrag', () => {
    expect(buendelText(B({ richtung: 'soll_1576', differenz: '19.00', betrag: '19.00' }))).toBe('Soll 1576 / Haben 50100 · 19,00 €')
  })
  it('istNullausgleich nur bei verbuchbar und ohne Bündel mit Richtung', () => {
    expect(istNullausgleich({ verbuchbar: true, buendel: [B({})] })).toBe(true)
    expect(istNullausgleich({ verbuchbar: true, buendel: [B({ richtung: 'soll_1576', differenz: '1.00', betrag: '1.00' })] })).toBe(false)
    expect(istNullausgleich({ verbuchbar: false, buendel: [B({})] })).toBe(false)
  })
  it('buchungsBuendel: nur Bündel mit Differenz', () => {
    const mit = B({ richtung: 'haben_1576', differenz: '-1.00', betrag: '1.00' })
    expect(buchungsBuendel({ buendel: [B({}), mit] })).toEqual([mit])
  })
})
