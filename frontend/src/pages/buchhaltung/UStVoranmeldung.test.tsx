import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, within, waitFor, fireEvent } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { AxiosError } from 'axios'
import { UStVoranmeldung } from './UStVoranmeldung'
import {
  BERICHTIGEN_ALTERNATIVE, NICHT_WEG_TEXT, SPERR_HINWEIS, VERBUCHEN_BUCHUNGSSATZ, VORSCHAU_VERALTET_TEXT,
} from './ustVoranmeldungHilfen'
import { ustFinanzamtZahlungApi, ustVoranmeldungApi } from '../../api/ustVoranmeldung'
import type {
  UStAuswertung, UStFinanzamtZahlung, UStVorschau, UStVoranmeldung as VoranmeldungDaten,
} from '../../api/ustVoranmeldung'
import { useObjektStore } from '../../stores/objekt'

vi.mock('../../api/ustVoranmeldung', () => ({
  ustVoranmeldungApi: {
    auswertung: vi.fn(), auswertungExport: vi.fn(), vorschau: vi.fn(), liste: vi.fn(), detail: vi.fn(),
    verbuchen: vi.fn(), stornieren: vi.fn(), berichtigen: vi.fn(),
  },
  ustFinanzamtZahlungApi: { liste: vi.fn(), stornieren: vi.fn() },
}))

const api = vi.mocked(ustVoranmeldungApi)
const zApi = vi.mocked(ustFinanzamtZahlungApi)

const AUSWERTUNG: UStAuswertung = {
  objekte: [{ id: 'o1', bezeichnung: 'Haus Test', objektnummer: 'H1', objekt_typ: 'ZH', umsatzsteuer_pflichtig: true, versteuerung: 'soll' }],
  von: '2027-01-01', bis: '2027-03-31', zeitraum_art: 'quartal',
  zeilen: [
    { kz: '81', bezeichnung: 'Lieferungen und sonstige Leistungen zu 19 %', art: 'kennzahl', bemessungsgrundlage: '10000.00', bemessungsgrundlage_exakt: '10000.50', steuer: '1900.00', steuer_elster: '1900.00', ust_satz: '19', quelle: 'Hauptbuch: Erlösbuchungen' },
    { kz: '48', bezeichnung: 'Steuerfreie Umsätze', art: 'kennzahl', bemessungsgrundlage: '5000.00', bemessungsgrundlage_exakt: '5000.00', steuer: null, steuer_elster: null, ust_satz: null, quelle: 'Hauptbuch: steuerfrei' },
    { kz: '48', bezeichnung: 'davon Saldovortrag (Altbestand)', art: 'davon', bemessungsgrundlage: '1200.00', bemessungsgrundlage_exakt: '1200.00', steuer: null, steuer_elster: null, ust_satz: null, quelle: 'Zahlungsbuchungen' },
    { kz: '83', bezeichnung: 'Beitrag des Objekts zur Vorauszahlung', art: 'beitrag', bemessungsgrundlage: null, bemessungsgrundlage_exakt: null, steuer: '1900.00', steuer_elster: null, ust_satz: null, quelle: 'Summe' },
  ],
  abstimmungen: [
    { nummer: 1, kennung: '1', titel: 'Sätze', status: 'ok', text: 'Alle Sätze bekannt.', betrag: null },
    { nummer: 3, kennung: '3', titel: 'Herkunft', status: 'warnung', text: 'Eine Buchung ohne Herkunft.', betrag: '12.00' },
    { nummer: 2, kennung: '2', titel: 'Schlüssel', status: 'fehler', text: 'Buchung ohne Steuerschlüssel.', betrag: null },
  ],
  nachmeldungen: [],
  j2: {
    stichtag: '2027-03-31', hinweis: 'rechtlich ungeklärt (J2, Steuerberater)',
    ist: [{ objekt_id: 'o1', objekt: 'Haus Test', mietvertrag_id: 'mv1', vertragsnummer: 'MV-7', mieter: 'Gerda Gewerbe', art: 'guthaben', ust_satz: '19.00', brutto: '238.00', rechnerische_ust: '38.00' }],
    soll: [], summe_ust_ist: '38.00', summe_ust_soll: '0.00',
  },
  hinweise: ['Abgabefrist: 10.04.2027 (10. Tag nach Ablauf des Zeitraums).', 'Die Auswertung ist rein lesend.'],
  warnungen: ['Vorsteuer nicht erfasst.'],
  offene_fragen: ['S1: Gehört der Altbestand in Kz 48?', 'J2: Entsteht Umsatzsteuer auf Vorauszahlungen?'],
  frist: '2027-04-10', frist_dauerfristverlaengerung: '2027-05-10',
}

