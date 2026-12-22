import { describe, it, expect, vi, beforeEach } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { PortoStaffelPage, euroZuCent } from './PortoStaffelPage'
import { portoStaffelKopieren, portoStaffelLaden, portoStufeAnlegen } from '../../api/portal'

vi.mock('../../api/portal', async () => {
  const echt = await vi.importActual<typeof import('../../api/portal')>('../../api/portal')
  return { ...echt, portoStaffelLaden: vi.fn(), portoStufeAnlegen: vi.fn(), portoStufeLoeschen: vi.fn(), portoStaffelKopieren: vi.fn() }
})

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(portoStaffelLaden).mockResolvedValue([
    { id: 's1', bezeichnung: 'Standard', bis_blatt: 3, preis_cent: 185, gueltig_ab: '2026-01-01', erstellt_am: '', benutzt: true },
  ])
})

function rendere() {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <PortoStaffelPage />
    </QueryClientProvider>,
  )
}

describe('PortoStaffelPage', () => {
  it('rechnet Euro in Cent um', () => {
    expect(euroZuCent('1,85')).toBe(185)
    expect(euroZuCent('2')).toBe(200)
    expect(euroZuCent('abc')).toBeNull()
  })

  it('zeigt Liste gruppiert und legt eine Stufe mit Cent an', async () => {
    vi.mocked(portoStufeAnlegen).mockResolvedValue({} as never)
    rendere()
    expect(await screen.findByText('Gültig ab 01.01.2026')).toBeInTheDocument()
    expect(screen.getByText('in Verwendung')).toBeInTheDocument()
    await userEvent.type(screen.getByLabelText('Bezeichnung'), 'Groß')
    await userEvent.type(screen.getByLabelText('Bis Blatt'), '10')
    await userEvent.type(screen.getByLabelText('Preis (€)'), '2,95')
    fireEvent.change(screen.getByLabelText('Gültig ab'), { target: { value: '2027-01-01' } })
    await userEvent.click(screen.getByRole('button', { name: 'Stufe anlegen' }))
    await waitFor(() => expect(portoStufeAnlegen).toHaveBeenCalledWith(
      { bezeichnung: 'Groß', bis_blatt: 10, preis_cent: 295, gueltig_ab: '2027-01-01' }))
  })

  it('kopiert die Liste ab Datum', async () => {
    vi.mocked(portoStaffelKopieren).mockResolvedValue([])
    rendere()
    await screen.findByText('Gültig ab 01.01.2026')
    fireEvent.change(screen.getByLabelText('Neu gültig ab'), { target: { value: '2027-03-01' } })
    await userEvent.click(screen.getByRole('button', { name: 'Liste kopieren' }))
    await waitFor(() => expect(portoStaffelKopieren).toHaveBeenCalledWith('2027-03-01', undefined))
  })
})
