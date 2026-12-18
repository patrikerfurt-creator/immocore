import { describe, it, expect } from 'vitest'
import {
  KAUTION_VERWENDUNGSZWECK_HINWEIS, ampelFuer, hatMieterVorschlag, istKautionVorschlag, istMieterQuelle, nenntKaution, vorgewaehltesMieterkonto,
} from './mieterVorschlag'
import type { BankBuchung } from '../../types'

function b(extra: Record<string, unknown>): BankBuchung {
  return {
    id: 'bb1', betrag: '1000.00', verwendungszweck: '', erkennungs_quelle: 'keine', erkannt_personenkonto: null, erkannt_personenkonto_detail: null,
    mieter_alternativen: [], ...extra,
  } as unknown as BankBuchung
}

const ALT = { personenkonto_id: 'pk1', mietvertrag_id: 'mv1', mieter: 'Max Mieter', konfidenz: '0.90', signale: [] }

describe('Quelle miet_kaution: nur Vorschlag', () => {
  it('ist eine Mieter-Quelle mit Vorschlag, aber ohne Vorauswahl', () => {
    const u = b({ erkennungs_quelle: 'miet_kaution', erkennungs_konfidenz: '0.90', mieter_alternativen: [ALT] })
    expect(istMieterQuelle('miet_kaution')).toBe(true)
    expect(istKautionVorschlag(u)).toBe(true)
    expect(hatMieterVorschlag(u)).toBe(true)
    expect(vorgewaehltesMieterkonto(u, ['pk1'])).toBe('')
    expect(nenntKaution(u)).toBe(true)
    expect(KAUTION_VERWENDUNGSZWECK_HINWEIS).toBe('Verwendungszweck nennt Kaution')
  })

  it('Warnhinweis auch bei normalem Mietvorschlag mit Stichwort, nicht ohne', () => {
    expect(nenntKaution(b({ erkennungs_quelle: 'miet_referenz', verwendungszweck: 'Miete Mai inkl. KAUTION' }))).toBe(true)
    expect(nenntKaution(b({ erkennungs_quelle: 'miet_referenz', verwendungszweck: 'Miete Mai' }))).toBe(false)
    expect(nenntKaution(b({ erkennungs_quelle: 'keine', verwendungszweck: 'Kaution' }))).toBe(false)
    expect(istKautionVorschlag(b({ erkennungs_quelle: 'miet_referenz' }))).toBe(false)
  })

  it('Ampel unverändert (Konfidenz höchstens 0,90)', () => {
    expect(ampelFuer('0.90', 'miet_kaution')).toBe('gruen')
    expect(ampelFuer('0.80', 'miet_kaution')).toBe('gelb')
  })
})