function vorschau(extra: Partial<UStVorschau> = {}): UStVorschau {
  return {
    auswertung: AUSWERTUNG, vorschau_hash: 'hash-1', ust_betrag: '1900.00', vorsteuer_betrag: '0.00', zahllast: '1900.00',
    verbuchbar: true, hindernisse: [], hinweise: [], ...extra,
  }
}

function va(extra: Partial<VoranmeldungDaten> = {}): VoranmeldungDaten {
  return {
    id: 'va1', objekt_id: 'o1', objekt_bezeichnung: 'Haus Test', zeitraum_von: '2027-01-01', zeitraum_bis: '2027-03-31',
    zeitraum_art: 'quartal', versteuerung: 'soll', status: 'verbucht', berichtigung: false, ersetzt_id: null,
    kennzahlen: AUSWERTUNG, ust_betrag: '1900.00', vorsteuer_betrag: '0.00', zahllast: '1900.00', offener_betrag: '1900.00',
    vorschau_hash: 'hash-0', erstellt_von_name: 'Admin', erstellt_am: '2027-04-02T10:00:00Z',
    storniert_von_name: null, storniert_am: null, storno_grund: '', ...extra,
  }
}

function zahlung(extra: Partial<UStFinanzamtZahlung> = {}): UStFinanzamtZahlung {
  return {
    id: 'z1', objekt_id: 'o1', zeitraum_von: '2027-01-01', zeitraum_bis: '2027-03-31', kontoumsatz_id: 'ku1', buchung_id: 'b1',
    betrag: '500.00', art: 'zahlung', datum: '2027-04-08', status: 'aktiv', storno_buchung_id: null,
    storniert_von_name: null, storniert_am: null, storno_grund: '', erstellt_von_name: 'Admin', erstellt_am: '2027-04-08T09:00:00Z',
    ...extra,
  }
}

function axiosFehler(status: number, error: string) {
  const e = new AxiosError('x')
  e.response = { status, data: { error }, statusText: '', headers: {}, config: {} as never }
  return e
}

function rendere() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}><UStVoranmeldung /></QueryClientProvider>)
}

async function werteQuartal1Aus(user: ReturnType<typeof userEvent.setup>) {
  await user.selectOptions(screen.getByLabelText('Zeitraumart'), 'quartal')
  await user.selectOptions(screen.getByLabelText('Quartal'), '1')
  fireEvent.change(screen.getByLabelText('Jahr'), { target: { value: '2027' } })
  await user.click(screen.getByRole('button', { name: 'Auswerten' }))
}

beforeEach(() => {
  vi.clearAllMocks()
  useObjektStore.setState({ selectedId: 'o1', selectedName: 'Haus Test', selectedNummer: 'H1', selectedTyp: 'ZH' })
  api.auswertung.mockResolvedValue(AUSWERTUNG)
  api.vorschau.mockResolvedValue(vorschau())
  api.liste.mockResolvedValue([])
  zApi.liste.mockResolvedValue([])
})

afterEach(() => {
  vi.restoreAllMocks()
})

