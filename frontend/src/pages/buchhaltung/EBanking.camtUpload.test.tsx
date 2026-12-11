import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, waitFor, fireEvent } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { EBanking } from './EBanking'
import { buchhaltungApi } from '../../api/buchhaltung'
import { useObjektStore } from '../../stores/objekt'

vi.mock('../../api/buchhaltung', () => ({
  buchhaltungApi: {
    eBankingBuchungen: vi.fn(),
    eBankingObjektUebersicht: vi.fn(),
    eBankingCamt054Liste: vi.fn(),
    camtVorschauUpload: vi.fn(),
    camtDirektImport: vi.fn(),
    camt054Upload: vi.fn(),
  },
}))
vi.mock('../../api/mietRuecklastschriftHinweise', () => ({
  mietRuecklastschriftHinweiseApi: { liste: vi.fn().mockResolvedValue([]) },
}))
vi.mock('../../api/objekte', () => ({ objekteApi: { list: vi.fn().mockResolvedValue([]) } }))

const api = vi.mocked(buchhaltungApi)

const VORSCHAU_054 = {
  camt_typ: 'camt054', transaktionen: [], neu_anzahl: 0, duplikat_anzahl: 0, gesamt: 0,
  import_datei: 'r.xml', hinweis: 'camt.054-Datei erkannt. ...',
}
const VORSCHAU_053 = {
  camt_typ: 'camt053', transaktionen: [{ x: 1 }], neu_anzahl: 1, duplikat_anzahl: 0, gesamt: 1, import_datei: 'k.xml',
}

let alertSpy: ReturnType<typeof vi.spyOn>

function rendere() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const invalidate = vi.spyOn(qc, 'invalidateQueries')
  const view = render(
    <QueryClientProvider client={qc}>
      <MemoryRouter><EBanking /></MemoryRouter>
    </QueryClientProvider>,
  )
  return { view, invalidate }
}

function hochladen(container: HTMLElement, name: string) {
  const input = container.querySelector('input[type="file"]') as HTMLInputElement
  const file = new File(['<xml/>'], name, { type: 'text/xml' })
  fireEvent.change(input, { target: { files: [file] } })
  return file
}

beforeEach(() => {
  vi.clearAllMocks()
  useObjektStore.setState({ selectedId: 'o1', selectedName: 'Haus', selectedNummer: 'H1', selectedTyp: 'ZH' })
  api.eBankingBuchungen.mockResolvedValue([])
  api.eBankingCamt054Liste.mockResolvedValue([])
  alertSpy = vi.spyOn(window, 'alert').mockImplementation(() => {})
})
afterEach(() => alertSpy.mockRestore())

describe('E-Banking — CAMT-Upload', () => {
  it('camt.054: ruft camt054Upload mit derselben Datei, zeigt Meldung mit Zahlen, kein Kontoumsatz-Import, wechselt in den Tab', async () => {
    api.camtVorschauUpload.mockResolvedValue(VORSCHAU_054)
    api.camt054Upload.mockResolvedValue({
      id: 'l1', typ: 'camt054', status: 'miet_hinweise', notiz: '', datei: 'r.xml', miet_hinweise: { neu: 2, duplikate: 1 },
    })
    const { view, invalidate } = rendere()
    const file = hochladen(view.container, 'r.xml')

    const meldung = await screen.findByTestId('camt054-meldung')
    expect(meldung.textContent).toContain(
      'camt.054 gespeichert: 2 Mieter-Rücklastschrift-Hinweise neu, 1 bereits vorhanden. Es wurde nichts gebucht.',
    )
    expect(api.camt054Upload).toHaveBeenCalledTimes(1)
    expect(api.camt054Upload).toHaveBeenCalledWith(file)
    expect(api.camtDirektImport).not.toHaveBeenCalled()
    expect(alertSpy).not.toHaveBeenCalled()
    // Tab camt.054 aktiv: Hinweis-Tabelle und Liste werden geladen
    await waitFor(() => expect(api.eBankingCamt054Liste).toHaveBeenCalled())
    expect(screen.getByTestId('miet-rl-hinweise')).toBeTruthy()
    const keys = invalidate.mock.calls.map(c => JSON.stringify((c[0] as { queryKey: unknown[] }).queryKey))
    expect(keys).toContain('["miet-ruecklastschrift-hinweise"]')
    expect(keys).toContain('["camt054-liste"]')
  })

  it('camt.054 ohne Mieter-Treffer: 0/0-Meldung', async () => {
    api.camtVorschauUpload.mockResolvedValue(VORSCHAU_054)
    api.camt054Upload.mockResolvedValue({
      id: 'l1', typ: 'camt054', status: 'pending_mahnwesen_spec', notiz: '', datei: 'r.xml',
      miet_hinweise: { neu: 0, duplikate: 0 },
    })
    const { view } = rendere()
    hochladen(view.container, 'r.xml')
    const meldung = await screen.findByTestId('camt054-meldung')
    expect(meldung.textContent).toContain(
      'camt.054 gespeichert; keine Mieter-Rücklastschriften erkannt (WEG-Einträge bleiben zurückgestellt, wie bisher).',
    )
    expect(api.camtDirektImport).not.toHaveBeenCalled()
  })

  it('camt.053: unveraendert (Direktimport, alert), camt054Upload wird nicht aufgerufen', async () => {
    api.camtVorschauUpload.mockResolvedValue(VORSCHAU_053)
    api.camtDirektImport.mockResolvedValue({ importiert: 3, duplikate: 1, erkannt: 2, gesamt: 4 })
    const { view } = rendere()
    hochladen(view.container, 'k.xml')
    await waitFor(() => expect(alertSpy).toHaveBeenCalled())
    expect(alertSpy.mock.calls[0][0]).toContain('3 importiert, 1 Duplikate, 2 erkannt')
    expect(api.camtDirektImport).toHaveBeenCalledWith('o1', { transaktionen: [{ x: 1 }], import_datei: 'k.xml' })
    expect(api.camt054Upload).not.toHaveBeenCalled()
    expect(screen.queryByTestId('camt054-meldung')).toBeNull()
  })

  it('Fehler beim camt054-Upload: Fehlerbanner, keine Erfolgsmeldung', async () => {
    api.camtVorschauUpload.mockResolvedValue(VORSCHAU_054)
    api.camt054Upload.mockRejectedValue({ response: { data: { error: 'datei erforderlich' } } })
    const { view } = rendere()
    hochladen(view.container, 'r.xml')
    expect(await screen.findByText(/Import-Fehler: datei erforderlich/)).toBeTruthy()
    expect(screen.queryByTestId('camt054-meldung')).toBeNull()
    expect(alertSpy).not.toHaveBeenCalled()
  })
})
