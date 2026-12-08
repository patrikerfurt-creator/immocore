import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { ProzessWizard } from './ProzessWizard'
import { prozesseApi } from '../../api/prozesse'
import { objekteApi } from '../../api/objekte'
import type { Prozess } from '../../types'

vi.mock('../../api/prozesse', () => ({
  prozesseApi: { list: vi.fn(), get: vi.fn(), saveStep: vi.fn(), abschliessen: vi.fn(), abbrechen: vi.fn(), starten: vi.fn() },
}))
vi.mock('../../api/objekte', () => ({ objekteApi: { list: vi.fn() } }))
vi.mock('../../api/mietvertraege', () => ({ mietvertraegeApi: { warnungen: vi.fn() } }))
vi.mock('../../api/personen', () => ({ personenApi: { list: vi.fn() } }))

function prozess(objektTyp: string): Prozess {
  return {
    id: 'p1', prozess_typ: 'objekt_anlegen', prozess_typ_display: 'Objekt anlegen', objekt: null,
    current_step: 8, status: 'aktiv', gestartet_am: '2026-12-08T10:00:00Z', abgeschlossen_am: null,
    jahresabrechnung_id: null,
    steps_data: {
      '1': { objekt_typ: objektTyp, umsatzsteuer_pflichtig: false },
      '5': { einheiten: [{ wohnungsbezeichnung: 'WE01', einheit_typ: 'Gewerbe', lage: 'EG' }] },
    },
  } as Prozess
}

async function zeigeSchritt8(objektTyp: string) {
  const p = prozess(objektTyp)
  vi.mocked(prozesseApi.list).mockResolvedValue([p])
  vi.mocked(prozesseApi.get).mockResolvedValue(p)
  vi.mocked(objekteApi.list).mockResolvedValue([])
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter><ProzessWizard /></MemoryRouter>
    </QueryClientProvider>,
  )
  await userEvent.setup().click(await screen.findByRole('button', { name: 'Fortsetzen' }))
}

beforeEach(() => vi.clearAllMocks())

describe('ProzessWizard — Schritt 8 je Objekttyp', () => {
  it.each(['ZH', 'SEV'])('%s: Label „Mietverträge“ und Mietvertrags-Schritt', async (typ) => {
    await zeigeSchritt8(typ)
    expect(await screen.findByRole('heading', { name: '8. Mietverträge' })).toBeInTheDocument()
    // Stepper (horizontal + vertikal) führt dieselbe Bezeichnung
    expect(screen.getAllByText('Mietverträge').length).toBeGreaterThanOrEqual(2)
    expect(screen.queryByText('Verträge')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Mietvertrag erfassen – Einheit WE01' })).toBeInTheDocument()
  })

  it('WEG: unverändert „Verträge“ mit Eigentümer-Erfassung', async () => {
    await zeigeSchritt8('WEG')
    expect(await screen.findByRole('heading', { name: '8. Verträge' })).toBeInTheDocument()
    expect(screen.getAllByText('Verträge').length).toBeGreaterThanOrEqual(2)
    expect(screen.queryByText('Mietverträge')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Mietvertrag erfassen/ })).not.toBeInTheDocument()
    expect(screen.getByText(/Eigentümer können übersprungen/)).toBeInTheDocument()
  })
})
