import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { PortalPostfachKarte } from './PortalPostfachKarte'
import { zustellungenLaden, zustellungZurueckziehen, zustellungBereitstellen } from '../../api/portal'
import type { PortalZustellung } from '../../api/portal'
import { dokumenteApi } from '../../api/dokumente'

vi.mock('../../api/portal', async () => {
  const echt = await vi.importActual<typeof import('../../api/portal')>('../../api/portal')
  return {
    ...echt, zustellungenLaden: vi.fn(), zustellungZurueckziehen: vi.fn(),
    zustellungBereitstellen: vi.fn(), zustellungBenachrichtigungWiederholen: vi.fn(),
  }
})
vi.mock('../../api/dokumente', () => ({ dokumenteApi: { list: vi.fn() } }))

function zeile(teil: Partial<PortalZustellung> = {}): PortalZustellung {
  return {
    id: 'z1', person: 'p1', person_name: 'Anna', zusteller_id: 'p1', zusteller_name: 'Anna', zu_haenden: false,
    quelle: 'serienlauf', objekt_bezeichnung: 'WEG Eins', einheit_bezeichnung: '0001', dokument: 'd1',
    titel: 'Mahnung', kategorie: 'korrespondenz', schreiben: null, serienlauf: null, ev: null,
    status: 'benachrichtigt', bereitgestellt_am: '2026-03-01T10:00:00Z', benachrichtigt_am: '2026-03-01T10:05:00Z',
    benachrichtigung_fehler: '', erinnert_am: null, erinnerung_fehler: '', zuerst_abgerufen_am: null,
    zuletzt_abgerufen_am: null, abruf_anzahl: 0, abrufe: [], kopie_kanal: 'post', kopie_status: 'offen',
    kopie_fehler: '', post_kostenfrei: false, seiten: 3, blatt: 3, doppelseitig: false,
    porto_stufe_bezeichnung: '', porto_cent: null, seitenpreis_cent: null, kosten_cent: null, porto_fehlt: false,
    zurueckgezogen_am: null, zurueckgezogen_grund: '', zurueckgezogen_von_name: '', ...teil,
  }
}

function rendere() {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <PortalPostfachKarte personId="p1" />
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(dokumenteApi.list).mockResolvedValue([])
})

describe('PortalPostfachKarte', () => {
  it('zeigt Porto fehlt als Warnhinweis und „zu Händen“', async () => {
    vi.mocked(zustellungenLaden).mockResolvedValue([
      zeile({ porto_fehlt: true, zu_haenden: true, zusteller_name: 'Bernd Bevoll' }),
    ])
    rendere()
    expect(await screen.findByText('Porto fehlt')).toBeInTheDocument()
    expect(screen.getByText('zu Händen Bernd Bevoll')).toBeInTheDocument()
    expect(zustellungenLaden).toHaveBeenCalledWith({ person: 'p1' })
  })

  it('Zurückziehen verlangt einen Grund', async () => {
    vi.mocked(zustellungenLaden).mockResolvedValue([zeile()])
    vi.mocked(zustellungZurueckziehen).mockResolvedValue(zeile({ status: 'zurueckgezogen' }))
    rendere()
    await userEvent.click(await screen.findByRole('button', { name: 'Zurückziehen' }))
    const dialog = screen.getByRole('dialog')
    const knopf = dialog.querySelector('button.bg-red-600') as HTMLElement
    await userEvent.click(knopf)
    expect(await screen.findByText('Bitte einen Grund angeben.')).toBeInTheDocument()
    expect(zustellungZurueckziehen).not.toHaveBeenCalled()
    await userEvent.type(screen.getByLabelText(/Grund/), 'Falsches Dokument')
    await userEvent.click(knopf)
    await waitFor(() => expect(zustellungZurueckziehen).toHaveBeenCalledWith('z1', 'Falsches Dokument'))
  })

  it('Bereitstellen zeigt die 400-Meldung', async () => {
    vi.mocked(zustellungenLaden).mockResolvedValue([])
    vi.mocked(dokumenteApi.list).mockResolvedValue([
      { id: 'd9', dateiname: 'brief.pdf', person: 'p1' }, { id: 'dx', dateiname: 'fremd.pdf', person: 'p2' },
    ] as never)
    vi.mocked(zustellungBereitstellen).mockRejectedValue({ response: { data: { detail: 'Portal nicht möglich: keine Einwilligung' } } })
    rendere()
    const auswahl = await screen.findByLabelText('Dokument auswählen')
    await waitFor(() => expect(screen.getByRole('option', { name: 'brief.pdf' })).toBeInTheDocument())
    expect(screen.queryByRole('option', { name: 'fremd.pdf' })).not.toBeInTheDocument()
    await userEvent.selectOptions(auswahl, 'd9')
    await userEvent.click(screen.getByRole('button', { name: 'Dokument bereitstellen' }))
    expect(await screen.findByText('Portal nicht möglich: keine Einwilligung')).toBeInTheDocument()
  })
})
