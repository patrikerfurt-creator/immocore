import { describe, it, expect, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import {
  BundeslandSelect, VermieterUnternehmerEingabe, bundeslandAnzeige, BUNDESLAND_OPTIONEN,
  VERMIETER_UNTERNEHMER_HINWEIS, BUNDESLAND_NICHT_GESETZT,
} from './ObjektMahnFelder'

describe('Bundesland (Objektmaske)', () => {
  it('leerer Wert erscheint als „nicht gesetzt“ — kein stilles HE', () => {
    expect(bundeslandAnzeige('')).toBe(BUNDESLAND_NICHT_GESETZT)
    expect(bundeslandAnzeige(null)).toBe('nicht gesetzt')
    expect(bundeslandAnzeige(undefined)).toBe('nicht gesetzt')
    expect(bundeslandAnzeige('BY')).toBe('Bayern')
    expect(bundeslandAnzeige('XX')).toBe('XX')
    expect(BUNDESLAND_OPTIONEN).toHaveLength(16)
  })

  it('Auswahl: bei leerem Wert ist „— nicht gesetzt —“ gewählt, nicht das erste Bundesland', () => {
    render(<BundeslandSelect value="" onChange={() => {}} />)
    expect(screen.getByRole('combobox')).toHaveValue('')
    expect(screen.getByRole('option', { name: '— nicht gesetzt —' })).toBeInTheDocument()
    expect(screen.queryByRole('option', { name: /^HE — / })).toBeInTheDocument()
  })

  it('Auswahl meldet das gewählte Kürzel; gesetzter Wert wird angezeigt', async () => {
    const onChange = vi.fn()
    render(<BundeslandSelect value="HE" onChange={onChange} />)
    const sel = screen.getByRole('combobox')
    expect(sel).toHaveValue('HE')
    await userEvent.selectOptions(sel, 'BY')
    expect(onChange).toHaveBeenCalledWith('BY')
    await userEvent.selectOptions(sel, '')
    expect(onChange).toHaveBeenLastCalledWith('')
  })
})

describe('Vermieter als Unternehmer (Objektmaske)', () => {
  it('Checkbox mit §-288-Hinweis meldet die Änderung', async () => {
    const onChange = vi.fn()
    render(<VermieterUnternehmerEingabe checked={false} onChange={onChange} />)
    const box = screen.getByRole('checkbox', { name: 'Vermieter handelt als Unternehmer' })
    expect(box).not.toBeChecked()
    expect(screen.getByText(VERMIETER_UNTERNEHMER_HINWEIS)).toBeInTheDocument()
    expect(VERMIETER_UNTERNEHMER_HINWEIS).toContain('§ 288 BGB')
    expect(VERMIETER_UNTERNEHMER_HINWEIS).toContain('Mieter UND Vermieter')
    await userEvent.click(box)
    expect(onChange).toHaveBeenCalledWith(true)
  })

  it('zeigt den gesetzten Zustand', () => {
    render(<VermieterUnternehmerEingabe checked onChange={() => {}} />)
    expect(screen.getByRole('checkbox')).toBeChecked()
  })
})
