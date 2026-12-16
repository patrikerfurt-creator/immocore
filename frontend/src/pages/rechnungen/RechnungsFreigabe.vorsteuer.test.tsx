import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { AxiosError } from 'axios'
import RechnungsFreigabe from './RechnungsFreigabe'
import { rechnungenApi } from '../../api/rechnungen'
import { objekteApi } from '../../api/objekte'
import { buchhaltungApi } from '../../api/buchhaltung'
import { wkzApi } from '../../api/wkz'
import { vorsteuerSchluesselApi } from '../../api/vorsteuerSchluessel'
import type { Rechnung, RechnungList } from '../../types'

vi.mock('../../api/rechnungen', () => ({
  rechnungenApi: { freigabeListe: vi.fn(), freigeben: vi.fn(), get: vi.fn(), ablehnen: vi.fn(), openPdf: vi.fn() },
}))
vi.mock('../../api/objekte', () => ({ objekteApi: { list: vi.fn(), get: vi.fn() } }))
vi.mock('../../api/buchhaltung', () => ({ buchhaltungApi: { konten: vi.fn() } }))
vi.mock('../../api/wkz', () => ({
  wkzApi: { freigabeListe: vi.fn(), vorlageFreigeben: vi.fn(), vorlageAblehnen: vi.fn() },
}))
vi.mock('../../api/vorsteuerSchluessel', () => ({ vorsteuerSchluesselApi: { vorschau: vi.fn() } }))

const api = vi.mocked(rechnungenApi)
const oApi = vi.mocked(objekteApi)

const KONTEN = [
  { id: 'ka', kontonummer: '50100', kontoname: 'Reparatur', direktes_buchen: true, aktiv: true, kontoart: 'aufwand' },
  { id: 'kb', kontonummer: '50200', kontoname: 'Wartung', direktes_buchen: true, aktiv: true, kontoart: 'aufwand' },
]

function listenZeile(extra: Record<string, unknown> = {}): RechnungList {
  return {
    id: 'r1', kreditor_name: 'Handwerker GmbH', lieferant_name: '', rechnungsnummer: 'R-1', objekt_id: 'o-zh',
    objekt_bezeichnung: 'Zinshaus Mit Steuer', betrag_brutto: '1190.00', rechnungsdatum: '2027-02-10',
    aufwandskonto_id: 'ka', erkennung_ampel: null, splits: [], ust_betrag: '190.00', vorsteuer_kz: '',
    vorsteuer_betrag: null, status: 'zur_freigabe', ...extra,
  } as unknown as RechnungList
}

function detail(extra: Record<string, unknown> = {}): Rechnung {
  return {
    ...listenZeile(), betrag_netto: '1000.00', mwst_satz: '19.00', ist_gutschrift: false, ...extra,
  } as unknown as Rechnung
}

function axiosFehler(status: number, error: string) {
  const e = new AxiosError('x')
  e.response = { status, data: { error }, statusText: '', headers: {}, config: {} as never }
  return e
}

function steuerObjekte(typ: string, pflichtig: boolean) {
  oApi.list.mockResolvedValue([{ id: 'o-zh', objekt_typ: typ }] as never)
  oApi.get.mockResolvedValue({ id: 'o-zh', objekt_typ: typ, umsatzsteuer_pflichtig: pflichtig } as never)
}

async function oeffneDialog(user: ReturnType<typeof userEvent.setup>) {
  await screen.findByTestId('freigabe-ust-objekt')
  await user.click(screen.getByRole('button', { name: 'Freigabe' }))
  return screen.findByRole('dialog')
}

beforeEach(() => {
  vi.clearAllMocks()
  api.freigabeListe.mockResolvedValue([listenZeile()])
  api.get.mockResolvedValue(detail())
  api.freigeben.mockResolvedValue({ id: 'r1' } as never)
  steuerObjekte('ZH', true)
  vi.mocked(buchhaltungApi.konten).mockResolvedValue(KONTEN as never)
  vi.mocked(wkzApi.freigabeListe).mockResolvedValue([])
  // Stufe 5c-5a: die Masken laden die Schlüssel-Vorschau (Option „anteilig“); hier ohne Freischaltung (Verhalten der Altfälle unverändert)
  vi.mocked(vorsteuerSchluesselApi.vorschau).mockResolvedValue(
    { anteilig_freigeschaltet: false, aktiver_schluessel: null } as never)
})

