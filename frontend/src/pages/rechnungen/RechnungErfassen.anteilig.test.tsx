import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor, within, fireEvent } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { AxiosError } from 'axios'
import RechnungErfassen from './RechnungErfassen'
import { rechnungenApi } from '../../api/rechnungen'
import { objekteApi } from '../../api/objekte'
import { buchhaltungApi } from '../../api/buchhaltung'
import { wkzApi } from '../../api/wkz'
import { vorgaengeApi } from '../../api/vorgaenge'
import { vorsteuerSchluesselApi } from '../../api/vorsteuerSchluessel'
import type { SchluesselVorschau } from '../../api/vorsteuerSchluessel'
import type { Rechnung } from '../../types'

/**
 * Stufe 5c-5a: Rechnungserfassung mit „Vorsteuer anteilig“ — gleiche Regeln wie in der Freigabe (nur Gemeinkosten, Flag,
 * Schlüssel des Rechnungsjahres), Vorschau aus den read-only Feldern der gespeicherten Rechnung, WEG/ohne Steuer unverändert.
 */

vi.mock('../../api/rechnungen', () => ({
  rechnungenApi: {
    kreditoren: vi.fn(), get: vi.fn(), erfassen: vi.fn(), getPdfBlobUrl: vi.fn(), openPdf: vi.fn(),
    ocr: vi.fn(), ablehnen: vi.fn(), ablehnenUndVorgang: vi.fn(),
  },
}))
vi.mock('../../api/objekte', () => ({ objekteApi: { list: vi.fn(), get: vi.fn(), listEinheiten: vi.fn() } }))
vi.mock('../../api/buchhaltung', () => ({ buchhaltungApi: { konten: vi.fn() } }))
vi.mock('../../api/wkz', () => ({ wkzApi: { vorlagenJeRechnung: vi.fn() } }))
vi.mock('../../api/vorgaenge', () => ({ vorgaengeApi: { typenListe: vi.fn() } }))
vi.mock('../../api/vorsteuerSchluessel', () => ({ vorsteuerSchluesselApi: { vorschau: vi.fn() } }))

const api = vi.mocked(rechnungenApi)
const oApi = vi.mocked(objekteApi)
const schluesselApi = vi.mocked(vorsteuerSchluesselApi)

const OBJEKTE = [
  { id: 'o-zh', bezeichnung: 'Zinshaus Mit Steuer', objekt_typ: 'ZH' },
  { id: 'o-zh0', bezeichnung: 'Zinshaus Ohne Steuer', objekt_typ: 'ZH' },
  { id: 'o-weg', bezeichnung: 'WEG Eins', objekt_typ: 'WEG' },
]
const KONTEN = [{ id: 'ka', kontonummer: '50100', kontoname: 'Reparatur', direktes_buchen: true }]

function rechnung(extra: Record<string, unknown> = {}): Rechnung {
  return {
    id: 'r1', objekt: 'o-zh', kreditor: 'k1', kreditor_name: 'Handwerker GmbH', aufwandskonto: 'ka',
    vorgeschlagenes_konto_id: null, rechnungsnummer: 'R-1', rechnungsdatum: '2027-02-10', faelligkeitsdatum: null,
    betrag_netto: '1000.00', betrag_brutto: '1190.00', mwst_satz: '19.00', betrag_haushaltsnah: null,
    ist_schlussrechnung: false, ist_gutschrift: false, sepa_lastschrift: false, skonto_prozent: null,
    skonto_betrag: null, skonto_faellig_bis: null, kostenverursacher: null, leistungsbeschreibung: '',
    ust_betrag: '190.00', vorsteuer_kz: '', vorsteuer_betrag: null, vorsteuer_quote: null, vorsteuer_schluessel: null,
    op_buchung: null, status: 'in_buchhaltung', splits: [], pfad: null, erkennung_ampel: null, ...extra,
  } as unknown as Rechnung
}

function vorschau(extra: Partial<SchluesselVorschau> = {}): SchluesselVorschau {
  return {
    objekt_id: 'o-zh', jahr: 2027, art: 'vorlaeufig', anteilig_freigeschaltet: true, feststellbar: true, feststellung_hindernisse: [],
    aktiver_schluessel: { id: 's1', quote: '40.00' } as never, berechnung: {} as never, vorschlag: {} as never, ...extra,
  }
}

