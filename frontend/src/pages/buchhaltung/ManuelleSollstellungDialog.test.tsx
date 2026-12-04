import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { ManuelleSollstellungDialog } from './ManuelleSollstellungDialog'
import { buchhaltungApi } from '../../api/buchhaltung'

vi.mock('../../api/buchhaltung', () => ({
  buchhaltungApi: {
    verfuegbareForderungsarten: vi.fn(),
    personenkontenMitSaldo: vi.fn(),
    manuelleSollstellungAnlegen: vi.fn(),
  },
}))

const mockBA = vi.mocked(buchhaltungApi.verfuegbareForderungsarten)
const mockAnlegen = vi.mocked(buchhaltungApi.manuelleSollstellungAnlegen)

function renderDialog(props: Record<string, unknown> = {}) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <ManuelleSollstellungDialog
        objektId="obj-1"
        evId="ev-1"
        personenkontoLabel="0001 — Max Muster"
        onClose={() => {}}
        {...props}
      />
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  mockBA.mockResolvedValue([
    { ba_nr: '900', kuerzel: 'HG',  bezeichnung: 'Hausgeld',   erloeskonto: '41900', ruecklagen_relevant: false },
    { ba_nr: '911', kuerzel: 'RL1', bezeichnung: 'Rücklage I', erloeskonto: '41911', ruecklagen_relevant: true },
  ])
  mockAnlegen.mockResolvedValue({})
})

describe('ManuelleSollstellungDialog', () => {
  it('zeigt die verfügbaren Forderungsarten und das fixe Personenkonto', async () => {
    renderDialog()
    expect(screen.getByText('0001 — Max Muster')).toBeInTheDocument()
    await waitFor(() => expect(screen.getByText('900 — Hausgeld')).toBeInTheDocument())
    expect(screen.getByText('911 — Rücklage I')).toBeInTheDocument()
  })

  it('legt eine Forderung mit den eingegebenen Split-Beträgen an', async () => {
    const user = userEvent.setup()
    renderDialog()
    await waitFor(() => screen.getByText('900 — Hausgeld'))
    const inputs = screen.getAllByPlaceholderText('0,00')
    await user.type(inputs[0], '250')
    await user.type(inputs[1], '50')
    await user.click(screen.getByRole('button', { name: /Sollstellung anlegen/ }))
    await waitFor(() => expect(mockAnlegen).toHaveBeenCalledTimes(1))
    expect(mockAnlegen).toHaveBeenCalledWith(expect.objectContaining({
      ev_id: 'ev-1',
      richtung: 'forderung',
      splits: [{ ba_nr: '900', betrag: '250' }, { ba_nr: '911', betrag: '50' }],
    }))
  })

  it('sendet richtung guthaben nach Umschalten', async () => {
    const user = userEvent.setup()
    renderDialog()
    await waitFor(() => screen.getByText('900 — Hausgeld'))
    await user.click(screen.getByRole('button', { name: 'Guthaben' }))
    const inputs = screen.getAllByPlaceholderText('0,00')
    await user.type(inputs[0], '80')
    await user.click(screen.getByRole('button', { name: /Sollstellung anlegen/ }))
    await waitFor(() => expect(mockAnlegen).toHaveBeenCalled())
    expect(mockAnlegen).toHaveBeenCalledWith(expect.objectContaining({
      richtung: 'guthaben',
      splits: [{ ba_nr: '900', betrag: '80' }],
    }))
  })

  it('Button bleibt deaktiviert ohne Betrag', async () => {
    renderDialog()
    await waitFor(() => screen.getByText('900 — Hausgeld'))
    expect(screen.getByRole('button', { name: /Sollstellung anlegen/ })).toBeDisabled()
  })
})
