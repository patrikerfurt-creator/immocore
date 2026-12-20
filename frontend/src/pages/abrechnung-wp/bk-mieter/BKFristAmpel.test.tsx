import { describe, it, expect } from 'vitest'
import { render, screen } from '@testing-library/react'
import { BKFristAmpel } from './BKBausteine'
import { abrechnung, fristampelDaten } from './bkMieter.testdaten'

describe('BKFristAmpel am Kopf: Zustand des Backends (6d-3)', () => {
  const kopf = (o: Parameters<typeof abrechnung>[0], f?: Parameters<typeof fristampelDaten>[0]) =>
    ({ ...abrechnung(o), ...(f ? { fristampel: fristampelDaten(f) } : {}) })

  it.each([
    ['gruen', 'frist_offen', 'Frist offen'],
    ['gelb', 'frist_naht', 'Frist naht (noch 20 Tage)'],
    ['rot', 'frist_knapp', 'Frist knapp (noch 20 Tage)'],
    ['rot', 'frist_abgelaufen', 'Frist abgelaufen'],
    ['rot', 'zugang_nach_frist', 'Zugang nach Frist'],
    ['info', 'keine_ausschlussfrist', 'Gewerbe: keine Ausschlussfrist'],
    ['keine', 'keine_nachzahlung', 'keine Nachzahlung'],
  ] as const)('verbucht: %s / %s', (zustand, code, text) => {
    render(<BKFristAmpel abrechnung={kopf({ status: 'verbucht' }, { zustand, code, tage_bis_frist: 20, text: `Backendtext ${code}` })} />)
    const e = screen.getByTestId('bk-frist')
    expect(e).toHaveAttribute('data-zustand', zustand)
    expect(e).toHaveAttribute('data-code', code)
    expect(e).toHaveTextContent(text)
    expect(e).toHaveAttribute('title', expect.stringContaining(`Backendtext ${code}`))
  })

  it('vor dem Verbuchen oder ohne Backend-Ampel (Liste) gilt die Restlaufzeit-Ampel des Clients', () => {
    render(<BKFristAmpel abrechnung={kopf({ status: 'geprueft', frist_bis: '2027-06-15' }, { zustand: 'rot', code: 'frist_abgelaufen' })} heute="2027-06-01" />)
    expect(screen.getByTestId('bk-frist')).toHaveAttribute('data-stufe', 'orange')
    expect(screen.getByTestId('bk-frist')).not.toHaveAttribute('data-zustand')
  })

  it('storniert/ersetzt: keine Ampel', () => {
    render(<BKFristAmpel abrechnung={kopf({ status: 'storniert' }, { zustand: 'rot', code: 'frist_abgelaufen' })} />)
    expect(screen.getByTestId('bk-frist')).toHaveAttribute('data-stufe', 'keine')
  })
})
