import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { BKStammdaten } from './BKStammdaten'
import { mietBkStammdatenApi } from '../../../api/mietBkStammdaten'
import { mietvertraegeApi } from '../../../api/mietvertraege'
import { objekteApi } from '../../../api/objekte'
import { buchhaltungApi } from '../../../api/buchhaltung'
import { wirtschaftsjahreApi } from '../../../api/wirtschaftsjahre'
import { hinweis, kostenartenListe, objektFelder, stammdaten, vertrag, vorbelegung, zuordnung } from './bkMieter.testdaten'

vi.mock('../../../api/mietBkStammdaten', () => ({
  mietBkStammdatenApi: {
    kostenarten: vi.fn(), stammdaten: vi.fn(), uebernehmeVorbelegung: vi.fn(), zuordnungAnlegen: vi.fn(), zuordnungAendern: vi.fn(),
    zuordnungLoeschen: vi.fn(), objektFelder: vi.fn(),
  },
}))
vi.mock('../../../api/mietvertraege', () => ({
  mietvertraegeApi: { list: vi.fn(), get: vi.fn(), update: vi.fn(), create: vi.fn(), warnungen: vi.fn() },
  mietvertragPersonenApi: { liste: vi.fn().mockResolvedValue([]), anlegen: vi.fn(), loeschen: vi.fn() },
}))
vi.mock('../../../api/objekte', () => ({ objekteApi: { get: vi.fn(), verteilerschluessel: vi.fn() } }))
vi.mock('../../../api/buchhaltung', () => ({ buchhaltungApi: { konten: vi.fn() } }))
vi.mock('../../../api/wirtschaftsjahre', () => ({ wirtschaftsjahreApi: { list: vi.fn() } }))
vi.mock('../../../api/personen', () => ({ personenApi: { list: vi.fn().mockResolvedValue([]) } }))
vi.mock('../../../api/mietKaution', () => ({ mietKautionApi: { liste: vi.fn().mockResolvedValue({ kautionen: [] }), detail: vi.fn(), vorbelegung: vi.fn().mockResolvedValue(null) } }))

const api = vi.mocked(mietBkStammdatenApi)
const vertraegeApi = vi.mocked(mietvertraegeApi)

function rendere() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}><MemoryRouter><BKStammdaten objektId="o1" /></MemoryRouter></QueryClientProvider>,
  )
}
const konto = (nr: string, o: Record<string, unknown> = {}) => ({
  id: `k${nr}`, wirtschaftsjahr: 'wj1', wirtschaftsjahr_jahr: 2026, kontonummer: nr, kontoname: `Konto ${nr}`, abrechnungsart: null,
  direktes_buchen: true, verteilerschluessel: null, kontoart: 'standard', arge_konto: false, arge_kostenart: null, aktiv: true, ...o,
})
const schluessel = (id: string, bezeichnung: string, vs_typ: string | null, aktiv = true) => ({ id, bezeichnung, vs_typ, aktiv, objekt: 'o1' })

beforeEach(() => {
  vi.clearAllMocks()
  api.stammdaten.mockResolvedValue(stammdaten({ zuordnungen: [zuordnung()] }))
  api.kostenarten.mockResolvedValue(kostenartenListe())
  vertraegeApi.list.mockResolvedValue([])
  vi.mocked(objekteApi.get).mockResolvedValue({ id: 'o1', umsatzsteuer_pflichtig: false, einheiten: [{ id: 'e1', einheit_typ: 'Wohnung' }] } as never)
  vi.mocked(objekteApi.verteilerschluessel).mockResolvedValue([
    schluessel('vsF', 'Wohnfläche', 'flaeche'), schluessel('vsM', 'MEA-Schlüssel', 'mea'), schluessel('vsD', 'Direkt', 'direkt'),
    schluessel('vsX', 'Alt-Fläche', 'flaeche', false),
  ] as never)
  vi.mocked(wirtschaftsjahreApi.list).mockResolvedValue([{ id: 'wj1', jahr: 2026, status: 'offen', beginn_monat: 1 }] as never)
  vi.mocked(buchhaltungApi.konten).mockResolvedValue([
    konto('50100'), konto('50200'), konto('55100'), konto('50999', { kontoart: 'summierung' }), konto('50300', { aktiv: false }), konto('60000'),
  ] as never)
})

