import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { ObjektDetail } from './ObjektDetail'
import { objekteApi } from '../../api/objekte'
import type { Objekt } from '../../types'

vi.mock('../../api/objekte', () => ({ objekteApi: { get: vi.fn(), update: vi.fn() } }))
vi.mock('../../api/personen', () => ({ personenApi: { eigentumsverhaeltnisse: vi.fn().mockResolvedValue([]) } }))
vi.mock('../../api/mitarbeiter', () => ({
  mitarbeiterApi: { list: vi.fn().mockResolvedValue([]) },
  zuordnungApi: { listByObjekt: vi.fn().mockResolvedValue([]), create: vi.fn(), delete: vi.fn(), updateAufgabe: vi.fn() },
}))
vi.mock('../../api/buchhaltung', () => ({ buchhaltungApi: { autoPipelineProtokolle: vi.fn().mockResolvedValue([]) } }))
vi.mock('../../api/dokumente', () => ({ dokumenteApi: { listByObjekt: vi.fn().mockResolvedValue([]), openDatei: vi.fn() } }))
vi.mock('../../api/handwerker', () => ({ handwerkerApi: { kreditorenHandwerker: vi.fn().mockResolvedValue([]) } }))
vi.mock('../../api/mietvertraege', () => ({ mietvertraegeApi: { list: vi.fn().mockResolvedValue([]) } }))
vi.mock('./MahnEinstellungSection', () => ({ MahnEinstellungSection: () => null }))
vi.mock('./MietAutobuchungKarte', () => ({ MietAutobuchungKarte: () => null }))
vi.mock('../mietvertraege/MietvertragDialog', () => ({ MietvertragDialog: () => null }))
vi.mock('../mietvertraege/MietvertragMandat', () => ({ MietvertragMandat: () => null }))

const api = vi.mocked(objekteApi)

const objekt = (o: Partial<Objekt> = {}): Objekt => ({
  id: 'o1', objektnummer: 'H1', bezeichnung: 'Haus Eins', objekt_typ: 'ZH', status: 'aktiv', strasse: 'Weg 1', plz: '60000', ort: 'Stadt', baujahr: null,
  verwaltung_seit: '2020-01-01', wirtschaftsjahr_start: 1, zahlungsfreigabe_grenzen: [], umsatzsteuer_pflichtig: false, versteuerung: 'ist', glaeubiger_id: '',
  kurzbezeichnung: '', auto_pipeline_aktiv: true, mailversand_aktiv: false, bundesland: 'HE', vermieter_unternehmer: false,
  vermieter_name: 'Haus GmbH', vermieter_anschrift: 'Weg 1\n60000 Stadt', vermieter_steuernummer: '12/345/67890', vermieter_ust_idnr: '',
  eingaenge: [], bankkonten: [], einheiten: [], ...o,
} as unknown as Objekt)

function rendere() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/objekte/o1']}>
        <Routes><Route path="objekte/:id" element={<ObjektDetail />} /></Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  api.get.mockResolvedValue(objekt())
  api.update.mockResolvedValue(objekt())
})

describe('ObjektDetail: Vermieter-Steuerangaben (6d-1/6e-4)', () => {
  it('ZH, Lesemodus: die vier Angaben stehen da', async () => {
    rendere()
    expect(await screen.findByText('Vermieter: Name (leistender Unternehmer)')).toBeInTheDocument()
    expect(screen.getByText('Haus GmbH')).toBeInTheDocument()
    expect(screen.getByText('12/345/67890')).toBeInTheDocument()
    expect(screen.getByText('Vermieter: USt-IdNr.')).toBeInTheDocument()
  })

  it('ZH, Bearbeiten: Felder mit Hinweis; Speichern sendet die geänderten Vermieterfelder', async () => {
    const user = userEvent.setup()
    rendere()
    await user.click((await screen.findAllByRole('button', { name: 'Bearbeiten' }))[0])
    expect(screen.getByTestId('objekt-vermieter-hinweis')).toHaveTextContent('wird für steuerpflichtige BK-Abrechnungen benötigt')
    const idnr = screen.getByLabelText('Vermieter: USt-IdNr.')
    await user.type(idnr, 'DE123456789')
    await user.click(screen.getByRole('button', { name: 'Speichern' }))
    await waitFor(() => expect(api.update).toHaveBeenCalledTimes(1))
    expect(api.update).toHaveBeenCalledWith('o1', expect.objectContaining({
      vermieter_name: 'Haus GmbH', vermieter_anschrift: 'Weg 1\n60000 Stadt', vermieter_steuernummer: '12/345/67890', vermieter_ust_idnr: 'DE123456789',
    }))
  })

  it('SEV: dieselben Felder', async () => {
    const user = userEvent.setup()
    api.get.mockResolvedValue(objekt({ objekt_typ: 'SEV' }))
    rendere()
    await user.click((await screen.findAllByRole('button', { name: 'Bearbeiten' }))[0])
    expect(screen.getByTestId('objekt-vermieter-felder')).toBeInTheDocument()
  })

  it('WEG: keine Vermieterfelder im Lesemodus und im Formular; Speichern sendet sie nicht', async () => {
    const user = userEvent.setup()
    api.get.mockResolvedValue(objekt({ objekt_typ: 'WEG', vermieter_name: '', vermieter_anschrift: '', vermieter_steuernummer: '', vermieter_ust_idnr: '' }))
    rendere()
    await screen.findByText('Haus Eins')
    expect(screen.queryByText('Vermieter: Name (leistender Unternehmer)')).not.toBeInTheDocument()
    await user.click(screen.getAllByRole('button', { name: 'Bearbeiten' })[0])
    expect(screen.queryByTestId('objekt-vermieter-felder')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Speichern' }))
    await waitFor(() => expect(api.update).toHaveBeenCalledTimes(1))
    const payload = api.update.mock.calls[0][1] as Record<string, unknown>
    expect(Object.keys(payload).filter(k => k.startsWith('vermieter_') && k !== 'vermieter_unternehmer')).toEqual([])
  })

  it('Typwechsel ZH auf WEG: Felder verschwinden, gespeichert werden sie geleert', async () => {
    const user = userEvent.setup()
    rendere()
    await user.click((await screen.findAllByRole('button', { name: 'Bearbeiten' }))[0])
    expect(screen.getByTestId('objekt-vermieter-felder')).toBeInTheDocument()
    await user.selectOptions(screen.getByDisplayValue('ZH'), 'WEG')
    expect(screen.queryByTestId('objekt-vermieter-felder')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Speichern' }))
    await waitFor(() => expect(api.update).toHaveBeenCalledTimes(1))
    expect(api.update).toHaveBeenCalledWith('o1', expect.objectContaining({
      objekt_typ: 'WEG', vermieter_name: '', vermieter_anschrift: '', vermieter_steuernummer: '', vermieter_ust_idnr: '',
    }))
  })
})
