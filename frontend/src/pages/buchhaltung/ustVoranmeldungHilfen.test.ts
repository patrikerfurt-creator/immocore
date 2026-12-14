import { describe, it, expect } from 'vitest'
import {
  abstimmungKlassen, berechneZeitraum, datumDe, ersetzbareVoranmeldung, formatEuro, hatAbstimmungsfehler, istMietobjektOderUnbekannt,
  istOffeneVoranmeldung, istZhSev, offenerBetragText, ohneVorzeichen, richtungPasst, richtungsHinweis,
  vorigerMonat, vorzeichen, zahllastArt, zahlungenZumZeitraum, zeitraumLabel,
} from './ustVoranmeldungHilfen'
import type { UStFinanzamtZahlung } from '../../api/ustVoranmeldung'

describe('berechneZeitraum', () => {
  it('Monat: Monatserster bis Monatsletzter', () => {
    expect(berechneZeitraum('monat', 2027, 1)).toEqual({ von: '2027-01-01', bis: '2027-01-31' })
    expect(berechneZeitraum('monat', 2027, 4)).toEqual({ von: '2027-04-01', bis: '2027-04-30' })
    expect(berechneZeitraum('monat', 2027, 12)).toEqual({ von: '2027-12-01', bis: '2027-12-31' })
  })

  it('Februar: Schaltjahr und normales Jahr', () => {
    expect(berechneZeitraum('monat', 2028, 2).bis).toBe('2028-02-29')
    expect(berechneZeitraum('monat', 2027, 2).bis).toBe('2027-02-28')
    expect(berechneZeitraum('monat', 2100, 2).bis).toBe('2100-02-28')
  })

  it('Quartal: Quartalserster bis Quartalsende', () => {
    expect(berechneZeitraum('quartal', 2027, 1)).toEqual({ von: '2027-01-01', bis: '2027-03-31' })
    expect(berechneZeitraum('quartal', 2027, 2)).toEqual({ von: '2027-04-01', bis: '2027-06-30' })
    expect(berechneZeitraum('quartal', 2027, 3)).toEqual({ von: '2027-07-01', bis: '2027-09-30' })
    expect(berechneZeitraum('quartal', 2027, 4)).toEqual({ von: '2027-10-01', bis: '2027-12-31' })
  })

  it('ungültige Nummern werfen', () => {
    expect(() => berechneZeitraum('monat', 2027, 0)).toThrow()
    expect(() => berechneZeitraum('monat', 2027, 13)).toThrow()
    expect(() => berechneZeitraum('quartal', 2027, 5)).toThrow()
    expect(() => berechneZeitraum('quartal', 2027, 1.5)).toThrow()
  })
})

describe('vorigerMonat', () => {
  it('Januar -> Dezember des Vorjahres', () => {
    expect(vorigerMonat(new Date(2027, 0, 15))).toEqual({ jahr: 2026, nr: 12 })
  })
  it('sonst Vormonat im selben Jahr', () => {
    expect(vorigerMonat(new Date(2026, 11, 14))).toEqual({ jahr: 2026, nr: 11 })
  })
})

describe('zeitraumLabel / datumDe', () => {
  it('erkennt Monat und Quartal', () => {
    expect(zeitraumLabel('2027-03-01', '2027-03-31')).toBe('März 2027')
    expect(zeitraumLabel('2028-02-01', '2028-02-29')).toBe('Februar 2028')
    expect(zeitraumLabel('2027-01-01', '2027-03-31')).toBe('1. Quartal 2027')
    expect(zeitraumLabel('2027-10-01', '2027-12-31')).toBe('4. Quartal 2027')
  })
  it('sonst von – bis', () => {
    expect(zeitraumLabel('2027-02-01', '2027-04-30')).toBe('01.02.2027 – 30.04.2027')
    expect(zeitraumLabel('2027-01-01', '2027-01-20')).toBe('01.01.2027 – 20.01.2027')
  })
  it('datumDe', () => {
    expect(datumDe('2027-01-31')).toBe('31.01.2027')
    expect(datumDe('2027-01-31T10:00:00Z')).toBe('31.01.2027')
    expect(datumDe(null)).toBe('—')
  })
})

describe('Betragsformatierung', () => {
  it('formatEuro: Tausenderpunkt, Komma, zwei Stellen', () => {
    expect(formatEuro('1190.00')).toBe('1.190,00\u00a0€')
    expect(formatEuro('1234567.5')).toBe('1.234.567,50\u00a0€')
    expect(formatEuro('0.00')).toBe('0,00\u00a0€')
    expect(formatEuro('12')).toBe('12,00\u00a0€')
    expect(formatEuro('-190.40')).toBe('-190,40\u00a0€')
  })
  it('formatEuro: Minus-Null wird 0,00; ungültig -> Strich', () => {
    expect(formatEuro('-0.00')).toBe('0,00\u00a0€')
    expect(formatEuro(null)).toBe('—')
    expect(formatEuro('')).toBe('—')
    expect(formatEuro('abc')).toBe('—')
  })
  it('vorzeichen / ohneVorzeichen', () => {
    expect(vorzeichen('190.00')).toBe(1)
    expect(vorzeichen('-0.01')).toBe(-1)
    expect(vorzeichen('0.00')).toBe(0)
    expect(vorzeichen('-0.00')).toBe(0)
    expect(vorzeichen(undefined)).toBe(0)
    expect(ohneVorzeichen('-190.00')).toBe('190.00')
    expect(ohneVorzeichen('190.00')).toBe('190.00')
  })
  it('zahllastArt / offenerBetragText', () => {
    expect(zahllastArt('190.00')).toBe('Zahllast')
    expect(zahllastArt('-5.00')).toBe('Erstattung')
    expect(zahllastArt('0.00')).toBe('ausgeglichen')
    expect(offenerBetragText('190.00')).toBe('190,00\u00a0€ noch zu zahlen')
    expect(offenerBetragText('-50.00')).toBe('50,00\u00a0€ Erstattung offen')
    expect(offenerBetragText('0.00')).toBe('ausgeglichen')
  })
})

