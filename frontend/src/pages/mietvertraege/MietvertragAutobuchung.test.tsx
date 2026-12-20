import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor, fireEvent } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MietvertragDialog } from './MietvertragDialog'
import { mietvertraegeApi, type Mietvertrag } from '../../api/mietvertraege'
import { personenApi } from '../../api/personen'
import { AUSSCHLUSS_GRUND_PFLICHT, AUSSCHLUSS_HINWEIS } from '../buchhaltung/mietAutobuchung'

vi.mock('../../api/mietvertraege', () => ({
  mietvertraegeApi: { create: vi.fn(), update: vi.fn(), warnungen: vi.fn() },
  mietvertragPersonenApi: { liste: vi.fn().mockResolvedValue([]), anlegen: vi.fn(), loeschen: vi.fn() },
}))
// Betriebskosten-Abschnitt der Maske (Stufe 6e): Kostenarten für die Auswahl.
vi.mock('../../api/mietBkStammdaten', () => ({ mietBkStammdatenApi: { kostenarten: vi.fn().mockResolvedValue([]) } }))
vi.mock('../../api/personen', () => ({ personenApi: { list: vi.fn() } }))
vi.mock('../../api/buchhaltung', () => ({ buchhaltungApi: { konten: vi.fn().mockResolvedValue([]) } }))
vi.mock('../../api/wirtschaftsjahre', () => ({ wirtschaftsjahreApi: { list: vi.fn().mockResolvedValue([]) } }))
vi.mock('../../api/mietKaution', () => ({
  mietKautionApi: {
    liste: vi.fn().mockResolvedValue({ kaution_aktiv: true, kautionen: [] }), detail: vi.fn(),
    vorbelegung: vi.fn().mockRejectedValue(new Error('keine Vorbelegung')), anlegen: vi.fn(), aendern: vi.fn(),
  },
}))

const mockCreate = vi.mocked(mietvertraegeApi.create)
const mockUpdate = vi.mocked(mietvertraegeApi.update)

const EINHEIT = { id: 'e-1', einheit_nr: '3' }

function gespeichert(patch: Partial<Mietvertrag> = {}): Mietvertrag {
  return {
    id: 'mv-1', einheit: 'e-1', mieter: 'p-1', beginn: '2025-01-01', ende: null, kaltmiete: '500.00', nebenkosten_vorauszahlung: '0',
    umsatzsteuer_option: false, ust_satz: '19.00', kaution: '0', status: 'aktiv', vertragsnummer: 'MV-H1-0001', vertragsabschluss: null,
    kuendigungsverzicht_bis: null, staffeln: [], warnungen: [], personenkonto_id: null, personenkonto_nr: null, mieter_name: 'Max Muster',
    einheit_nr: '3', objekt_id: 'o-1', objekt_bezeichnung: 'Haus', objekt_nummer: 'H1', ...patch,
  }
}

function renderDialog(props: Partial<Parameters<typeof MietvertragDialog>[0]> = {}) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={qc}>
      <MietvertragDialog einheit={EINHEIT} objektUmsatzsteuerPflichtig={true} onClose={vi.fn()} {...props} />
    </QueryClientProvider>,
  )
}

async function fuelleAnlegen(user: ReturnType<typeof userEvent.setup>) {
  await user.type(screen.getByLabelText('Mieter suchen'), 'Mus')
  await user.click(await screen.findByText('Max Muster'))
  fireEvent.change(screen.getByLabelText('Beginn *'), { target: { value: '2025-01-01' } })
  await user.type(screen.getByLabelText('Kaltmiete (Anfangsmiete) *'), '500')
}

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(mietvertraegeApi.warnungen).mockResolvedValue({ warnungen: [] })
  vi.mocked(personenApi.list).mockResolvedValue([{ id: 'p-1', name: 'Max Muster', email: 'max@example.org' }] as never)
})