function axiosFehler(status: number, data: unknown) {
  const e = new AxiosError('x')
  e.response = { status, data, statusText: '', headers: {}, config: {} as never }
  return e
}

function rendere() {
  return render(
    <MemoryRouter initialEntries={['/rechnungen/r1/erfassen']}>
      <Routes>
        <Route path="/rechnungen/:id/erfassen" element={<RechnungErfassen />} />
        <Route path="/rechnungen/inbox" element={<div>INBOX</div>} />
      </Routes>
    </MemoryRouter>,
  )
}

const anteiligRadio = () => screen.getByRole('radio', { name: /Vorsteuer anteilig abziehbar/ })

beforeEach(() => {
  vi.clearAllMocks()
  api.kreditoren.mockResolvedValue([])
  api.get.mockResolvedValue(rechnung())
  api.erfassen.mockResolvedValue(rechnung())
  oApi.list.mockResolvedValue(OBJEKTE as never)
  oApi.listEinheiten.mockResolvedValue([{ id: 'e1', einheit_nr: '1', lage: 'EG links' }] as never)
  oApi.get.mockImplementation(async (id: string) => ({
    id, objekt_typ: id === 'o-weg' ? 'WEG' : 'ZH', umsatzsteuer_pflichtig: id === 'o-zh',
  }) as never)
  vi.mocked(buchhaltungApi.konten).mockResolvedValue(KONTEN as never)
  vi.mocked(wkzApi.vorlagenJeRechnung).mockResolvedValue([])
  vi.mocked(vorgaengeApi.typenListe).mockResolvedValue([])
  schluesselApi.vorschau.mockResolvedValue(vorschau())
})

describe('RechnungErfassen — Option „anteilig“: Verfügbarkeit', () => {
  it('Gemeinkosten, Flag an, Schlüssel des Rechnungsjahres vorhanden: Option aktiv, ohne Vorbelegung', async () => {
    rendere()
    await screen.findByLabelText('USt-Betrag (laut Rechnung)')
    await waitFor(() => expect(anteiligRadio()).toBeEnabled())
    expect(anteiligRadio()).not.toBeChecked()
    expect(screen.getAllByRole('radio')).toHaveLength(3)
    expect(schluesselApi.vorschau).toHaveBeenCalledWith({ objekt: 'o-zh', jahr: 2027, art: 'vorlaeufig' })
  })

  it('Flag aus: Option deaktiviert, Erklärung „noch nicht freigeschaltet“', async () => {
    schluesselApi.vorschau.mockResolvedValue(vorschau({ anteilig_freigeschaltet: false, aktiver_schluessel: null }))
    rendere()
    await screen.findByLabelText('USt-Betrag (laut Rechnung)')
    await waitFor(() => expect(screen.getByTestId('vorsteuer-anteilig-hinweis')).toHaveTextContent('Vorsteuer-Aufteilung noch nicht freigeschaltet'))
    expect(anteiligRadio()).toBeDisabled()
    expect(screen.getByRole('radio', { name: /Vorsteuer voll abziehbar/ })).toBeEnabled()
  })

  it('kein Schlüssel im Jahr des Rechnungsdatums: Hinweis mit Jahr und Link; Datumswechsel lädt das andere Jahr', async () => {
    schluesselApi.vorschau.mockImplementation(async p => (
      p.jahr === 2027 ? vorschau() : vorschau({ jahr: p.jahr, aktiver_schluessel: null })))
    rendere()
    await screen.findByLabelText('USt-Betrag (laut Rechnung)')
    await waitFor(() => expect(anteiligRadio()).toBeEnabled())

    fireEvent.change(screen.getByDisplayValue('2027-02-10'), { target: { value: '2028-01-05' } })
    const hinweis = await screen.findByTestId('vorsteuer-anteilig-hinweis')
    await waitFor(() => expect(hinweis).toHaveTextContent(/Für 2028 ist noch kein vorläufiger Vorsteuerschlüssel festgestellt — bitte unter Buchhaltung → Vorsteuer-Aufteilung feststellen/))
    expect(within(hinweis).getByRole('link', { name: 'Buchhaltung → Vorsteuer-Aufteilung' })).toHaveAttribute('href', '/buchhaltung/vorsteuer-aufteilung')
    expect(anteiligRadio()).toBeDisabled()
    expect(schluesselApi.vorschau).toHaveBeenCalledWith({ objekt: 'o-zh', jahr: 2028, art: 'vorlaeufig' })
  })

  it('mit Kostenverursacher: deaktiviert (nur Gemeinkosten)', async () => {
    const user = userEvent.setup()
    rendere()
    await screen.findByLabelText('USt-Betrag (laut Rechnung)')
    await waitFor(() => expect(anteiligRadio()).toBeEnabled())
    await user.selectOptions(screen.getByDisplayValue('— kein Kostenverursacher —'), 'e1')
    await waitFor(() => expect(anteiligRadio()).toBeDisabled())
    expect(screen.getByTestId('vorsteuer-anteilig-hinweis')).toHaveTextContent(/nur für Gemeinkosten möglich \(Rechnung ohne Kostenverursacher\)/)
  })

  it('bereits gespeicherter Kostenverursacher: deaktiviert, keine Schlüssel-Abfrage', async () => {
    api.get.mockResolvedValue(rechnung({ kostenverursacher: 'e1' }))
    rendere()
    await screen.findByLabelText('USt-Betrag (laut Rechnung)')
    await waitFor(() => expect(anteiligRadio()).toBeDisabled())
    expect(schluesselApi.vorschau).not.toHaveBeenCalled()
  })
})

