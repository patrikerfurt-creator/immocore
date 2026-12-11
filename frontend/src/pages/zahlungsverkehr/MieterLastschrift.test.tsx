import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, within, fireEvent, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { AxiosError } from 'axios'
import { MieterLastschrift, MIETER_LASTSCHRIFT_BESTAETIGUNG, MIETER_LASTSCHRIFT_HINWEIS } from './MieterLastschrift'
import { mietLastschriftApi } from '../../api/mietLastschrift'
import type {
  MietLastschriftKandidaten, MietLastschriftLauf, MietLastschriftPosition, MietLastschriftAusschluss,
} from '../../api/mietLastschrift'
import { useObjektStore } from '../../stores/objekt'

vi.mock('../../api/mietLastschrift', () => ({
  mietLastschriftApi: {
    kandidaten: vi.fn(), laeufe: vi.fn(), lauf: vi.fn(), erstellen: vi.fn(), xmlDownload: vi.fn(), ruecklastschrift: vi.fn(),
  },
}))

const api = vi.mocked(mietLastschriftApi)

const POS: MietLastschriftPosition = {
  mietvertrag_id: 'mv1', vertragsnummer: 'MV-1', einheit_nr: '1', personenkonto_id: 'pk1',
  sollstellung_ids: ['s1'], opos_nrn: ['OPOS-M-0001'], betrag: '690.00', end_to_end_id: 'OPOS-M-0001',
  schuldner_name: 'Max Mieter', schuldner_iban: 'DE89370400440532013000', schuldner_bic: 'NOTPROVIDED',
  mandatsreferenz: 'REF-1', mandat_datum: '2026-01-01', verwendungszweck: 'Miete 11/2026 MV-1',
  faelligkeitsdatum: '2026-12-15', seq_typ: 'RCUR',
}
const OHNE: MietLastschriftAusschluss = {
  mietvertrag_id: 'mv2', vertragsnummer: 'MV-2', mieter: 'Gerda Gewerbe', einheit: '2',
  sollstellung_ids: ['s2'], betrag: '1190.00', grund_typ: 'kein_mandat', grund: 'Kein aktives SEPA-Mandat',
}
const AUSG: MietLastschriftAusschluss = {
  mietvertrag_id: 'mv3', vertragsnummer: 'MV-3', mieter: 'Frieda Frist', einheit: '3',
  sollstellung_ids: ['s3'], betrag: '500.00', grund_typ: 'mandat_typ_frst',
  grund: 'FRST-Mandat — Erstlastschrift wird nicht unterstützt, manuelle Lastschrift nötig',
}
const POS_FRST: MietLastschriftPosition = {
  ...POS, mietvertrag_id: 'mv4', vertragsnummer: 'MV-4', schuldner_name: 'Erika Erst', mandatsreferenz: 'REF-4',
  end_to_end_id: 'OPOS-M-0004', seq_typ: 'FRST',
}
const AUSG_VERFALLEN: MietLastschriftAusschluss = {
  mietvertrag_id: 'mv5', vertragsnummer: 'MV-5', mieter: 'Veit Verfallen', einheit: '5',
  sollstellung_ids: ['s5'], betrag: '300.00', grund_typ: 'mandat_verfallen',
  grund: 'Mandat verfallen — letzter Einzug mehr als 36 Monate her, neues Mandat nötig',
}
const KAND: MietLastschriftKandidaten = {
  objekt_id: 'o1', einzugsdatum: '2026-12-15', positionen: [POS], ohne_mandat: [OHNE], ausgeschlossen: [AUSG],
  hinweise: ['Am Objekt ist keine Gläubiger-ID hinterlegt.'], anzahl_positionen: 1,
  summe: '690.00', summe_ohne_mandat: '1190.00', summe_ausgeschlossen: '500.00',
}
const LAUF: MietLastschriftLauf = {
  id: 'l1', objekt_id: 'o1', objekt_bezeichnung: 'Haus', quelle: 'miete', bezeichnung: 'Miete 12/2026',
  faelligkeitsdatum: '2026-12-15', status: 'erstellt', anzahl_positionen: 1, gesamt_summe: '690.00',
  positionen: [{ ...POS, zahlung_id: 'z1', buchung_id: 'b1', belegnr: 'BU-0042' }],
  ohne_mandat: [OHNE], ausgeschlossen: [AUSG], buchungen_erstellt: true, buchungen_datum: '2026-12-15',
  erstellt_am: '2026-12-10T10:00:00Z', erstellt_von_name: 'Anna Admin',
}

function axiosFehler(data: unknown) {
  const e = new AxiosError('Request failed with status code 400')
  e.response = { status: 400, data, statusText: '', headers: {}, config: {} as never }
  return e
}