describe('BKStammdaten: Hindernisse, Zuordnungen', () => {
  it('zeigt Hindernisse (nur schwere = hindernis rot), Warnungen getrennt, ohne Link zur eigenen Seite', async () => {
    api.stammdaten.mockResolvedValue(stammdaten({
      hindernisse: [
        hinweis('konto_ohne_zuordnung', 'hindernis', { konto: '50400' }),
        hinweis('arge_konto_ohne_extern', 'warnung', { meldung: 'Doppelumlage droht' }),
      ],
    }))
    rendere()
    const h = await screen.findByTestId('bk-hindernisse')
    expect(h).toHaveTextContent('Meldung zu konto_ohne_zuordnung')
    expect(h).toHaveTextContent('Konto 50400')
    expect(h).not.toHaveTextContent('Doppelumlage')
    expect(screen.getByTestId('bk-warnungen')).toHaveTextContent('Doppelumlage droht')
    expect(screen.getByTestId('bk-hinweise-kopf')).toHaveTextContent('1 Hindernis, 1 Warnung')
    expect(within(h).queryByRole('link', { name: 'Zu den Stammdaten' })).not.toBeInTheDocument()
  })

  it('zeigt die Zuordnungstabelle mit Warnungen', async () => {
    api.stammdaten.mockResolvedValue(stammdaten({
      zuordnungen: [zuordnung({ warnungen: ['Gefahr der Doppelumlage.'], kontonummer: '50300', kostenart_bezeichnung: 'Heizung', schluessel_art: 'extern', verteilerschluessel_bezeichnung: null })],
    }))
    rendere()
    const z = await screen.findByTestId('bk-zuordnung-zeile')
    expect(z).toHaveTextContent('50300')
    expect(z).toHaveTextContent('Heizung')
    expect(z).toHaveTextContent('Extern (Messdienst)')
    expect(within(z).getByTestId('bk-zuordnung-warnungen')).toHaveTextContent('Gefahr der Doppelumlage.')
    expect(screen.getByText(/neue Zuordnung mit späterem „gültig ab“/)).toBeInTheDocument()
  })

  it('Löschen: Bestätigung, API-Aufruf; Backend-400 bleibt im Dialog sichtbar', async () => {
    const user = userEvent.setup()
    api.zuordnungLoeschen.mockRejectedValueOnce({ response: { status: 400, data: { error: 'Zuordnung ist in einer Abrechnung verwendet.' } } })
    api.zuordnungLoeschen.mockResolvedValueOnce(undefined as never)
    rendere()
    await user.click(await screen.findByRole('button', { name: 'Löschen' }))
    const dlg = screen.getByRole('dialog', { name: 'Kostenzuordnung löschen' })
    await user.click(within(dlg).getByTestId('bk-bestaetigen'))
    expect(await within(dlg).findByRole('alert')).toHaveTextContent('in einer Abrechnung verwendet')
    expect(api.zuordnungLoeschen).toHaveBeenCalledWith('z1')
    await user.click(within(dlg).getByTestId('bk-bestaetigen'))
    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Kostenzuordnung löschen' })).not.toBeInTheDocument())
  })
})

