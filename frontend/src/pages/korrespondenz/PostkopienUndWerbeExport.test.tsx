import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import client from '../../api/client'
import { ZustellKanalBadge } from '../../components/ZustellKanalBadge'
import { ZustellungenUebersicht } from '../../components/ZustellungenUebersicht'
import { PostkopienEinzelschreibenPage } from './PostkopienEinzelschreibenPage'
import { WerbeEinwilligungenPage } from './WerbeEinwilligungenPage'
import { dateinameAusHeader } from '../../api/download'

vi.mock('../../api/client', () => ({ default: { get: vi.fn(), post: vi.fn() } }))

const get = vi.mocked(client.get)
const post = vi.mocked(client.post)

function mitQuery(ui: React.ReactElement) {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      {ui}
    </QueryClientProvider>,
  )
}

const SUMME = { anzahl: 2, seiten: 7, blatt: 4, porto_cent: 300, seiten_cent: 140, summe_cent: 440, anzahl_porto_fehlt: 1 }
const ZEILE = {
  id: 'k1', eigentuemer_nr: '1001', eigentuemer_name: 'Anna Test', zu_haenden: '', anschrift: '', objekt: 'WEG Eins',
  einheit: '0001', dokument: 'Mahnung', datum: '01.03.2026', seiten: 3, blatt: 2, porto_stufe: 'Standard',
  porto_eur: '1,50 €', seitenpreis_eur: '0,20 €', seiten_eur: '0,60 €', summe_eur: '2,10 €', kostenfrei: 'nein',
  kopie_status: 'offen', hinweis: '', porto_cent: 150, seiten_cent: 60, summe_cent: 210, porto_fehlt: true,
}
const ZUSTELLUNG = {
  id: 'z1', person: 'p1', person_name: 'Anna Test', zusteller_name: 'Anna Test', zu_haenden: false,
  status: 'abgerufen', bereitgestellt_am: '2026-03-01T10:00:00Z', benachrichtigt_am: '2026-03-01T10:05:00Z',
  erinnert_am: null, zuerst_abgerufen_am: '2026-03-02T08:00:00Z', kopie_kanal: 'post', kopie_status: 'offen',
  porto_fehlt: false,
}

let urlSpy: ReturnType<typeof vi.fn>
beforeEach(() => {
  vi.clearAllMocks()
  urlSpy = vi.fn(() => 'blob:x')
  Object.assign(URL, { createObjectURL: urlSpy, revokeObjectURL: vi.fn() })
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined)
})

describe('Content-Disposition', () => {
  it('liest den Dateinamen oder liefert null', () => {
    expect(dateinameAusHeader('attachment; filename="postkopien_x.csv"')).toBe('postkopien_x.csv')
    expect(dateinameAusHeader(undefined)).toBeNull()
  })
})

describe('Portal-Kanal-Badge', () => {
  it('zeigt Portal als Badge, andere Kanäle als Text', () => {
    render(<><ZustellKanalBadge kanal="portal" /><ZustellKanalBadge kanal="brief" /></>)
    expect(screen.getByTestId('kanal-badge-portal')).toHaveTextContent('Portal')
    expect(screen.getByText('brief')).toBeInTheDocument()
  })
})

describe('ZustellungenUebersicht Serienlauf', () => {
  it('zeigt Abrufstatus und ruft für „CSV Postkopien“ den richtigen Endpunkt', async () => {
    get.mockImplementation(async (url: string) => {
      if (url.endsWith('/zustellungen/')) return { data: [ZUSTELLUNG] }
      if (url.endsWith('/postkopien/csv/')) {
        return { data: new Blob(['a;b']), headers: { 'content-disposition': 'attachment; filename="postkopien_serienlauf_ab12.csv"' } }
      }
      return { data: { zeilen: [ZEILE], summe: SUMME } }
    })
    mitQuery(<ZustellungenUebersicht quelle={{ serienlauf: 'sl1' }} />)
    expect(await screen.findByText('Anna Test')).toBeInTheDocument()
    expect(screen.getByText('Abgerufen', { selector: 'td' })).toBeInTheDocument()
    expect(await screen.findByTestId('kopien-summe')).toHaveTextContent("7 Seiten")
    expect(screen.getByText(/Porto fehlt \(1\)/)).toBeInTheDocument()
    expect(get).toHaveBeenCalledWith('/portal-verwaltung/zustellungen/', { params: { serienlauf: 'sl1' } })
    await userEvent.click(screen.getByRole('button', { name: 'CSV Postkopien' }))
    await waitFor(() => expect(get).toHaveBeenCalledWith(
      '/portal-verwaltung/postkopien/csv/', { params: { serienlauf: 'sl1' }, responseType: 'blob' }))
    expect(urlSpy).toHaveBeenCalled()
  })
})

describe('PostkopienEinzelschreibenPage', () => {
  it('lädt mit monat und zeigt Summenzeile und Porto-fehlt-Warnung', async () => {
    get.mockResolvedValue({ data: { zeilen: [ZEILE], summe: SUMME } })
    mitQuery(<PostkopienEinzelschreibenPage />)
    const monat = screen.getByLabelText('Monat') as HTMLInputElement
    await waitFor(() => expect(get).toHaveBeenCalledWith(
      '/portal-verwaltung/postkopien/', { params: { monat: monat.value } }))
    expect(await screen.findByTestId('summenzeile')).toHaveTextContent('Summe (2 Postkopien)')
    expect(screen.getByTestId('summenzeile')).toHaveTextContent('4,40')
    expect(screen.getByRole('alert')).toHaveTextContent('Porto fehlt bei 1')
  })
})

describe('WerbeEinwilligungenPage', () => {
  it('Bestätigung, POST, dann Download über csv_url', async () => {
    const export_ = {
      id: '7', zeitpunkt: '2026-03-01T10:00:00Z', firma: 'maurer', anzahl_neu: 3, anzahl_widerrufen: 1,
      erstellt_von: 'pmaurer', csv_url: '/api/v1/portal-verwaltung/werbe-export/7/csv/',
    }
    get.mockImplementation(async (url: string) => (
      url.endsWith('/csv/') ? { data: new Blob(['x']), headers: {} } : { data: [] }
    ))
    post.mockResolvedValue({ data: export_ })
    mitQuery(<WerbeEinwilligungenPage />)
    await userEvent.click(screen.getByRole('button', { name: 'Neuer Export Maurer Immobilien Service' }))
    expect(post).not.toHaveBeenCalled()
    expect(screen.getByRole('dialog')).toHaveTextContent('protokolliert')
    await userEvent.click(screen.getByRole('button', { name: 'Export erstellen' }))
    await waitFor(() => expect(post).toHaveBeenCalledWith('/portal-verwaltung/werbe-export/', { firma: 'maurer' }))
    await waitFor(() => expect(get).toHaveBeenCalledWith(
      '/portal-verwaltung/werbe-export/7/csv/', { params: undefined, responseType: 'blob' }))
  })

  it('Gesamtliste Demme lädt mit firma=demme', async () => {
    get.mockImplementation(async (url: string) => (
      url.includes('gesamtliste') ? { data: new Blob(['x']), headers: {} } : { data: [] }
    ))
    mitQuery(<WerbeEinwilligungenPage />)
    await userEvent.click(screen.getByRole('button', { name: 'Gesamtliste Demme' }))
    await waitFor(() => expect(get).toHaveBeenCalledWith(
      '/portal-verwaltung/werbe-export/gesamtliste/', { params: { firma: 'demme' }, responseType: 'blob' }))
  })
})
