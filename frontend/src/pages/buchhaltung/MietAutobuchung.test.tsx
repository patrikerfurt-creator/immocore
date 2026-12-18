import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, within, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { MietAutobuchung } from './MietAutobuchung'
import { mietAutobuchungApi } from '../../api/mietAutobuchung'
import { objekteApi } from '../../api/objekte'
import { buchhaltungApi } from '../../api/buchhaltung'
import { useObjektStore } from '../../stores/objekt'
import { ERLEDIGT_HINWEIS } from './mietAutobuchung'
import { apiFehlerMit, autoStatus, entscheid, lauf } from './mietAutobuchung.testdaten'
import { mieterKonto } from './mietKaution.testdaten'

vi.mock('../../api/mietAutobuchung', () => ({
  mietAutobuchungApi: {
    status: vi.fn(), entscheide: vi.fn(), zaehler: vi.fn(), laeufe: vi.fn(), geprueft: vi.fn(), geprueftSammel: vi.fn(),
    rueckgaengig: vi.fn(), umbuchen: vi.fn(),
  },
}))
vi.mock('../../api/objekte', () => ({ objekteApi: { list: vi.fn() } }))
vi.mock('../../api/buchhaltung', () => ({ buchhaltungApi: { personenkontenMitSaldo: vi.fn() } }))

const api = vi.mocked(mietAutobuchungApi)

function rendere(pfad = '/buchhaltung/auto-buchung-mieter') {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}><MemoryRouter initialEntries={[pfad]}><MietAutobuchung /></MemoryRouter></QueryClientProvider>)
}

const E1 = entscheid()
const E2 = entscheid({ id: 'e2', kontoumsatz_id: 'ku2', betrag: '850.00', auftraggeber_name: 'Erika Muster', kontonummer: '5001', vertragsnummer: 'MV-1-0002', buchungsdatum: '2027-03-02' })
const E3 = entscheid({
  id: 'e3', ergebnis: 'abgelehnt', ergebnis_text: 'Abgelehnt (bleibt Vorschlag)', modus: 'probelauf', modus_text: 'Probelauf', miet_zahlung_id: null, zahlung_status: null,
  gruende: ['guthaben', 'nicht_miete_typ'], gruende_texte: ['Es würde Guthaben entstehen (Überzahlung oder keine passende Sollstellung)', 'Die Tilgung berührt eine Forderung, die keine Miete ist'],
  ungeprueft: false, plan: null,
})

beforeEach(() => {
  vi.clearAllMocks()
  useObjektStore.setState({ selectedId: 'o1', selectedName: 'Haus', selectedNummer: 'H1', selectedTyp: 'ZH' })
  vi.mocked(objekteApi.list).mockResolvedValue([
    { id: 'o1', objektnummer: 'H1', bezeichnung: 'Haus Eins', objekt_typ: 'ZH' },
    { id: 'o2', objektnummer: 'H2', bezeichnung: 'Haus Zwei', objekt_typ: 'SEV' },
    { id: 'o3', objektnummer: 'W1', bezeichnung: 'WEG Drei', objekt_typ: 'WEG' },
  ] as never)
  vi.mocked(buchhaltungApi.personenkontenMitSaldo).mockResolvedValue([
    mieterKonto({ id: 'pk1', kontonummer: '5000', eigentuemer_name: 'Max Mieter' }),
    mieterKonto({ id: 'pk2', kontonummer: '5001', eigentuemer_name: 'Erika Muster', einheit_nr: '2' }),
    mieterKonto({ id: 'pk3', kontonummer: '5002', eigentuemer_name: 'Archiv Alt', status: 'archiviert' }),
  ])
  api.entscheide.mockResolvedValue([E1, E2])
  api.zaehler.mockResolvedValue({ gesamt: 2, je_objekt: { o1: 2 } })
  api.laeufe.mockResolvedValue([lauf()])
  api.status.mockResolvedValue(autoStatus({ modus: 'scharf' }))
})

