import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { Sidebar, buchhaltungItems, menuepunktSichtbar } from './Sidebar'
import { mietAutobuchungApi } from '../api/mietAutobuchung'
import { useObjektStore } from '../stores/objekt'

vi.mock('../api/objekte', () => ({ objekteApi: { list: vi.fn().mockResolvedValue([]) } }))
vi.mock('../api/client', () => ({ default: { get: vi.fn().mockResolvedValue({ data: { gruppen: [] } }), post: vi.fn() } }))
vi.mock('../api/mietAutobuchung', () => ({ mietAutobuchungApi: { zaehler: vi.fn() } }))

const zaehler = vi.mocked(mietAutobuchungApi.zaehler)

function rendere() {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/buchhaltung/auto-buchung-mieter']}><Sidebar /></MemoryRouter>
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  useObjektStore.setState({ selectedId: null, selectedName: null, selectedNummer: null, selectedTyp: null })
  zaehler.mockResolvedValue({ gesamt: 0, je_objekt: {} })
})

describe('Sidebar — Auto-Buchung Mieter (Stufe 4f-9c)', () => {
  const item = buchhaltungItems.find(i => i.to === '/buchhaltung/auto-buchung-mieter')

  it('ist unter Buchhaltung registriert, direkt nach den Mietkautionen, objektbezogen und nur für Mietobjekte', () => {
    const idx = buchhaltungItems.findIndex(i => i.to === '/buchhaltung/mietkautionen')
    expect(buchhaltungItems[idx + 1]).toMatchObject({ label: 'Auto-Buchung Mieter', objektAware: true, nurMietobjekt: true, badge: 'autobuchung' })
    expect(menuepunktSichtbar(item!, 'ZH')).toBe(true)
    expect(menuepunktSichtbar(item!, 'SEV')).toBe(true)
    expect(menuepunktSichtbar(item!, 'WEG')).toBe(false)
  })

  it('zeigt Link und Badge mit dem Zähler (gesamt ohne Objekt)', async () => {
    zaehler.mockResolvedValue({ gesamt: 5, je_objekt: { o1: 5 } })
    rendere()
    const link = await screen.findByRole('link', { name: /Auto-Buchung Mieter/ })
    expect(link).toHaveAttribute('href', '/buchhaltung/auto-buchung-mieter')
    expect(await screen.findByTestId('autobuchung-badge')).toHaveTextContent('5')
    expect(zaehler).toHaveBeenCalledWith(undefined)
  })

  it('mit gewähltem Objekt zählt dieses Objekt; bei 0 kein Badge', async () => {
    useObjektStore.setState({ selectedId: 'o1', selectedTyp: 'ZH' })
    rendere()
    await screen.findByRole('link', { name: /Auto-Buchung Mieter/ })
    await vi.waitFor(() => expect(zaehler).toHaveBeenCalledWith('o1'))
    expect(screen.queryByTestId('autobuchung-badge')).not.toBeInTheDocument()
  })

  it('bei WEG-Objekt ausgeblendet, ohne Zähleraufruf', async () => {
    useObjektStore.setState({ selectedId: 'o3', selectedTyp: 'WEG' })
    rendere()
    await screen.findByRole('link', { name: /Mietlauf/ })
    expect(screen.queryByRole('link', { name: /Auto-Buchung Mieter/ })).not.toBeInTheDocument()
    expect(zaehler).not.toHaveBeenCalled()
  })

  it('unbrauchbare Zähler-Antwort ergibt kein Badge', async () => {
    zaehler.mockResolvedValue({ gruppen: [] } as never)
    rendere()
    await screen.findByRole('link', { name: /Auto-Buchung Mieter/ })
    await vi.waitFor(() => expect(zaehler).toHaveBeenCalled())
    expect(screen.queryByTestId('autobuchung-badge')).not.toBeInTheDocument()
  })
})
