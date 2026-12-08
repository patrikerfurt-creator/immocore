import { useState } from 'react'
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor, fireEvent } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MietvertragFelder } from './MietvertragFelder'
import { leereFelderWerte, type MietvertragFelderWerte } from './mietvertragFormular'
import { mietvertraegeApi } from '../../api/mietvertraege'

vi.mock('../../api/mietvertraege', () => ({
  mietvertraegeApi: { warnungen: vi.fn() },
}))

const mockWarnungen = vi.mocked(mietvertraegeApi.warnungen)

let letzterWert: MietvertragFelderWerte

function Harness({
  start, pflichtig = true, fehler, zusatz,
}: {
  start?: Partial<MietvertragFelderWerte>
  pflichtig?: boolean
  fehler?: Record<string, unknown>
  zusatz?: string[]
}) {
  const [wert, setWert] = useState<MietvertragFelderWerte>({ ...leereFelderWerte(), ...start })
  letzterWert = wert
  return (
    <MietvertragFelder value={wert} onChange={setWert} objektUmsatzsteuerPflichtig={pflichtig}
      fehler={fehler} zusatzWarnungen={zusatz} />
  )
}

function renderFelder(props: Parameters<typeof Harness>[0] = {}) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}><Harness {...props} /></QueryClientProvider>)
}

beforeEach(() => {
  vi.clearAllMocks()
  mockWarnungen.mockResolvedValue({ warnungen: [] })
})

describe('MietvertragFelder — Staffelmiete', () => {
  it('Zeile hinzufügen und entfernen', async () => {
    const user = userEvent.setup()
    renderFelder()
    expect(screen.queryByLabelText('Staffel 1 gültig ab')).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Staffelstufe hinzufügen' }))
    await user.click(screen.getByRole('button', { name: 'Staffelstufe hinzufügen' }))
    expect(screen.getByLabelText('Staffel 1 gültig ab')).toBeInTheDocument()
    expect(screen.getByLabelText('Staffel 2 Kaltmiete')).toBeInTheDocument()
    expect(letzterWert.staffeln).toHaveLength(2)

    await user.type(screen.getByLabelText('Staffel 2 Kaltmiete'), '700')
    await user.click(screen.getByRole('button', { name: 'Staffel 1 entfernen' }))
    expect(screen.queryByLabelText('Staffel 2 gültig ab')).not.toBeInTheDocument()
    // verbleibende Zeile ist die ehemalige zweite
    expect(screen.getByLabelText('Staffel 1 Kaltmiete')).toHaveValue('700')
  })

  it('sortiert die Zeilen beim Verlassen des Datumsfelds', () => {
    renderFelder({
      start: {
        staffeln: [
          { key: 'a', gueltig_ab: '2027-01-01', kaltmiete: '600' },
          { key: 'b', gueltig_ab: '2026-01-01', kaltmiete: '550' },
        ],
      },
    })
    fireEvent.blur(screen.getByLabelText('Staffel 1 gültig ab'))
    expect(screen.getByLabelText('Staffel 1 gültig ab')).toHaveValue('2026-01-01')
    expect(screen.getByLabelText('Staffel 2 Kaltmiete')).toHaveValue('600')
  })

  it('weist darauf hin, dass die Kaltmiete oben die Anfangsmiete ist', () => {
    renderFelder()
    expect(screen.getByText(/Kaltmiete oben ist die Anfangsmiete/)).toBeInTheDocument()
  })

  it('zeigt Staffel-Fehler des Backends als Liste', () => {
    renderFelder({
      fehler: {
        staffeln: [
          'Staffel ab 2025-01-01: Die Stufe muss nach dem Vertragsbeginn liegen.',
          'Staffel ab 2026-01-01: Das Datum ist mehrfach vergeben.',
        ],
      },
    })
    expect(screen.getAllByRole('listitem').map(li => li.textContent)).toEqual(expect.arrayContaining([
      'Staffel ab 2025-01-01: Die Stufe muss nach dem Vertragsbeginn liegen.',
      'Staffel ab 2026-01-01: Das Datum ist mehrfach vergeben.',
    ]))
  })

  it('zeigt Feldfehler (Verzicht) am Feld', () => {
    renderFelder({ fehler: { kuendigungsverzicht_bis: ['Datum liegt vor dem Beginn.'] } })
    expect(screen.getByText('Datum liegt vor dem Beginn.')).toBeInTheDocument()
  })
})

describe('MietvertragFelder — Umsatzsteuer-Gate', () => {
  it('Checkbox ist bei Objekt ohne Steuer gesperrt, mit Hinweis', () => {
    renderFelder({ pflichtig: false })
    expect(screen.getByLabelText(/Umsatzsteuer-Option/)).toBeDisabled()
    expect(screen.getByText(/Objekt ist „ohne Steuer“ geführt/)).toBeInTheDocument()
    expect(screen.queryByLabelText('USt-Satz (%)')).not.toBeInTheDocument()
  })

  it('bei Objekt mit Steuer wählbar; Satz erscheint nur bei Option, Default 19,00', async () => {
    const user = userEvent.setup()
    renderFelder({ pflichtig: true })
    const box = screen.getByLabelText(/Umsatzsteuer-Option/)
    expect(box).toBeEnabled()
    expect(screen.queryByLabelText('USt-Satz (%)')).not.toBeInTheDocument()
    await user.click(box)
    expect(screen.getByLabelText('USt-Satz (%)')).toHaveValue('19,00')
  })
})

