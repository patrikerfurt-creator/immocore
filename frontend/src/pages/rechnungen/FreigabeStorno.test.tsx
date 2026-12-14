import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { AxiosError } from 'axios'
import { RechnungenListe } from './RechnungenListe'
import { FreigabeStornoDialog } from './FreigabeStornoDialog'
import { rechnungenApi } from '../../api/rechnungen'
import { objekteApi } from '../../api/objekte'
import { wkzApi } from '../../api/wkz'
import type { Rechnung, RechnungList } from '../../types'

vi.mock('../../api/rechnungen', () => ({
  rechnungenApi: {
    list: vi.fn(), get: vi.fn(), kreditoren: vi.fn(), ocrWiederholenAnzahl: vi.fn(), stornierenFreigabe: vi.fn(),
    ocrWiederholen: vi.fn(), openPdf: vi.fn(), update: vi.fn(),
  },
}))
vi.mock('../../api/objekte', () => ({ objekteApi: { list: vi.fn() } }))
vi.mock('../../api/wkz', () => ({ wkzApi: { vorlagenJeRechnung: vi.fn() } }))

const api = vi.mocked(rechnungenApi)

function zeile(extra: Record<string, unknown> = {}): RechnungList {
  return {
    id: 'r1', dateiname: 'rechnung.pdf', rechnungsnummer: 'R-1', kreditor_name: 'Handwerker GmbH', lieferant_name: '',
    betrag_brutto: '1190.00', waehrung: 'EUR', rechnungsdatum: '2027-02-10', faelligkeitsdatum: null,
    status: 'freigegeben', duplikat_typ: '', objekt_id: 'o1', objekt_bezeichnung: 'Haus Eins', aufwandskonto_label: '50100 — Reparatur',
    kostenstelle_label: null, vorgeschlagenes_konto_label: null, op_nummer: 27000001, ist_gutschrift: false,
    sepa_lastschrift: false, zugewiesen_an_name: null, splits: [],
    ust_betrag: '190.00', vorsteuer_kz: 'voll', vorsteuer_betrag: '190.00', ...extra,
  } as unknown as RechnungList
}

function storno(extra: Record<string, unknown> = {}) {
  return {
    ...zeile({ status: 'storniert' }),
    storno_buchungen: [
      { id: 'b1', betrag: '1000.00', buchungsdatum: '2027-02-10', soll_konto: '70001', haben_konto: '15900', steuer_kz: '' },
      { id: 'b2', betrag: '190.00', buchungsdatum: '2027-02-10', soll_konto: '70001', haben_konto: '1576', steuer_kz: 'vorsteuer' },
    ],
    ...extra,
  } as never
}

function axiosFehler(status: number, error: string) {
  const e = new AxiosError('x')
  e.response = { status, data: { error }, statusText: '', headers: {}, config: {} as never }
  return e
}

beforeEach(() => {
  vi.clearAllMocks()
  api.list.mockResolvedValue([zeile()])
  api.get.mockResolvedValue({ ...zeile(), kreditor: 'k1', freigaben: [], splits: [] } as unknown as Rechnung)
  api.kreditoren.mockResolvedValue([])
  api.ocrWiederholenAnzahl.mockResolvedValue({ anzahl: 0 })
  vi.mocked(objekteApi.list).mockResolvedValue([])
  vi.mocked(wkzApi.vorlagenJeRechnung).mockResolvedValue([])
})