describe('Abstimmung', () => {
  it('Farben je Status', () => {
    expect(abstimmungKlassen('ok')).toContain('green')
    expect(abstimmungKlassen('warnung')).toContain('amber')
    expect(abstimmungKlassen('fehler')).toContain('red')
  })
  it('hatAbstimmungsfehler', () => {
    expect(hatAbstimmungsfehler([{ status: 'ok' }, { status: 'warnung' }])).toBe(false)
    expect(hatAbstimmungsfehler([{ status: 'ok' }, { status: 'fehler' }])).toBe(true)
  })
})

describe('Objekttyp', () => {
  it('istZhSev ist strikt', () => {
    expect(istZhSev('ZH')).toBe(true)
    expect(istZhSev('SEV')).toBe(true)
    expect(istZhSev('WEG')).toBe(false)
    expect(istZhSev('')).toBe(false)
    expect(istZhSev(null)).toBe(false)
  })
  it('Seite: unbekannter Typ zulässig, WEG nicht', () => {
    expect(istMietobjektOderUnbekannt(null)).toBe(true)
    expect(istMietobjektOderUnbekannt('')).toBe(true)
    expect(istMietobjektOderUnbekannt('ZH')).toBe(true)
    expect(istMietobjektOderUnbekannt('WEG')).toBe(false)
  })
})

describe('Voranmeldungen / Finanzamt', () => {
  it('istOffeneVoranmeldung: verbucht und offener Betrag ungleich 0', () => {
    expect(istOffeneVoranmeldung({ status: 'verbucht', offener_betrag: '190.00' })).toBe(true)
    expect(istOffeneVoranmeldung({ status: 'verbucht', offener_betrag: '-10.00' })).toBe(true)
    expect(istOffeneVoranmeldung({ status: 'verbucht', offener_betrag: '0.00' })).toBe(false)
    expect(istOffeneVoranmeldung({ status: 'storniert', offener_betrag: '190.00' })).toBe(false)
  })

  it('zahlungenZumZeitraum filtert nach von/bis', () => {
    const z = (von: string, bis: string) => ({ zeitraum_von: von, zeitraum_bis: bis }) as UStFinanzamtZahlung
    const liste = [z('2027-01-01', '2027-01-31'), z('2027-02-01', '2027-02-28')]
    expect(zahlungenZumZeitraum(liste, { zeitraum_von: '2027-02-01', zeitraum_bis: '2027-02-28' })).toEqual([liste[1]])
  })

  it('richtungPasst: Ausgang <-> Zahllast, Eingang <-> Erstattung', () => {
    expect(richtungPasst('-190.00', '190.00')).toBe(true)
    expect(richtungPasst('190.00', '-190.00')).toBe(true)
    expect(richtungPasst('190.00', '190.00')).toBe(false)
    expect(richtungPasst('-190.00', '-190.00')).toBe(false)
    expect(richtungPasst('-190.00', '0.00')).toBe(false)
  })

  it('richtungsHinweis nennt Richtung und Obergrenze', () => {
    expect(richtungsHinweis('-5.00')).toContain('Bankausgang')
    expect(richtungsHinweis('-5.00')).toContain('offenen Betrag')
    expect(richtungsHinweis('5.00')).toContain('Bankeingang')
  })
})

describe('ersetzbareVoranmeldung', () => {
  const v = (id: string, status: 'verbucht' | 'storniert', ersetzt_id: string | null = null, von = '2027-01-01', bis = '2027-01-31') =>
    ({ id, status, zeitraum_von: von, zeitraum_bis: bis, ersetzt_id })

  it('findet die stornierte Voranmeldung des Zeitraums', () => {
    expect(ersetzbareVoranmeldung([v('a', 'storniert')], '2027-01-01', '2027-01-31')).toBe('a')
  })
  it('nichts bei anderem Zeitraum, bei verbuchter oder bei bereits ersetzter Voranmeldung', () => {
    expect(ersetzbareVoranmeldung([v('a', 'storniert')], '2027-02-01', '2027-02-28')).toBeNull()
    expect(ersetzbareVoranmeldung([v('a', 'verbucht')], '2027-01-01', '2027-01-31')).toBeNull()
    expect(ersetzbareVoranmeldung([v('a', 'storniert'), v('b', 'verbucht', 'a')], '2027-01-01', '2027-01-31')).toBeNull()
  })
})
