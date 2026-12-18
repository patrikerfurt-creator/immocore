import { describe, it, expect } from 'vitest'
import {
  EBANKING_GESPERRTE_KONTEN, KAUTIONSKONTO, MANUELL_GESPERRTE_KONTEN, MANUELL_GESPERRT_HINWEIS, istManuellGesperrt, ohneGesperrteKonten,
} from './kontoSperren'

describe('kontoSperren (Stufe 5c-6b, Entscheidung B)', () => {
  it('gesperrt sind 1576, 1650 (Mietkaution, Stufe 4f-8) und 1780; 1776 bleibt in der freien Kontowahl (nur E-Banking sperrt es)', () => {
    expect([...MANUELL_GESPERRTE_KONTEN].sort()).toEqual(['1576', '1650', '1780'])
    expect(KAUTIONSKONTO).toBe('1650')
    expect([...EBANKING_GESPERRTE_KONTEN].sort()).toEqual(['1576', '1650', '1776', '1780'])
    expect(MANUELL_GESPERRT_HINWEIS).toMatch(/1650/)
  })

  it('1650 ist im Mietobjekt gesperrt, im WEG-Objekt nicht; Kautions-Bankkonten (18100) bleiben frei wählbar', () => {
    expect(istManuellGesperrt('1650', true)).toBe(true)
    expect(istManuellGesperrt('1650', false)).toBe(false)
    expect(istManuellGesperrt('18100', true)).toBe(false)
    expect(istManuellGesperrt('90000', true)).toBe(false)
  })

  it('istManuellGesperrt: nur im Mietobjekt (ZH/SEV)', () => {
    expect(istManuellGesperrt('1576', true)).toBe(true)
    expect(istManuellGesperrt('1780', true)).toBe(true)
    expect(istManuellGesperrt('1776', true)).toBe(false)
    expect(istManuellGesperrt('50100', true)).toBe(false)
    expect(istManuellGesperrt('1576', false)).toBe(false)
    expect(istManuellGesperrt('1780', false)).toBe(false)
  })

  it('ohneGesperrteKonten: ZH/SEV ohne 1576/1650/1780, WEG unverändert', () => {
    const konten = ['18000', '18100', '1576', '1650', '1776', '1780', '50100'].map(kontonummer => ({ kontonummer }))
    expect(ohneGesperrteKonten(konten, true).map(k => k.kontonummer)).toEqual(['18000', '18100', '1776', '50100'])
    expect(ohneGesperrteKonten(konten, false)).toHaveLength(7)
  })
})
