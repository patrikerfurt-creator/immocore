import { describe, it, expect } from 'vitest'
import {
  aktiverSaldovortrag, istMonatserster, istSteuerfreiesMieterkonto, positionsBetrag, saldovortragAnlegbar, vortragBetrag,
} from './saldovortragMieter'
import type { MietSollstellung } from '../../api/mietSollstellung'
import type { PersonenkontoSaldo } from '../../types'

function konto(extra: Partial<PersonenkontoSaldo> = {}): PersonenkontoSaldo {
  return {
    id: 'pk1', vertrag_id: null, debitor_typ: 'mieter', mietvertrag_id: 'mv1', umsatzsteuer_option: false,
    kontonummer: '5000', eigentuemer_id: 'p1', eigentuemer_name: 'Max Mieter', eigentuemer_ibans: [],
    einheit_nr: '1', status: 'aktiv', saldo_offen: 0, sepa_mandat: null, ...extra,
  }
}
function ss(extra: Partial<MietSollstellung> = {}): MietSollstellung {
  return {
    id: 's1', typ: 'saldovortrag', status: 'offen', storniert_am: null, ist_betrag: '0.00', positionen: [], ...extra,
  } as unknown as MietSollstellung
}

describe('saldovortragMieter', () => {
  it('steuerfreies Mieterkonto: nur Mieter mit Vertrag und ohne USt-Option', () => {
    expect(istSteuerfreiesMieterkonto(konto())).toBe(true)
    expect(istSteuerfreiesMieterkonto(konto({ umsatzsteuer_option: null }))).toBe(true)
    expect(istSteuerfreiesMieterkonto(konto({ umsatzsteuer_option: true }))).toBe(false)
    expect(istSteuerfreiesMieterkonto(konto({ mietvertrag_id: null }))).toBe(false)
    expect(istSteuerfreiesMieterkonto(konto({ debitor_typ: 'eigentuemer', mietvertrag_id: null, umsatzsteuer_option: null }))).toBe(false)
    expect(istSteuerfreiesMieterkonto(null)).toBe(false)
  })

  it('aktiver Saldovortrag: stornierte und andere Typen zählen nicht', () => {
    expect(aktiverSaldovortrag(undefined)).toBeNull()
    expect(aktiverSaldovortrag([])).toBeNull()
    expect(aktiverSaldovortrag([ss({ storniert_am: '2027-01-05T10:00:00Z', status: 'storniert' })])).toBeNull()
    expect(aktiverSaldovortrag([ss({ status: 'storniert' })])).toBeNull()
    expect(aktiverSaldovortrag([ss({ typ: 'miete' })])).toBeNull()
    const aktiv = ss({ id: 's2' })
    expect(aktiverSaldovortrag([ss({ storniert_am: '2027-01-05T10:00:00Z' }), aktiv])).toBe(aktiv)
  })

  it('anlegbar: steuerfrei, geladen und ohne aktiven Vortrag', () => {
    expect(saldovortragAnlegbar(konto(), [])).toBe(true)
    expect(saldovortragAnlegbar(konto(), [ss({ storniert_am: '2027-01-05T10:00:00Z' })])).toBe(true)
    expect(saldovortragAnlegbar(konto(), [ss()])).toBe(false)
    expect(saldovortragAnlegbar(konto({ umsatzsteuer_option: true }), [])).toBe(false)
    expect(saldovortragAnlegbar(konto(), undefined)).toBe(false)
  })

  it('Monatserster', () => {
    expect(istMonatserster('2027-01-01')).toBe(true)
    expect(istMonatserster('2027-01-15')).toBe(false)
    expect(istMonatserster('')).toBe(false)
  })

  it('Betrag: deutsches/englisches Format, leer = 0.00, ungültig = null', () => {
    expect(vortragBetrag('1.428,50')).toBe('1428.50')
    expect(vortragBetrag('1428.5')).toBe('1428.50')
    expect(vortragBetrag('')).toBe('0.00')
    expect(vortragBetrag(' 0 ')).toBe('0.00')
    expect(vortragBetrag('abc')).toBeNull()
    expect(vortragBetrag('-5')).toBeNull()
    expect(vortragBetrag('1,234')).toBeNull()
  })

  it('Positionsbetrag je Buchungsart', () => {
    const s = ss({ positionen: [{ ba_nr: '015', brutto: '900.00' }] as never })
    expect(positionsBetrag(s, '015')).toBe('900.00')
    expect(positionsBetrag(s, '016')).toBe('0.00')
  })
})
