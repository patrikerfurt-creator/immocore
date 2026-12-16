import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, within, fireEvent } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { UStVoranmeldung } from './UStVoranmeldung'
import { VERBUCHEN_BUCHUNGSSATZ, ZAHLLAST_FORMEL } from './ustVoranmeldungHilfen'
import { ustFinanzamtZahlungApi, ustVoranmeldungApi } from '../../api/ustVoranmeldung'
import type { UStAuswertung, UStVorschau, UStVoranmeldung as VoranmeldungDaten } from '../../api/ustVoranmeldung'
import { useObjektStore } from '../../stores/objekt'

/**
 * Stufe 5b-3, Frontend: Vorsteuer in der USt-Voranmeldung — Kz 66 (nur Steuer-Spalte), Kz 83, Abstimmung 7a–7g
 * (7d/7f = Hinweis, 7e/7g = Warnung bei Abweichung; Stufe 5c-5a ergänzt 7e–7g), neue Hinweise, Vorsteuer/Zahllast/Erstattung in der
 * Vorschau und im Buchungssatz.
 */

vi.mock('../../api/ustVoranmeldung', () => ({
  ustVoranmeldungApi: {
    auswertung: vi.fn(), auswertungExport: vi.fn(), vorschau: vi.fn(), liste: vi.fn(), detail: vi.fn(),
    verbuchen: vi.fn(), stornieren: vi.fn(), berichtigen: vi.fn(),
  },
  ustFinanzamtZahlungApi: { liste: vi.fn(), stornieren: vi.fn() },
}))

const api = vi.mocked(ustVoranmeldungApi)
const zApi = vi.mocked(ustFinanzamtZahlungApi)

const HINWEIS_AUFTEILUNG = 'Gemeinkosten ohne Vorsteuerabzug in gemischt genutzten Objekten: 2 Rechnungen, Σ USt 57.00 — bewusst „Kein Vorsteuerabzug“ (Aufteilung nach § 15 Abs. 4 UStG nur über „Vorsteuer anteilig“, derzeit noch nicht freigeschaltet (Freischaltung erst nach Klärung mit dem Steuerberater; Flag VORSTEUER_ANTEILIG_AKTIV)).'
const HINWEIS_NICHT_ENTHALTEN = 'Vorsteuer (Kz 66) enthält nur die Vorsteuer aus Eingangsrechnungen mit Vorsteuerabzug (Freigabe, Skonto-Korrektur, Gutschrift, Storno); bei „Vorsteuer anteilig“ (§ 15 Abs. 4 UStG) nur den nach der Quote abziehbaren Anteil. NICHT enthalten: Direktaufwand ohne Rechnung (E-Banking/Journal) und Wohnungskostenzuschüsse (WKZ) — auch in gemischt genutzten Objekten ohne anteiligen Abzug, Vorsteuer nach § 13b UStG, Einfuhrumsatzsteuer, der nicht abziehbare Anteil anteiliger Rechnungen und Rechnungen mit „Kein Vorsteuerabzug“ (auch Gemeinkosten in gemischt genutzten Objekten).'
const HINWEIS_DEPLOY = 'Vorsteuer wird ab Einführung der Stufe 5b aus Eingangsrechnungen mit Vorsteuerabzug erfasst; für Zeiträume davor ist Kz 66 unvollständig.'
const TEXT_7D = 'Hinweis: Vorsteuer evtl. nicht erfasst: 3 Buchungen, Σ brutto 357.00 (Ausgaben auf Aufwandskonten 50000–55999 ohne Eingangsrechnung). Sie sind nicht in Kz 66.'

