import { describe, it, expect } from 'vitest'
import { MANUELL_GESPERRTE_KONTEN, istManuellGesperrt, ohneGesperrteKonten } from './kontoSperren'

describe('kontoSperren (Stufe 5c-6b, Entscheidung B)', () => {
  it('gesperrt sind 1576 und 1780; 1776 bleibt in der freien Kontowahl (nur E-Banking sperrt es)', () => {
    expect([...MANUELL_GESPERRTE_KONTEN].sort()).toEqual(['1576', '1780'])
  })

  it('istManuellGesperrt: nur im Mietobjekt (ZH/SEV)', () => {
    expect(istManuellGesperrt('1576', true)).toBe(true)
    expect(istManuellGesperrt('1780', true)).toBe(true)
    expect(istManuellGesperrt('1776', true)).toBe(false)
    expect(istManuellGesperrt('50100', true)).toBe(false)
    expect(istManuellGesperrt('1576', false)).toBe(false)
    expect(istManuellGesperrt('1780', false)).toBe(false)
  })

  it('ohneGesperrteKonten: ZH/SEV ohne 1576/1780, WEG unverändert', () => {
    const konten = ['18000', '1576', '1776', '1780', '50100'].map(kontonummer => ({ kontonummer }))
    expect(ohneGesperrteKonten(konten, true).map(k => k.kontonummer)).toEqual(['18000', '1776', '50100'])
    expect(ohneGesperrteKonten(konten, false)).toHaveLength(5)
  })
})