describe('Seite „Auto-Buchung Mieter“: Liste und Filter', () => {
  it('zeigt Datum, Betrag, Mieter/Konto, Ergebnis, Zahlung-Status und Prüfstatus; Reiter mit Zähler', async () => {
    rendere()
    const zeilen = await screen.findAllByTestId('autobuchung-zeile')
    expect(zeilen).toHaveLength(2)
    expect(zeilen[0]).toHaveTextContent('01.03.2027')
    expect(zeilen[0]).toHaveTextContent('1.190,00')
    expect(zeilen[0]).toHaveTextContent('Max Mieter')
    expect(zeilen[0]).toHaveTextContent('Konto 5000')
    expect(zeilen[0]).toHaveTextContent('MV-1-0001')
    expect(zeilen[0]).toHaveTextContent('Automatisch gebucht')
    expect(within(zeilen[0]).getByTestId('autobuchung-zahlung-status')).toHaveTextContent('Zahlung aktiv')
    expect(within(zeilen[0]).getByTestId('autobuchung-pruefstatus')).toHaveTextContent('Noch nicht geprüft')
    expect(await screen.findByTestId('autobuchung-reiter-zaehler')).toHaveTextContent('2')
    expect(api.entscheide).toHaveBeenCalledWith({ objekt: 'o1', ungeprueft: true })
    expect(api.zaehler).toHaveBeenCalledWith('o1')
  })

  it('Reiter wechseln die Backend-Filter: Würde buchen, Abgelehnt (mit lesbaren Gründen), Alle', async () => {
    const user = userEvent.setup()
    rendere()
    await screen.findAllByTestId('autobuchung-zeile')
    api.entscheide.mockResolvedValue([entscheid({ id: 'e4', ergebnis: 'wuerde_buchen', ergebnis_text: 'Würde buchen (Probelauf)', modus: 'probelauf', modus_text: 'Probelauf', miet_zahlung_id: null, zahlung_status: null, abgleich: 'gleich', abgleich_text: 'Manuelle Buchung entspricht dem Plan', ungeprueft: false })])
    await user.click(screen.getByTestId('autobuchung-reiter-wuerde'))
    await waitFor(() => expect(api.entscheide).toHaveBeenLastCalledWith({ objekt: 'o1', ergebnis: 'wuerde_buchen' }))
    const zeile = await screen.findByTestId('autobuchung-zeile')
    expect(zeile).toHaveTextContent('Würde buchen (Probelauf)')
    expect(within(zeile).getByTestId('autobuchung-zeile-abgleich')).toHaveTextContent('Manuelle Buchung entspricht dem Plan')
    // Probelauf-Zeilen haben weder Geprüft noch Rückgängig noch Umbuchen
    expect(within(zeile).queryByTestId('autobuchung-aktion-geprueft')).not.toBeInTheDocument()
    expect(within(zeile).queryByTestId('autobuchung-aktion-rueckgaengig')).not.toBeInTheDocument()

    api.entscheide.mockResolvedValue([E3])
    await user.click(screen.getByTestId('autobuchung-reiter-abgelehnt'))
    await waitFor(() => expect(api.entscheide).toHaveBeenLastCalledWith({ objekt: 'o1', ergebnis: 'abgelehnt' }))
    const gruende = await screen.findByTestId('autobuchung-gruende')
    expect(within(gruende).getAllByRole('listitem').map(li => li.textContent)).toEqual([
      'Es würde Guthaben entstehen (Überzahlung oder keine passende Sollstellung)', 'Die Tilgung berührt eine Forderung, die keine Miete ist',
    ])

    api.entscheide.mockResolvedValue([E1, E3])
    await user.click(screen.getByTestId('autobuchung-reiter-alle'))
    await waitFor(() => expect(api.entscheide).toHaveBeenLastCalledWith({ objekt: 'o1' }))
    expect(await screen.findAllByTestId('autobuchung-zeile')).toHaveLength(2)
  })

  it('Objekt-Filter (nur Miet-Objekte) und „Alle Miet-Objekte“; Vorbelegung aus ?objekt=', async () => {
    const user = userEvent.setup()
    rendere('/buchhaltung/auto-buchung-mieter?objekt=o2')
    await screen.findAllByTestId('autobuchung-zeile')
    expect(api.entscheide).toHaveBeenCalledWith({ objekt: 'o2', ungeprueft: true })
    const select = screen.getByLabelText('Objekt')
    expect(within(select).getAllByRole('option').map(o => o.textContent)).toEqual(['Alle Miet-Objekte', 'H1 Haus Eins', 'H2 Haus Zwei'])
    await user.selectOptions(select, '')
    await waitFor(() => expect(api.entscheide).toHaveBeenLastCalledWith({ ungeprueft: true }))
    await user.selectOptions(select, 'o1')
    await waitFor(() => expect(api.entscheide).toHaveBeenLastCalledWith({ objekt: 'o1', ungeprueft: true }))
  })

  it('Leerzustände je Reiter, Ladefehler, Läufe-Liste', async () => {
    const user = userEvent.setup()
    api.entscheide.mockResolvedValue([])
    api.zaehler.mockResolvedValue({ gesamt: 0, je_objekt: {} })
    rendere()
    expect(await screen.findByTestId('autobuchung-leer')).toHaveTextContent('Keine automatisch gebuchten Zahlungen warten auf Prüfung.')
    expect(screen.queryByTestId('autobuchung-reiter-zaehler')).not.toBeInTheDocument()
    await user.click(screen.getByTestId('autobuchung-reiter-wuerde'))
    expect(await screen.findByText(/noch keine Zahlung gefunden, die er buchen würde/)).toBeInTheDocument()
    const laeufe = await screen.findAllByTestId('autobuchung-lauf')
    expect(laeufe[0]).toHaveTextContent('Import')
    expect(laeufe[0]).toHaveTextContent('4')
    api.entscheide.mockRejectedValue(apiFehlerMit(400, { error: 'Ungültiger Filter.' }))
    await user.click(screen.getByTestId('autobuchung-reiter-alle'))
    expect(await screen.findByText('Ungültiger Filter.')).toBeInTheDocument()
  })

  it('Banner bei gewähltem Objekt (Probelauf: „Es wird nichts gebucht“; Schalter aus: deaktiviert)', async () => {
    api.status.mockResolvedValue(autoStatus({ modus: 'probelauf' }))
    const a = rendere()
    expect(await screen.findByTestId('autobuchung-liste-banner')).toHaveAttribute('data-zustand', 'probelauf')
    a.unmount()
    api.status.mockResolvedValue(autoStatus({ global_aktiv: false }))
    rendere()
    await waitFor(() => expect(screen.getByTestId('autobuchung-liste-banner')).toHaveAttribute('data-zustand', 'global_aus'))
  })

  it('Tilgungsplan klappt auf: Plan, Signale, Verwendungszweck', async () => {
    const user = userEvent.setup()
    rendere()
    const zeile = (await screen.findAllByTestId('autobuchung-zeile'))[0]
    expect(screen.queryByTestId('autobuchung-plan')).not.toBeInTheDocument()
    await user.click(within(zeile).getByTestId('autobuchung-aktion-details'))
    const plan = await screen.findByTestId('autobuchung-plan')
    expect(within(plan).getByTestId('autobuchung-plan-zeile')).toHaveTextContent('OP-0001')
    expect(within(plan).getByTestId('autobuchung-plan-zeile')).toHaveTextContent('BA 101')
    expect(screen.getByTestId('autobuchung-signale')).toHaveTextContent('IBAN, Betrag = eine Sollstellung')
    expect(screen.getByTestId('autobuchung-details')).toHaveTextContent('Miete März MV-1-0001')
    await user.click(within(zeile).getByTestId('autobuchung-aktion-details'))
    expect(screen.queryByTestId('autobuchung-plan')).not.toBeInTheDocument()
  })
})

