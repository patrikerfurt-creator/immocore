import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { RechnungenListe } from './RechnungenListe'
import { FreigabeStornoDialog } from './FreigabeStornoDialog'
import { rechnungenApi } from '../../api/rechnungen'
import { objekteApi } from '../../api/objekte'
import { wkzApi } from '../../api/wkz'
import type { Rechnung, RechnungList } from '../../types'

/** Stufe 5c-5a: Badge „Vorsteuer: anteilig 40,00 % (76,00 €)“ und „Freigabe stornieren“ auch bei „anteilig“. */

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
    ust_betrag: '190.00', vorsteuer_kz: 'anteilig', vorsteuer_betrag: '76.00', vorsteuer_quote: '40.00', ...extra,
  } as unknown as RechnungList
}

function rendereListe() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter><RechnungenListe /></MemoryRouter>
    </QueryClientProvider>,
  )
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

describe('Rechnungsliste — „anteilig“', () => {
  it('Badge „Vorsteuer: anteilig 40,00 % (76,00 €)“ in der Zeile; voll/nicht daneben unverändert', async () => {
    api.list.mockResolvedValue([
      zeile({ id: 'r1' }),
      zeile({ id: 'r2', rechnungsnummer: 'R-2', vorsteuer_kz: 'voll', vorsteuer_betrag: '190.00', vorsteuer_quote: null }),
      zeile({ id: 'r3', rechnungsnummer: 'R-3', vorsteuer_kz: 'nicht', vorsteuer_betrag: '0.00', vorsteuer_quote: null }),
    ])
    rendereListe()
    await screen.findByText('R-1')
    const badges = screen.getAllByTestId('vorsteuer-badge')
    expect(badges).toHaveLength(3)
    expect(badges[0]).toHaveTextContent('Vorsteuer: anteilig 40,00 % (76,00 €)')
    expect(badges[0].className).toContain('sky')
    expect(badges[1]).toHaveTextContent('Vorsteuer: voll (190,00 €)')
    expect(badges[2]).toHaveTextContent('Vorsteuer: nicht abziehbar')
  })

  it('freigegeben + anteilig: Detail zeigt Badge und „Freigabe stornieren“; Storno-Dialog nennt Gegenbuchungen der Originalbeträge', async () => {
    api.stornierenFreigabe.mockResolvedValue({
      ...zeile({ status: 'storniert' }),
      storno_buchungen: [
        { id: 'b1', betrag: '1114.00', buchungsdatum: '2027-02-10', soll_konto: '70001', haben_konto: '15900', steuer_kz: '' },
        { id: 'b2', betrag: '76.00', buchungsdatum: '2027-02-10', soll_konto: '70001', haben_konto: '1576', steuer_kz: 'vorsteuer' },
      ],
    } as never)
    const user = userEvent.setup()
    rendereListe()
    await user.click(await screen.findByText('R-1'))
    const box = await screen.findByTestId('freigabe-storno-box')
    expect(screen.getAllByTestId('vorsteuer-badge')[1]).toHaveTextContent('Vorsteuer: anteilig 40,00 % (76,00 €)')
    await user.click(within(box).getByRole('button', { name: 'Freigabe stornieren' }))

    const dlg = await screen.findByRole('dialog')
    expect(within(dlg).getByTestId('storno-hinweis-anteilig')).toHaveTextContent(/Gegenbuchungen mit den Originalbeträgen der Freigabe.*Jahresausgleich.*gesperrt/)
    expect(within(dlg).getByText(/Vorsteuer: anteilig 40,00.% \(76,00.€\)/)).toBeInTheDocument()
    await user.type(within(dlg).getByLabelText('Begründung (Pflichtfeld)'), 'Falscher Kreditor')
    await user.click(within(dlg).getByRole('button', { name: 'Freigabe stornieren' }))
    await waitFor(() => expect(api.stornierenFreigabe).toHaveBeenCalledWith('r1', 'Falscher Kreditor'))
    const buchungen = await screen.findAllByTestId('storno-buchung')
    expect(buchungen[1]).toHaveTextContent(/70001.*1576.*76,00.€/)
  })

  it.each([
    ['bezahlt'], ['teilbezahlt'], ['storniert'], ['zur_freigabe'],
  ])('kein Storno-Button bei „anteilig“ und Status %s', async status => {
    api.list.mockResolvedValue([zeile({ status })])
    const user = userEvent.setup()
    rendereListe()
    await user.click(await screen.findByText('R-1'))
    await screen.findByText('Rechnungsdetails')
    expect(screen.queryByTestId('freigabe-storno-box')).not.toBeInTheDocument()
  })

  it('Storno-Dialog bei „voll“ zeigt den Zusatz zu „anteilig“ nicht', () => {
    render(<FreigabeStornoDialog rechnung={zeile({ vorsteuer_kz: 'voll', vorsteuer_quote: null })} onClose={vi.fn()} onStorniert={vi.fn()} />)
    expect(screen.getByTestId('storno-hinweis')).toBeInTheDocument()
    expect(screen.queryByTestId('storno-hinweis-anteilig')).not.toBeInTheDocument()
  })
})