describe('Mietvertrag: „Von Auto-Buchung ausschließen“', () => {
  it('Schalter mit Hinweistext; der Grund erscheint erst bei Ausschluss', async () => {
    const user = userEvent.setup()
    renderDialog()
    expect(screen.getByText(AUSSCHLUSS_HINWEIS)).toBeInTheDocument()
    expect(screen.queryByLabelText(/Grund des Ausschlusses/)).not.toBeInTheDocument()
    await user.click(screen.getByLabelText('Von Auto-Buchung ausschließen'))
    expect(screen.getByLabelText(/Grund des Ausschlusses/)).toBeInTheDocument()
  })

  it('Anlegen mit Ausschluss ohne Grund: Pflicht-Fehler am Feld, kein API-Aufruf (auch wenn das Backend es nicht erzwingt)', async () => {
    const user = userEvent.setup()
    renderDialog()
    await fuelleAnlegen(user)
    await user.click(screen.getByLabelText('Von Auto-Buchung ausschließen'))
    await user.type(screen.getByLabelText(/Grund des Ausschlusses/), '   ')
    await user.click(screen.getByRole('button', { name: 'Speichern' }))
    expect(mockCreate).not.toHaveBeenCalled()
    expect(screen.getByText(AUSSCHLUSS_GRUND_PFLICHT)).toBeInTheDocument()
  })

  it('Anlegen mit Ausschluss und Grund sendet beide Felder', async () => {
    const user = userEvent.setup()
    mockCreate.mockResolvedValue(gespeichert())
    renderDialog()
    await fuelleAnlegen(user)
    await user.click(screen.getByLabelText('Von Auto-Buchung ausschließen'))
    await user.type(screen.getByLabelText(/Grund des Ausschlusses/), 'Mieter zahlt bar')
    await user.click(screen.getByRole('button', { name: 'Speichern' }))
    await waitFor(() => expect(mockCreate).toHaveBeenCalledTimes(1))
    expect(mockCreate.mock.calls[0][0]).toMatchObject({ autobuchung_ausgeschlossen: true, autobuchung_ausgeschlossen_grund: 'Mieter zahlt bar' })
  })

  it('Bearbeiten: Vorbelegung aus dem Vertrag; unverändert werden die Felder nicht gesendet', async () => {
    const user = userEvent.setup()
    mockUpdate.mockResolvedValue(gespeichert())
    renderDialog({ vertrag: gespeichert({ autobuchung_ausgeschlossen: true, autobuchung_ausgeschlossen_grund: 'Sonderabrede' }) })
    expect(screen.getByLabelText('Von Auto-Buchung ausschließen')).toBeChecked()
    expect(screen.getByLabelText(/Grund des Ausschlusses/)).toHaveValue('Sonderabrede')
    await user.click(screen.getByRole('button', { name: 'Speichern' }))
    await waitFor(() => expect(mockUpdate).toHaveBeenCalledTimes(1))
    expect(mockUpdate.mock.calls[0][1]).not.toHaveProperty('autobuchung_ausgeschlossen')
    expect(mockUpdate.mock.calls[0][1]).not.toHaveProperty('autobuchung_ausgeschlossen_grund')
  })

  it('Bearbeiten: Ausschluss aufheben sendet false und leeren Grund; Ausschluss ohne Grund wird blockiert', async () => {
    const user = userEvent.setup()
    mockUpdate.mockResolvedValue(gespeichert())
    renderDialog({ vertrag: gespeichert({ autobuchung_ausgeschlossen: true, autobuchung_ausgeschlossen_grund: 'Sonderabrede' }) })
    await user.click(screen.getByLabelText('Von Auto-Buchung ausschließen'))
    await user.click(screen.getByRole('button', { name: 'Speichern' }))
    await waitFor(() => expect(mockUpdate).toHaveBeenCalledTimes(1))
    expect(mockUpdate.mock.calls[0][1]).toMatchObject({ autobuchung_ausgeschlossen: false, autobuchung_ausgeschlossen_grund: '' })
  })

  it('Bearbeiten: neuer Ausschluss ohne Grund wird blockiert, mit Grund gesendet', async () => {
    const user = userEvent.setup()
    mockUpdate.mockResolvedValue(gespeichert())
    renderDialog({ vertrag: gespeichert() })
    await user.click(screen.getByLabelText('Von Auto-Buchung ausschließen'))
    await user.click(screen.getByRole('button', { name: 'Speichern' }))
    expect(mockUpdate).not.toHaveBeenCalled()
    expect(screen.getByText(AUSSCHLUSS_GRUND_PFLICHT)).toBeInTheDocument()
    await user.type(screen.getByLabelText(/Grund des Ausschlusses/), 'Streitfall')
    await user.click(screen.getByRole('button', { name: 'Speichern' }))
    await waitFor(() => expect(mockUpdate).toHaveBeenCalledTimes(1))
    expect(mockUpdate.mock.calls[0][1]).toMatchObject({ autobuchung_ausgeschlossen: true, autobuchung_ausgeschlossen_grund: 'Streitfall' })
  })

  it('Backend-Feldfehler zum Grund erscheint am Feld, nicht im Kopf', async () => {
    const user = userEvent.setup()
    mockUpdate.mockRejectedValue(Object.assign(new Error('400'), {
      response: { status: 400, data: { autobuchung_ausgeschlossen_grund: ['Der Grund ist zu lang.'] } },
    }))
    renderDialog({ vertrag: gespeichert({ autobuchung_ausgeschlossen: true, autobuchung_ausgeschlossen_grund: 'a' }) })
    await user.type(screen.getByLabelText(/Grund des Ausschlusses/), 'b')
    await user.click(screen.getByRole('button', { name: 'Speichern' }))
    const meldung = await screen.findByText('Der Grund ist zu lang.')
    expect(meldung.closest('[data-testid="mv-autobuchung"]')).not.toBeNull()
  })
})