const AUSWERTUNG: UStAuswertung = {
  objekte: [{ id: 'o1', bezeichnung: 'Haus Test', objektnummer: 'H1', objekt_typ: 'ZH', umsatzsteuer_pflichtig: true, versteuerung: 'soll' }],
  von: '2027-01-01', bis: '2027-03-31', zeitraum_art: 'quartal',
  zeilen: [
    { kz: '81', bezeichnung: 'Lieferungen und sonstige Leistungen zu 19 %', art: 'kennzahl', bemessungsgrundlage: '10000.00', bemessungsgrundlage_exakt: '10000.50', steuer: '1900.00', steuer_elster: '1900.00', ust_satz: '19', quelle: 'Hauptbuch' },
    { kz: '66', bezeichnung: 'Abziehbare Vorsteuerbeträge aus Rechnungen anderer Unternehmer', art: 'kennzahl', bemessungsgrundlage: null, bemessungsgrundlage_exakt: null, steuer: '190.00', steuer_elster: null, ust_satz: null, quelle: 'Hauptbuch: Beine auf 1576' },
    { kz: '83', bezeichnung: 'Beitrag des Objekts zur verbleibenden USt-Vorauszahlung (USt - Vorsteuer)', art: 'beitrag', bemessungsgrundlage: null, bemessungsgrundlage_exakt: null, steuer: '1710.00', steuer_elster: null, ust_satz: null, quelle: 'Summe minus Kz 66' },
  ],
  abstimmungen: [
    { nummer: 7, kennung: '7a', titel: 'Buchungen auf 1576 ohne Steuerschlüssel', status: 'ok', text: 'Keine Buchungen auf 1576 ohne Steuerschlüssel.', betrag: '0.00' },
    { nummer: 7, kennung: '7b', titel: 'Vorsteuer-Buchungen ohne Eingangsrechnung', status: 'fehler', text: 'Eine Vorsteuer-Buchung gehört zu keiner Eingangsrechnung.', betrag: '19.00' },
    { nummer: 7, kennung: '7c', titel: 'Vorsteuer gegen Rechnungen', status: 'warnung', text: 'Summe der Vorsteuer weicht von den Rechnungen ab.', betrag: '2.00' },
    { nummer: 7, kennung: '7d', titel: 'Ausgaben ohne Eingangsrechnung', status: 'ok', text: TEXT_7D, betrag: '357.00' },
  ],
  nachmeldungen: [],
  j2: { stichtag: '2027-03-31', hinweis: 'rechtlich ungeklärt', ist: [], soll: [], summe_ust_ist: '0.00', summe_ust_soll: '0.00' },
  hinweise: [HINWEIS_AUFTEILUNG, HINWEIS_NICHT_ENTHALTEN, HINWEIS_DEPLOY, 'Abgabefrist: 10.04.2027 (10. Tag nach Ablauf des Zeitraums).'],
  warnungen: [], offene_fragen: [], frist: '2027-04-10', frist_dauerfristverlaengerung: '2027-05-10',
}

function vorschau(extra: Partial<UStVorschau> = {}): UStVorschau {
  return {
    auswertung: AUSWERTUNG, vorschau_hash: 'hash-1', ust_betrag: '1900.00', vorsteuer_betrag: '190.00', zahllast: '1710.00',
    verbuchbar: true, hindernisse: [], hinweise: [], ...extra,
  }
}

function va(extra: Partial<VoranmeldungDaten> = {}): VoranmeldungDaten {
  return {
    id: 'va1', objekt_id: 'o1', objekt_bezeichnung: 'Haus Test', zeitraum_von: '2027-01-01', zeitraum_bis: '2027-03-31',
    zeitraum_art: 'quartal', versteuerung: 'soll', status: 'verbucht', berichtigung: false, ersetzt_id: null,
    kennzahlen: AUSWERTUNG, ust_betrag: '1900.00', vorsteuer_betrag: '190.00', zahllast: '1710.00', offener_betrag: '1710.00',
    vorschau_hash: 'hash-0', erstellt_von_name: 'Admin', erstellt_am: '2027-04-02T10:00:00Z',
    storniert_von_name: null, storniert_am: null, storno_grund: '', ...extra,
  }
}

function rendere() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}><UStVoranmeldung /></QueryClientProvider>)
}

