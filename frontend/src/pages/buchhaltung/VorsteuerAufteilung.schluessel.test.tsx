import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, within, fireEvent, waitFor, act } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { VorsteuerAufteilung } from './VorsteuerAufteilung'
import { vorsteuerSchluesselApi } from '../../api/vorsteuerSchluessel'
import { vorsteuerAusgleichApi } from '../../api/vorsteuerAusgleich'
import { useObjektStore } from '../../stores/objekt'
import { BANNER_FLAG_AUS, ERSETZEN_HINWEIS, NICHT_MIETOBJEKT_TEXT } from './vorsteuerAufteilungHilfen'
import { JETZT, VORJAHR, schluessel, schluesselVorschau } from './vorsteuerAufteilung.testdaten'

/** Stufe 5c-5b: Seite „Vorsteuer-Aufteilung“, Abschnitt Vorsteuerschlüssel. */

vi.mock('../../api/vorsteuerSchluessel', () => ({
  vorsteuerSchluesselApi: { vorschau: vi.fn(), liste: vi.fn(), detail: vi.fn(), feststellen: vi.fn(), stornieren: vi.fn() },
}))
vi.mock('../../api/vorsteuerAusgleich', () => ({
  vorsteuerAusgleichApi: { vorschau: vi.fn(), liste: vi.fn(), detail: vi.fn(), verbuchen: vi.fn(), stornieren: vi.fn() },
}))

const api = vi.mocked(vorsteuerSchluesselApi)
const ausgleichApi = vi.mocked(vorsteuerAusgleichApi)

function fehler(status: number, text: string) {
  return { response: { status, data: { error: text } } }
}

function rendere() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}><VorsteuerAufteilung /></QueryClientProvider>)
}

async function oeffneFeststellen(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByRole('button', { name: 'Schlüssel feststellen' }))
  return screen.getByRole('dialog', { name: 'Schlüssel feststellen' })
}

beforeEach(() => {
  vi.clearAllMocks()
  useObjektStore.setState({ selectedId: 'o1', selectedName: 'Haus Test', selectedNummer: 'H1', selectedTyp: 'ZH' })
  api.vorschau.mockImplementation(async p => schluesselVorschau({ art: p.art, jahr: p.jahr }))
  api.liste.mockResolvedValue([])
  api.feststellen.mockResolvedValue(schluessel())
  api.stornieren.mockResolvedValue(schluessel({ status: 'storniert' }))
  ausgleichApi.liste.mockResolvedValue([])
})