describe('MietvertragFelder — Kündigungsverzicht', () => {
  it('„Auf 4 Jahre setzen“ nutzt den Vertragsabschluss als Fristbeginn', async () => {
    const user = userEvent.setup()
    renderFelder({ start: { beginn: '2025-01-01', vertragsabschluss: '2024-02-29' } })
    await user.click(screen.getByRole('button', { name: 'Auf 4 Jahre setzen' }))
    expect(letzterWert.kuendigungsverzicht_bis).toBe('2028-02-29')
    expect(screen.getByLabelText('Kündigungsverzicht bis')).toHaveValue('2028-02-29')
  })

  it('Fallback auf Beginn; ohne Fristbeginn ist der Button gesperrt', async () => {
    const user = userEvent.setup()
    const { unmount } = renderFelder({ start: { beginn: '2025-03-15' } })
    await user.click(screen.getByRole('button', { name: 'Auf 4 Jahre setzen' }))
    expect(letzterWert.kuendigungsverzicht_bis).toBe('2029-03-15')
    unmount()

    renderFelder()
    expect(screen.getByRole('button', { name: 'Auf 4 Jahre setzen' })).toBeDisabled()
  })

  it('nennt die Höchstdauer von 4 Jahren', () => {
    renderFelder()
    expect(screen.getByText(/Höchstens 4 Jahre ab Vertragsabschluss bzw\. Beginn/)).toBeInTheDocument()
  })
})

describe('MietvertragFelder — Live-Warnungen', () => {
  it('ruft den Warn-Endpunkt debounced auf und zeigt die Warnungen (nicht blockierend)', async () => {
    mockWarnungen.mockResolvedValue({
      warnungen: ['Kündigungsverzicht überschreitet 4 Jahre ab Vertragsabschluss/-beginn; bitte prüfen.'],
    })
    renderFelder({ start: { beginn: '2025-01-01', kaltmiete: '500,00' } })
    expect(mockWarnungen).not.toHaveBeenCalled() // nichts Relevantes gesetzt

    fireEvent.change(screen.getByLabelText('Kündigungsverzicht bis'), { target: { value: '2031-01-01' } })
    expect(mockWarnungen).not.toHaveBeenCalled() // Debounce

    await waitFor(() => expect(mockWarnungen).toHaveBeenCalledTimes(1))
    expect(mockWarnungen).toHaveBeenCalledWith({
      beginn: '2025-01-01', ende: null, vertragsabschluss: null,
      kuendigungsverzicht_bis: '2031-01-01', kaltmiete: '500.00', staffeln: [],
    })
    const box = await screen.findByRole('status', { name: 'Hinweise zum Mietvertrag' })
    expect(box).toHaveTextContent('Kündigungsverzicht überschreitet 4 Jahre')
    expect(box).toHaveClass('bg-amber-50')
  })

  it('fasst schnelle Änderungen zu einem Aufruf zusammen', async () => {
    renderFelder({ start: { beginn: '2025-01-01', kaltmiete: '500,00' } })
    const feld = screen.getByLabelText('Kündigungsverzicht bis')
    fireEvent.change(feld, { target: { value: '2029-01-01' } })
    fireEvent.change(feld, { target: { value: '2030-01-01' } })
    fireEvent.change(feld, { target: { value: '2031-01-01' } })
    await waitFor(() => expect(mockWarnungen).toHaveBeenCalled())
    await new Promise(r => setTimeout(r, 600))
    expect(mockWarnungen).toHaveBeenCalledTimes(1)
    expect(mockWarnungen.mock.calls[0][0].kuendigungsverzicht_bis).toBe('2031-01-01')
  })

  it('sendet vollständige Staffelzeilen sortiert mit', async () => {
    renderFelder({
      start: {
        beginn: '2025-01-01', kaltmiete: '500,00',
        staffeln: [
          { key: 'a', gueltig_ab: '2026-06-01', kaltmiete: '600,00' },
          { key: 'b', gueltig_ab: '2025-06-01', kaltmiete: '550,00' },
        ],
      },
    })
    await waitFor(() => expect(mockWarnungen).toHaveBeenCalledTimes(1))
    expect(mockWarnungen.mock.calls[0][0].staffeln).toEqual([
      { gueltig_ab: '2025-06-01', kaltmiete: '550.00' },
      { gueltig_ab: '2026-06-01', kaltmiete: '600.00' },
    ])
  })

  it('zeigt zusätzlich übergebene Warnungen (nach dem Speichern)', () => {
    renderFelder({ zusatz: ['Option auf einer Wohnung gesetzt.'] })
    expect(screen.getByRole('status', { name: 'Hinweise zum Mietvertrag' }))
      .toHaveTextContent('Option auf einer Wohnung gesetzt.')
  })

  it('ein Fehler des Warn-Endpunkts erzeugt keine Anzeige und blockiert nichts', async () => {
    mockWarnungen.mockRejectedValue(new Error('400'))
    renderFelder({ start: { beginn: '2025-01-01', kuendigungsverzicht_bis: '2031-01-01' } })
    await waitFor(() => expect(mockWarnungen).toHaveBeenCalled())
    expect(screen.queryByRole('status', { name: 'Hinweise zum Mietvertrag' })).not.toBeInTheDocument()
  })
})