describe('UStVoranmeldung — Auswahl und Auswertung', () => {
  it('ohne Objekt: Hinweis; WEG-Objekt: klare Meldung, keine Abfragen', async () => {
    useObjektStore.setState({ selectedId: null, selectedTyp: null })
    const { unmount } = rendere()
    expect(screen.getByText(/Bitte zuerst ein Objekt/)).toBeInTheDocument()
    unmount()

    useObjektStore.setState({ selectedId: 'o9', selectedTyp: 'WEG' })
    rendere()
    expect(screen.getByText(NICHT_WEG_TEXT)).toBeInTheDocument()
    expect(api.liste).not.toHaveBeenCalled()
  })

  it('Quartal 1/2027 -> von = Quartalserster, bis = Quartalsende', async () => {
    const user = userEvent.setup()
    rendere()
    await werteQuartal1Aus(user)
    await waitFor(() => expect(api.auswertung).toHaveBeenCalledWith({ objekt: 'o1', von: '2027-01-01', bis: '2027-03-31' }))
    expect(api.vorschau).toHaveBeenCalledWith({ objekt: 'o1', von: '2027-01-01', bis: '2027-03-31' })
  })

  it('Monat: Februar 2028 -> 29.02.', async () => {
    const user = userEvent.setup()
    rendere()
    await user.selectOptions(screen.getByLabelText('Zeitraumart'), 'monat')
    await user.selectOptions(screen.getByLabelText('Monat'), '2')
    fireEvent.change(screen.getByLabelText('Jahr'), { target: { value: '2028' } })
    await user.click(screen.getByRole('button', { name: 'Auswerten' }))
    await waitFor(() => expect(api.auswertung).toHaveBeenCalledWith({ objekt: 'o1', von: '2028-02-01', bis: '2028-02-29' }))
  })

  it('rendert Kennzahlen, davon-Unterzeile, Abstimmungen mit Status, Warnungen, Hinweise und J2-Block', async () => {
    const user = userEvent.setup()
    rendere()
    await werteQuartal1Aus(user)

    const tabelle = await screen.findByRole('table', { name: 'Kennzahlen' })
    expect(within(tabelle).getByText('Lieferungen und sonstige Leistungen zu 19 %')).toBeInTheDocument()
    expect(within(tabelle).getByText('10.000,00 €')).toBeInTheDocument()
    expect(within(tabelle).getAllByText('1.900,00 €').length).toBeGreaterThanOrEqual(2)
    const davon = within(tabelle).getByText('davon Saldovortrag (Altbestand)').closest('tr')!
    expect(davon).toHaveAttribute('data-testid', 'ust-zeile-davon')
    expect(within(davon).getByText('1.200,00 €')).toBeInTheDocument()

    expect(screen.getByTestId('ust-abstimmung-1')).toHaveAttribute('data-status', 'ok')
    expect(screen.getByTestId('ust-abstimmung-1').className).toContain('green')
    expect(screen.getByTestId('ust-abstimmung-3').className).toContain('amber')
    expect(screen.getByTestId('ust-abstimmung-2').className).toContain('red')
    expect(screen.getByText('Buchung ohne Steuerschlüssel.')).toBeInTheDocument()

    expect(within(screen.getByTestId('ust-warnungen')).getByText('Vorsteuer nicht erfasst.')).toBeInTheDocument()
    expect(within(screen.getByTestId('ust-hinweise')).getByText(/Abgabefrist: 10\.04\.2027/)).toBeInTheDocument()

    const j2 = screen.getByTestId('ust-j2')
    expect(within(j2).getByText(/nicht in den Kennzahlen enthalten/)).toBeInTheDocument()
    expect(within(j2).getByText('Gerda Gewerbe')).toBeInTheDocument()
    expect(within(j2).getAllByText('38,00 €').length).toBeGreaterThanOrEqual(1)
  })

  it('„Offene Fragen an den Steuerberater“ ist einklappbar (standardmäßig zu)', async () => {
    const user = userEvent.setup()
    rendere()
    await werteQuartal1Aus(user)
    const knopf = await screen.findByRole('button', { name: /Offene Fragen an den Steuerberater/ })
    expect(knopf).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByText(/S1: Gehört der Altbestand/)).not.toBeInTheDocument()
    await user.click(knopf)
    expect(screen.getByText(/S1: Gehört der Altbestand/)).toBeInTheDocument()
    expect(screen.getByText(/J2: Entsteht Umsatzsteuer/)).toBeInTheDocument()
    await user.click(knopf)
    expect(screen.queryByText(/S1: Gehört der Altbestand/)).not.toBeInTheDocument()
  })

  it('Auswertungsfehler (400) zeigt den Backend-Text', async () => {
    const user = userEvent.setup()
    api.auswertung.mockRejectedValue(axiosFehler(400, 'WEG-Objekte haben keine USt-Voranmeldung.'))
    rendere()
    await werteQuartal1Aus(user)
    expect(await screen.findByText('WEG-Objekte haben keine USt-Voranmeldung.')).toBeInTheDocument()
  })

  it('CSV-Export ruft die API und erzeugt den Download; Drucken ruft window.print', async () => {
    const user = userEvent.setup()
    api.auswertungExport.mockResolvedValue(new Blob(['x']))
    const create = vi.fn(() => 'blob:x')
    Object.defineProperty(URL, 'createObjectURL', { value: create, configurable: true, writable: true })
    Object.defineProperty(URL, 'revokeObjectURL', { value: vi.fn(), configurable: true, writable: true })
    const klick = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    const druck = vi.spyOn(window, 'print').mockImplementation(() => {})
    rendere()
    await werteQuartal1Aus(user)
    await screen.findByRole('table', { name: 'Kennzahlen' })

    await user.click(screen.getByRole('button', { name: 'CSV exportieren' }))
    await waitFor(() => expect(api.auswertungExport).toHaveBeenCalledWith({ objekt: 'o1', von: '2027-01-01', bis: '2027-03-31' }))
    await waitFor(() => expect(klick).toHaveBeenCalled())
    expect(create).toHaveBeenCalled()

    await user.click(screen.getByRole('button', { name: 'Drucken' }))
    expect(druck).toHaveBeenCalled()
  })
})

