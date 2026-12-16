import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor, fireEvent } from '@testing-library/react'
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
import type { Rechnung } from '../../types'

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

const OBJEKTE = [
  { id: 'o-zh', bezeichnung: 'Zinshaus Mit Steuer', objekt_typ: 'ZH' },
  { id: 'o-zh0', bezeichnung: 'Zinshaus Ohne Steuer', objekt_typ: 'ZH' },
  { id: 'o-weg', bezeichnung: 'WEG Eins', objekt_typ: 'WEG' },
]
const KONTEN = [
  { id: 'ka', kontonummer: '50100', kontoname: 'Reparatur', direktes_buchen: true },
  { id: 'kb', kontonummer: '50200', kontoname: 'Wartung', direktes_buchen: true },
]

function rechnung(extra: Record<string, unknown> = {}): Rechnung {
  return {
    id: 'r1', objekt: 'o-zh', kreditor: 'k1', kreditor_name: 'Handwerker GmbH', aufwandskonto: 'ka',
    vorgeschlagenes_konto_id: null, rechnungsnummer: 'R-1', rechnungsdatum: '2027-02-10', faelligkeitsdatum: null,
    betrag_netto: '1000.00', betrag_brutto: '1190.00', mwst_satz: '19.00', betrag_haushaltsnah: null,
    ist_schlussrechnung: false, ist_gutschrift: false, sepa_lastschrift: false, skonto_prozent: null,
    skonto_betrag: null, skonto_faellig_bis: null, kostenverursacher: null, leistungsbeschreibung: '',
    ust_betrag: '190.00', vorsteuer_kz: '', vorsteuer_betrag: null, op_buchung: null, status: 'in_buchhaltung',
    splits: [], pfad: null, erkennung_ampel: null, ...extra,
  } as unknown as Rechnung
}