describe('RechnungErfassen — „anteilig“: Vorschau und Speichern', () => {
  it('Entwurf mit gespeichertem „anteilig“: Quote und abziehbarer Betrag aus den read-only Feldern; Wechsel auf „voll“ räumt die Anzeige', async () => {
    api.get.mockResolvedValue(rechnung({ vorsteuer_kz: 'anteilig', vorsteuer_quote: '40.00', vorsteuer_betrag: '76.00', vorsteuer_schluessel: 's1' }))
    const user = userEvent.setup()
    rendere()
    await waitFor(() => expect(anteiligRadio()).toBeChecked())
    const box = screen.getByTestId('vorsteuer-anteilig-entwurf')
    expect(within(box).getByTestId('vorsteuer-anteilig-quote')).toHaveTextContent('40,00 %')
    expect(within(box).getByTestId('vorsteuer-anteilig-betrag')).toHaveTextContent('76,00 €')
    expect(box).toHaveTextContent(/Stand der letzten Speicherung/)
    expect(box).toHaveTextContent(/Jahresausgleich/)

    await user.click(screen.getByRole('radio', { name: /Vorsteuer voll abziehbar/ }))
    expect(screen.queryByTestId('vorsteuer-anteilig-entwurf')).not.toBeInTheDocument()
    await user.click(screen.getByRole('radio', { name: /Kein Vorsteuerabzug/ }))
    expect(screen.queryByTestId('vorsteuer-anteilig-entwurf')).not.toBeInTheDocument()
  })

  it('frisch gewählt (noch nicht gespeichert): keine selbst gerechnete Quote, nur der Hinweis auf die Vorschau nach dem Speichern', async () => {
    const user = userEvent.setup()
    rendere()
    await screen.findByLabelText('USt-Betrag (laut Rechnung)')
    await waitFor(() => expect(anteiligRadio()).toBeEnabled())
    await user.click(anteiligRadio())
    const box = screen.getByTestId('vorsteuer-anteilig-entwurf')
    expect(within(box).getByTestId('vorsteuer-anteilig-ungespeichert')).toHaveTextContent(/nach dem Speichern/)
    expect(within(box).queryByTestId('vorsteuer-anteilig-quote')).not.toBeInTheDocument()
  })

  it('Speichern sendet vorsteuer_kz „anteilig“ und ust_betrag, aber keine Quote und keinen Schlüssel', async () => {
    const user = userEvent.setup()
    rendere()
    await screen.findByLabelText('USt-Betrag (laut Rechnung)')
    await waitFor(() => expect(anteiligRadio()).toBeEnabled())
    await user.click(anteiligRadio())
    await user.click(screen.getByRole('button', { name: 'Entwurf speichern' }))
    await waitFor(() => expect(api.erfassen).toHaveBeenCalled())
    const payload = api.erfassen.mock.calls[0][0]
    expect(payload).toMatchObject({ modus: 'entwurf', vorsteuer_kz: 'anteilig', ust_betrag: '190.00' })
    expect(Object.keys(payload).filter(k => /quote|schluessel|vorsteuer_betrag/.test(k))).toEqual([])
  })

  it('Backend-Ablehnung beim Speichern (String oder Feld-Dict) wird lesbar angezeigt', async () => {
    api.erfassen.mockRejectedValueOnce(axiosFehler(400, { error: '„Vorsteuer anteilig“ ist noch nicht freigeschaltet — bitte „Vorsteuer voll abziehbar“ oder „Kein Vorsteuerabzug“ wählen.' }))
    const user = userEvent.setup()
    rendere()
    await screen.findByLabelText('USt-Betrag (laut Rechnung)')
    await user.click(screen.getByRole('button', { name: 'Entwurf speichern' }))
    expect(await screen.findByText(/noch nicht freigeschaltet — bitte/)).toBeInTheDocument()

    api.erfassen.mockRejectedValueOnce(axiosFehler(400, { error: { vorsteuer_kz: ['Für „Vorsteuer anteilig“ ist kein vorläufiger Vorsteuerschlüssel für 2027 festgestellt.'] } }))
    await user.click(screen.getByRole('button', { name: 'Entwurf speichern' }))
    expect(await screen.findByText(/kein vorläufiger Vorsteuerschlüssel für 2027 festgestellt/)).toBeInTheDocument()
  })

  it('nach Freigabe mit „anteilig“ sind Kennzeichen, USt und Splits gesperrt (Snapshot)', async () => {
    api.get.mockResolvedValue(rechnung({
      vorsteuer_kz: 'anteilig', vorsteuer_quote: '40.00', vorsteuer_betrag: '76.00', op_buchung: 'b1', status: 'freigegeben',
    }))
    rendere()
    expect(await screen.findByLabelText('USt-Betrag (laut Rechnung)')).toBeDisabled()
    await waitFor(() => expect(screen.getByRole('radio', { name: /Vorsteuer voll abziehbar/ })).toBeDisabled())
    expect(screen.getByRole('radio', { name: /Vorsteuer anteilig/ })).toBeChecked()
    expect(screen.getByText(/festgeschrieben/)).toBeInTheDocument()
  })
})