describe('Seite: Geprüft (einzeln und Sammel)', () => {
  it('Einzelaktion „Geprüft“ ruft den Endpunkt auf und lädt neu', async () => {
    const user = userEvent.setup()
    api.geprueft.mockResolvedValue(entscheid({ geprueft_am: '2027-03-03T10:00:00Z' }))
    rendere()
    const zeile = (await screen.findAllByTestId('autobuchung-zeile'))[0]
    await user.click(within(zeile).getByTestId('autobuchung-aktion-geprueft'))
    await waitFor(() => expect(api.geprueft).toHaveBeenCalledWith('e1'))
    expect(await screen.findByTestId('autobuchung-meldung')).toHaveTextContent('Als geprüft markiert.')
    await waitFor(() => expect(api.entscheide.mock.calls.length).toBeGreaterThan(1))
  })

  it('Sammelaktion: Auswahl einzelner Zeilen, Knopf zeigt die Anzahl, Meldung nennt das Ergebnis', async () => {
    const user = userEvent.setup()
    api.geprueftSammel.mockResolvedValue({ geprueft: 2, bereits_geprueft: 0, uebersprungen: [], geprueft_ids: ['e1', 'e2'] })
    rendere()
    const zeilen = await screen.findAllByTestId('autobuchung-zeile')
    const sammel = screen.getByTestId('autobuchung-sammel-geprueft')
    expect(sammel).toBeDisabled()
    await user.click(within(zeilen[0]).getByRole('checkbox'))
    await user.click(within(zeilen[1]).getByRole('checkbox'))
    expect(sammel).toHaveTextContent('(2)')
    await user.click(sammel)
    await waitFor(() => expect(api.geprueftSammel).toHaveBeenCalledWith(['e1', 'e2']))
    expect(await screen.findByTestId('autobuchung-meldung')).toHaveTextContent('2 als geprüft markiert.')
  })

  it('„Alle auswählen“ markiert alle prüfbaren Zeilen; übersprungene werden gemeldet', async () => {
    const user = userEvent.setup()
    api.geprueftSammel.mockResolvedValue({ geprueft: 1, bereits_geprueft: 0, uebersprungen: [{ id: 'e2', grund: 'Ergebnis ist nicht „gebucht“.' }], geprueft_ids: ['e1'] })
    rendere()
    await screen.findAllByTestId('autobuchung-zeile')
    await user.click(screen.getByLabelText('Alle prüfbaren Zeilen auswählen'))
    expect(screen.getByTestId('autobuchung-sammel-geprueft')).toHaveTextContent('(2)')
    await user.click(screen.getByTestId('autobuchung-sammel-geprueft'))
    await waitFor(() => expect(api.geprueftSammel).toHaveBeenCalledWith(['e1', 'e2']))
    expect(await screen.findByTestId('autobuchung-meldung')).toHaveTextContent(/1 als geprüft markiert, 1 übersprungen \(Ergebnis ist nicht „gebucht“\.\)/)
  })

  it('bereits geprüfte Zeilen haben keine Auswahl und keinen Geprüft-Knopf, zeigen aber den Vermerk', async () => {
    api.entscheide.mockResolvedValue([entscheid({ geprueft_am: '2027-03-03T10:00:00Z', geprueft_von_name: 'anna', ungeprueft: false })])
    const user = userEvent.setup()
    rendere()
    await user.click(screen.getByTestId('autobuchung-reiter-alle'))
    const zeile = await screen.findByTestId('autobuchung-zeile')
    expect(within(zeile).queryByRole('checkbox')).not.toBeInTheDocument()
    expect(within(zeile).queryByTestId('autobuchung-aktion-geprueft')).not.toBeInTheDocument()
    expect(within(zeile).getByTestId('autobuchung-pruefstatus')).toHaveTextContent('Geprüft von anna')
  })

  it('Fehler 400 „bereits erledigt“ beim Prüfvermerk wird freundlich gemeldet; 403 und Sammelfehler lesbar', async () => {
    const user = userEvent.setup()
    api.geprueft.mockRejectedValueOnce(apiFehlerMit(400, { error: 'Nur automatisch gebuchte Umsätze (Ergebnis „gebucht“) können als geprüft markiert werden.' }))
    rendere()
    const zeile = (await screen.findAllByTestId('autobuchung-zeile'))[0]
    await user.click(within(zeile).getByTestId('autobuchung-aktion-geprueft'))
    expect(await screen.findByTestId('autobuchung-erledigt-hinweis')).toHaveTextContent(ERLEDIGT_HINWEIS)
    api.geprueftSammel.mockRejectedValueOnce(apiFehlerMit(400, { error: 'Höchstens 500 Entscheide je Aufruf.' }))
    await user.click(screen.getByLabelText('Alle prüfbaren Zeilen auswählen'))
    await user.click(screen.getByTestId('autobuchung-sammel-geprueft'))
    expect(await screen.findByText('Höchstens 500 Entscheide je Aufruf.')).toBeInTheDocument()
  })
})