async function werteAus(user: ReturnType<typeof userEvent.setup>) {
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

afterEach(() => { vi.restoreAllMocks() })

describe('USt-Voranmeldung — Kennzahlen Kz 66 / Kz 83', () => {
  it('Kz 66 ist eine echte Zeile mit Steuerbetrag und ohne Bemessungsgrundlage; Kz 83 als Beitrag', async () => {
    const user = userEvent.setup()
    rendere()
    await werteAus(user)
    const tabelle = await screen.findByRole('table', { name: 'Kennzahlen' })

    const kz66 = tabelle.querySelector('tr[data-kz="66"]') as HTMLElement
    expect(kz66).toBeTruthy()
    const zellen66 = within(kz66).getAllByRole('cell')
    expect(zellen66[0]).toHaveTextContent('66')
    expect(zellen66[1]).toHaveTextContent('Abziehbare Vorsteuerbeträge')
    expect(zellen66[2]).toHaveTextContent('—')                  // Bemessungsgrundlage: keine
    expect(zellen66[3]).toHaveTextContent('190,00 €')           // nur die Steuer-Spalte
    expect(zellen66[4]).toHaveTextContent('Beine auf 1576')

    const kz83 = tabelle.querySelector('tr[data-kz="83"]') as HTMLElement
    expect(kz83).toHaveAttribute('data-testid', 'ust-zeile-beitrag')
    const zellen83 = within(kz83).getAllByRole('cell')
    expect(zellen83[2]).toHaveTextContent('—')
    expect(zellen83[3]).toHaveTextContent('1.710,00 €')
    expect(kz83.className).toContain('font-semibold')
  })
})

describe('USt-Voranmeldung — Abstimmung 7a–7g', () => {
  it('alle vier Zeilen erscheinen mit Status-Farben; 7d (ok + „Hinweis:“) ist ein gestrichelter gelber Hinweis statt grün', async () => {
    const user = userEvent.setup()
    rendere()
    await werteAus(user)
    await screen.findByTestId('ust-abstimmungen')
    const sieben = screen.getAllByTestId('ust-abstimmung-7')
    expect(sieben).toHaveLength(4)
    const nach = (k: string) => sieben.find(e => e.getAttribute('data-kennung') === k) as HTMLElement

    expect(nach('7a')).toHaveAttribute('data-status', 'ok')
    expect(nach('7a').className).toContain('green')
    expect(within(nach('7a')).getByText('In Ordnung')).toBeInTheDocument()
    expect(nach('7b').className).toContain('red')
    expect(nach('7c').className).toContain('amber')

    const d = nach('7d')
    expect(d).toHaveAttribute('data-status', 'ok')
    expect(d).toHaveAttribute('data-hinweis', 'ja')
    expect(d.className).toContain('yellow')
    expect(d.className).toContain('border-dashed')
    expect(d.className).not.toContain('green')
    expect(within(d).getByText('Hinweis')).toBeInTheDocument()
    expect(within(d).queryByText('In Ordnung')).not.toBeInTheDocument()
    expect(within(d).getByText(TEXT_7D)).toBeInTheDocument()
    expect(within(d).getByText('357,00 €')).toBeInTheDocument()
  })

  it('7e (Warnung), 7f (ok + „Hinweis:“) und 7g (Warnung) der anteiligen Vorsteuer werden mit Status-Farbe, Beschriftung und Text dargestellt', async () => {
    const TEXT_7E = '2 Rechnung(en) mit „Vorsteuer anteilig“ im Zeitraum. Quote seit der Freigabe ersetzt bei 1 Rechnung(en): Rechnung R-1: Quote bei Freigabe 40.00 %, aktiver Schlüssel 2027 jetzt 35.00 %.'
    const TEXT_7F = 'Hinweis: Jahresausgleich für 2027 noch offen: 2027: Haus Test (2 Rechnung(en), abgezogene Vorsteuer Σ 76.00). Die Vorsteuer wurde mit der vorläufigen Quote abgezogen; die Berichtigung nach der endgültigen Quote erfolgt über den Jahresausgleich.'
    const TEXT_7G = '1 von 1 Jahresausgleich(en) weichen ab: Ausgleich 2027 (Verbucht): Hauptbuch 10.00, Nebenbuch 12.00.'
    api.auswertung.mockResolvedValue({
      ...AUSWERTUNG,
      abstimmungen: [
        { nummer: 7, kennung: '7e', titel: 'Quote anteiliger Vorsteuer (Plausibilität)', status: 'warnung', text: TEXT_7E, betrag: null },
        { nummer: 7, kennung: '7f', titel: 'Jahresausgleich der anteiligen Vorsteuer', status: 'ok', text: TEXT_7F, betrag: null },
        { nummer: 7, kennung: '7g', titel: 'Vorsteuer-Jahresausgleich: Beine (Hauptbuch) gegen Nebenbuch', status: 'warnung', text: TEXT_7G, betrag: '-2.00' },
      ],
    })
    const user = userEvent.setup()
    rendere()
    await werteAus(user)
    await screen.findByTestId('ust-abstimmungen')
    const sieben = screen.getAllByTestId('ust-abstimmung-7')
    expect(sieben).toHaveLength(3)
    const nach = (k: string) => sieben.find(e => e.getAttribute('data-kennung') === k) as HTMLElement

    const e7 = nach('7e')
    expect(e7).toHaveAttribute('data-status', 'warnung')
    expect(e7.className).toContain('amber')
    expect(e7).not.toHaveAttribute('data-hinweis')
    expect(within(e7).getByText('Warnung')).toBeInTheDocument()
    expect(within(e7).getByText(TEXT_7E)).toBeInTheDocument()

    const f7 = nach('7f')
    expect(f7).toHaveAttribute('data-status', 'ok')
    expect(f7).toHaveAttribute('data-hinweis', 'ja')
    expect(f7.className).toContain('yellow')
    expect(f7.className).toContain('border-dashed')
    expect(f7.className).not.toContain('green')
    expect(within(f7).getByText('Hinweis')).toBeInTheDocument()
    expect(within(f7).queryByText('In Ordnung')).not.toBeInTheDocument()
    expect(within(f7).getByText(TEXT_7F)).toBeInTheDocument()

    const g7 = nach('7g')
    expect(g7).toHaveAttribute('data-status', 'warnung')
    expect(g7.className).toContain('amber')
    expect(within(g7).getByText('Warnung')).toBeInTheDocument()
    expect(within(g7).getByText(TEXT_7G)).toBeInTheDocument()
    expect(within(g7).getByText(/2,00.€/)).toBeInTheDocument()
  })

  it('7e/7f ohne Auffälligkeit (Status ok, kein „Hinweis:“-Präfix) sind grün', async () => {
    api.auswertung.mockResolvedValue({
      ...AUSWERTUNG,
      abstimmungen: [
        { nummer: 7, kennung: '7e', titel: 'Quote anteiliger Vorsteuer (Plausibilität)', status: 'ok', text: 'Keine Rechnungen mit „Vorsteuer anteilig“ mit Freigabe im Zeitraum.', betrag: null },
        { nummer: 7, kennung: '7f', titel: 'Jahresausgleich der anteiligen Vorsteuer', status: 'ok', text: 'Kein Jahresausgleich der anteiligen Vorsteuer offen (oder noch nicht fällig).', betrag: null },
      ],
    })
    const user = userEvent.setup()
    rendere()
    await werteAus(user)
    await screen.findByTestId('ust-abstimmungen')
    const sieben = screen.getAllByTestId('ust-abstimmung-7')
    expect(sieben).toHaveLength(2)
    for (const e of sieben) {
      expect(e.className).toContain('green')
      expect(e).not.toHaveAttribute('data-hinweis')
      expect(within(e).getByText('In Ordnung')).toBeInTheDocument()
    }
  })

  it('andere ok-Abstimmungen ohne „Hinweis:“-Präfix bleiben grün', async () => {
    api.auswertung.mockResolvedValue({
      ...AUSWERTUNG,
      abstimmungen: [{ nummer: 7, kennung: '7d', titel: 'Ausgaben', status: 'ok', text: 'Keine Ausgaben auf Aufwandskonten ohne Eingangsrechnung im Zeitraum.', betrag: '0.00' }],
    })
    const user = userEvent.setup()
    rendere()
    await werteAus(user)
    const e = await screen.findByTestId('ust-abstimmung-7')
    expect(e.className).toContain('green')
    expect(e).not.toHaveAttribute('data-hinweis')
  })
})

describe('USt-Voranmeldung — Hinweise zur Vorsteuer', () => {
  it('Aufteilung offen, nicht enthaltene Vorsteuer und Einführungs-Text stehen im Hinweis-Block', async () => {
    const user = userEvent.setup()
    rendere()
    await werteAus(user)
    const block = await screen.findByTestId('ust-hinweise')
    expect(within(block).getByText(HINWEIS_AUFTEILUNG)).toBeInTheDocument()
    expect(within(block).getByText(HINWEIS_NICHT_ENTHALTEN)).toBeInTheDocument()
    expect(within(block).getByText(HINWEIS_DEPLOY)).toBeInTheDocument()
    expect(within(block).getByText(/Abgabefrist: 10\.04\.2027/)).toBeInTheDocument()
  })
})

describe('USt-Voranmeldung — Verbuchen: Vorsteuer, Zahllast, Buchungssatz', () => {
  async function oeffneVerbuchen() {
    const user = userEvent.setup()
    rendere()
    await werteAus(user)
    await user.click(await screen.findByRole('button', { name: 'Voranmeldung verbuchen' }))
    const dialog = await screen.findByRole('dialog', { name: 'Voranmeldung verbuchen' })
    await within(dialog).findByTestId('ust-vorschau')
    return dialog
  }

  it('Vorschau zeigt USt, Vorsteuer und Zahllast (USt − Vorsteuer); Buchungssatz nennt zusätzlich Soll 1780 / Haben 1576', async () => {
    const dialog = await oeffneVerbuchen()
    expect(within(dialog).getByTestId('ust-vorschau-ust')).toHaveTextContent('1.900,00')
    expect(within(dialog).getByTestId('ust-vorschau-vorsteuer')).toHaveTextContent('190,00')
    expect(within(dialog).getByTestId('ust-vorschau-zahllast')).toHaveTextContent('1.710,00')
    expect(within(dialog).getByText('Zahllast')).toBeInTheDocument()
    expect(within(dialog).getByTestId('ust-vorschau-formel')).toHaveTextContent(ZAHLLAST_FORMEL)

    expect(within(dialog).getByText(VERBUCHEN_BUCHUNGSSATZ)).toBeInTheDocument()
    const zusatz = within(dialog).getByTestId('ust-verbuchen-vorsteuer-buchungssatz')
    expect(zusatz).toHaveTextContent(/Soll 1780.*\/ Haben 1576.*= Vorsteuer 190,00.€/)
  })

  it('Erstattung (Zahllast < 0) ist klar als „Erstattung“ mit Betrag ohne Minus beschriftet', async () => {
    api.vorschau.mockResolvedValue(vorschau({ ust_betrag: '100.00', vorsteuer_betrag: '190.00', zahllast: '-90.00' }))
    const dialog = await oeffneVerbuchen()
    expect(within(dialog).queryByText('Zahllast')).not.toBeInTheDocument()
    expect(within(dialog).getByText('Erstattung')).toBeInTheDocument()
    expect(within(dialog).getByTestId('ust-vorschau-zahllast')).toHaveTextContent(/^90,00.€$/)
    expect(within(dialog).getByTestId('ust-verbuchen-vorsteuer-buchungssatz')).toHaveTextContent(/Soll 1780.*Haben 1576/)
  })

  it('ohne Vorsteuer (0,00): kein zusätzlicher Buchungssatz', async () => {
    api.vorschau.mockResolvedValue(vorschau({ vorsteuer_betrag: '0.00', zahllast: '1900.00' }))
    const dialog = await oeffneVerbuchen()
    expect(within(dialog).queryByTestId('ust-verbuchen-vorsteuer-buchungssatz')).not.toBeInTheDocument()
    expect(within(dialog).getByTestId('ust-vorschau-zahllast')).toHaveTextContent('1.900,00')
  })

  it('negative Vorsteuer (Gutschriften überwiegen): Beine getauscht beschrieben', async () => {
    api.vorschau.mockResolvedValue(vorschau({ vorsteuer_betrag: '-40.00', zahllast: '1940.00' }))
    const dialog = await oeffneVerbuchen()
    expect(within(dialog).getByTestId('ust-verbuchen-vorsteuer-buchungssatz'))
      .toHaveTextContent(/Soll 1576.*Haben 1780.*40,00.€.*Beine getauscht/)
  })
})

describe('USt-Voranmeldung — Berichtigen und Liste mit Vorsteuer', () => {
  it('Berichtigen-Dialog zeigt Vorsteuer, Zahllast und den Buchungssatz zur Vorsteuer', async () => {
    api.liste.mockResolvedValue([va()])
    api.vorschau.mockResolvedValue(vorschau({ verbuchbar: false, hindernisse: ['bereits verbucht'] }))
    const user = userEvent.setup()
    rendere()
    const karte = await screen.findByTestId('ust-va')
    await user.click(within(karte).getByRole('button', { name: 'Berichtigen' }))
    const dialog = await screen.findByRole('dialog', { name: 'Voranmeldung berichtigen' })
    await within(dialog).findByTestId('ust-vorschau')
    expect(within(dialog).getByTestId('ust-vorschau-vorsteuer')).toHaveTextContent('190,00')
    expect(within(dialog).getByTestId('ust-vorschau-zahllast')).toHaveTextContent('1.710,00')
    expect(within(dialog).getByTestId('ust-berichtigen-vorsteuer-buchungssatz')).toHaveTextContent(/Soll 1780.*Haben 1576/)
  })

  it('Voranmeldung in der Liste: Zahllast nach Vorsteuer; Details nennen Umsatzsteuer, Vorsteuer und Erstattung', async () => {
    api.liste.mockResolvedValue([
      va(),
      va({ id: 'va2', ust_betrag: '100.00', vorsteuer_betrag: '190.00', zahllast: '-90.00', offener_betrag: '-90.00' }),
    ])
    const user = userEvent.setup()
    rendere()
    const karten = await screen.findAllByTestId('ust-va')
    expect(within(karten[0]).getByTestId('ust-va-zahllast')).toHaveTextContent('1.710,00')
    expect(within(karten[1]).getByText('Erstattung:')).toBeInTheDocument()
    expect(within(karten[1]).getByTestId('ust-va-zahllast')).toHaveTextContent('90,00')
    await user.click(within(karten[1]).getByRole('button', { name: 'Details' }))
    expect(within(karten[1]).getByTestId('ust-va-details')).toHaveTextContent(/Umsatzsteuer 100,00.€ · Vorsteuer 190,00.€ · Erstattung 90,00.€/)
  })
})
