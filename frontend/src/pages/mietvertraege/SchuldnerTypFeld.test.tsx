import { describe, it, expect, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { SchuldnerTypFeld, schuldnerTypVorschlag, SCHULDNER_TYP_HINWEIS } from './SchuldnerTypFeld'

describe('schuldnerTypVorschlag', () => {
  it('Gewerbe -> Unternehmer, sonst Verbraucher, ohne Typ kein Vorschlag', () => {
    expect(schuldnerTypVorschlag('Gewerbe')).toBe('unternehmer')
    expect(schuldnerTypVorschlag('Wohnung')).toBe('verbraucher')
    expect(schuldnerTypVorschlag('Stellplatz')).toBe('verbraucher')
    expect(schuldnerTypVorschlag(null)).toBeNull()
    expect(schuldnerTypVorschlag(undefined)).toBeNull()
  })
})

describe('SchuldnerTypFeld', () => {
  it('zeigt Auswahl und den §-288-Hinweis', () => {
    render(<SchuldnerTypFeld value="" onChange={() => {}} />)
    expect(screen.getByLabelText('Schuldnertyp (Mahnwesen)')).toHaveValue('')
    expect(screen.getByText(SCHULDNER_TYP_HINWEIS)).toBeInTheDocument()
    expect(SCHULDNER_TYP_HINWEIS).toContain('§ 288 BGB: 9 Prozentpunkte')
    expect(SCHULDNER_TYP_HINWEIS).toContain('Mieter Unternehmer UND der Vermieter Unternehmer')
    expect(screen.getByRole('option', { name: 'Verbraucher' })).toBeInTheDocument()
    expect(screen.getByRole('option', { name: 'Unternehmer' })).toBeInTheDocument()
  })

  it('Vorschlag wird nur angezeigt und erst per „übernehmen“ gesetzt', async () => {
    const onChange = vi.fn()
    render(<SchuldnerTypFeld value="" onChange={onChange} vorschlag="unternehmer" />)
    expect(screen.getByText(/Vorschlag laut Einheitentyp: Unternehmer/)).toBeInTheDocument()
    expect(onChange).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: 'übernehmen' }))
    expect(onChange).toHaveBeenCalledWith('unternehmer')
  })

  it('kein Vorschlagstext, wenn der Wert dem Vorschlag entspricht', () => {
    render(<SchuldnerTypFeld value="verbraucher" onChange={() => {}} vorschlag="verbraucher" />)
    expect(screen.queryByText(/Vorschlag laut/)).not.toBeInTheDocument()
  })
})
