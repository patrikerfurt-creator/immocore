import { describe, it, expect } from 'vitest'
import {
  abstimmungKlassen, abstimmungStatusLabel, istHinweisAbstimmung, vorsteuerBuchungssatz,
} from './ustVoranmeldungHilfen'

const TEXT_7D = 'Hinweis: Vorsteuer evtl. nicht erfasst: 3 Buchungen, Σ brutto 357.00.'

describe('istHinweisAbstimmung (7d/7f: ok + „Hinweis:“)', () => {
  it('erkennt den Text-Präfix nur bei Status ok', () => {
    expect(istHinweisAbstimmung({ status: 'ok', text: TEXT_7D })).toBe(true)
    expect(istHinweisAbstimmung({ status: 'ok', text: '  Hinweis: mit Leerraum davor' })).toBe(true)
    expect(istHinweisAbstimmung({ status: 'warnung', text: TEXT_7D })).toBe(false)
    expect(istHinweisAbstimmung({ status: 'fehler', text: TEXT_7D })).toBe(false)
  })

  it('kein Treffer ohne Präfix am Anfang', () => {
    expect(istHinweisAbstimmung({ status: 'ok', text: 'Keine Ausgaben im Zeitraum.' })).toBe(false)
    expect(istHinweisAbstimmung({ status: 'ok', text: 'Siehe Hinweis: später im Text' })).toBe(false)
    expect(istHinweisAbstimmung({ status: 'ok', text: 'hinweis: klein' })).toBe(false)
    expect(istHinweisAbstimmung({ status: 'ok', text: '' })).toBe(false)
  })
})

describe('abstimmungKlassen / abstimmungStatusLabel mit Text', () => {
  it('Hinweis: gelb gestrichelt, nicht grün; sonst unverändert (auch ohne Text-Argument)', () => {
    const k = abstimmungKlassen('ok', TEXT_7D)
    expect(k).toContain('yellow')
    expect(k).toContain('border-dashed')
    expect(k).not.toContain('green')
    expect(abstimmungKlassen('ok', 'Alles in Ordnung.')).toContain('green')
    expect(abstimmungKlassen('ok')).toContain('green')
    expect(abstimmungKlassen('warnung', TEXT_7D)).toContain('amber')
    expect(abstimmungKlassen('fehler', TEXT_7D)).toContain('red')
  })

  it('Status-Beschriftung: „Hinweis“ für reine Hinweise, sonst nach Status', () => {
    expect(abstimmungStatusLabel({ status: 'ok', text: TEXT_7D })).toBe('Hinweis')
    expect(abstimmungStatusLabel({ status: 'ok', text: 'passt' })).toBe('In Ordnung')
    expect(abstimmungStatusLabel({ status: 'warnung', text: 'x' })).toBe('Warnung')
    expect(abstimmungStatusLabel({ status: 'fehler', text: 'x' })).toBe('Fehler')
  })
})

describe('vorsteuerBuchungssatz', () => {
  it('positiv: Soll 1780 / Haben 1576 = Vorsteuer', () => {
    const t = vorsteuerBuchungssatz('190.00')!
    expect(t).toMatch(/Soll 1780.*\/ Haben 1576.*= Vorsteuer 190,00.€/)
  })

  it('negativ: Beine getauscht, Betrag ohne Vorzeichen', () => {
    const t = vorsteuerBuchungssatz('-40.00')!
    expect(t).toMatch(/Soll 1576.*\/ Haben 1780.*40,00.€/)
    expect(t).not.toContain('-40')
  })

  it('0, leer, ungültig -> kein Zusatz', () => {
    expect(vorsteuerBuchungssatz('0.00')).toBeNull()
    expect(vorsteuerBuchungssatz('')).toBeNull()
    expect(vorsteuerBuchungssatz(null)).toBeNull()
    expect(vorsteuerBuchungssatz('abc')).toBeNull()
  })
})
