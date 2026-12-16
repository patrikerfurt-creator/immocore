import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen } from '@testing-library/react'
import App from './App'
import { useAuthStore } from './stores/auth'
import { useObjektStore } from './stores/objekt'
import { VORSTEUER_AUFTEILUNG_PFAD } from './pages/rechnungen/vorsteuerHilfen'

/** Stufe 5c-5b: Route /buchhaltung/vorsteuer-aufteilung (Link-Ziel aus 5c-5a) führt auf die neue Seite. */

vi.mock('./api/client', () => ({
  default: { get: vi.fn().mockResolvedValue({ data: { gruppen: [] } }), post: vi.fn() },
}))
vi.mock('./api/objekte', () => ({ objekteApi: { list: vi.fn().mockResolvedValue([]) } }))
vi.mock('./pages/buchhaltung/VorsteuerAufteilung', () => ({
  VorsteuerAufteilung: () => <h1>Seite Vorsteuer-Aufteilung</h1>,
}))

describe('App — Route Vorsteuer-Aufteilung', () => {
  beforeEach(() => {
    useAuthStore.setState({ isAuthenticated: true })
    useObjektStore.setState({ selectedId: 'o1', selectedName: 'Haus Test', selectedNummer: 'H1', selectedTyp: 'ZH' })
    window.history.pushState({}, '', VORSTEUER_AUFTEILUNG_PFAD)
  })

  it('der Pfad aus VORSTEUER_AUFTEILUNG_PFAD rendert die Seite (nicht den Catch-all-Redirect)', async () => {
    render(<App />)
    expect(await screen.findByRole('heading', { name: 'Seite Vorsteuer-Aufteilung' })).toBeInTheDocument()
    expect(window.location.pathname).toBe('/buchhaltung/vorsteuer-aufteilung')
  })
})