describe('FreigabeStornoDialog', () => {
  it('verlangt einen Grund, erklärt Gutschrift-Weg und Voranmeldungs-Sperre, ruft den Endpoint und zeigt die Gegenbuchungen', async () => {
    api.stornierenFreigabe.mockResolvedValue(storno())
    const onStorniert = vi.fn()
    const user = userEvent.setup()
    render(<FreigabeStornoDialog rechnung={zeile()} onClose={vi.fn()} onStorniert={onStorniert} />)

    const hinweis = screen.getByTestId('storno-hinweis')
    expect(hinweis).toHaveTextContent(/bezahlte Rechnungen werden per Gutschrift korrigiert/)
    expect(hinweis).toHaveTextContent(/verbuchter USt-Voranmeldung.*zuerst die Voranmeldung storniert oder berichtigt/)
    expect(screen.getByText(/Vorsteuer: voll \(190,00.€\)/)).toBeInTheDocument()

    const btn = screen.getByRole('button', { name: 'Freigabe stornieren' })
    expect(btn).toBeDisabled()
    await user.type(screen.getByLabelText('Begründung (Pflichtfeld)'), '   ')
    expect(btn).toBeDisabled()                 // nur Leerzeichen genügt nicht
    await user.type(screen.getByLabelText('Begründung (Pflichtfeld)'), 'Doppelt erfasst')
    expect(btn).toBeEnabled()
    await user.click(btn)

    await waitFor(() => expect(api.stornierenFreigabe).toHaveBeenCalledWith('r1', 'Doppelt erfasst'))
    expect(await screen.findByText(/Die Freigabe wurde storniert/)).toBeInTheDocument()
    const zeilen = screen.getAllByTestId('storno-buchung')
    expect(zeilen).toHaveLength(2)
    expect(zeilen[1]).toHaveTextContent(/70001.*1576.*190,00.€/)
    expect(onStorniert).not.toHaveBeenCalled()
    await user.click(screen.getByText('Schließen'))
    expect(onStorniert).toHaveBeenCalledTimes(1)
  })

  it.each([
    [400, 'Die Rechnung ist bereits bezahlt (oder ausgeglichen) — ein Storno ist nicht mehr möglich. Die Korrektur erfolgt per Gutschrift.'],
    [403, 'Keine Freigabeberechtigung für diese Betragsstufe/dieses Objekt.'],
    [409, 'Die Rechnung ist bereits storniert.'],
  ])('Fehler %i wird lesbar im Dialog angezeigt; der Dialog bleibt offen', async (status, text) => {
    api.stornierenFreigabe.mockRejectedValue(axiosFehler(status, text))
    const user = userEvent.setup()
    render(<FreigabeStornoDialog rechnung={zeile()} onClose={vi.fn()} onStorniert={vi.fn()} />)
    await user.type(screen.getByLabelText('Begründung (Pflichtfeld)'), 'Grund')
    await user.click(screen.getByRole('button', { name: 'Freigabe stornieren' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(text)
    expect(screen.getByRole('dialog')).toBeInTheDocument()
  })

  it('Zeitraum per USt-Voranmeldung verbucht (400): Text plus Hinweis zum Vorgehen', async () => {
    api.stornierenFreigabe.mockRejectedValue(axiosFehler(
      400, 'Der Zeitraum 01.02.2027–28.02.2027 ist per Umsatzsteuer-Voranmeldung abgeschlossen: erst die Voranmeldung stornieren.'))
    const user = userEvent.setup()
    render(<FreigabeStornoDialog rechnung={zeile()} onClose={vi.fn()} onStorniert={vi.fn()} />)
    await user.type(screen.getByLabelText('Begründung (Pflichtfeld)'), 'Grund')
    await user.click(screen.getByRole('button', { name: 'Freigabe stornieren' }))
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent(/ist per Umsatzsteuer-Voranmeldung abgeschlossen/)
    expect(alert).toHaveTextContent(/Zuerst die USt-Voranmeldung dieses Zeitraums stornieren oder berichtigen/)
  })
})

function rendereListe() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter><RechnungenListe /></MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('Rechnungsansicht — Vorsteuer-Anzeige und Aktion „Freigabe stornieren“', () => {
  it('Listenzeile zeigt das Badge „Vorsteuer: voll (190,00 €)“ bzw. „nicht abziehbar“; ohne Entscheidung nichts', async () => {
    api.list.mockResolvedValue([
      zeile({ id: 'r1' }),
      zeile({ id: 'r2', rechnungsnummer: 'R-2', vorsteuer_kz: 'nicht', vorsteuer_betrag: '0.00' }),
      zeile({ id: 'r3', rechnungsnummer: 'R-3', vorsteuer_kz: '', vorsteuer_betrag: null, ust_betrag: null }),
    ])
    rendereListe()
    await screen.findByText('R-1')
    const badges = screen.getAllByTestId('vorsteuer-badge')
    expect(badges).toHaveLength(2)
    expect(badges[0]).toHaveTextContent('Vorsteuer: voll (190,00 €)')
    expect(badges[1]).toHaveTextContent('Vorsteuer: nicht abziehbar')
  })

  it('freigegebene Rechnung mit „voll“: Detail zeigt Badge und Button; Storno ruft den Endpoint und lädt die Liste neu', async () => {
    api.stornierenFreigabe.mockResolvedValue(storno())
    const user = userEvent.setup()
    rendereListe()
    await user.click(await screen.findByText('R-1'))

    const box = await screen.findByTestId('freigabe-storno-box')
    expect(screen.getAllByTestId('vorsteuer-badge').length).toBeGreaterThanOrEqual(2)   // Zeile + Kopf des Details
    await user.click(within(box).getByRole('button', { name: 'Freigabe stornieren' }))

    const dlg = await screen.findByRole('dialog')
    await user.type(within(dlg).getByLabelText('Begründung (Pflichtfeld)'), 'Falscher Kreditor')
    await user.click(within(dlg).getByRole('button', { name: 'Freigabe stornieren' }))
    await waitFor(() => expect(api.stornierenFreigabe).toHaveBeenCalledWith('r1', 'Falscher Kreditor'))
    expect(await screen.findAllByTestId('storno-buchung')).toHaveLength(2)

    const listenAufrufe = api.list.mock.calls.length
    await user.click(screen.getByText('Schließen'))
    await waitFor(() => expect(api.list.mock.calls.length).toBeGreaterThan(listenAufrufe))
    expect(screen.queryByTestId('freigabe-storno-box')).not.toBeInTheDocument()   // Detail geschlossen
  })

  it.each([
    ['bezahlt', 'voll'],
    ['teilbezahlt', 'voll'],
    ['storniert', 'voll'],
    ['freigegeben', 'nicht'],
    ['freigegeben', ''],
    ['zur_freigabe', 'voll'],
  ])('kein Storno-Button bei Status %s mit Kennzeichen „%s“', async (status, kz) => {
    api.list.mockResolvedValue([zeile({ status, vorsteuer_kz: kz })])
    const user = userEvent.setup()
    rendereListe()
    await user.click(await screen.findByText('R-1'))
    await screen.findByText('Rechnungsdetails')
    expect(screen.queryByTestId('freigabe-storno-box')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Freigabe stornieren' })).not.toBeInTheDocument()
  })
})