function axiosFehler(status: number, error: string) {
  const e = new AxiosError('x')
  e.response = { status, data: { error }, statusText: '', headers: {}, config: {} as never }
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

function steuerObjekt(id: string, typ: string, pflichtig: boolean) {
  return { id, objekt_typ: typ, umsatzsteuer_pflichtig: pflichtig }
}

beforeEach(() => {
  vi.clearAllMocks()
  api.kreditoren.mockResolvedValue([])
  api.get.mockResolvedValue(rechnung())
  api.erfassen.mockResolvedValue(rechnung())
  oApi.list.mockResolvedValue(OBJEKTE as never)
  oApi.listEinheiten.mockResolvedValue([])
  oApi.get.mockImplementation(async (id: string) => (
    id === 'o-zh' ? steuerObjekt(id, 'ZH', true)
      : id === 'o-zh0' ? steuerObjekt(id, 'ZH', false)
        : steuerObjekt(id, 'WEG', false)) as never)
  vi.mocked(buchhaltungApi.konten).mockResolvedValue(KONTEN as never)
  vi.mocked(wkzApi.vorlagenJeRechnung).mockResolvedValue([])
  vi.mocked(vorgaengeApi.typenListe).mockResolvedValue([])
  // Stufe 5c-5a: die Masken laden die Schlüssel-Vorschau (Option „anteilig“); hier ohne Freischaltung (Verhalten der Altfälle unverändert)
  vi.mocked(vorsteuerSchluesselApi.vorschau).mockResolvedValue(
    { anteilig_freigeschaltet: false, aktiver_schluessel: null } as never)
})

describe('RechnungErfassen — Vorsteuerfelder je Objekttyp', () => {
  it('ZH mit Umsatzsteuer: USt-Feld vorbelegt (Factur-X), Netto/USt/Brutto-Anzeige, Radio OHNE Vorbelegung, Gemischt-Hinweis', async () => {
    rendere()
    const ust = await screen.findByLabelText('USt-Betrag (laut Rechnung)')
    expect(ust).toHaveValue('190.00')
    expect(screen.getByTestId('vorsteuer-block')).toBeInTheDocument()
    expect(screen.getByTestId('vorsteuer-nub-ok')).toBeInTheDocument()
    expect(screen.getByText(/Netto 1\.000,00.€ \+ USt 190,00.€ = Brutto 1\.190,00.€/)).toBeInTheDocument()

    const voll = screen.getByRole('radio', { name: /Vorsteuer voll abziehbar/ })
    const nicht = screen.getByRole('radio', { name: /Kein Vorsteuerabzug/ })
    expect(voll).not.toBeChecked()
    expect(nicht).not.toBeChecked()
    expect(screen.getByTestId('vorsteuer-gemischt-hinweis')).toHaveTextContent(/alle Einheiten des Objekts steuerpflichtig vermietet sind.*Kein Vorsteuerabzug.*anteilig/)
    expect(oApi.get).toHaveBeenCalledWith('o-zh')
  })

  it('zeigt eine bereits getroffene Entscheidung (kein Raten, nur Wiedergabe des gespeicherten Kennzeichens)', async () => {
    api.get.mockResolvedValue(rechnung({ vorsteuer_kz: 'nicht' }))
    rendere()
    expect(await screen.findByRole('radio', { name: /Kein Vorsteuerabzug/ })).toBeChecked()
    expect(screen.getByRole('radio', { name: /Vorsteuer voll abziehbar/ })).not.toBeChecked()
  })

  it('Abweichung brutto − netto ≠ USt wird in der Anzeige markiert', async () => {
    api.get.mockResolvedValue(rechnung({ ust_betrag: '180.00' }))
    rendere()
    expect(await screen.findByTestId('vorsteuer-nub-abweichung')).toHaveTextContent(/Brutto − Netto = 190,00.€, ausgewiesene USt 180,00.€/)
  })

  it('WEG: keine Vorsteuerfelder, kein Objekt-Detail-Abruf, Speichern sendet weder ust_betrag noch vorsteuer_kz (unverändert)', async () => {
    api.get.mockResolvedValue(rechnung({ objekt: 'o-weg', ust_betrag: '190.00' }))
    const user = userEvent.setup()
    rendere()
    await screen.findByLabelText('Rechnungsnummer')
    await waitFor(() => expect(screen.getByLabelText('Objekt')).toHaveValue('o-weg'))
    expect(screen.queryByTestId('vorsteuer-block')).not.toBeInTheDocument()
    expect(screen.queryByLabelText('USt-Betrag (laut Rechnung)')).not.toBeInTheDocument()
    expect(screen.queryByRole('radio')).not.toBeInTheDocument()
    expect(oApi.get).not.toHaveBeenCalled()

    await user.click(screen.getByRole('button', { name: 'Entwurf speichern' }))
    await waitFor(() => expect(api.erfassen).toHaveBeenCalled())
    const payload = api.erfassen.mock.calls[0][0]
    expect(payload).not.toHaveProperty('ust_betrag')
    expect(payload).not.toHaveProperty('vorsteuer_kz')
    expect(payload).toMatchObject({ modus: 'entwurf', id: 'r1', betrag_brutto: '1190.00', splits: [] })
  })

  it('ZH ohne Umsatzsteuer: Detail wird geprüft, aber keine Vorsteuerfelder und keine Vorsteuer-Payload', async () => {
    api.get.mockResolvedValue(rechnung({ objekt: 'o-zh0' }))
    const user = userEvent.setup()
    rendere()
    await waitFor(() => expect(oApi.get).toHaveBeenCalledWith('o-zh0'))
    await screen.findByLabelText('Rechnungsnummer')
    expect(screen.queryByTestId('vorsteuer-block')).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Entwurf speichern' }))
    await waitFor(() => expect(api.erfassen).toHaveBeenCalled())
    expect(api.erfassen.mock.calls[0][0]).not.toHaveProperty('ust_betrag')
    expect(api.erfassen.mock.calls[0][0]).not.toHaveProperty('vorsteuer_kz')
  })
})

describe('RechnungErfassen — Speichern mit Vorsteuer', () => {
  it('sendet vorsteuer_kz und normalisierten ust_betrag („190,00“ -> „190.00“)', async () => {
    api.get.mockResolvedValue(rechnung({ ust_betrag: null }))
    const user = userEvent.setup()
    rendere()
    const ust = await screen.findByLabelText('USt-Betrag (laut Rechnung)')
    await user.type(ust, '190,00')
    await user.click(screen.getByRole('radio', { name: /Vorsteuer voll abziehbar/ }))
    await user.click(screen.getByRole('button', { name: 'Entwurf speichern' }))
    await waitFor(() => expect(api.erfassen).toHaveBeenCalled())
    expect(api.erfassen.mock.calls[0][0]).toMatchObject({ modus: 'entwurf', ust_betrag: '190.00', vorsteuer_kz: 'voll' })
  })

  it('unlesbarer USt-Betrag wird vor dem Senden abgefangen (das Backend würde ihn still leeren)', async () => {
    const user = userEvent.setup()
    rendere()
    const ust = await screen.findByLabelText('USt-Betrag (laut Rechnung)')
    await user.clear(ust)
    await user.type(ust, 'neunzehn')
    await user.click(screen.getByRole('button', { name: 'Entwurf speichern' }))
    expect(await screen.findByText(/USt-Betrag ist keine gültige Zahl/)).toBeInTheDocument()
    expect(api.erfassen).not.toHaveBeenCalled()
  })

  it('Backend-Fehler (400) beim Speichern wird als Text angezeigt', async () => {
    api.erfassen.mockRejectedValue(axiosFehler(400, 'Brutto (1190.00) muss Netto (1000.00) + Umsatzsteuer (180.00) entsprechen.'))
    const user = userEvent.setup()
    rendere()
    await screen.findByLabelText('USt-Betrag (laut Rechnung)')
    await user.click(screen.getByRole('button', { name: 'Entwurf speichern' }))
    expect(await screen.findByText(/muss Netto \(1000\.00\) \+ Umsatzsteuer \(180\.00\) entsprechen/)).toBeInTheDocument()
  })

  it('nach Freigabe mit Vorsteuerabzug sind die Felder gesperrt (Snapshot)', async () => {
    api.get.mockResolvedValue(rechnung({ vorsteuer_kz: 'voll', op_buchung: 'b1', status: 'freigegeben' }))
    rendere()
    expect(await screen.findByLabelText('USt-Betrag (laut Rechnung)')).toBeDisabled()
    expect(screen.getByRole('radio', { name: /Vorsteuer voll abziehbar/ })).toBeDisabled()
    expect(screen.getByText(/festgeschrieben/)).toBeInTheDocument()
  })
})

describe('RechnungErfassen — Kleinbetragsrechnung', () => {
  it('≤ 250 €: „USt aus Satz herausrechnen“ macht nur einen Vorschlag; erst „Übernehmen“ trägt ein', async () => {
    api.get.mockResolvedValue(rechnung({ betrag_brutto: '119.00', betrag_netto: '', mwst_satz: '19.00', ust_betrag: null }))
    const user = userEvent.setup()
    rendere()
    const ust = await screen.findByLabelText('USt-Betrag (laut Rechnung)')
    await user.click(screen.getByRole('button', { name: 'USt aus Satz herausrechnen' }))
    const v = screen.getByTestId('vorsteuer-kleinbetrag-vorschlag')
    expect(v).toHaveTextContent(/USt 19,00.€, Netto 100,00.€ bei 19\.00 %/)
    expect(ust).toHaveValue('')                      // noch nichts übernommen

    await user.click(screen.getByRole('button', { name: 'Übernehmen' }))
    expect(ust).toHaveValue('19.00')
    expect(screen.getByLabelText('Betrag netto')).toHaveValue('100.00')   // nur weil leer
    expect(screen.queryByTestId('vorsteuer-kleinbetrag-vorschlag')).not.toBeInTheDocument()
  })

  it('„Verwerfen“ lässt die Felder unberührt; vorhandenes Netto bleibt bei „Übernehmen“ unverändert', async () => {
    api.get.mockResolvedValue(rechnung({ betrag_brutto: '119.00', betrag_netto: '100.50', mwst_satz: '19.00', ust_betrag: null }))
    const user = userEvent.setup()
    rendere()
    const ust = await screen.findByLabelText('USt-Betrag (laut Rechnung)')
    await user.click(screen.getByRole('button', { name: 'USt aus Satz herausrechnen' }))
    await user.click(screen.getByRole('button', { name: 'Verwerfen' }))
    expect(ust).toHaveValue('')
    await user.click(screen.getByRole('button', { name: 'USt aus Satz herausrechnen' }))
    await user.click(screen.getByRole('button', { name: 'Übernehmen' }))
    expect(ust).toHaveValue('19.00')
    expect(screen.getByLabelText('Betrag netto')).toHaveValue('100.50')
  })

  it('über 250 € oder bei Aufteilung: kein Button; ohne Satz deaktiviert', async () => {
    api.get.mockResolvedValue(rechnung({ betrag_brutto: '250.01', betrag_netto: '210.09', ust_betrag: '39.92' }))
    const { unmount } = rendere()
    await screen.findByLabelText('USt-Betrag (laut Rechnung)')
    expect(screen.queryByRole('button', { name: 'USt aus Satz herausrechnen' })).not.toBeInTheDocument()
    unmount()

    api.get.mockResolvedValue(rechnung({ betrag_brutto: '100.00', betrag_netto: '', mwst_satz: '', ust_betrag: null }))
    rendere()
    await screen.findByLabelText('USt-Betrag (laut Rechnung)')
    expect(screen.getByRole('button', { name: 'USt aus Satz herausrechnen' })).toBeDisabled()
  })
})

describe('RechnungErfassen — Split-Positionen mit Satz und USt', () => {
  it('Split-Zeilen zeigen Satz/USt, Summe wird verglichen, Payload trägt ust_satz/ust_betrag (Betrag bleibt Brutto)', async () => {
    api.get.mockResolvedValue(rechnung({
      splits: [
        { id: 's1', aufwandskonto: 'ka', aufwandskonto_label: '50100', betrag: '595.00', position: 0, ust_satz: '19.00', ust_betrag: '95.00' },
        { id: 's2', aufwandskonto: 'kb', aufwandskonto_label: '50200', betrag: '595.00', position: 1, ust_satz: '19.00', ust_betrag: '95.00' },
      ],
    }))
    const user = userEvent.setup()
    rendere()
    expect(await screen.findByLabelText('Steuersatz Position 1')).toHaveValue('19.00')
    expect(screen.getByLabelText('USt Position 2')).toHaveValue('95.00')
    expect(screen.getByTestId('vorsteuer-split-ust-summe')).toHaveTextContent(/Summe Split-USt 190,00.€ = USt-Betrag der Rechnung ✓/)
    // Kleinbetrag-Vorschlag gibt es bei Aufteilung nicht
    expect(screen.queryByRole('button', { name: 'USt aus Satz herausrechnen' })).not.toBeInTheDocument()

    fireEvent.change(screen.getByLabelText('USt Position 2'), { target: { value: '90,00' } })
    expect(screen.getByTestId('vorsteuer-split-ust-summe')).toHaveTextContent(/185,00.€ ≠ USt-Betrag der Rechnung \(190,00.€\)/)
    fireEvent.change(screen.getByLabelText('USt Position 2'), { target: { value: '95,00' } })

    await user.click(screen.getByRole('button', { name: 'Entwurf speichern' }))
    await waitFor(() => expect(api.erfassen).toHaveBeenCalled())
    expect(api.erfassen.mock.calls[0][0].splits).toEqual([
      { aufwandskonto: 'ka', betrag: '595.00', ust_satz: '19.00', ust_betrag: '95.00' },
      { aufwandskonto: 'kb', betrag: '595.00', ust_satz: '19.00', ust_betrag: '95.00' },
    ])
  })

  it('WEG: Split-Zeilen ohne Satz-/USt-Felder, Payload unverändert (nur Konto und Betrag)', async () => {
    api.get.mockResolvedValue(rechnung({
      objekt: 'o-weg',
      splits: [
        { id: 's1', aufwandskonto: 'ka', aufwandskonto_label: '50100', betrag: '595.00', position: 0, ust_satz: null, ust_betrag: null },
        { id: 's2', aufwandskonto: 'kb', aufwandskonto_label: '50200', betrag: '595.00', position: 1, ust_satz: null, ust_betrag: null },
      ],
    }))
    const user = userEvent.setup()
    rendere()
    await waitFor(() => expect(screen.getAllByPlaceholderText('0.00')).toHaveLength(2))
    expect(screen.queryByLabelText('Steuersatz Position 1')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Entwurf speichern' }))
    await waitFor(() => expect(api.erfassen).toHaveBeenCalled())
    expect(api.erfassen.mock.calls[0][0].splits).toEqual([
      { aufwandskonto: 'ka', betrag: '595.00' }, { aufwandskonto: 'kb', betrag: '595.00' },
    ])
  })
})