describe('RechnungErfassen — WEG und Objekte ohne Steuer: UI unverändert', () => {
  it('WEG: keine Vorsteuerfelder, keine Radios, keine Schlüssel-Abfrage', async () => {
    api.get.mockResolvedValue(rechnung({ objekt: 'o-weg' }))
    rendere()
    await screen.findByLabelText('Rechnungsnummer')
    await waitFor(() => expect(screen.getByLabelText('Objekt')).toHaveValue('o-weg'))
    expect(screen.queryByTestId('vorsteuer-block')).not.toBeInTheDocument()
    expect(screen.queryByRole('radio')).not.toBeInTheDocument()
    expect(screen.queryByTestId('vorsteuer-anteilig-hinweis')).not.toBeInTheDocument()
    expect(schluesselApi.vorschau).not.toHaveBeenCalled()
  })

  it('ZH ohne Umsatzsteuer: keine Vorsteuerfelder, keine Radios, keine Schlüssel-Abfrage, Payload ohne Vorsteuer', async () => {
    api.get.mockResolvedValue(rechnung({ objekt: 'o-zh0' }))
    const user = userEvent.setup()
    rendere()
    await waitFor(() => expect(oApi.get).toHaveBeenCalledWith('o-zh0'))
    await screen.findByLabelText('Rechnungsnummer')
    expect(screen.queryByTestId('vorsteuer-block')).not.toBeInTheDocument()
    expect(screen.queryByRole('radio')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Entwurf speichern' }))
    await waitFor(() => expect(api.erfassen).toHaveBeenCalled())
    expect(api.erfassen.mock.calls[0][0]).not.toHaveProperty('vorsteuer_kz')
    expect(api.erfassen.mock.calls[0][0]).not.toHaveProperty('ust_betrag')
    expect(schluesselApi.vorschau).not.toHaveBeenCalled()
  })
})
