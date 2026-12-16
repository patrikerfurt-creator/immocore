import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, within, fireEvent, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { VorsteuerAufteilung } from './VorsteuerAufteilung'
import { vorsteuerSchluesselApi } from '../../api/vorsteuerSchluessel'
import { vorsteuerAusgleichApi } from '../../api/vorsteuerAusgleich'
import { useObjektStore } from '../../stores/objekt'
import { AUSGLEICH_VERALTET_TEXT, NULLAUSGLEICH_TEXT } from './vorsteuerAufteilungHilfen'
import {
  JETZT, VORJAHR, ausgleichDetail, ausgleichListe, ausgleichVorschau, schluesselVorschau,
} from './vorsteuerAufteilung.testdaten'

/** Stufe 5c-5b: Seite „Vorsteuer-Aufteilung“, Abschnitt Jahresausgleich. */

vi.mock('../../api/vorsteuerSchluessel', () => ({
  vorsteuerSchluesselApi: { vorschau: vi.fn(), liste: vi.fn(), detail: vi.fn(), feststellen: vi.fn(), stornieren: vi.fn() },
}))
vi.mock('../../api/vorsteuerAusgleich', () => ({
  vorsteuerAusgleichApi: { vorschau: vi.fn(), liste: vi.fn(), detail: vi.fn(), verbuchen: vi.fn(), stornieren: vi.fn() },
}))

const api = vi.mocked(vorsteuerAusgleichApi)
const sApi = vi.mocked(vorsteuerSchluesselApi)

const E5_TEXT = 'Der Zeitraum 4. Quartal ist durch eine verbuchte Voranmeldung gesperrt. Weg: Voranmeldung stornieren → Ausgleich verbuchen → Voranmeldung als Berichtigung neu verbuchen.'

function fehler(status: number, text: string) {
  return { response: { status, data: { error: text } } }
}

function rendere() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}><VorsteuerAufteilung /></QueryClientProvider>)
}

/** Seite öffnen, Jahr auf das abgelaufene Vorjahr, Reiter „Jahresausgleich“. */
async function oeffneAusgleich(user: ReturnType<typeof userEvent.setup>) {
  rendere()
  fireEvent.change(await screen.findByLabelText('Jahr'), { target: { value: String(VORJAHR) } })
  await user.click(screen.getByRole('tab', { name: 'Jahresausgleich' }))
  await screen.findByTestId('vst-ausgleich-bereich')
}

async function oeffneVerbuchenDialog(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByRole('button', { name: 'Jahresausgleich verbuchen' }))
  return screen.getByRole('dialog', { name: 'Jahresausgleich verbuchen' })
}

beforeEach(() => {
  vi.clearAllMocks()
  useObjektStore.setState({ selectedId: 'o1', selectedName: 'Haus Test', selectedNummer: 'H1', selectedTyp: 'ZH' })
  sApi.vorschau.mockImplementation(async p => schluesselVorschau({ art: p.art, jahr: p.jahr }))
  sApi.liste.mockResolvedValue([])
  api.liste.mockResolvedValue([])
  api.vorschau.mockImplementation(async p => ausgleichVorschau({ jahr: p.jahr }))
  api.detail.mockResolvedValue(ausgleichDetail())
  api.verbuchen.mockResolvedValue(ausgleichDetail())
  api.stornieren.mockResolvedValue(ausgleichDetail({ status: 'storniert' }))
})

