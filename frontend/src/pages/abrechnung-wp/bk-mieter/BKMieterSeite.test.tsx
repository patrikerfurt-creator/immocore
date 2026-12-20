import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { BKMieterSeite } from './BKMieterSeite'
import { mietBkStammdatenApi } from '../../../api/mietBkStammdaten'
import { mietvertraegeApi } from '../../../api/mietvertraege'
import { objekteApi } from '../../../api/objekte'
import { useObjektStore } from '../../../stores/objekt'
import { stammdaten } from './bkMieter.testdaten'

vi.mock('../../../api/mietBkStammdaten', () => ({
  mietBkStammdatenApi: { stammdaten: vi.fn(), kostenarten: vi.fn().mockResolvedValue([]) },
}))
vi.mock('../../../api/mietvertraege', () => ({
  mietvertraegeApi: { list: vi.fn().mockResolvedValue([]), get: vi.fn() },
  mietvertragPersonenApi: { liste: vi.fn(), anlegen: vi.fn(), loeschen: vi.fn() },
}))
vi.mock('../../../api/objekte', () => ({ objekteApi: { get: vi.fn().mockResolvedValue({ umsatzsteuer_pflichtig: false, einheiten: [] }), verteilerschluessel: vi.fn() } }))

function Ort() {
  const l = useLocation()
  return <span data-testid="ort">{l.pathname}{l.search}</span>
}
function rendere(pfad = '/abrechnung-wp/bk-mieter') {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}><MemoryRouter initialEntries={[pfad]}><BKMieterSeite /><Ort /></MemoryRouter></QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  useObjektStore.setState({ selectedId: 'o1', selectedName: 'Haus', selectedNummer: 'H1', selectedTyp: 'ZH' })
  vi.mocked(mietBkStammdatenApi.stammdaten).mockResolvedValue(stammdaten())
  vi.mocked(mietvertraegeApi.list).mockResolvedValue([])
  vi.mocked(objekteApi.get).mockResolvedValue({ umsatzsteuer_pflichtig: false, einheiten: [] } as never)
})

describe('BKMieterSeite', () => {
  it('ohne Objekt: Hinweis, keine Tabs, kein API-Aufruf', () => {
    useObjektStore.setState({ selectedId: null, selectedName: null, selectedNummer: null, selectedTyp: null })
    rendere()
    expect(screen.getByTestId('bk-kein-objekt')).toHaveTextContent('Bitte zuerst ein Objekt auswählen.')
    expect(screen.queryByRole('tablist')).not.toBeInTheDocument()
    expect(mietBkStammdatenApi.stammdaten).not.toHaveBeenCalled()
  })

  it('WEG: Hinweis „nur für Zinshaus- und SEV-Objekte“, kein API-Aufruf', () => {
    useObjektStore.setState({ selectedId: 'o3', selectedName: 'WEG', selectedNummer: 'W1', selectedTyp: 'WEG' })
    rendere()
    expect(screen.getByTestId('bk-nur-mietobjekt')).toHaveTextContent('nur für Zinshaus- und SEV-Objekte, nicht für WEG')
    expect(mietBkStammdatenApi.stammdaten).not.toHaveBeenCalled()
  })

  it('Standard-Tab „Abrechnungen“ (Platzhalter); Tab-Wechsel setzt ?tab=stammdaten und lädt die Stammdaten', async () => {
    const user = userEvent.setup()
    rendere()
    expect(screen.getByRole('tab', { name: 'Abrechnungen' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByTestId('bk-abrechnungen-platzhalter')).toBeInTheDocument()
    await user.click(screen.getByRole('tab', { name: 'Stammdaten' }))
    expect(await screen.findByTestId('bk-stammdaten')).toBeInTheDocument()
    expect(screen.getByTestId('ort')).toHaveTextContent('?tab=stammdaten')
    expect(mietBkStammdatenApi.stammdaten).toHaveBeenCalledWith('o1')
  })

  it('?tab=stammdaten öffnet direkt den Stammdaten-Tab', async () => {
    rendere('/abrechnung-wp/bk-mieter?tab=stammdaten')
    expect(await screen.findByTestId('bk-stammdaten')).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Stammdaten' })).toHaveAttribute('aria-selected', 'true')
  })

  it('Ladefehler der Stammdaten wird angezeigt', async () => {
    vi.mocked(mietBkStammdatenApi.stammdaten).mockRejectedValue({ response: { status: 400, data: { error: 'Nur ZH/SEV.' } } })
    rendere('/abrechnung-wp/bk-mieter?tab=stammdaten')
    expect(await screen.findByRole('alert')).toHaveTextContent('Nur ZH/SEV.')
  })
})