describe('Seite: Rückgängig', () => {
  async function oeffneRueckgaengig() {
    const user = userEvent.setup()
    rendere()
    const zeile = (await screen.findAllByTestId('autobuchung-zeile'))[0]
    await user.click(within(zeile).getByTestId('autobuchung-aktion-rueckgaengig'))
    return { user, dialog: await screen.findByRole('dialog', { name: 'Automatische Buchung rückgängig machen' }) }
  }

  it('Dialog: Warnhinweis „nie wieder automatisch gebucht“, Grund ist Pflicht, dann Aufruf mit Grund', async () => {
    api.rueckgaengig.mockResolvedValue(entscheid({ ergebnis: 'rueckgaengig' }))
    const { user, dialog } = await oeffneRueckgaengig()
    expect(within(dialog).getByTestId('autobuchung-rueckgaengig-warnung')).toHaveTextContent('Der Umsatz wird danach nie wieder automatisch gebucht')
    const ok = within(dialog).getByTestId('autobuchung-rueckgaengig-ok')
    expect(ok).toBeDisabled()
    await user.type(within(dialog).getByLabelText('Grund (Pflicht)'), '   ')
    expect(ok).toBeDisabled()
    await user.type(within(dialog).getByLabelText('Grund (Pflicht)'), 'Falscher Mieter')
    await user.click(ok)
    await waitFor(() => expect(api.rueckgaengig).toHaveBeenCalledWith('e1', 'Falscher Mieter'))
    expect(await screen.findByTestId('autobuchung-meldung')).toHaveTextContent(/rückgängig gemacht/)
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('400 „bereits erledigt“: freundlicher Hinweis statt Fehler, Dialog schließt, Liste lädt neu', async () => {
    api.rueckgaengig.mockRejectedValue(apiFehlerMit(400, { error: 'Die automatisch erzeugte Mietzahlung ist nicht mehr aktiv.' }))
    const { user, dialog } = await oeffneRueckgaengig()
    const vorher = api.entscheide.mock.calls.length
    await user.type(within(dialog).getByLabelText('Grund (Pflicht)'), 'doppelt')
    await user.click(within(dialog).getByTestId('autobuchung-rueckgaengig-ok'))
    expect(await screen.findByTestId('autobuchung-erledigt-hinweis')).toHaveTextContent(ERLEDIGT_HINWEIS)
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    await waitFor(() => expect(api.entscheide.mock.calls.length).toBeGreaterThan(vorher))
  })

  it('409 und sonstige 400 bleiben als Fehler im Dialog', async () => {
    api.rueckgaengig.mockRejectedValueOnce(apiFehlerMit(409, { error: 'Auto-Buchung nicht freigeschaltet.' }))
    const { user, dialog } = await oeffneRueckgaengig()
    await user.type(within(dialog).getByLabelText('Grund (Pflicht)'), 'x')
    await user.click(within(dialog).getByTestId('autobuchung-rueckgaengig-ok'))
    expect(await within(dialog).findByText('Nicht möglich: Auto-Buchung nicht freigeschaltet.')).toBeInTheDocument()
    api.rueckgaengig.mockRejectedValueOnce(apiFehlerMit(400, { error: 'Storno nicht möglich: Wirtschaftsjahr abgeschlossen.' }))
    await user.click(within(dialog).getByTestId('autobuchung-rueckgaengig-ok'))
    expect(await within(dialog).findByText('Storno nicht möglich: Wirtschaftsjahr abgeschlossen.')).toBeInTheDocument()
    expect(screen.getByRole('dialog')).toBeInTheDocument()
  })

  it('Zahlung nicht mehr aktiv: Rückgängig und Umbuchen gesperrt mit Erklärung', async () => {
    api.entscheide.mockResolvedValue([entscheid({ zahlung_status: 'storniert' })])
    rendere()
    const zeile = await screen.findByTestId('autobuchung-zeile')
    expect(within(zeile).getByTestId('autobuchung-aktion-rueckgaengig')).toBeDisabled()
    expect(within(zeile).getByTestId('autobuchung-aktion-umbuchen')).toBeDisabled()
    expect(within(zeile).getByTestId('autobuchung-aktion-rueckgaengig')).toHaveAttribute('title', expect.stringMatching(/nicht mehr aktiv/))
    expect(within(zeile).getByTestId('autobuchung-zahlung-status')).toHaveTextContent('Zahlung storniert')
  })
})

describe('Seite: Umbuchen', () => {
  async function oeffneUmbuchen() {
    const user = userEvent.setup()
    rendere()
    const zeile = (await screen.findAllByTestId('autobuchung-zeile'))[0]
    await user.click(within(zeile).getByTestId('autobuchung-aktion-umbuchen'))
    return { user, dialog: await screen.findByRole('dialog', { name: 'Rückgängig und anderem Mieter zuordnen' }) }
  }

  it('Zielkonten ohne das bisherige und ohne archivierte; Vorschau + Bestätigung + Grund sind Pflicht', async () => {
    api.umbuchen.mockResolvedValue(entscheid({ ergebnis: 'rueckgaengig' }))
    const { user, dialog } = await oeffneUmbuchen()
    const select = await within(dialog).findByLabelText('Zielkonto (Mieter)')
    await waitFor(() => expect(within(select).getAllByRole('option').map(o => o.textContent)).toEqual(['— Mieterkonto wählen —', '5001 · Erika Muster (Einheit 2)']))
    expect(buchhaltungApi.personenkontenMitSaldo).toHaveBeenCalledWith('o1', { debitor_typ: 'mieter' })
    const ok = within(dialog).getByTestId('autobuchung-umbuchen-ok')
    expect(within(dialog).queryByTestId('autobuchung-umbuchen-vorschau')).not.toBeInTheDocument()
    await user.selectOptions(select, 'pk2')
    const vorschau = within(dialog).getByTestId('autobuchung-umbuchen-vorschau')
    expect(vorschau).toHaveTextContent('1.190,00')
    expect(vorschau).toHaveTextContent('von Mieterkonto 5000 auf 5001 · Erika Muster')
    expect(vorschau).toHaveTextContent('nie wieder automatisch gebucht')
    await user.type(within(dialog).getByLabelText('Grund (Pflicht)'), 'Zahlung gehört Frau Muster')
    expect(ok).toBeDisabled()                                   // Vorschau noch nicht bestätigt
    await user.click(within(vorschau).getByRole('checkbox'))
    expect(ok).toBeEnabled()
    await user.click(ok)
    await waitFor(() => expect(api.umbuchen).toHaveBeenCalledWith('e1', { grund: 'Zahlung gehört Frau Muster', personenkonto_id: 'pk2' }))
    expect(await screen.findByTestId('autobuchung-meldung')).toHaveTextContent(/umgebucht/)
  })

  it('ein Wechsel des Zielkontos nimmt die Bestätigung zurück', async () => {
    const { user, dialog } = await oeffneUmbuchen()
    const select = await within(dialog).findByLabelText('Zielkonto (Mieter)')
    await waitFor(() => expect(within(select).getAllByRole('option')).toHaveLength(2))
    await user.selectOptions(select, 'pk2')
    await user.type(within(dialog).getByLabelText('Grund (Pflicht)'), 'x')
    await user.click(within(dialog).getByRole('checkbox'))
    expect(within(dialog).getByTestId('autobuchung-umbuchen-ok')).toBeEnabled()
    await user.selectOptions(select, '')
    await user.selectOptions(select, 'pk2')
    expect(within(dialog).getByTestId('autobuchung-umbuchen-ok')).toBeDisabled()
  })

  it('403, 409 und „bereits erledigt“ werden sauber gemeldet', async () => {
    const { user, dialog } = await oeffneUmbuchen()
    const select = await within(dialog).findByLabelText('Zielkonto (Mieter)')
    await waitFor(() => expect(within(select).getAllByRole('option')).toHaveLength(2))
    await user.selectOptions(select, 'pk2')
    await user.type(within(dialog).getByLabelText('Grund (Pflicht)'), 'x')
    await user.click(within(dialog).getByRole('checkbox'))
    api.umbuchen.mockRejectedValueOnce(apiFehlerMit(403, { error: 'Keine Rechte.' }))
    await user.click(within(dialog).getByTestId('autobuchung-umbuchen-ok'))
    expect(await within(dialog).findByText('Keine Berechtigung: Keine Rechte.')).toBeInTheDocument()
    api.umbuchen.mockRejectedValueOnce(apiFehlerMit(409, { error: 'Schalter aus.' }))
    await user.click(within(dialog).getByTestId('autobuchung-umbuchen-ok'))
    expect(await within(dialog).findByText('Nicht möglich: Schalter aus.')).toBeInTheDocument()
    api.umbuchen.mockRejectedValueOnce(apiFehlerMit(400, { error: 'Nur automatisch gebuchte Umsätze (Ergebnis „gebucht“) können bearbeitet werden.' }))
    await user.click(within(dialog).getByTestId('autobuchung-umbuchen-ok'))
    expect(await screen.findByTestId('autobuchung-erledigt-hinweis')).toHaveTextContent(ERLEDIGT_HINWEIS)
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })
})