function rendere() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const invalidate = vi.spyOn(qc, 'invalidateQueries')
  const ui = render(<QueryClientProvider client={qc}><MieterLastschrift /></QueryClientProvider>)
  return { ...ui, invalidate }
}

function heuteIso() {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

beforeEach(() => {
  vi.clearAllMocks()
  useObjektStore.setState({ selectedId: 'o1', selectedName: 'Haus', selectedNummer: 'H1', selectedTyp: 'ZH' })
  api.kandidaten.mockResolvedValue(KAND)
  api.laeufe.mockResolvedValue([LAUF])
  api.erstellen.mockResolvedValue({
    lauf: LAUF, ergebnis: { anzahl_positionen: 1, summe: '690.00', ohne_mandat: [OHNE], ausgeschlossen: [AUSG] },
  })
})

afterEach(() => {
  vi.restoreAllMocks()
})

describe('MieterLastschrift — Seite', () => {
  it('Hinweis-Banner und Einzugsdatum-Default heute; Läufe werden objektbezogen geladen', async () => {
    rendere()
    expect(screen.getByText(MIETER_LASTSCHRIFT_HINWEIS)).toBeInTheDocument()
    expect(MIETER_LASTSCHRIFT_HINWEIS).toContain('camt.054')
    expect(MIETER_LASTSCHRIFT_HINWEIS).not.toMatch(/Vorabank|FRST/)
    expect(screen.getByLabelText('Einzugsdatum')).toHaveValue(heuteIso())
    await waitFor(() => expect(api.laeufe).toHaveBeenCalledWith({ objekt: 'o1' }))
    expect(api.kandidaten).not.toHaveBeenCalled()
  })

  it('Nicht-Mietobjekt (WEG): Hinweis statt Seite, keine Aufrufe', () => {
    useObjektStore.setState({ selectedTyp: 'WEG' })
    rendere()
    expect(screen.getByText(/nur für Zinshaus- \(ZH\) und SEV-Objekte/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Kandidaten laden' })).not.toBeInTheDocument()
    expect(api.laeufe).not.toHaveBeenCalled()
  })

  it('ohne Objekt: Auswahl-Hinweis', () => {
    useObjektStore.setState({ selectedId: null, selectedTyp: null })
    rendere()
    expect(screen.getByText(/Bitte zuerst ein Objekt/)).toBeInTheDocument()
  })
})

describe('MieterLastschrift — Kandidaten', () => {
  async function ladeKandidaten() {
    const user = userEvent.setup()
    const r = rendere()
    fireEvent.change(screen.getByLabelText('Einzugsdatum'), { target: { value: '2026-12-15' } })
    await user.click(screen.getByRole('button', { name: 'Kandidaten laden' }))
    await screen.findByRole('table', { name: 'Einziehbare Positionen' })
    return { user, ...r }
  }

  it('lädt mit objekt+einzugsdatum und zeigt Positionen, Summen, Abschnitte mit Grund und Hinweise', async () => {
    await ladeKandidaten()
    expect(api.kandidaten).toHaveBeenCalledWith({ objekt: 'o1', einzugsdatum: '2026-12-15' })

    const tab = screen.getByRole('table', { name: 'Einziehbare Positionen' })
    for (const name of ['Mieter', 'Vertragsnr.', 'Betrag (offener Rest)', 'Verwendungszweck', 'E2E-ID', 'Mandatsreferenz', 'Sequenz']) {
      expect(within(tab).getByRole('columnheader', { name })).toBeInTheDocument()
    }
    expect(within(tab).getByText('Max Mieter')).toBeInTheDocument()
    expect(within(tab).getByText('MV-1')).toBeInTheDocument()
    expect(within(tab).getByText('Miete 11/2026 MV-1')).toBeInTheDocument()
    expect(within(tab).getByText('OPOS-M-0001')).toBeInTheDocument()
    expect(within(tab).getByText('REF-1')).toBeInTheDocument()
    expect(tab).toHaveTextContent(/690,00/)
    expect(screen.getByRole('heading', { name: /Summe 690,00/ })).toBeInTheDocument()

    const ohne = screen.getByRole('table', { name: 'Ohne Mandat' })
    expect(within(ohne).getByText('Gerda Gewerbe')).toBeInTheDocument()
    expect(within(ohne).getByText('Kein aktives SEPA-Mandat')).toBeInTheDocument()
    const ausg = screen.getByRole('table', { name: 'Ausgeschlossen' })
    expect(within(ausg).getByText('Frieda Frist')).toBeInTheDocument()
    expect(within(ausg).getByText(/FRST-Mandat/)).toBeInTheDocument()

    expect(screen.getByRole('status', { name: 'Hinweise' })).toHaveTextContent('Am Objekt ist keine Gläubiger-ID hinterlegt.')
  })

  it('zeigt je Position die Sequenz: Erstlastschrift (FRST) / Folgelastschrift (RCUR)', async () => {
    api.kandidaten.mockResolvedValue({ ...KAND, positionen: [POS, POS_FRST], anzahl_positionen: 2, summe: '1380.00' })
    const user = userEvent.setup()
    rendere()
    await user.click(screen.getByRole('button', { name: 'Kandidaten laden' }))
    const tab = await screen.findByRole('table', { name: 'Einziehbare Positionen' })
    const rcur = within(within(tab).getByText('Max Mieter').closest('tr') as HTMLElement)
    const frst = within(within(tab).getByText('Erika Erst').closest('tr') as HTMLElement)
    expect(rcur.getByText('Folgelastschrift (RCUR)')).toBeInTheDocument()
    expect(rcur.queryByText('Erstlastschrift (FRST)')).not.toBeInTheDocument()
    expect(frst.getByText('Erstlastschrift (FRST)')).toBeInTheDocument()
  })

  it('Ausschlussgrund mandat_verfallen wird mit dem Backend-Text angezeigt', async () => {
    api.kandidaten.mockResolvedValue({ ...KAND, ausgeschlossen: [AUSG_VERFALLEN] })
    const user = userEvent.setup()
    rendere()
    await user.click(screen.getByRole('button', { name: 'Kandidaten laden' }))
    const ausg = await screen.findByRole('table', { name: 'Ausgeschlossen' })
    expect(within(ausg).getByText('Veit Verfallen')).toBeInTheDocument()
    expect(within(ausg).getByText('Mandat verfallen — letzter Einzug mehr als 36 Monate her, neues Mandat nötig')).toBeInTheDocument()
  })

  it('Kandidaten-Fehler wird mehrzeilig angezeigt', async () => {
    api.kandidaten.mockRejectedValue(axiosFehler({ error: 'Zeile eins\nZeile zwei' }))
    const user = userEvent.setup()
    rendere()
    await user.click(screen.getByRole('button', { name: 'Kandidaten laden' }))
    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toBe('Zeile eins\nZeile zwei')
    expect(alert.className).toContain('whitespace-pre-line')
  })

  it('ohne einziehbare Positionen ist "erstellen" gesperrt', async () => {
    api.kandidaten.mockResolvedValue({ ...KAND, positionen: [], anzahl_positionen: 0, summe: '0.00' })
    const user = userEvent.setup()
    rendere()
    await user.click(screen.getByRole('button', { name: 'Kandidaten laden' }))
    await screen.findByRole('table', { name: 'Einziehbare Positionen' })
    expect(screen.getByRole('button', { name: 'Lastschriftlauf erstellen und verbuchen' })).toBeDisabled()
  })
})

describe('MieterLastschrift — Erstellen und Verbuchen', () => {
  async function bisBestaetigung() {
    const user = userEvent.setup()
    const r = rendere()
    fireEvent.change(screen.getByLabelText('Einzugsdatum'), { target: { value: '2026-12-15' } })
    await user.click(screen.getByRole('button', { name: 'Kandidaten laden' }))
    await user.click(await screen.findByRole('button', { name: 'Lastschriftlauf erstellen und verbuchen' }))
    const dialog = await screen.findByRole('dialog')
    return { user, dialog, ...r }
  }

  it('Bestätigungsdialog nennt die sofortige Verbuchung; ohne Bestätigung wird nichts erstellt', async () => {
    const { user, dialog } = await bisBestaetigung()
    expect(within(dialog).getByText(MIETER_LASTSCHRIFT_BESTAETIGUNG)).toBeInTheDocument()
    expect(MIETER_LASTSCHRIFT_BESTAETIGUNG).toContain('13650')
    expect(MIETER_LASTSCHRIFT_BESTAETIGUNG).toContain('sofort')
    expect(api.erstellen).not.toHaveBeenCalled()
    await user.click(within(dialog).getByRole('button', { name: 'Abbrechen' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(api.erstellen).not.toHaveBeenCalled()
  })

  it('nach Bestätigung: erstellen, Ergebnisanzeige, XML-Download, Invalidierung', async () => {
    const blob = new Blob(['<xml/>'])
    api.xmlDownload.mockResolvedValue(blob)
    const createUrl = vi.fn(() => 'blob:x')
    const revokeUrl = vi.fn()
    Object.assign(URL, { createObjectURL: createUrl, revokeObjectURL: revokeUrl })
    const klick = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})

    const { user, dialog, invalidate } = await bisBestaetigung()
    await user.click(within(dialog).getByRole('button', { name: 'Jetzt erstellen und verbuchen' }))
    await waitFor(() => expect(api.erstellen).toHaveBeenCalledWith({ objekt: 'o1', einzugsdatum: '2026-12-15' }))

    const ergebnis = await screen.findByRole('region', { name: 'Ergebnis' })
    expect(ergebnis).toHaveTextContent(/erstellt und verbucht: 1 Position\(en\), Summe 690,00/)
    expect(ergebnis).toHaveTextContent('Ohne Mandat: 1')
    expect(ergebnis).toHaveTextContent('Ausgeschlossen: 1')
    for (const key of ['miet-lastschriftlaeufe', 'kontoauszug', 'personenkonten-saldo', 'miet-sollstellungen', 'miet-zahlungen', 'miet-offene-posten']) {
      expect(invalidate).toHaveBeenCalledWith({ queryKey: [key] })
    }
    // Kandidaten sind nach dem Verbuchen veraltet und verschwinden
    expect(screen.queryByRole('table', { name: 'Einziehbare Positionen' })).not.toBeInTheDocument()

    await user.click(within(ergebnis).getByRole('button', { name: 'XML herunterladen' }))
    await waitFor(() => expect(api.xmlDownload).toHaveBeenCalledWith('l1'))
    await waitFor(() => expect(klick).toHaveBeenCalledTimes(1))
    expect(createUrl).toHaveBeenCalledWith(blob)
    expect(revokeUrl).toHaveBeenCalledWith('blob:x')
  })

  it('Erstellen-Fehler: mehrzeilig, mit Ohne-Mandat-/Ausgeschlossen-Listen aus der Antwort', async () => {
    api.erstellen.mockRejectedValue(axiosFehler({
      error: 'Keine einziehbaren Positionen:\nMV-2: Kein aktives SEPA-Mandat',
      ohne_mandat: [OHNE], ausgeschlossen: [AUSG],
    }))
    const { user, dialog } = await bisBestaetigung()
    await user.click(within(dialog).getByRole('button', { name: 'Jetzt erstellen und verbuchen' }))
    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toBe('Keine einziehbaren Positionen:\nMV-2: Kein aktives SEPA-Mandat')
    expect(alert.className).toContain('whitespace-pre-line')
    expect(screen.queryByRole('region', { name: 'Ergebnis' })).not.toBeInTheDocument()
  })

  it('XML-Fehler wird angezeigt', async () => {
    api.xmlDownload.mockRejectedValue(axiosFehler({ error: 'Export nicht möglich\nLauf leer' }))
    const user = userEvent.setup()
    rendere()
    await user.click(await screen.findByRole('button', { name: 'XML herunterladen' }))
    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toBe('Export nicht möglich\nLauf leer')
  })
})

describe('MieterLastschrift — bisherige Läufe', () => {
  it('Liste mit Datum, Status, Anzahl, Summe, XML-Button; Details klappen Positionen und Ausgeschlossene auf', async () => {
    const user = userEvent.setup()
    api.xmlDownload.mockResolvedValue(new Blob(['x']))
    Object.assign(URL, { createObjectURL: vi.fn(() => 'blob:x'), revokeObjectURL: vi.fn() })
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    rendere()
    const tab = await screen.findByRole('table', { name: 'Lastschriftläufe' })
    const zeile = (await within(tab).findByText('15.12.2026')).closest('tr') as HTMLElement
    expect(zeile).toHaveTextContent('erstellt')
    expect(zeile).toHaveTextContent(/690,00/)
    expect(zeile).toHaveTextContent('Anna Admin')

    expect(screen.queryByRole('table', { name: 'Positionen 15.12.2026' })).not.toBeInTheDocument()
    await user.click(within(zeile).getByRole('button', { name: 'Details' }))
    const pos = await screen.findByRole('table', { name: 'Positionen 15.12.2026' })
    expect(within(pos).getByText('Max Mieter')).toBeInTheDocument()
    expect(within(pos).getByText('BU-0042')).toBeInTheDocument()
    expect(within(pos).getByRole('columnheader', { name: 'Belegnr.' })).toBeInTheDocument()
    expect(screen.getByRole('table', { name: 'Ohne Mandat' })).toBeInTheDocument()
    expect(within(screen.getByRole('table', { name: 'Ausgeschlossen' })).getByText('Frieda Frist')).toBeInTheDocument()

    await user.click(within(zeile).getByRole('button', { name: 'XML herunterladen' }))
    await waitFor(() => expect(api.xmlDownload).toHaveBeenCalledWith('l1'))
  })

  it('leere Liste: Hinweis', async () => {
    api.laeufe.mockResolvedValue([])
    rendere()
    expect(await screen.findByText('Noch keine Mieter-Lastschriftläufe')).toBeInTheDocument()
  })
})