describe('BKStammdaten: Vorbelegung', () => {
  it('Übernehmen ruft die API (mit gültig ab) und zeigt die Meldung mit übersprungenen Konten', async () => {
    const user = userEvent.setup()
    api.stammdaten.mockResolvedValue(stammdaten({
      vorbelegung: [vorbelegung(), vorbelegung({ kontonummer: '50300', kontoname: 'Müll', verteilerschluessel_id: null, verteilerschluessel_bezeichnung: null })],
    }))
    api.uebernehmeVorbelegung.mockResolvedValue({ angelegt: 2, kontonummern: ['50200', '50300'], uebersprungen: ['50100'] })
    rendere()
    const zeilen = await screen.findAllByTestId('bk-vorbelegung-zeile')
    expect(zeilen).toHaveLength(2)
    expect(within(zeilen[1]).getByTestId('bk-vorbelegung-ohne-schluessel')).toHaveTextContent('kein eindeutiger Flächenschlüssel, wird Hindernis')
    await user.type(screen.getByLabelText(/Gültig ab/), '2026-01-01')
    await user.click(screen.getByTestId('bk-vorbelegung-uebernehmen'))
    await waitFor(() => expect(api.uebernehmeVorbelegung).toHaveBeenCalledWith('o1', '2026-01-01'))
    expect(await screen.findByTestId('bk-vorbelegung-ergebnis')).toHaveTextContent('2 Zuordnung(en) angelegt; übersprungen (bereits zugeordnet): 50100')
    expect(screen.getByText(/Es wird nie überschrieben/)).toBeInTheDocument()
  })

  it('ohne Vorschläge keine Karte', async () => {
    rendere()
    await screen.findByTestId('bk-stammdaten')
    expect(screen.queryByTestId('bk-vorbelegung')).not.toBeInTheDocument()
  })

  it('ohne Datum wird kein gueltig_ab gesendet', async () => {
    const user = userEvent.setup()
    api.stammdaten.mockResolvedValue(stammdaten({ vorbelegung: [vorbelegung()] }))
    api.uebernehmeVorbelegung.mockResolvedValue({ angelegt: 1, kontonummern: ['50200'], uebersprungen: [] })
    rendere()
    await user.click(await screen.findByTestId('bk-vorbelegung-uebernehmen'))
    await waitFor(() => expect(api.uebernehmeVorbelegung).toHaveBeenCalledWith('o1', undefined))
    expect(await screen.findByTestId('bk-vorbelegung-ergebnis')).toHaveTextContent('1 Zuordnung(en) angelegt')
  })
})

describe('BKStammdaten: Objektfelder', () => {
  it('PATCH enthält nur die BK-Felder', async () => {
    const user = userEvent.setup()
    api.objektFelder.mockResolvedValue({})
    api.stammdaten.mockResolvedValue(stammdaten({ objekt: objektFelder({ objekt_typ: 'SEV', bk_kostenquelle_empfehlung: 'manuell' }) }))
    rendere()
    expect(await screen.findByTestId('bk-quelle-empfehlung')).toHaveTextContent('Empfehlung für diesen Objekttyp: manuell')
    await user.click(screen.getByRole('button', { name: 'Bearbeiten' }))
    await user.selectOptions(screen.getByLabelText('Kostenquelle'), 'manuell')
    const tage = screen.getByLabelText(/Fälligkeit der Nachzahlung/)
    await user.clear(tage)
    await user.type(tage, '45')
    const personen = screen.getByLabelText('Personen bei Leerstand')
    await user.clear(personen)
    await user.type(personen, '0')
    await user.click(screen.getByTestId('bk-objektfelder-speichern'))
    await waitFor(() => expect(api.objektFelder).toHaveBeenCalledTimes(1))
    expect(api.objektFelder).toHaveBeenCalledWith('o1', { bk_kostenquelle: 'manuell', bk_faelligkeit_tage: 45, bk_leerstand_personen: 0 })
  })

  it('Fälligkeit außerhalb 1 bis 120 sperrt Speichern', async () => {
    const user = userEvent.setup()
    rendere()
    await user.click(await screen.findByRole('button', { name: 'Bearbeiten' }))
    const tage = screen.getByLabelText(/Fälligkeit der Nachzahlung/)
    await user.clear(tage)
    await user.type(tage, '0')
    expect(screen.getByTestId('bk-objektfelder-speichern')).toBeDisabled()
    await user.clear(tage)
    await user.type(tage, '121')
    expect(screen.getByTestId('bk-objektfelder-speichern')).toBeDisabled()
    await user.clear(tage)
    await user.type(tage, '120')
    expect(screen.getByTestId('bk-objektfelder-speichern')).toBeEnabled()
  })

  it('weicht die Kostenquelle von der Empfehlung ab, steht der Hinweis da', async () => {
    api.stammdaten.mockResolvedValue(stammdaten({ objekt: objektFelder({ bk_kostenquelle: 'buchungen', bk_kostenquelle_empfehlung: 'manuell' }) }))
    rendere()
    expect(await screen.findByTestId('bk-quelle-empfehlung')).toHaveTextContent('weicht von der Empfehlung ab')
  })
})