afterEach(() => { vi.restoreAllMocks() })

describe('Rechnungsfreigabe — ZH/SEV mit Umsatzsteuer: Freigabe-Dialog', () => {
  it('Klick auf „Freigabe“ öffnet den Dialog statt sofort zu buchen; Pflichtwahl ohne Vorbelegung, Senden gesperrt', async () => {
    const user = userEvent.setup()
    render(<RechnungsFreigabe />)
    const dlg = await oeffneDialog(user)
    expect(api.freigeben).not.toHaveBeenCalled()
    expect(api.get).toHaveBeenCalledWith('r1')

    const radioVoll = await within(dlg).findByRole('radio', { name: /Vorsteuer voll abziehbar/ })
    expect(radioVoll).not.toBeChecked()
    expect(within(dlg).getByRole('radio', { name: /Kein Vorsteuerabzug/ })).not.toBeChecked()
    expect(within(dlg).getByRole('button', { name: 'Freigeben' })).toBeDisabled()
    expect(within(dlg).getByTestId('vorsteuer-vorpruefung')).toHaveTextContent(/voll abziehbar.*nicht abziehbar/)
    expect(within(dlg).getByTestId('vorsteuer-gemischt-hinweis')).toHaveTextContent(/alle Einheiten des Objekts steuerpflichtig vermietet sind.*Kein Vorsteuerabzug.*anteilig/)
    expect(within(dlg).getByTestId('vorsteuer-gemischt-hinweis')).not.toHaveTextContent(/Stufe 5c/)
  })

  it('„voll“: USt vorbelegt, Buchungsvorschau (Soll 15900 netto, Soll 1576 USt, festgeschrieben), sendet vorsteuer_kz + ust_betrag', async () => {
    const user = userEvent.setup()
    render(<RechnungsFreigabe />)
    const dlg = await oeffneDialog(user)
    await user.click(await within(dlg).findByRole('radio', { name: /Vorsteuer voll abziehbar/ }))

    expect(within(dlg).getByLabelText('USt-Betrag (laut Rechnung)')).toHaveValue('190.00')
    const zeilen = within(dlg).getAllByTestId('vorsteuer-buchungszeile')
    expect(zeilen).toHaveLength(2)
    expect(zeilen[0]).toHaveTextContent(/Soll 15900 Schwebende Eingangsrechnungen.*Haben Kreditor \(70xxx\).*1\.000,00.€/)
    expect(zeilen[1]).toHaveTextContent(/Soll 1576 Vorsteuer.*Haben Kreditor \(70xxx\).*190,00.€/)
    expect(within(dlg).getByTestId('vorsteuer-buchungsvorschau')).toHaveTextContent(/festgeschrieben/)

    await user.click(within(dlg).getByRole('button', { name: 'Freigeben' }))
    await waitFor(() => expect(api.freigeben).toHaveBeenCalledTimes(1))
    expect(api.freigeben).toHaveBeenCalledWith('r1', { vorsteuer_kz: 'voll', ust_betrag: '190.00' })
    // Liste wird neu geladen, Dialog schließt
    await waitFor(() => expect(api.freigabeListe).toHaveBeenCalledTimes(2))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })

  it('geänderter USt-Betrag („180,00“) wird als „180.00“ gesendet; Abweichung brutto ≠ netto + USt sperrt vorab', async () => {
    const user = userEvent.setup()
    render(<RechnungsFreigabe />)
    const dlg = await oeffneDialog(user)
    await user.click(await within(dlg).findByRole('radio', { name: /Vorsteuer voll abziehbar/ }))
    const feld = within(dlg).getByLabelText('USt-Betrag (laut Rechnung)')
    await user.clear(feld)
    await user.type(feld, '180,00')
    expect(within(dlg).getByTestId('vorsteuer-vorpruefung')).toHaveTextContent(/Brutto \(1\.190,00.€\) muss Netto \(1\.000,00.€\) \+ USt \(180,00.€\) entsprechen/)
    expect(within(dlg).getByRole('button', { name: 'Freigeben' })).toBeDisabled()
    expect(api.freigeben).not.toHaveBeenCalled()
  })

  it('USt-Betrag fehlt: „voll“ nicht sendbar; „nicht abziehbar“ sendet nur das Kennzeichen', async () => {
    api.get.mockResolvedValue(detail({ ust_betrag: null }))
    const user = userEvent.setup()
    render(<RechnungsFreigabe />)
    const dlg = await oeffneDialog(user)
    await user.click(await within(dlg).findByRole('radio', { name: /Vorsteuer voll abziehbar/ }))
    expect(within(dlg).getByRole('button', { name: 'Freigeben' })).toBeDisabled()
    expect(within(dlg).getByTestId('vorsteuer-vorpruefung')).toHaveTextContent(/USt-Betrag laut Rechnung angeben/)

    await user.click(within(dlg).getByRole('radio', { name: /Kein Vorsteuerabzug/ }))
    expect(within(dlg).getByRole('button', { name: 'Freigeben' })).toBeEnabled()
    await user.click(within(dlg).getByRole('button', { name: 'Freigeben' }))
    await waitFor(() => expect(api.freigeben).toHaveBeenCalledWith('r1', { vorsteuer_kz: 'nicht' }))
  })

  it('Kleinbetragsrechnung: „USt aus Satz herausrechnen“ ist ein Vorschlag, erst „Übernehmen“ setzt den Wert', async () => {
    api.get.mockResolvedValue(detail({ betrag_brutto: '119.00', betrag_netto: '100.00', ust_betrag: null }))
    const user = userEvent.setup()
    render(<RechnungsFreigabe />)
    const dlg = await oeffneDialog(user)
    await user.click(await within(dlg).findByRole('radio', { name: /Vorsteuer voll abziehbar/ }))
    const feld = within(dlg).getByLabelText('USt-Betrag (laut Rechnung)')
    await user.click(within(dlg).getByRole('button', { name: 'USt aus Satz herausrechnen' }))
    expect(feld).toHaveValue('')
    await user.click(within(dlg).getByRole('button', { name: 'Übernehmen' }))
    expect(feld).toHaveValue('19.00')
    await user.click(within(dlg).getByRole('button', { name: 'Freigeben' }))
    await waitFor(() => expect(api.freigeben).toHaveBeenCalledWith('r1', { vorsteuer_kz: 'voll', ust_betrag: '19.00' }))
  })

  it('zeigt die Warnungen der Antwort (USt weicht von Netto × Satz ab) und schließt erst nach „Schließen“', async () => {
    api.freigeben.mockResolvedValue({
      id: 'r1', warnungen: ['Rechnung: Die ausgewiesene Umsatzsteuer 190.00 weicht um mehr als 0.05 € von Netto × Steuersatz ab.'],
    } as never)
    const user = userEvent.setup()
    render(<RechnungsFreigabe />)
    const dlg = await oeffneDialog(user)
    await user.click(await within(dlg).findByRole('radio', { name: /Vorsteuer voll abziehbar/ }))
    await user.click(within(dlg).getByRole('button', { name: 'Freigeben' }))

    const w = await screen.findByTestId('vorsteuer-warnungen')
    expect(w).toHaveTextContent(/weicht um mehr als 0\.05 €/)
    expect(api.freigabeListe).toHaveBeenCalledTimes(1)          // noch nicht neu geladen
    await user.click(screen.getByText('Schließen'))
    await waitFor(() => expect(api.freigabeListe).toHaveBeenCalledTimes(2))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('Backend-400 (gemischtes Objekt) bleibt im Dialog lesbar; nichts schließt', async () => {
    api.freigeben.mockRejectedValue(axiosFehler(400, '„Vorsteuer voll abziehbar“ ist nur für Einheiten mit steuerpflichtigem Mietvertrag zulässig. Gemeinkosten und leer stehende oder steuerfrei vermietete Einheiten: bitte „Kein Vorsteuerabzug“ wählen.'))
    const user = userEvent.setup()
    render(<RechnungsFreigabe />)
    const dlg = await oeffneDialog(user)
    await user.click(await within(dlg).findByRole('radio', { name: /Vorsteuer voll abziehbar/ }))
    await user.click(within(dlg).getByRole('button', { name: 'Freigeben' }))
    expect(await within(dlg).findByRole('alert')).toHaveTextContent(/nur für Einheiten mit steuerpflichtigem Mietvertrag zulässig.*Kein Vorsteuerabzug/)
    expect(screen.getByRole('dialog')).toBeInTheDocument()
    expect(api.freigabeListe).toHaveBeenCalledTimes(1)
  })

  it('Zeitraumsperre: Text des Backends plus Hinweis, zuerst die Voranmeldung zu stornieren', async () => {
    api.freigeben.mockRejectedValue(axiosFehler(
      400, 'Der Zeitraum 01.02.2027–28.02.2027 ist per Umsatzsteuer-Voranmeldung abgeschlossen: Es darf nichts Steuerrelevantes gebucht werden.'))
    const user = userEvent.setup()
    render(<RechnungsFreigabe />)
    const dlg = await oeffneDialog(user)
    await user.click(await within(dlg).findByRole('radio', { name: /Kein Vorsteuerabzug/ }))
    await user.click(within(dlg).getByRole('button', { name: 'Freigeben' }))
    const alert = await within(dlg).findByRole('alert')
    expect(alert).toHaveTextContent(/Zeitraum 01\.02\.2027–28\.02\.2027 ist per Umsatzsteuer-Voranmeldung abgeschlossen/)
    expect(alert).toHaveTextContent(/Zuerst die USt-Voranmeldung dieses Zeitraums stornieren oder berichtigen/)
  })

  it('Kontokorrektur + Match-Regel-Antwort werden zusätzlich zur Vorsteuer mitgesendet', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    const user = userEvent.setup()
    render(<RechnungsFreigabe />)
    await screen.findByTestId('freigabe-ust-objekt')
    await waitFor(() => expect(screen.getByRole('option', { name: '50200 — Wartung' })).toBeInTheDocument())
    await user.selectOptions(screen.getByRole('combobox'), 'kb')
    await user.click(screen.getByRole('button', { name: 'Freigabe' }))
    const dlg = await screen.findByRole('dialog')
    await user.click(await within(dlg).findByRole('radio', { name: /Kein Vorsteuerabzug/ }))
    await user.click(within(dlg).getByRole('button', { name: 'Freigeben' }))
    await waitFor(() => expect(api.freigeben).toHaveBeenCalledWith('r1', {
      aufwandskonto_id: 'kb', lernen: true, vorsteuer_kz: 'nicht',
    }))
  })

  it('Splits: Satz und USt je Position schreibgeschützt; fehlende Angaben sperren „voll“', async () => {
    const splits = [
      { id: 's1', aufwandskonto: 'ka', aufwandskonto_label: '50100 — Reparatur', betrag: '595.00', position: 0, ust_satz: '19.00', ust_betrag: '95.00' },
      { id: 's2', aufwandskonto: 'kb', aufwandskonto_label: '50200 — Wartung', betrag: '595.00', position: 1, ust_satz: null, ust_betrag: null },
    ]
    api.freigabeListe.mockResolvedValue([listenZeile({ splits, aufwandskonto_id: null })])
    api.get.mockResolvedValue(detail({ splits }))
    const user = userEvent.setup()
    render(<RechnungsFreigabe />)
    const dlg = await oeffneDialog(user)
    await user.click(await within(dlg).findByRole('radio', { name: /Vorsteuer voll abziehbar/ }))
    expect(within(dlg).getAllByTestId('vorsteuer-split')).toHaveLength(2)
    expect(within(dlg).getAllByText('fehlt')).toHaveLength(2)
    expect(within(dlg).getByTestId('vorsteuer-vorpruefung')).toHaveTextContent(/Split-Position 2: Steuersatz und USt-Betrag sind Pflicht/)
    expect(within(dlg).getByRole('button', { name: 'Freigeben' })).toBeDisabled()
  })

  it('Splits vollständig: Buchungsvorschau mit einem 1576-Bein je Steuersatz', async () => {
    const splits = [
      { id: 's1', aufwandskonto: 'ka', aufwandskonto_label: '50100', betrag: '119.00', position: 0, ust_satz: '19.00', ust_betrag: '19.00' },
      { id: 's2', aufwandskonto: 'kb', aufwandskonto_label: '50200', betrag: '107.00', position: 1, ust_satz: '7.00', ust_betrag: '7.00' },
    ]
    api.freigabeListe.mockResolvedValue([listenZeile({ splits, aufwandskonto_id: null, betrag_brutto: '226.00' })])
    api.get.mockResolvedValue(detail({ splits, betrag_brutto: '226.00', betrag_netto: '200.00', ust_betrag: '26.00' }))
    const user = userEvent.setup()
    render(<RechnungsFreigabe />)
    const dlg = await oeffneDialog(user)
    await user.click(await within(dlg).findByRole('radio', { name: /Vorsteuer voll abziehbar/ }))
    const zeilen = within(dlg).getAllByTestId('vorsteuer-buchungszeile')
    expect(zeilen).toHaveLength(3)
    expect(zeilen[1]).toHaveTextContent(/Umsatzsteuer 19 % \(Vorsteuer\).*19,00.€/)
    expect(zeilen[2]).toHaveTextContent(/Umsatzsteuer 7 % \(Vorsteuer\).*7,00.€/)
    await user.click(within(dlg).getByRole('button', { name: 'Freigeben' }))
    await waitFor(() => expect(api.freigeben).toHaveBeenCalledWith('r1', { vorsteuer_kz: 'voll', ust_betrag: '26.00' }))
  })
})

describe('Rechnungsfreigabe — Objekte ohne Vorsteuerlogik: Verhalten unverändert', () => {
  it('WEG: „Freigabe“ bucht direkt ohne Dialog und ohne Vorsteuer-Felder', async () => {
    oApi.list.mockResolvedValue([{ id: 'o-zh', objekt_typ: 'WEG' }] as never)
    const user = userEvent.setup()
    render(<RechnungsFreigabe />)
    await screen.findByText('R-1')
    await waitFor(() => expect(oApi.list).toHaveBeenCalled())
    await user.click(screen.getByRole('button', { name: 'Freigabe' }))
    await waitFor(() => expect(api.freigeben).toHaveBeenCalledWith('r1', {}))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(oApi.get).not.toHaveBeenCalled()
    expect(screen.queryByTestId('freigabe-ust-objekt')).not.toBeInTheDocument()
  })

  it('ZH/SEV ohne Umsatzsteuer: ebenfalls direkte Freigabe mit leerem Body', async () => {
    steuerObjekte('ZH', false)
    const user = userEvent.setup()
    render(<RechnungsFreigabe />)
    await screen.findByText('R-1')
    await waitFor(() => expect(oApi.get).toHaveBeenCalledWith('o-zh'))
    await user.click(screen.getByRole('button', { name: 'Freigabe' }))
    await waitFor(() => expect(api.freigeben).toHaveBeenCalledWith('r1', {}))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('Fehler der direkten Freigabe erscheint wie bisher in der Seite', async () => {
    oApi.list.mockResolvedValue([{ id: 'o-zh', objekt_typ: 'WEG' }] as never)
    api.freigeben.mockRejectedValue(axiosFehler(400, 'Kein Betrag vorhanden – Freigabe nicht möglich.'))
    const user = userEvent.setup()
    render(<RechnungsFreigabe />)
    await screen.findByText('R-1')
    await user.click(screen.getByRole('button', { name: 'Freigabe' }))
    expect(await screen.findByText('Kein Betrag vorhanden – Freigabe nicht möglich.')).toBeInTheDocument()
  })
})