describe('Jahresausgleich — Vorschau', () => {
  it('lädt Liste und Vorschau zu Objekt/Jahr und zeigt Endquote, Summen, Bündel mit Soll/Haben-Klartext und Hash', async () => {
    const user = userEvent.setup()
    await oeffneAusgleich(user)
    const v = await screen.findByTestId('vst-ausgleich-vorschau')
    expect(api.liste).toHaveBeenCalledWith({ objekt: 'o1', jahr: VORJAHR })
    expect(api.vorschau).toHaveBeenCalledWith({ objekt: 'o1', jahr: VORJAHR })
    expect(within(v).getByTestId('vst-ausgleich-endquote')).toHaveTextContent('40,00 %')
    expect(within(v).getByTestId('vst-summe-gebucht')).toHaveTextContent('100,00')
    expect(within(v).getByTestId('vst-summe-soll')).toHaveTextContent('120,00')
    expect(within(v).getByTestId('vst-summe-differenz')).toHaveTextContent('+20,00')
    const buendel = within(v).getAllByTestId('vst-buendel')
    expect(buendel).toHaveLength(2)
    expect(buendel[0]).toHaveAttribute('data-richtung', 'soll_1576')
    expect(within(buendel[0]).getByTestId('vst-buendel-buchung')).toHaveTextContent('Soll 1576 / Haben 50100 · 19,00')
    expect(within(buendel[1]).getByTestId('vst-buendel-buchung')).toHaveTextContent('Soll 50200 / Haben 1576 · 1,00')
    expect(within(v).getByTestId('vst-ausgleich-hash')).toHaveTextContent('hash-a1')
    expect(screen.getByRole('button', { name: 'Jahresausgleich verbuchen' })).toBeEnabled()
  })

  it('Positionen: Rechnung, Bewegung, Quoten, Soll/Ist, Differenz; Summenzeile; Container scrollbar; sortierbar', async () => {
    const user = userEvent.setup()
    await oeffneAusgleich(user)
    const container = await screen.findByTestId('vst-positionen')
    expect(container.className).toContain('max-h-96')
    expect(container.className).toContain('overflow-auto')
    let zeilen = within(container).getAllByTestId('vst-position')
    expect(zeilen).toHaveLength(2)
    // Standard: nach Rechnungsnummer aufsteigend (RE-050 vor RE-100)
    expect(zeilen[0]).toHaveTextContent('RE-050')
    expect(zeilen[0]).toHaveTextContent('Skonto')
    expect(zeilen[1]).toHaveTextContent('RE-100')
    expect(zeilen[1]).toHaveTextContent('Freigabe')
    expect(zeilen[1]).toHaveTextContent('30,00 %')
    expect(zeilen[1]).toHaveTextContent('57,00')
    expect(zeilen[1]).toHaveTextContent('76,00')
    expect(zeilen[1]).toHaveTextContent('+19,00')
    expect(within(container).getByTestId('vst-positionen-summe')).toHaveTextContent('+20,00')

    await user.click(within(container).getByRole('button', { name: /Differenz/ }))   // aufsteigend: -1 vor 19
    zeilen = within(container).getAllByTestId('vst-position')
    expect(zeilen[0]).toHaveTextContent('-1,00')
    await user.click(within(container).getByRole('button', { name: /Differenz/ }))   // absteigend
    zeilen = within(container).getAllByTestId('vst-position')
    expect(zeilen[0]).toHaveTextContent('+19,00')
  })

  it('Hindernis: rot, im Klartext, Verbuchen-Button deaktiviert', async () => {
    const user = userEvent.setup()
    api.vorschau.mockImplementation(async p => ausgleichVorschau({
      jahr: p.jahr, verbuchbar: false, hindernisse: ['Für 2026 ist noch kein endgültiger Vorsteuer-Schlüssel festgestellt.'],
    }))
    await oeffneAusgleich(user)
    const h = await screen.findByTestId('vst-ausgleich-hindernisse')
    expect(h).toHaveTextContent('noch kein endgültiger Vorsteuer-Schlüssel')
    expect(h.className).toContain('bg-red-50')
    expect(screen.getByRole('button', { name: 'Jahresausgleich verbuchen' })).toBeDisabled()
  })

  it('Hinweise erscheinen gelb und blockieren nicht', async () => {
    const user = userEvent.setup()
    api.vorschau.mockImplementation(async p => ausgleichVorschau({ jahr: p.jahr, hinweise: ['Die Endquote weicht um mehr als 5 Prozentpunkte von der Ist-Quote ab.'] }))
    await oeffneAusgleich(user)
    const h = await screen.findByTestId('vst-ausgleich-hinweise')
    expect(h).toHaveTextContent('weicht um mehr als 5 Prozentpunkte')
    expect(h.className).toContain('bg-amber-50')
    expect(screen.getByRole('button', { name: 'Jahresausgleich verbuchen' })).toBeEnabled()
  })

  it('Nullausgleich: verständlicher Text, keine Buchung angekündigt', async () => {
    const user = userEvent.setup()
    api.vorschau.mockImplementation(async p => ausgleichVorschau({
      jahr: p.jahr, summe_differenz: '0.00', summe_vst_soll: '100.00',
      buendel: [{ kontonummer: '50100', ust_satz: '19.00', differenz: '0.00', richtung: null, betrag: '0.00', anzahl_positionen: 2 }],
    }))
    await oeffneAusgleich(user)
    expect(await screen.findByTestId('vst-nullausgleich')).toHaveTextContent(NULLAUSGLEICH_TEXT)
    expect(NULLAUSGLEICH_TEXT).toBe('Keine Differenz — es werden keine Buchungen erzeugt; der Nachweis der Aufteilung wird gespeichert.')
    expect(screen.getByTestId('vst-buendel-buchung')).toHaveTextContent('keine Buchung')
    const dialog = await oeffneVerbuchenDialog(user)
    expect(within(dialog).getByTestId('vst-verbuchen-null')).toHaveTextContent(NULLAUSGLEICH_TEXT)
    expect(within(dialog).queryByTestId('vst-verbuchen-buchungen')).not.toBeInTheDocument()
  })

  it('Fehler der Vorschau (400) wird lesbar angezeigt', async () => {
    const user = userEvent.setup()
    api.vorschau.mockRejectedValue(fehler(400, 'Vorsteuerlogik nur bei ZH/SEV mit Umsatzsteuer.'))
    await oeffneAusgleich(user)
    expect(await screen.findByText('Vorsteuerlogik nur bei ZH/SEV mit Umsatzsteuer.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Jahresausgleich verbuchen' })).toBeDisabled()
  })
})