describe('Vorsteuer-Aufteilung — Seite', () => {
  it('lädt Schlüssel und Berechnung zu Objekt und laufendem Jahr; Objektwechsel lädt neu', async () => {
    rendere()
    expect(await screen.findByRole('heading', { name: 'Vorsteuer-Aufteilung' })).toBeInTheDocument()
    expect(screen.getByLabelText('Jahr')).toHaveValue(JETZT)
    await waitFor(() => expect(api.liste).toHaveBeenCalledWith({ objekt: 'o1', jahr: JETZT }))
    expect(api.vorschau).toHaveBeenCalledWith({ objekt: 'o1', jahr: JETZT, art: 'vorlaeufig' })

    act(() => { useObjektStore.setState({ selectedId: 'o2', selectedName: 'Haus Zwei', selectedNummer: 'H2', selectedTyp: 'SEV' }) })
    await waitFor(() => expect(api.liste).toHaveBeenCalledWith({ objekt: 'o2', jahr: JETZT }))
    expect(api.vorschau).toHaveBeenCalledWith({ objekt: 'o2', jahr: JETZT, art: 'vorlaeufig' })
  })

  it('Jahreswechsel lädt für das neue Jahr', async () => {
    rendere()
    await screen.findByRole('heading', { name: 'Vorsteuer-Aufteilung' })
    fireEvent.change(screen.getByLabelText('Jahr'), { target: { value: String(VORJAHR) } })
    await waitFor(() => expect(api.liste).toHaveBeenCalledWith({ objekt: 'o1', jahr: VORJAHR }))
  })

  it('ohne Objekt: Hinweis; WEG-Objekt: Hinweis, keine Abfragen', async () => {
    useObjektStore.setState({ selectedId: null, selectedTyp: null })
    const { unmount } = rendere()
    expect(screen.getByText(/Bitte zuerst ein Objekt/)).toBeInTheDocument()
    unmount()
    useObjektStore.setState({ selectedId: 'w1', selectedTyp: 'WEG' })
    rendere()
    expect(screen.getByText(NICHT_MIETOBJEKT_TEXT)).toBeInTheDocument()
    expect(api.liste).not.toHaveBeenCalled()
  })

  it('Banner „nicht freigeschaltet“ nur, wenn anteilig_freigeschaltet false meldet', async () => {
    const { unmount } = rendere()
    await screen.findByTestId('vst-schluessel-bereich')
    await waitFor(() => expect(api.vorschau).toHaveBeenCalled())
    expect(screen.queryByTestId('vst-banner-flag-aus')).not.toBeInTheDocument()
    unmount()

    api.vorschau.mockImplementation(async p => schluesselVorschau({ art: p.art, jahr: p.jahr, anteilig_freigeschaltet: false }))
    rendere()
    expect(await screen.findByTestId('vst-banner-flag-aus')).toHaveTextContent(BANNER_FLAG_AUS)
    expect(BANNER_FLAG_AUS).toBe('Vorsteuer-Aufteilung nach § 15 Abs. 4 UStG ist noch nicht freigeschaltet — nur Quote 0 % möglich.')
  })

  it('zwei Reiter: Vorsteuerschlüssel (Standard) und Jahresausgleich', async () => {
    const user = userEvent.setup()
    ausgleichApi.vorschau.mockResolvedValue((await import('./vorsteuerAufteilung.testdaten')).ausgleichVorschau({ jahr: JETZT }))
    rendere()
    expect(await screen.findByRole('tab', { name: 'Vorsteuerschlüssel' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByTestId('vst-schluessel-bereich')).toBeInTheDocument()
    await user.click(screen.getByRole('tab', { name: 'Jahresausgleich' }))
    expect(await screen.findByTestId('vst-ausgleich-bereich')).toBeInTheDocument()
    expect(screen.queryByTestId('vst-schluessel-bereich')).not.toBeInTheDocument()
  })
})

describe('Vorsteuer-Aufteilung — Anzeige der Schlüssel', () => {
  it('aktiver vorläufiger Schlüssel mit Quote, Herkunft, Methode, Ersteller; endgültiger noch nicht festgestellt', async () => {
    api.liste.mockResolvedValue([schluessel({ begruendung: '', erstellt_von_name: 'Admin' })])
    rendere()
    const karte = await screen.findByTestId('vst-schluessel-vorlaeufig')
    expect(within(karte).getByTestId('vst-schluessel-vorlaeufig-quote')).toHaveTextContent('40,00 %')
    expect(karte).toHaveTextContent('Herkunft: automatisch')
    expect(karte).toHaveTextContent('Flächenquote (automatisch)')
    expect(karte).toHaveTextContent('von Admin')
    expect(karte).toHaveTextContent('Aktiv')
    expect(screen.getByTestId('vst-schluessel-endgueltig-leer')).toHaveTextContent('Noch nicht festgestellt.')
  })

  it('manueller endgültiger Schlüssel zeigt die Begründung', async () => {
    api.liste.mockResolvedValue([
      schluessel({ id: 's2', art: 'endgueltig', herkunft: 'manuell', methode: 'sonstig', quote: '12.50', begruendung: 'Abstimmung mit dem Steuerberater', grundlage: {} }),
    ])
    rendere()
    const karte = await screen.findByTestId('vst-schluessel-endgueltig')
    expect(within(karte).getByTestId('vst-schluessel-endgueltig-quote')).toHaveTextContent('12,50 %')
    expect(karte).toHaveTextContent('Herkunft: manuell')
    expect(karte).toHaveTextContent('Sonstiger Schlüssel')
    expect(karte).toHaveTextContent('Begründung: Abstimmung mit dem Steuerberater')
  })

  it('Versionshistorie (ausklappbar) zeigt ersetzte und stornierte Schlüssel mit Storno-Grund', async () => {
    const user = userEvent.setup()
    api.liste.mockResolvedValue([
      schluessel({ id: 's3', quote: '45.00' }),
      schluessel({ id: 's2', quote: '40.00', status: 'ersetzt' }),
      schluessel({ id: 's1', quote: '20.00', status: 'storniert', storno_grund: 'Falsche Flächen', storniert_von_name: 'Chef', storniert_am: `${JETZT}-01-20T09:00:00Z` }),
    ])
    rendere()
    const knopf = await screen.findByRole('button', { name: /Versionshistorie \(2\)/ })
    expect(screen.queryByTestId('vst-historie-zeile')).not.toBeInTheDocument()
    await user.click(knopf)
    const zeilen = screen.getAllByTestId('vst-historie-zeile')
    expect(zeilen).toHaveLength(2)
    expect(zeilen[0]).toHaveAttribute('data-status', 'ersetzt')
    expect(zeilen[0]).toHaveTextContent('40,00 %')
    expect(zeilen[1]).toHaveAttribute('data-status', 'storniert')
    expect(screen.getByTestId('vst-historie-storno')).toHaveTextContent('Falsche Flächen')
    expect(screen.getByTestId('vst-historie-storno')).toHaveTextContent('von Chef')
  })

  it('Berechnungsgrundlage: Gesamtquote, Summen, Einheiten, Hinweise und Vorschlag aus der Vorschau', async () => {
    rendere()
    const g = await screen.findByTestId('vst-berechnung')
    expect(within(g).getByTestId('vst-berechnung-quote')).toHaveTextContent('40,00 %')
    expect(g).toHaveTextContent('1.000,00')
    expect(g).toHaveTextContent('2.500,00')
    const zeilen = within(g).getAllByTestId('vst-einheit')
    expect(zeilen).toHaveLength(2)
    expect(zeilen[0]).toHaveTextContent('EH1')
    expect(zeilen[1]).toHaveTextContent('75,50')
    expect(zeilen[1]).toHaveTextContent('zeitloser Wert')
    expect(await screen.findByTestId('vst-berechnung-hinweise')).toHaveTextContent('Einheit EH2 ist leerstehend.')
    expect(screen.getByTestId('vst-vorschlag')).toHaveTextContent('35,00 %')
  })

  it('Hindernisse der Berechnung erscheinen in Klartext (nicht berechenbar)', async () => {
    api.vorschau.mockImplementation(async p => schluesselVorschau({
      art: p.art, jahr: p.jahr, feststellbar: false, feststellung_hindernisse: ['Vorsteuerlogik nur bei ZH/SEV mit Umsatzsteuer.'],
      berechnung: { ...schluesselVorschau().berechnung, quote: null, berechenbar: false, einheiten: [], hindernisse: ['Das Objekt hat keinen Verteilerschlüssel vom Typ „Fläche“ — keine automatische Quote möglich.'] },
    }))
    rendere()
    expect(await screen.findByTestId('vst-berechnung-hindernisse')).toHaveTextContent('keinen Verteilerschlüssel vom Typ „Fläche“')
    expect(screen.getByTestId('vst-grundlage-feststellung-hindernisse')).toHaveTextContent('Vorsteuerlogik nur bei ZH/SEV')
    expect(screen.getByTestId('vst-berechnung-quote')).toHaveTextContent('nicht berechenbar')
  })

  it('Backend-Fehler beim Laden der Liste wird lesbar angezeigt', async () => {
    api.liste.mockRejectedValue(fehler(400, 'jahr: ungültiges Jahr.'))
    rendere()
    expect(await screen.findByText('jahr: ungültiges Jahr.')).toBeInTheDocument()
  })
})

describe('Vorsteuer-Aufteilung — Schlüssel feststellen', () => {
  it('automatisch: sendet KEINE Quote (Methode flaeche), zeigt die berechnete Quote, Erfolgsmeldung', async () => {
    const user = userEvent.setup()
    rendere()
    const dialog = await oeffneFeststellen(user)
    expect(await within(dialog).findByTestId('vst-auto-quote')).toHaveTextContent('40,00 %')
    await user.click(within(dialog).getByRole('button', { name: 'Schlüssel feststellen' }))
    await waitFor(() => expect(api.feststellen).toHaveBeenCalledTimes(1))
    expect(api.feststellen).toHaveBeenCalledWith({ objekt: 'o1', jahr: JETZT, art: 'vorlaeufig', methode: 'flaeche' })
    expect(api.feststellen.mock.calls[0][0]).not.toHaveProperty('quote')
    expect(await screen.findByTestId('vst-schluessel-meldung')).toHaveTextContent('Vorläufiger Schlüssel')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('automatisch ist gesperrt, wenn keine Quote berechenbar ist (Hindernisse im Dialog)', async () => {
    const user = userEvent.setup()
    api.vorschau.mockImplementation(async p => schluesselVorschau({
      art: p.art, jahr: p.jahr,
      berechnung: { ...schluesselVorschau().berechnung, quote: null, berechenbar: false, einheiten: [], hindernisse: ['Kein Flächenschlüssel.'] },
    }))
    rendere()
    const dialog = await oeffneFeststellen(user)
    expect(await within(dialog).findByTestId('vst-auto-hindernisse')).toHaveTextContent('Kein Flächenschlüssel.')
    expect(within(dialog).getByRole('button', { name: 'Schlüssel feststellen' })).toBeDisabled()
  })

  it('manuell: Begründung unter 20 Zeichen blockiert, Zähler zählt; danach wird Quote normalisiert und gesendet', async () => {
    const user = userEvent.setup()
    rendere()
    const dialog = await oeffneFeststellen(user)
    await user.click(within(dialog).getByRole('radio', { name: /Manuell/ }))
    const knopf = within(dialog).getByRole('button', { name: 'Schlüssel feststellen' })
    await user.type(within(dialog).getByLabelText(/Quote in %/), '35,5')
    await user.type(within(dialog).getByLabelText(/^Begründung/), 'zu kurz')
    expect(within(dialog).getByTestId('vst-begruendung-zaehler')).toHaveTextContent('7 / 20 Zeichen')
    expect(knopf).toBeDisabled()

    await user.clear(within(dialog).getByLabelText(/^Begründung/))
    await user.type(within(dialog).getByLabelText(/^Begründung/), 'Nutzungsanteil lt. Steuerberater')
    expect(within(dialog).getByTestId('vst-begruendung-zaehler')).toHaveTextContent('32 / 20 Zeichen')
    expect(knopf).toBeEnabled()
    await user.click(knopf)
    await waitFor(() => expect(api.feststellen).toHaveBeenCalledTimes(1))
    expect(api.feststellen).toHaveBeenCalledWith({
      objekt: 'o1', jahr: JETZT, art: 'vorlaeufig', methode: 'flaeche_manuell', quote: '35.50', begruendung: 'Nutzungsanteil lt. Steuerberater',
    })
  })

  it('manuell: ungültige Quote (über 100) blockiert und wird markiert; Schlüsselart wählbar', async () => {
    const user = userEvent.setup()
    rendere()
    const dialog = await oeffneFeststellen(user)
    await user.click(within(dialog).getByRole('radio', { name: /Manuell/ }))
    await user.selectOptions(within(dialog).getByLabelText('Schlüsselart'), 'umsatz')
    await user.type(within(dialog).getByLabelText(/Quote in %/), '120')
    await user.type(within(dialog).getByLabelText(/^Begründung/), 'Begründung mit mehr als zwanzig Zeichen')
    expect(within(dialog).getByTestId('vst-quote-ungueltig')).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Schlüssel feststellen' })).toBeDisabled()
    await user.clear(within(dialog).getByLabelText(/Quote in %/))
    await user.type(within(dialog).getByLabelText(/Quote in %/), '0')
    await user.click(within(dialog).getByRole('button', { name: 'Schlüssel feststellen' }))
    await waitFor(() => expect(api.feststellen).toHaveBeenCalled())
    expect(api.feststellen.mock.calls[0][0]).toMatchObject({ methode: 'umsatz', quote: '0.00' })
  })

  it('endgültig ist im laufenden Jahr deaktiviert (mit Erklärung), für ein abgelaufenes Jahr wählbar und wird gesendet', async () => {
    const user = userEvent.setup()
    rendere()
    let dialog = await oeffneFeststellen(user)
    expect(within(dialog).getByRole('option', { name: /Endgültig/ })).toBeDisabled()
    expect(within(dialog).getByTestId('vst-endgueltig-hinweis')).toHaveTextContent('erst nach Ablauf des Jahres')
    await user.click(within(dialog).getByRole('button', { name: 'Abbrechen' }))

    fireEvent.change(screen.getByLabelText('Jahr'), { target: { value: String(VORJAHR) } })
    await waitFor(() => expect(api.liste).toHaveBeenCalledWith({ objekt: 'o1', jahr: VORJAHR }))
    dialog = await oeffneFeststellen(user)
    expect(within(dialog).getByRole('option', { name: /Endgültig/ })).toBeEnabled()
    expect(within(dialog).queryByTestId('vst-endgueltig-hinweis')).not.toBeInTheDocument()
    await user.selectOptions(within(dialog).getByLabelText('Art'), 'endgueltig')
    await waitFor(() => expect(api.vorschau).toHaveBeenCalledWith({ objekt: 'o1', jahr: VORJAHR, art: 'endgueltig' }))
    await user.click(await within(dialog).findByRole('button', { name: 'Schlüssel feststellen' }))
    await waitFor(() => expect(api.feststellen).toHaveBeenCalledWith({ objekt: 'o1', jahr: VORJAHR, art: 'endgueltig', methode: 'flaeche' }))
  })

  it('Hindernisse der Feststellung (z. B. endgültig vor Jahresende laut Backend) blockieren und stehen im Klartext da', async () => {
    const user = userEvent.setup()
    api.vorschau.mockImplementation(async p => schluesselVorschau({
      art: p.art, jahr: p.jahr, feststellbar: false, feststellung_hindernisse: ['Vorsteuerlogik nur bei ZH/SEV mit Umsatzsteuer.'],
    }))
    rendere()
    const dialog = await oeffneFeststellen(user)
    expect(await within(dialog).findByTestId('vst-feststellen-hindernisse')).toHaveTextContent('Vorsteuerlogik nur bei ZH/SEV')
    expect(within(dialog).getByRole('button', { name: 'Schlüssel feststellen' })).toBeDisabled()
  })

  it('Flag aus: Banner und Hinweis im Dialog; der Backend-Fehler (400) wird unverändert gezeigt, der Dialog bleibt offen', async () => {
    const user = userEvent.setup()
    const text = 'Vorsteuer-Aufteilung ist noch nicht freigeschaltet (VORSTEUER_ANTEILIG_AKTIV) — es kann nur eine Quote von 0,00 % festgestellt werden.'
    api.vorschau.mockImplementation(async p => schluesselVorschau({ art: p.art, jahr: p.jahr, anteilig_freigeschaltet: false }))
    api.feststellen.mockRejectedValue(fehler(400, text))
    rendere()
    expect(await screen.findByTestId('vst-banner-flag-aus')).toBeInTheDocument()
    const dialog = await oeffneFeststellen(user)
    expect(await within(dialog).findByTestId('vst-flag-aus-formular')).toHaveTextContent('nur Quote 0 % möglich')
    await within(dialog).findByTestId('vst-auto-quote')
    await user.click(within(dialog).getByRole('button', { name: 'Schlüssel feststellen' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(text)
    expect(screen.getByRole('dialog', { name: 'Schlüssel feststellen' })).toBeInTheDocument()
  })

  it('409 (endgültiger Schlüssel bei verbuchtem Ausgleich) bleibt als Klartext im Dialog', async () => {
    const user = userEvent.setup()
    const text = 'Der endgültige Schlüssel 2026 kann nicht ersetzt werden: Für 2026 ist ein Vorsteuer-Jahresausgleich verbucht. Weg: Ausgleich 2026 stornieren → Schlüssel neu feststellen → Ausgleich 2026 neu verbuchen.'
    api.feststellen.mockRejectedValue(fehler(409, text))
    rendere()
    fireEvent.change(screen.getByLabelText('Jahr'), { target: { value: String(VORJAHR) } })
    const dialog = await oeffneFeststellen(user)
    await user.selectOptions(within(dialog).getByLabelText('Art'), 'endgueltig')
    await user.click(await within(dialog).findByRole('button', { name: 'Schlüssel feststellen' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(text)
  })

  it('ersetzen: Hinweis auf den bisherigen Schlüssel und dass freigegebene Rechnungen ihre Quote behalten', async () => {
    const user = userEvent.setup()
    api.liste.mockResolvedValue([schluessel({ quote: '40.00' })])
    rendere()
    await screen.findByTestId('vst-schluessel-vorlaeufig-quote')
    await user.click(screen.getByRole('button', { name: 'Neu feststellen (ersetzen)' }))
    const dialog = screen.getByRole('dialog', { name: 'Schlüssel feststellen' })
    expect(within(dialog).getByTestId('vst-ersetzen-hinweis')).toHaveTextContent(ERSETZEN_HINWEIS)
    expect(within(dialog).getByTestId('vst-ersetzen-hinweis')).toHaveTextContent('40,00 %')
    expect(ERSETZEN_HINWEIS).toContain('bereits freigegebene Rechnungen behalten ihre gespeicherte Quote')
  })
})

describe('Vorsteuer-Aufteilung — Schlüssel stornieren', () => {
  it('Pflichtgrund: ohne Text gesperrt; sendet Id und getrimmten Grund; Erfolgsmeldung', async () => {
    const user = userEvent.setup()
    api.liste.mockResolvedValue([schluessel({ id: 's9' })])
    rendere()
    await screen.findByTestId('vst-schluessel-vorlaeufig-quote')
    await user.click(screen.getByRole('button', { name: 'Schlüssel stornieren' }))
    const dialog = screen.getByRole('dialog', { name: 'Schlüssel stornieren' })
    const knopf = within(dialog).getByRole('button', { name: 'Schlüssel stornieren' })
    expect(knopf).toBeDisabled()
    await user.type(within(dialog).getByLabelText(/Begründung/), '   ')
    expect(knopf).toBeDisabled()
    await user.type(within(dialog).getByLabelText(/Begründung/), ' Falsche Flächen ')
    expect(knopf).toBeEnabled()
    await user.click(knopf)
    await waitFor(() => expect(api.stornieren).toHaveBeenCalledWith('s9', 'Falsche Flächen'))
    expect(await screen.findByTestId('vst-schluessel-meldung')).toHaveTextContent('storniert')
  })

  it('409 (Rechnungen verweisen auf den Schlüssel) wird unverändert gezeigt', async () => {
    const user = userEvent.setup()
    const text = 'Der Schlüssel kann nicht storniert werden: Rechnungen verweisen darauf (Quote-Snapshot der Freigabe).'
    api.liste.mockResolvedValue([schluessel({ id: 's9' })])
    api.stornieren.mockRejectedValue(fehler(409, text))
    rendere()
    await screen.findByTestId('vst-schluessel-vorlaeufig-quote')
    await user.click(screen.getByRole('button', { name: 'Schlüssel stornieren' }))
    const dialog = screen.getByRole('dialog', { name: 'Schlüssel stornieren' })
    await user.type(within(dialog).getByLabelText(/Begründung/), 'Test')
    await user.click(within(dialog).getByRole('button', { name: 'Schlüssel stornieren' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(text)
  })
})