describe('BKStammdaten: Zuordnungsdialog', () => {
  async function oeffne() {
    const user = userEvent.setup()
    rendere()
    await user.click(await screen.findByTestId('bk-zuordnung-neu'))
    const dlg = await screen.findByRole('dialog', { name: 'Neue Kostenzuordnung' })
    await waitFor(() => expect(within(dlg).getByRole('option', { name: '50100 Konto 50100' })).toBeInTheDocument())
    return { user, dlg }
  }

  it('Konten: nur 50000 bis 55999, aktiv, keine Summenkonten', async () => {
    const { dlg } = await oeffne()
    const optionen = within(within(dlg).getByLabelText('Konto *')).getAllByRole('option').map(o => o.textContent)
    expect(optionen).toEqual(['— Konto wählen —', '50100 Konto 50100', '50200 Konto 50200', '55100 Konto 55100'])
  })

  it('Verteilerschlüssel werden nach Typ zur Schlüsselart gefiltert (nur aktive); bei einheiten/extern entfällt das Feld', async () => {
    const { user, dlg } = await oeffne()
    const namen = () => within(within(dlg).getByLabelText(/Verteilerschlüssel/)).getAllByRole('option').map(o => o.textContent)
    expect(namen()).toEqual(['— Schlüssel wählen —', 'Wohnfläche'])
    await user.selectOptions(within(dlg).getByLabelText('Schlüsselart *'), 'mea')
    expect(namen()).toEqual(['— Schlüssel wählen —', 'MEA-Schlüssel'])
    await user.selectOptions(within(dlg).getByLabelText('Schlüsselart *'), 'direkt')
    expect(namen()).toEqual(['— Schlüssel wählen —', 'Direkt'])
    await user.selectOptions(within(dlg).getByLabelText('Schlüsselart *'), 'einheiten')
    expect(within(dlg).queryByLabelText(/Verteilerschlüssel/)).not.toBeInTheDocument()
    await user.selectOptions(within(dlg).getByLabelText('Schlüsselart *'), 'extern')
    expect(within(dlg).queryByLabelText(/Verteilerschlüssel/)).not.toBeInTheDocument()
  })

  it('Konto ab 55000: nur Gewerbe-Zusatzarten mit Hinweis', async () => {
    const { user, dlg } = await oeffne()
    await user.selectOptions(within(dlg).getByLabelText('Konto *'), '50100')
    expect(within(within(dlg).getByLabelText('Kostenart *')).getAllByRole('option')).toHaveLength(4)
    await user.selectOptions(within(dlg).getByLabelText('Konto *'), '55100')
    const arten = within(within(dlg).getByLabelText('Kostenart *')).getAllByRole('option').map(o => o.textContent)
    expect(arten).toEqual(['— Kostenart wählen —', 'Verwaltungskosten'])
    expect(within(dlg).getByTestId('bkz-hinweis-verwaltung')).toBeInTheDocument()
  })

  it('Speichern sendet die Zuordnung; Pflichtfelder halten den Button gesperrt', async () => {
    const { user, dlg } = await oeffne()
    api.zuordnungAnlegen.mockResolvedValue(zuordnung())
    const speichern = within(dlg).getByTestId('bk-zuordnung-speichern')
    expect(speichern).toBeDisabled()
    await user.selectOptions(within(dlg).getByLabelText('Konto *'), '50200')
    await user.selectOptions(within(dlg).getByLabelText('Kostenart *'), 'ka2')
    await user.selectOptions(within(dlg).getByLabelText(/Verteilerschlüssel/), 'vsF')
    await user.type(within(dlg).getByLabelText('Gültig ab *'), '2026-01-01')
    expect(speichern).toBeEnabled()
    await user.click(speichern)
    await waitFor(() => expect(api.zuordnungAnlegen).toHaveBeenCalledWith({
      objekt: 'o1', kontonummer: '50200', kostenart: 'ka2', schluessel_art: 'flaeche', verteilerschluessel: 'vsF', gueltig_ab: '2026-01-01',
      umlegen: true, bemerkung: '',
    }))
  })

  it('Feldfehler des Backends erscheinen am Feld', async () => {
    const { user, dlg } = await oeffne()
    api.zuordnungAnlegen.mockRejectedValue({ response: { status: 400, data: { kontonummer: ['Für dieses Konto gibt es ab diesem Datum bereits eine Zuordnung.'] } } })
    await user.selectOptions(within(dlg).getByLabelText('Konto *'), '50200')
    await user.selectOptions(within(dlg).getByLabelText('Kostenart *'), 'ka2')
    await user.selectOptions(within(dlg).getByLabelText(/Verteilerschlüssel/), 'vsF')
    await user.type(within(dlg).getByLabelText('Gültig ab *'), '2026-01-01')
    await user.click(within(dlg).getByTestId('bk-zuordnung-speichern'))
    expect(await within(dlg).findByTestId('bkz-fehler-konto')).toHaveTextContent('bereits eine Zuordnung')
  })
})