describe('Jahresausgleich — Verbuchen', () => {
  it('Bestätigungsdialog nennt die Buchungen und den Voranmeldungs-Hinweis; sendet objekt/jahr/vorschau_hash und zeigt das Ergebnis', async () => {
    const user = userEvent.setup()
    await oeffneAusgleich(user)
    const dialog = await oeffneVerbuchenDialog(user)
    const knopf = within(dialog).getByRole('button', { name: 'Verbindlich verbuchen' })
    const buchungen = await within(dialog).findByTestId('vst-verbuchen-buchungen')
    expect(buchungen).toHaveTextContent('Soll 1576 / Haben 50100')
    expect(buchungen).toHaveTextContent('Soll 50200 / Haben 1576')
    expect(within(dialog).getByTestId('vst-verbuchen-voranmeldung-hinweis')).toHaveTextContent('Dezembers bzw. des 4. Quartals')
    expect(knopf).toBeDisabled()                                   // erst nach „geprüft“
    await user.click(within(dialog).getByRole('checkbox', { name: 'Ich habe die Vorschau geprüft' }))
    expect(knopf).toBeEnabled()

    api.liste.mockResolvedValue([ausgleichListe()])                // nach dem Verbuchen existiert der Ausgleich
    await user.click(knopf)
    await waitFor(() => expect(api.verbuchen).toHaveBeenCalledTimes(1))
    expect(api.verbuchen).toHaveBeenCalledWith({ objekt: 'o1', jahr: VORJAHR, vorschau_hash: 'hash-a1' })

    const ergebnis = await screen.findByTestId('vst-ausgleich-ergebnis')
    expect(ergebnis).toHaveTextContent(`VSTA-${VORJAHR}-H1`)
    expect(ergebnis).toHaveTextContent('+20,00')
    expect(ergebnis).toHaveTextContent(`VSTA-${VORJAHR}-H1-01: Soll 1576 / Haben 50100`)
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(await screen.findByTestId('vst-ausgleich-aktiv')).toBeInTheDocument()
  })

  it('409 (veraltete Vorschau): nichts verbucht, Dialog zu, Vorschau wird neu geladen, Meldung sichtbar', async () => {
    const user = userEvent.setup()
    api.verbuchen.mockRejectedValue(fehler(409, 'Die Vorschau ist veraltet — bitte neu laden.'))
    await oeffneAusgleich(user)
    const dialog = await oeffneVerbuchenDialog(user)
    await user.click(await within(dialog).findByRole('checkbox', { name: 'Ich habe die Vorschau geprüft' }))
    const vorher = api.vorschau.mock.calls.length
    await user.click(within(dialog).getByRole('button', { name: 'Verbindlich verbuchen' }))
    expect(await screen.findByTestId('vst-ausgleich-info')).toHaveTextContent(AUSGLEICH_VERALTET_TEXT)
    await waitFor(() => expect(api.vorschau.mock.calls.length).toBeGreaterThan(vorher))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(screen.queryByTestId('vst-ausgleich-ergebnis')).not.toBeInTheDocument()
    expect(api.verbuchen).toHaveBeenCalledTimes(1)
  })

  it('409 (bereits verbucht): Backend-Text bleibt lesbar, Daten werden neu geladen', async () => {
    const user = userEvent.setup()
    api.verbuchen.mockRejectedValue(fehler(409, 'Für 2026 ist bereits ein Jahresausgleich verbucht.'))
    await oeffneAusgleich(user)
    const dialog = await oeffneVerbuchenDialog(user)
    await user.click(await within(dialog).findByRole('checkbox', { name: 'Ich habe die Vorschau geprüft' }))
    api.liste.mockResolvedValue([ausgleichListe()])
    await user.click(within(dialog).getByRole('button', { name: 'Verbindlich verbuchen' }))
    const info = await screen.findByTestId('vst-ausgleich-info')
    expect(info).toHaveTextContent('Für 2026 ist bereits ein Jahresausgleich verbucht.')
    expect(info).toHaveTextContent('Die Daten wurden neu geladen.')
    expect(await screen.findByTestId('vst-ausgleich-aktiv')).toBeInTheDocument()
  })

  it('400 (E5-Sperre): Klartext mit dem Weg über die Voranmeldung steht unverändert im Dialog', async () => {
    const user = userEvent.setup()
    api.verbuchen.mockRejectedValue(fehler(400, E5_TEXT))
    await oeffneAusgleich(user)
    const dialog = await oeffneVerbuchenDialog(user)
    await user.click(await within(dialog).findByRole('checkbox', { name: 'Ich habe die Vorschau geprüft' }))
    await user.click(within(dialog).getByRole('button', { name: 'Verbindlich verbuchen' }))
    const alarm = await within(dialog).findByRole('alert')
    expect(alarm).toHaveTextContent(E5_TEXT)
    expect(alarm).toHaveTextContent('Voranmeldung stornieren → Ausgleich verbuchen → Voranmeldung als Berichtigung neu verbuchen')
    expect(screen.getByRole('dialog', { name: 'Jahresausgleich verbuchen' })).toBeInTheDocument()
    // Der Nutzer muss die Prüfung erneut bestätigen.
    expect(within(dialog).getByRole('checkbox', { name: 'Ich habe die Vorschau geprüft' })).not.toBeChecked()
  })
})

