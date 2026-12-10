import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, within, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { AxiosError } from 'axios'
import { Basiszinssaetze, fehlendeHalbjahre, halbjahresbeginn, satzAlsString } from './Basiszinssaetze'
import { mietMahnwesenApi } from '../../api/mietMahnwesen'

vi.mock('../../api/mietMahnwesen', () => ({
  mietMahnwesenApi: { basiszinssaetze: vi.fn(), basiszinssatzAnlegen: vi.fn(), basiszinssatzAendern: vi.fn() },
}))
const api = vi.mocked(mietMahnwesenApi)

function rendere() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}><Basiszinssaetze /></QueryClientProvider>)
}

function axiosFehler(error: string) {
  const e = new AxiosError('Request failed with status code 400')
  e.response = { status: 400, data: { error }, statusText: '', headers: {}, config: {} as never }
  return e
}

// Testwerte sind frei gewählt (keine echten Bundesbank-Sätze).
const SATZ_ALT = { id: 'b1', gueltig_ab: '2026-01-01', satz: '1.00', quelle: 'Testquelle A' }
const SATZ_NEU = { id: 'b2', gueltig_ab: '2026-07-01', satz: '-0.50', quelle: 'Testquelle B' }

beforeEach(() => {
  vi.clearAllMocks()
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date('2026-12-10T12:00:00'))
})
afterEach(() => { vi.useRealTimers() })

describe('Basiszinssätze — reine Hilfen', () => {
  it('halbjahresbeginn / fehlendeHalbjahre', () => {
    expect(halbjahresbeginn('2026-12-10')).toBe('2026-07-01')
    expect(halbjahresbeginn('2026-03-31')).toBe('2026-01-01')
    expect(fehlendeHalbjahre([], '2026-12-10')).toEqual(['2026-07-01'])
    expect(fehlendeHalbjahre([{ gueltig_ab: '2026-01-01' }], '2026-12-10')).toEqual(['2026-07-01'])
    expect(fehlendeHalbjahre([{ gueltig_ab: '2026-01-01' }, { gueltig_ab: '2026-07-01' }], '2026-12-10')).toEqual([])
    expect(fehlendeHalbjahre([{ gueltig_ab: '2025-01-01' }, { gueltig_ab: '2026-01-01' }], '2026-12-10'))
      .toEqual(['2025-07-01', '2026-07-01'])
  })

  it('satzAlsString: Komma/Punkt, negativ, ungültig', () => {
    expect(satzAlsString('2,27')).toBe('2.27')
    expect(satzAlsString(' -0,88 ')).toBe('-0.88')
    expect(satzAlsString('abc')).toBeNull()
    expect(satzAlsString('')).toBeNull()
    expect(satzAlsString('1,234')).toBeNull()
  })
})

describe('Basiszinssätze — Seite', () => {
  it('listet Sätze (gültig ab, Satz, Quelle), neueste zuerst', async () => {
    api.basiszinssaetze.mockResolvedValue([SATZ_ALT, SATZ_NEU])
    rendere()
    const tabelle = await screen.findByRole('table', { name: 'Basiszinssätze' })
    const zeilen = within(tabelle).getAllByRole('row').slice(1)
    expect(zeilen[0]).toHaveTextContent('01.07.2026')
    expect(zeilen[0]).toHaveTextContent('-0,50 %')
    expect(zeilen[0]).toHaveTextContent('Testquelle B')
    expect(zeilen[1]).toHaveTextContent('01.01.2026')
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('warnt, wenn das laufende Halbjahr fehlt', async () => {
    api.basiszinssaetze.mockResolvedValue([SATZ_ALT])
    rendere()
    const warnung = await screen.findByRole('alert')
    expect(warnung).toHaveTextContent('Für das laufende Halbjahr (ab 01.07.2026) ist kein Basiszinssatz gepflegt')
    expect(warnung).toHaveTextContent('Verzugszinsen können für diese Zeiträume nicht berechnet werden')
  })

  it('warnt auch ganz ohne gepflegte Sätze; es sind keine Werte vorbelegt', async () => {
    api.basiszinssaetze.mockResolvedValue([])
    rendere()
    expect(await screen.findByRole('alert')).toHaveTextContent('laufende Halbjahr')
    expect(screen.getByText('Keine Basiszinssätze gepflegt')).toBeInTheDocument()
  })

  it('Anlegen: Quelle ist Pflicht; sendet Datum, Satz mit Punkt und Quelle', async () => {
    api.basiszinssaetze.mockResolvedValue([SATZ_ALT])
    api.basiszinssatzAnlegen.mockResolvedValue(SATZ_NEU)
    const user = userEvent.setup()
    rendere()
    await screen.findByRole('table', { name: 'Basiszinssätze' })
    await user.click(screen.getByRole('button', { name: 'Basiszinssatz anlegen' }))
    const dialog = await screen.findByRole('dialog', { name: 'Basiszinssatz anlegen' })
    const ok = within(dialog).getByRole('button', { name: 'Speichern' })
    expect(within(dialog).getByLabelText(/Quelle/)).toHaveAttribute('placeholder', expect.stringContaining('Deutsche Bundesbank, Bekanntmachung § 247 BGB vom'))
    await user.type(within(dialog).getByLabelText(/Gültig ab/), '2026-07-01')
    await user.type(within(dialog).getByLabelText(/Satz \(Prozent\)/), '-0,50')
    expect(ok).toBeDisabled()
    await user.type(within(dialog).getByLabelText(/Quelle/), '   ')
    expect(ok).toBeDisabled()
    await user.type(within(dialog).getByLabelText(/Quelle/), 'Deutsche Bundesbank, Bekanntmachung § 247 BGB vom 01.07.2026')
    expect(ok).toBeEnabled()
    await user.click(ok)
    await waitFor(() => expect(api.basiszinssatzAnlegen).toHaveBeenCalledWith({
      gueltig_ab: '2026-07-01', satz: '-0.50', quelle: 'Deutsche Bundesbank, Bekanntmachung § 247 BGB vom 01.07.2026',
    }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })

  it('Bearbeiten: Vorbelegung, PATCH, Backend-Fehler bleibt im Dialog sichtbar', async () => {
    api.basiszinssaetze.mockResolvedValue([SATZ_NEU])
    api.basiszinssatzAendern.mockRejectedValue(axiosFehler('gueltig_ab: Basiszinssatz mit diesem Datum existiert bereits.'))
    const user = userEvent.setup()
    rendere()
    await user.click(await screen.findByRole('button', { name: 'Bearbeiten' }))
    const dialog = screen.getByRole('dialog', { name: 'Basiszinssatz bearbeiten' })
    expect(within(dialog).getByLabelText(/Satz \(Prozent\)/)).toHaveValue('-0,50')
    expect(within(dialog).getByLabelText(/Quelle/)).toHaveValue('Testquelle B')
    await user.clear(within(dialog).getByLabelText(/Quelle/))
    await user.type(within(dialog).getByLabelText(/Quelle/), 'Neue Quelle')
    await user.click(within(dialog).getByRole('button', { name: 'Speichern' }))
    await waitFor(() => expect(api.basiszinssatzAendern).toHaveBeenCalledWith('b2', {
      gueltig_ab: '2026-07-01', satz: '-0.50', quelle: 'Neue Quelle',
    }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('existiert bereits')
  })
})