describe('BKStammdaten: Verträge und Art-Bestätigung', () => {
  it('Vertragsübersicht: bestätigt als Badge, unbestätigt mit Bestätigen-Buttons', async () => {
    vertraegeApi.list.mockResolvedValue([
      vertrag({ id: 'mv1', einheit_nr: '1', mietverhaeltnis_art: 'gewerbe', mietverhaeltnis_art_bestaetigt_am: '2027-01-02T10:00:00Z', bk_umlage_modell: 'abrechnung', bk_alle_betrkv: true, bk_kostenarten: ['ka9'] }),
      vertrag({ id: 'mv2', einheit_nr: '2', mieter_name: 'Erika Muster', vertragsnummer: 'MV-H1-0002' }),
    ])
    vertraegeApi.get.mockResolvedValue(vertrag({ id: 'mv2', mietverhaeltnis_art_vorschlag: 'wohnraum' }))
    rendere()
    const zeilen = await screen.findAllByTestId('bk-vertrag-zeile')
    expect(zeilen).toHaveLength(2)
    expect(zeilen[0]).toHaveTextContent('Gewerbe – bestätigt')
    expect(zeilen[0]).toHaveTextContent('alle BetrKV + 1 Zusatzart')
    expect(zeilen[0]).toHaveTextContent('Abrechnung')
    expect(zeilen[1]).toHaveTextContent('nicht bestätigt')
    expect(await within(zeilen[1]).findByText('Vorschlag aus dem Einheitentyp: Wohnraum')).toBeInTheDocument()
    expect(within(zeilen[1]).getByRole('button', { name: 'Wohnraum bestätigen' })).toHaveAttribute('aria-pressed', 'false')
    expect(vertraegeApi.update).not.toHaveBeenCalled()
  })

  it('Inline-Bestätigung der Art sendet nur { mietverhaeltnis_art } und erst nach Klick', async () => {
    const user = userEvent.setup()
    vertraegeApi.list.mockResolvedValue([vertrag({ id: 'mv2', mietverhaeltnis_art: 'wohnraum', mietverhaeltnis_art_bestaetigt_am: null })])
    vertraegeApi.get.mockResolvedValue(vertrag({ id: 'mv2', mietverhaeltnis_art: 'wohnraum', mietverhaeltnis_art_bestaetigt_am: null }))
    vertraegeApi.update.mockResolvedValue(vertrag({ id: 'mv2', mietverhaeltnis_art: 'gewerbe' }))
    rendere()
    await user.click(await screen.findByRole('button', { name: 'Gewerbe bestätigen' }))
    await waitFor(() => expect(vertraegeApi.update).toHaveBeenCalledTimes(1))
    expect(vertraegeApi.update).toHaveBeenCalledWith('mv2', { mietverhaeltnis_art: 'gewerbe' })
  })

  it('Hindernis „mietverhaeltnis_art_fehlt“ bietet die Inline-Bestätigung erst nach Klick auf „Art bestätigen“', async () => {
    const user = userEvent.setup()
    api.stammdaten.mockResolvedValue(stammdaten({ hindernisse: [hinweis('mietverhaeltnis_art_fehlt', 'hindernis', { mietvertrag_id: 'mv2' })] }))
    vertraegeApi.get.mockResolvedValue(vertrag({ id: 'mv2' }))
    rendere()
    await user.click(await screen.findByTestId('bk-hinweis-art'))
    expect(await screen.findByTestId('bk-art-bestaetigen')).toBeInTheDocument()
    expect(vertraegeApi.update).not.toHaveBeenCalled()
  })

  it('„Vertrag bearbeiten“ öffnet den Vertragsdialog mit dem Betriebskosten-Abschnitt', async () => {
    const user = userEvent.setup()
    const v = vertrag({ id: 'mv1', mietverhaeltnis_art: 'wohnraum', mietverhaeltnis_art_bestaetigt_am: '2027-01-02T10:00:00Z' })
    vertraegeApi.list.mockResolvedValue([v])
    rendere()
    await user.click(await screen.findByRole('button', { name: 'Vertrag bearbeiten' }))
    const dlg = await screen.findByRole('dialog', { name: 'Mietvertrag bearbeiten' })
    expect(within(dlg).getByTestId('bk-felder')).toBeInTheDocument()
    expect(within(dlg).getByTestId('personenzahl')).toBeInTheDocument()
  })

  it('Hindernis „personenzahl_fehlt“ öffnet den Vertragsdialog des Vertrags', async () => {
    const user = userEvent.setup()
    api.stammdaten.mockResolvedValue(stammdaten({ hindernisse: [hinweis('personenzahl_fehlt', 'hindernis', { mietvertrag_id: 'mv1' })] }))
    vertraegeApi.list.mockResolvedValue([vertrag({ id: 'mv1' })])
    rendere()
    await user.click(await screen.findByRole('button', { name: 'Vertrag öffnen' }))
    expect(await screen.findByRole('dialog', { name: 'Mietvertrag bearbeiten' })).toBeInTheDocument()
  })
})