describe('Jahresausgleich — verbuchter Ausgleich', () => {
  beforeEach(() => {
    api.liste.mockResolvedValue([ausgleichListe()])
  })

  it('zeigt Detail mit Buchungen (Belegnr/Konten/Betrag/Datum), Positionen, Ergebnis-Hinweisen; keine Vorschau, kein Verbuchen', async () => {
    const user = userEvent.setup()
    await oeffneAusgleich(user)
    const aktiv = await screen.findByTestId('vst-ausgleich-aktiv')
    expect(aktiv).toHaveTextContent('Jahresausgleich')
    expect(aktiv).toHaveTextContent(`Beleg VSTA-${VORJAHR}-H1`)
    expect(api.detail).toHaveBeenCalledWith('a1')
    const buchungen = await within(aktiv).findAllByTestId('vst-buchung')
    expect(buchungen).toHaveLength(2)
    expect(buchungen[0]).toHaveTextContent(`VSTA-${VORJAHR}-H1-01`)
    expect(buchungen[0]).toHaveTextContent('Soll 1576 / Haben 50100')
    expect(buchungen[0]).toHaveTextContent('19,00')
    expect(buchungen[0]).toHaveTextContent(`31.12.${VORJAHR}`)
    expect(within(aktiv).getAllByTestId('vst-position')).toHaveLength(2)
    expect(within(aktiv).getByTestId('vst-detail-hinweise')).toHaveTextContent('Hinweis beim Verbuchen')
    expect(within(aktiv).getByTestId('vst-ausgleich-endquote')).toHaveTextContent('40,00 %')
    expect(api.vorschau).not.toHaveBeenCalled()
    expect(screen.queryByRole('button', { name: 'Jahresausgleich verbuchen' })).not.toBeInTheDocument()
  })

  it('Nullausgleich im Detail: Erklärtext statt Buchungen', async () => {
    const user = userEvent.setup()
    api.detail.mockResolvedValue(ausgleichDetail({ buchungen: [], summe_differenz: '0.00' }))
    await oeffneAusgleich(user)
    expect(await screen.findByTestId('vst-nullausgleich')).toHaveTextContent(NULLAUSGLEICH_TEXT)
    expect(screen.queryByTestId('vst-buchung')).not.toBeInTheDocument()
  })

  it('Storno: Pflichtgrund, Hinweis auf Gegenbuchungen und Sperren, sendet Id und Grund', async () => {
    const user = userEvent.setup()
    await oeffneAusgleich(user)
    await screen.findByTestId('vst-ausgleich-detail')
    await user.click(screen.getByRole('button', { name: 'Ausgleich stornieren' }))
    const dialog = screen.getByRole('dialog', { name: 'Ausgleich stornieren' })
    expect(within(dialog).getByTestId('vst-ausgleich-storno-hinweis')).toHaveTextContent('Gegenbuchungen')
    expect(within(dialog).getByTestId('vst-ausgleich-storno-hinweis')).toHaveTextContent('Zeitraumsperren')
    const knopf = within(dialog).getByRole('button', { name: 'Ausgleich stornieren' })
    expect(knopf).toBeDisabled()
    await user.type(within(dialog).getByLabelText(/Begründung/), '  ')
    expect(knopf).toBeDisabled()
    await user.type(within(dialog).getByLabelText(/Begründung/), ' Endquote war falsch ')
    expect(knopf).toBeEnabled()
    api.liste.mockResolvedValue([ausgleichListe({ status: 'storniert', storno_grund: 'Endquote war falsch' })])
    await user.click(knopf)
    await waitFor(() => expect(api.stornieren).toHaveBeenCalledWith('a1', 'Endquote war falsch'))
    expect(await screen.findByTestId('vst-ausgleich-meldung')).toHaveTextContent('storniert')
    // Danach ist wieder eine Vorschau mit Verbuchen möglich.
    expect(await screen.findByRole('button', { name: 'Jahresausgleich verbuchen' })).toBeInTheDocument()
  })

  it('Storno-Fehler (400, Zeitraumsperre) bleibt als Klartext im Dialog', async () => {
    const user = userEvent.setup()
    api.stornieren.mockRejectedValue(fehler(400, E5_TEXT))
    await oeffneAusgleich(user)
    await screen.findByTestId('vst-ausgleich-detail')
    await user.click(screen.getByRole('button', { name: 'Ausgleich stornieren' }))
    const dialog = screen.getByRole('dialog', { name: 'Ausgleich stornieren' })
    await user.type(within(dialog).getByLabelText(/Begründung/), 'Test')
    await user.click(within(dialog).getByRole('button', { name: 'Ausgleich stornieren' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(E5_TEXT)
  })
})

describe('Jahresausgleich — Historie', () => {
  it('zeigt stornierte Ausgleiche mit Grund und die ersetzt-Beziehung zwischen Vorgänger und Nachfolger', async () => {
    const user = userEvent.setup()
    api.liste.mockResolvedValue([
      ausgleichListe({ id: 'a2', belegnr: `VSTA-${VORJAHR}-H1-NEU`, ersetzt_id: 'a1' }),
      ausgleichListe({ id: 'a1', status: 'storniert', storno_grund: 'Schlüssel war falsch', storniert_von_name: 'Chef', storniert_am: `${JETZT}-02-01T08:00:00Z` }),
    ])
    await oeffneAusgleich(user)
    await user.click(await screen.findByRole('button', { name: /Historie \(2\)/ }))
    const zeilen = screen.getAllByTestId('vst-ausgleich-historie-zeile')
    expect(zeilen).toHaveLength(2)
    expect(zeilen[0]).toHaveAttribute('data-status', 'verbucht')
    expect(within(zeilen[0]).getByTestId('vst-ausgleich-ersetzt')).toHaveTextContent(`ersetzt den stornierten Ausgleich VSTA-${VORJAHR}-H1`)
    expect(zeilen[1]).toHaveAttribute('data-status', 'storniert')
    expect(within(zeilen[1]).getByTestId('vst-ausgleich-historie-storno')).toHaveTextContent('Schlüssel war falsch')
    expect(zeilen[1]).toHaveTextContent(`ersetzt durch Ausgleich VSTA-${VORJAHR}-H1-NEU`)
  })

  it('ohne verbuchten Ausgleich (nur stornierter) bleibt die Vorschau mit Verbuchen verfügbar', async () => {
    const user = userEvent.setup()
    api.liste.mockResolvedValue([ausgleichListe({ status: 'storniert', storno_grund: 'x' })])
    await oeffneAusgleich(user)
    expect(await screen.findByRole('button', { name: 'Jahresausgleich verbuchen' })).toBeEnabled()
    expect(screen.queryByTestId('vst-ausgleich-aktiv')).not.toBeInTheDocument()
  })
})