describe('UStVoranmeldung — Verbuchen', () => {
  it('Button nur bei verbuchbarer Vorschau; sonst werden die Hindernisse gezeigt', async () => {
    const user = userEvent.setup()
    api.vorschau.mockResolvedValue(vorschau({ verbuchbar: false, hindernisse: ['Der Zeitraum ist noch nicht abgelaufen.'] }))
    rendere()
    await werteQuartal1Aus(user)
    expect(await screen.findByTestId('ust-nicht-verbuchbar')).toHaveTextContent('Der Zeitraum ist noch nicht abgelaufen.')
    expect(screen.queryByRole('button', { name: 'Voranmeldung verbuchen' })).not.toBeInTheDocument()
  })

  it('Dialog zeigt Vorschau und Buchungssatz; ohne Bestätigung kein Senden; mit Bestätigung wird der Hash gesendet', async () => {
    const user = userEvent.setup()
    api.verbuchen.mockResolvedValue(va())
    rendere()
    await werteQuartal1Aus(user)
    await user.click(await screen.findByRole('button', { name: 'Voranmeldung verbuchen' }))

    const dialog = await screen.findByRole('dialog', { name: 'Voranmeldung verbuchen' })
    expect(within(dialog).getByText(VERBUCHEN_BUCHUNGSSATZ)).toBeInTheDocument()
    expect(within(dialog).getByText(/Danach ist der Zeitraum für steuerrelevante Buchungen gesperrt/)).toBeInTheDocument()
    expect(await within(dialog).findByTestId('ust-vorschau-ust')).toHaveTextContent('1.900,00')
    expect(within(dialog).getByTestId('ust-vorschau-vorsteuer')).toHaveTextContent('0,00')
    expect(within(dialog).getByTestId('ust-vorschau-zahllast')).toHaveTextContent('1.900,00')

    const senden = within(dialog).getByRole('button', { name: 'Verbindlich verbuchen' })
    await waitFor(() => expect(senden).toBeDisabled())
    await user.click(within(dialog).getByLabelText('Ich habe die Vorschau geprüft'))
    expect(senden).toBeEnabled()
    await user.click(senden)

    await waitFor(() => expect(api.verbuchen).toHaveBeenCalledWith({
      objekt: 'o1', von: '2027-01-01', bis: '2027-03-31', vorschau_hash: 'hash-1',
    }))
    expect(await screen.findByText(new RegExp(SPERR_HINWEIS))).toBeInTheDocument()
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })

  it('409 „Vorschau veraltet“: Vorschau wird neu geladen, Nutzer informiert, Bestätigung zurückgesetzt, nicht erneut gesendet', async () => {
    const user = userEvent.setup()
    api.verbuchen.mockRejectedValue(axiosFehler(409, 'Die Vorschau ist veraltet: die Buchungen des Zeitraums haben sich geändert.'))
    rendere()
    await werteQuartal1Aus(user)
    await user.click(await screen.findByRole('button', { name: 'Voranmeldung verbuchen' }))
    const dialog = await screen.findByRole('dialog', { name: 'Voranmeldung verbuchen' })
    await within(dialog).findByTestId('ust-vorschau')

    const vorschauAufrufe = api.vorschau.mock.calls.length
    api.vorschau.mockResolvedValue(vorschau({ vorschau_hash: 'hash-2', ust_betrag: '2100.00', zahllast: '2100.00' }))
    await user.click(within(dialog).getByLabelText('Ich habe die Vorschau geprüft'))
    await user.click(within(dialog).getByRole('button', { name: 'Verbindlich verbuchen' }))

    expect(await within(dialog).findByTestId('ust-verbuchen-info')).toHaveTextContent(VORSCHAU_VERALTET_TEXT)
    await waitFor(() => expect(api.vorschau.mock.calls.length).toBeGreaterThan(vorschauAufrufe))
    await waitFor(() => expect(within(dialog).getByTestId('ust-vorschau-ust')).toHaveTextContent('2.100,00'))
    expect(api.verbuchen).toHaveBeenCalledTimes(1)
    expect(within(dialog).getByLabelText('Ich habe die Vorschau geprüft')).not.toBeChecked()
    expect(within(dialog).getByRole('button', { name: 'Verbindlich verbuchen' })).toBeDisabled()

    // Erst nach erneuter Bestätigung geht der NEUE Hash raus.
    api.verbuchen.mockResolvedValue(va())
    await user.click(within(dialog).getByLabelText('Ich habe die Vorschau geprüft'))
    await user.click(within(dialog).getByRole('button', { name: 'Verbindlich verbuchen' }))
    await waitFor(() => expect(api.verbuchen).toHaveBeenLastCalledWith({
      objekt: 'o1', von: '2027-01-01', bis: '2027-03-31', vorschau_hash: 'hash-2',
    }))
  })

  it('andere Fehler (400) werden als Fehlertext gezeigt', async () => {
    const user = userEvent.setup()
    api.verbuchen.mockRejectedValue(axiosFehler(400, 'Wirtschaftsjahr 2027 ist abgeschlossen.'))
    rendere()
    await werteQuartal1Aus(user)
    await user.click(await screen.findByRole('button', { name: 'Voranmeldung verbuchen' }))
    const dialog = await screen.findByRole('dialog')
    await within(dialog).findByTestId('ust-vorschau')
    await user.click(within(dialog).getByLabelText('Ich habe die Vorschau geprüft'))
    await user.click(within(dialog).getByRole('button', { name: 'Verbindlich verbuchen' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Wirtschaftsjahr 2027 ist abgeschlossen.')
  })

  it('Checkbox „als Berichtigung“ erscheint nur bei ersetzbarer stornierter Voranmeldung und sendet berichtigung: true', async () => {
    const user = userEvent.setup()
    api.liste.mockResolvedValue([va({ id: 'alt', status: 'storniert', offener_betrag: '0.00', storno_grund: 'Fehler' })])
    api.verbuchen.mockResolvedValue(va({ berichtigung: true }))
    rendere()
    await werteQuartal1Aus(user)
    await user.click(await screen.findByRole('button', { name: 'Voranmeldung verbuchen' }))
    const dialog = await screen.findByRole('dialog')
    await within(dialog).findByTestId('ust-vorschau')
    await user.click(within(dialog).getByLabelText(/Als berichtigte Anmeldung/))
    await user.click(within(dialog).getByLabelText('Ich habe die Vorschau geprüft'))
    await user.click(within(dialog).getByRole('button', { name: 'Verbindlich verbuchen' }))
    await waitFor(() => expect(api.verbuchen).toHaveBeenCalledWith({
      objekt: 'o1', von: '2027-01-01', bis: '2027-03-31', vorschau_hash: 'hash-1', berichtigung: true,
    }))
  })
})

describe('UStVoranmeldung — Liste, Storno, Berichtigung, Zahlungen', () => {
  it('zeigt verbuchte und stornierte Voranmeldungen mit Zahllast, offenem Betrag, Badge, Storno-Grund, Sperr-Hinweis', async () => {
    api.liste.mockResolvedValue([
      va(),
      va({ id: 'va0', status: 'storniert', berichtigung: false, storno_grund: 'Falsche Miete', storniert_am: '2027-04-05T08:00:00Z', storniert_von_name: 'Chef', offener_betrag: '0.00', zeitraum_von: '2026-10-01', zeitraum_bis: '2026-12-31' }),
      va({ id: 'va2', berichtigung: true, ersetzt_id: 'va0', zeitraum_von: '2026-07-01', zeitraum_bis: '2026-09-30', zahllast: '-80.00', offener_betrag: '-80.00' }),
    ])
    zApi.liste.mockResolvedValue([zahlung()])
    rendere()

    const karten = await screen.findAllByTestId('ust-va')
    expect(karten).toHaveLength(3)
    expect(within(karten[0]).getByText('1. Quartal 2027')).toBeInTheDocument()
    expect(within(karten[0]).getByTestId('ust-va-zahllast')).toHaveTextContent('1.900,00')
    expect(within(karten[0]).getByTestId('ust-va-offen')).toHaveTextContent('noch zu zahlen')
    expect(within(karten[0]).getByTestId('ust-sperr-hinweis')).toHaveTextContent(SPERR_HINWEIS)
    // Zahlung zum Zeitraum
    expect(within(karten[0]).getByText('Zahlung ans Finanzamt')).toBeInTheDocument()
    expect(within(karten[0]).getByText('500,00 €')).toBeInTheDocument()

    expect(within(karten[1]).getByTestId('ust-storno-grund')).toHaveTextContent('Falsche Miete')
    expect(within(karten[1]).queryByRole('button', { name: 'Stornieren' })).not.toBeInTheDocument()

    expect(within(karten[2]).getByTestId('ust-berichtigung-badge')).toBeInTheDocument()
    expect(within(karten[2]).getByTestId('ust-va-zahllast')).toHaveTextContent('80,00')
    expect(within(karten[2]).getByText('Erstattung:')).toBeInTheDocument()
    expect(within(karten[2]).getByTestId('ust-va-offen')).toHaveTextContent('Erstattung offen')
  })

  it('Details zeigen den Snapshot der Kennzahlen', async () => {
    const user = userEvent.setup()
    api.liste.mockResolvedValue([va()])
    rendere()
    const karte = await screen.findByTestId('ust-va')
    await user.click(within(karte).getByRole('button', { name: 'Details' }))
    const details = within(karte).getByTestId('ust-va-details')
    expect(within(details).getByRole('table', { name: 'Kennzahlen' })).toBeInTheDocument()
    expect(within(details).getByText('Lieferungen und sonstige Leistungen zu 19 %')).toBeInTheDocument()
  })

  it('Storno verlangt einen Grund, sendet ihn und zeigt Hinweise zu aktiven Finanzamt-Zahlungen', async () => {
    const user = userEvent.setup()
    api.liste.mockResolvedValue([va()])
    api.stornieren.mockResolvedValue({ ...va({ status: 'storniert' }), hinweise: ['Zu diesem Zeitraum bestehen 1 aktive Zahlung(en).'] })
    rendere()
    const karte = await screen.findByTestId('ust-va')
    await user.click(within(karte).getByRole('button', { name: 'Stornieren' }))

    const dialog = await screen.findByRole('dialog', { name: 'Voranmeldung stornieren' })
    const knopf = within(dialog).getByRole('button', { name: 'Voranmeldung stornieren' })
    expect(knopf).toBeDisabled()
    await user.type(within(dialog).getByLabelText(/Begründung/), '   ')
    expect(knopf).toBeDisabled()
    await user.type(within(dialog).getByLabelText(/Begründung/), 'Miete falsch gebucht')
    expect(knopf).toBeEnabled()
    await user.click(knopf)

    await waitFor(() => expect(api.stornieren).toHaveBeenCalledWith('va1', 'Miete falsch gebucht'))
    const hinweise = await screen.findByTestId('ust-storno-hinweise')
    expect(hinweise).toHaveTextContent('Zu diesem Zeitraum bestehen 1 aktive Zahlung(en).')
  })

  it('Storno ohne Hinweise schließt den Dialog; 409 (schon storniert) zeigt den Fehler', async () => {
    const user = userEvent.setup()
    api.liste.mockResolvedValue([va()])
    api.stornieren.mockRejectedValueOnce(axiosFehler(409, 'Die Voranmeldung ist bereits storniert.'))
    api.stornieren.mockResolvedValueOnce(va({ status: 'storniert' }))
    rendere()
    const karte = await screen.findByTestId('ust-va')
    await user.click(within(karte).getByRole('button', { name: 'Stornieren' }))
    const dialog = await screen.findByRole('dialog')
    await user.type(within(dialog).getByLabelText(/Begründung/), 'Grund')
    await user.click(within(dialog).getByRole('button', { name: 'Voranmeldung stornieren' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Die Voranmeldung ist bereits storniert.')
    await user.click(within(dialog).getByRole('button', { name: 'Voranmeldung stornieren' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })

  it('Berichtigen: erklärt den Alternativweg, verlangt Grund und Bestätigung und sendet Grund + aktuellen Hash', async () => {
    const user = userEvent.setup()
    api.liste.mockResolvedValue([va()])
    api.vorschau.mockResolvedValue(vorschau({
      verbuchbar: false, hindernisse: ['Für diesen Zeitraum ist bereits eine Voranmeldung verbucht — zuerst diese Voranmeldung stornieren.'],
    }))
    api.berichtigen.mockResolvedValue(va({ id: 'va-neu', berichtigung: true }))
    rendere()
    const karte = await screen.findByTestId('ust-va')
    await user.click(within(karte).getByRole('button', { name: 'Berichtigen' }))

    const dialog = await screen.findByRole('dialog', { name: 'Voranmeldung berichtigen' })
    expect(within(dialog).getByTestId('ust-berichtigen-alternative')).toHaveTextContent(BERICHTIGEN_ALTERNATIVE)
    expect(api.vorschau).toHaveBeenCalledWith({ objekt: 'o1', von: '2027-01-01', bis: '2027-03-31' })
    await within(dialog).findByTestId('ust-vorschau')
    const knopf = within(dialog).getByRole('button', { name: 'Berichtigen' })
    expect(knopf).toBeDisabled()

    await user.type(within(dialog).getByLabelText(/Begründung/), 'Nachbuchung Februar')
    expect(knopf).toBeDisabled()
    await user.click(within(dialog).getByLabelText('Ich habe die Vorschau geprüft'))
    expect(knopf).toBeEnabled()
    await user.click(knopf)
    await waitFor(() => expect(api.berichtigen).toHaveBeenCalledWith('va1', 'Nachbuchung Februar', 'hash-1'))
  })

  it('Berichtigen mit 409 lädt die Vorschau neu und sendet nicht blind erneut', async () => {
    const user = userEvent.setup()
    api.liste.mockResolvedValue([va()])
    api.berichtigen.mockRejectedValue(axiosFehler(409, 'Die Vorschau ist veraltet: bitte neu laden.'))
    rendere()
    const karte = await screen.findByTestId('ust-va')
    await user.click(within(karte).getByRole('button', { name: 'Berichtigen' }))
    const dialog = await screen.findByRole('dialog')
    await within(dialog).findByTestId('ust-vorschau')
    const vorher = api.vorschau.mock.calls.length
    await user.type(within(dialog).getByLabelText(/Begründung/), 'Grund')
    await user.click(within(dialog).getByLabelText('Ich habe die Vorschau geprüft'))
    await user.click(within(dialog).getByRole('button', { name: 'Berichtigen' }))
    expect(await within(dialog).findByTestId('ust-berichtigen-info')).toHaveTextContent(VORSCHAU_VERALTET_TEXT)
    await waitFor(() => expect(api.vorschau.mock.calls.length).toBeGreaterThan(vorher))
    expect(api.berichtigen).toHaveBeenCalledTimes(1)
    expect(within(dialog).getByLabelText('Ich habe die Vorschau geprüft')).not.toBeChecked()
  })

  it('Zahlung stornieren verlangt einen Grund', async () => {
    const user = userEvent.setup()
    api.liste.mockResolvedValue([va()])
    zApi.liste.mockResolvedValue([zahlung()])
    zApi.stornieren.mockResolvedValue(zahlung({ status: 'storniert' }))
    rendere()
    const karte = await screen.findByTestId('ust-va')
    await user.click(await within(karte).findByRole('button', { name: 'Zahlung stornieren' }))

    const dialog = await screen.findByRole('dialog', { name: 'Finanzamt-Zahlung stornieren' })
    const knopf = within(dialog).getByRole('button', { name: 'Zahlung stornieren' })
    expect(knopf).toBeDisabled()
    await user.type(within(dialog).getByLabelText(/Begründung/), 'Falscher Umsatz gewählt')
    await user.click(knopf)
    await waitFor(() => expect(zApi.stornieren).toHaveBeenCalledWith('z1', 'Falscher Umsatz gewählt'))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })

  it('Zahlungen zu einem Zeitraum ohne verbuchte Voranmeldung bleiben stornierbar', async () => {
    api.liste.mockResolvedValue([va({ status: 'storniert', offener_betrag: '0.00', storno_grund: 'x' })])
    zApi.liste.mockResolvedValue([zahlung()])
    rendere()
    const box = await screen.findByTestId('ust-zahlungen-ohne-va')
    expect(within(box).getByRole('button', { name: 'Zahlung stornieren' })).toBeInTheDocument()
  })
})