describe('BKStammdaten: Vermieter-Steuerangaben fehlen (6d-1)', () => {
  const steuerpflichtig = () => vertrag({ umsatzsteuer_option: true, status: 'aktiv' })

  it('steuerpflichtiger Vertrag, am Objekt fehlen Angaben: Warnung mit Lücken und Link zum Objekt', async () => {
    vertraegeApi.list.mockResolvedValue([steuerpflichtig()])
    vi.mocked(objekteApi.get).mockResolvedValue({ id: 'o1', umsatzsteuer_pflichtig: true, einheiten: [], vermieter_name: 'Haus GmbH', vermieter_anschrift: '', vermieter_steuernummer: '', vermieter_ust_idnr: '' } as never)
    rendere()
    const w = await screen.findByTestId('bk-vermieter-warnung')
    expect(w).toHaveTextContent('Anschrift, Steuernummer oder USt-IdNr.')
    expect(w).not.toHaveTextContent('Name,')
    expect(w).toHaveTextContent('wird für steuerpflichtige BK-Abrechnungen benötigt')
    expect(screen.getByTestId('bk-vermieter-link')).toHaveAttribute('href', '/objekte/o1')
  })

  it('Angaben vollständig oder nur steuerfreie Verträge: keine Warnung', async () => {
    vertraegeApi.list.mockResolvedValue([steuerpflichtig()])
    vi.mocked(objekteApi.get).mockResolvedValue({ id: 'o1', umsatzsteuer_pflichtig: true, einheiten: [], vermieter_name: 'Haus GmbH', vermieter_anschrift: 'Weg 1', vermieter_steuernummer: '12/345', vermieter_ust_idnr: '' } as never)
    const { unmount } = rendere()
    await screen.findByTestId('bk-vertraege')
    await waitFor(() => expect(screen.getAllByTestId('bk-vertrag-zeile')).toHaveLength(1))
    expect(screen.queryByTestId('bk-vermieter-warnung')).not.toBeInTheDocument()
    unmount()
    vertraegeApi.list.mockResolvedValue([vertrag({ umsatzsteuer_option: false })])
    vi.mocked(objekteApi.get).mockResolvedValue({ id: 'o1', umsatzsteuer_pflichtig: false, einheiten: [] } as never)
    rendere()
    await waitFor(() => expect(screen.getAllByTestId('bk-vertrag-zeile')).toHaveLength(1))
    expect(screen.queryByTestId('bk-vermieter-warnung')).not.toBeInTheDocument()
  })

  it('beendete steuerpflichtige Verträge lösen keine Warnung aus', async () => {
    vertraegeApi.list.mockResolvedValue([vertrag({ umsatzsteuer_option: true, status: 'beendet' })])
    vi.mocked(objekteApi.get).mockResolvedValue({ id: 'o1', umsatzsteuer_pflichtig: true, einheiten: [] } as never)
    rendere()
    await waitFor(() => expect(screen.getAllByTestId('bk-vertrag-zeile')).toHaveLength(1))
    expect(screen.queryByTestId('bk-vermieter-warnung')).not.toBeInTheDocument()
  })
})
