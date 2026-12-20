import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, within, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { BKAbrechnungDetail } from './BKAbrechnungDetail'
import { mietBkAbrechnungApi, type BKKostenposition } from '../../../api/mietBkAbrechnung'
import { mietBkStammdatenApi } from '../../../api/mietBkStammdaten'
import { wirtschaftsjahreApi } from '../../../api/wirtschaftsjahre'
import { HINWEIS_ABLEITUNG_VERWORFEN } from './bkMieter'
import { abrechnung, detail, hinweis, kostenartenListe, mieter, stammdaten, verbuchungsvorschau, vorschau } from './bkMieter.testdaten'

vi.mock('../../../api/mietBkAbrechnung', () => ({
  mietBkAbrechnungApi: {
    detail: vi.fn(), liste: vi.fn(), vorschau: vi.fn(), ermittleKosten: vi.fn(), ermittleAbschnitte: vi.fn(), positionAnlegen: vi.fn(),
    positionLoeschen: vi.fn(), externeVerteilung: vi.fn(), altsystemVorauszahlung: vi.fn(), berechne: vi.fn(), pruefen: vi.fn(),
    pruefungZuruecknehmen: vi.fn(), zuruecksetzen: vi.fn(), loeschen: vi.fn(), verbuchungsvorschau: vi.fn(), verbuchen: vi.fn(), korrektur: vi.fn(),
    stornieren: vi.fn(),
  },
}))
vi.mock('../../../api/mietBkStammdaten', () => ({ mietBkStammdatenApi: { stammdaten: vi.fn(), kostenarten: vi.fn() } }))
vi.mock('../../../api/wirtschaftsjahre', () => ({ wirtschaftsjahreApi: { list: vi.fn() } }))
vi.mock('../../../api/mietvertraege', () => ({ mietvertraegeApi: { get: vi.fn(), update: vi.fn(), list: vi.fn() } }))
vi.mock('../../../api/me', () => ({ useIstSuperuser: () => false }))
vi.mock('./BKVertragDialogLader', () => ({
  BKVertragDialogLader: ({ mietvertragId }: { mietvertragId: string }) => <div data-testid="vertrag-dialog">{mietvertragId}</div>,
}))

const api = vi.mocked(mietBkAbrechnungApi)

function Ort() {
  const l = useLocation()
  return <span data-testid="ort">{l.pathname}{l.search}</span>
}
function rendere(pfad = '/abrechnung-wp/bk-mieter/ab1') {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[pfad]}>
        <Routes>
          <Route path="/abrechnung-wp/bk-mieter/:id" element={<BKAbrechnungDetail />} />
          <Route path="/abrechnung-wp/bk-mieter" element={<span data-testid="listenseite" />} />
        </Routes>
        <Ort />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

const position = (o: Partial<BKKostenposition> = {}): BKKostenposition => ({
  id: 'p1', abrechnung: 'ab1', kostenart: 'ka1', kostenart_code: 'grundsteuer', kostenart_bezeichnung: 'Grundsteuer', kontonummer: '50100',
  bezeichnung: '50100 Grundsteuer', quelle: 'buchungen', betrag_netto: '1000.00', ust_beleg: '0.00', betrag_brutto: '1000.00', vorsteuer_kz_info: '',
  schluessel: 'flaeche', umlegen: true, begruendung: '', herkunft: { summe_gebucht: '1000.00', abweichung: { betrag: '0.00', gruende: [] } },
  erstellt_von: 1, erstellt_am: '2027-01-01T00:00:00Z', ...o,
})

beforeEach(() => {
  vi.clearAllMocks()
  api.detail.mockResolvedValue(detail())
  api.liste.mockResolvedValue([abrechnung()])
  api.vorschau.mockResolvedValue(vorschau())
  api.verbuchungsvorschau.mockResolvedValue(verbuchungsvorschau())
  vi.mocked(mietBkStammdatenApi.stammdaten).mockResolvedValue(stammdaten())
  vi.mocked(mietBkStammdatenApi.kostenarten).mockResolvedValue(kostenartenListe())
  vi.mocked(wirtschaftsjahreApi.list).mockResolvedValue([])
})

const aktiverSchritt = () => screen.getByRole('button', { current: 'step' })

describe('BKAbrechnungDetail: Start-Schritt und Kopf', () => {
  it.each([
    ['entwurf ohne Positionen', {}, 'bk-schritt-kosten'],
    ['entwurf mit Positionen', { kostenpositionen: [position()] }, 'bk-schritt-vorschau'],
    ['berechnet', { status: 'berechnet' as const }, 'bk-schritt-pruefen'],
  ])('%s', async (_n, o, erwartet) => {
    api.detail.mockResolvedValue(detail(o))
    rendere()
    expect(await screen.findByTestId(erwartet)).toBeInTheDocument()
  })

  it('geprüft: Schritt „Verbuchen“; verbucht: „Versand“', async () => {
    api.detail.mockResolvedValue(detail({ status: 'geprueft' }))
    const { unmount } = rendere()
    await screen.findByTestId('bk-schritt-verbuchen')
    expect(aktiverSchritt()).toHaveTextContent('Verbuchen')
    unmount()
    api.detail.mockResolvedValue(detail({ status: 'verbucht' }))
    rendere()
    await screen.findByTestId('bk-schritt-versand')
    expect(aktiverSchritt()).toHaveTextContent('Versand')
  })

  it('?schritt= wählt den Schritt, die Schrittleiste wechselt ihn', async () => {
    const user = userEvent.setup()
    rendere('/abrechnung-wp/bk-mieter/ab1?schritt=zeitraum')
    expect(await screen.findByTestId('bk-schritt-zeitraum')).toBeInTheDocument()
    await user.click(screen.getByTestId('bk-leiste-nutzer'))
    expect(await screen.findByTestId('bk-schritt-nutzer')).toBeInTheDocument()
    expect(screen.getByTestId('ort')).toHaveTextContent('schritt=nutzer')
  })

  it('Kopf: Version, Status, Fristampel; ab V2 Link „Korrektur zu V1“; ersetzt: Link auf die Folgeversion; storniert: roter Kasten', async () => {
    api.detail.mockResolvedValue(detail({ version: 2, ersetzt: 'ab0', status: 'verbucht', abrechnungsdatum: '2027-03-01', verbucht_am: '2027-03-02T10:00:00Z' }))
    const { unmount } = rendere()
    expect(await screen.findByTestId('bk-version')).toHaveTextContent('V2')
    expect(screen.getByTestId('bk-status')).toHaveTextContent('Verbucht')
    expect(screen.getByTestId('bk-frist')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Korrektur zu V1' })).toHaveAttribute('href', '/abrechnung-wp/bk-mieter/ab0')
    expect(screen.getByTestId('bk-kopf-daten')).toHaveTextContent('Abrechnungsdatum 01.03.2027')
    unmount()

    api.detail.mockResolvedValue(detail({ status: 'ersetzt', ersetzt_durch: 'ab2' }))
    api.liste.mockResolvedValue([abrechnung({ status: 'ersetzt', ersetzt_durch: 'ab2' }), abrechnung({ id: 'ab2', version: 2, ersetzt: 'ab1', status: 'verbucht' })])
    const zweiter = rendere()
    expect(await screen.findByRole('link', { name: 'V2' })).toHaveAttribute('href', '/abrechnung-wp/bk-mieter/ab2')
    expect(screen.getByTestId('bk-frist')).toHaveAttribute('data-stufe', 'keine')
    zweiter.unmount()

    api.detail.mockResolvedValue(detail({ status: 'storniert', storniert_am: '2027-05-04T08:00:00Z', storno_grund: 'Fehlbuchung der Vorauszahlung' }))
    rendere()
    expect(await screen.findByTestId('bk-storniert-kasten')).toHaveTextContent('Storniert am 04.05.2027. Grund: Fehlbuchung der Vorauszahlung')
  })
})

describe('BKAbrechnungDetail: Kosten', () => {
  it('„Kosten aus Buchungen ermitteln“ ruft die API', async () => {
    const user = userEvent.setup()
    api.ermittleKosten.mockResolvedValue(detail({ kostenpositionen: [position()] }))
    rendere()
    const knopf = await screen.findByTestId('bk-kosten-ermitteln')
    api.detail.mockResolvedValue(detail({ kostenpositionen: [position()] }))   // Stand nach der Ermittlung (auch beim Neuladen)
    await user.click(knopf)
    await waitFor(() => expect(api.ermittleKosten).toHaveBeenCalledWith('ab1'))
    expect(await screen.findByTestId('bk-position-zeile')).toBeInTheDocument()
  })

  it('Kostenquelle manuell: Button ausgeblendet, stattdessen Hinweis', async () => {
    vi.mocked(mietBkStammdatenApi.stammdaten).mockResolvedValue(stammdaten({ objekt: { ...stammdaten().objekt, bk_kostenquelle: 'manuell' } }))
    rendere()
    expect(await screen.findByTestId('bk-kosten-manuell')).toHaveTextContent('Kostenquelle manuell: Positionen bitte manuell erfassen.')
    expect(screen.queryByTestId('bk-kosten-ermitteln')).not.toBeInTheDocument()
  })

  it('Tabelle: Gebucht und Abweichung (amber mit Tooltip nur bei Abweichung ungleich 0), Summenzeile', async () => {
    api.detail.mockResolvedValue(detail({
      kostenpositionen: [
        position(),
        position({ id: 'p2', bezeichnung: '50200 Wasser', kontonummer: '50200', betrag_netto: '200.00', ust_beleg: '38.00', betrag_brutto: '238.00',
          herkunft: { summe_gebucht: '200.00', abweichung: { betrag: '38.00', gruende: ['vorsteuer_voll'] } } }),
      ],
    }))
    rendere('/abrechnung-wp/bk-mieter/ab1?schritt=kosten')
    const zeilen = await screen.findAllByTestId('bk-position-zeile')
    expect(zeilen).toHaveLength(2)
    expect(within(zeilen[0]).queryByTestId('bk-position-abweichung')).not.toBeInTheDocument()
    const abw = within(zeilen[1]).getByTestId('bk-position-abweichung')
    expect(abw).toHaveAttribute('title', expect.stringContaining('Gebuchter Aufwand weicht vom Beleg ab'))
    expect(screen.getByTestId('bk-kosten-summe')).toHaveTextContent('1.238,00')
  })

  it('manuelle Position: ohne Begründung ist „Speichern“ deaktiviert', async () => {
    const user = userEvent.setup()
    rendere()
    await user.click(await screen.findByTestId('bk-position-neu'))
    const dialog = await screen.findByRole('dialog', { name: 'Manuelle Kostenposition' })
    expect(within(dialog).getByTestId('bk-position-speichern')).toBeDisabled()
  })

  it('Position löschen mit Bestätigung ruft die API', async () => {
    const user = userEvent.setup()
    api.detail.mockResolvedValue(detail({ kostenpositionen: [position({ quelle: 'manuell', herkunft: null })] }))
    api.positionLoeschen.mockResolvedValue(undefined as never)
    rendere('/abrechnung-wp/bk-mieter/ab1?schritt=kosten')
    await user.click(await screen.findByTestId('bk-position-loeschen'))
    expect(api.positionLoeschen).not.toHaveBeenCalled()
    await user.click(within(screen.getByRole('dialog')).getByTestId('bk-bestaetigen'))
    await waitFor(() => expect(api.positionLoeschen).toHaveBeenCalledWith('ab1', 'p1'))
  })

  it('N74: Änderung an einer berechneten Abrechnung zeigt den Hinweis „Ableitung verworfen“ und lädt neu', async () => {
    const user = userEvent.setup()
    api.detail.mockResolvedValue(detail({ status: 'berechnet', kostenpositionen: [position()] }))
    api.ermittleKosten.mockResolvedValue(detail({ status: 'entwurf', kostenpositionen: [position()] }))
    rendere('/abrechnung-wp/bk-mieter/ab1?schritt=kosten')
    const knopf = await screen.findByTestId('bk-kosten-ermitteln')
    expect(screen.queryByTestId('bk-ableitung-verworfen')).not.toBeInTheDocument()
    api.detail.mockResolvedValue(detail({ status: 'entwurf', kostenpositionen: [position()] }))
    await user.click(knopf)
    expect(await screen.findByTestId('bk-ableitung-verworfen')).toHaveTextContent(HINWEIS_ABLEITUNG_VERWORFEN)
    expect(screen.getByTestId('bk-status')).toHaveTextContent('Entwurf')
  })
})

describe('BKAbrechnungDetail: Extern und Nutzer', () => {
  it('Extern: Positionen mit Messdienst-Schlüssel, Status „Verteilung erfasst“ bzw. „fehlt“, Dialog mit Verträgen aus der Vorschau', async () => {
    const user = userEvent.setup()
    api.detail.mockResolvedValue(detail({
      kostenpositionen: [
        position({ id: 'p1', bezeichnung: 'Heizung', schluessel: 'extern', quelle: 'extern_heizkosten', herkunft: {} }),
        position({ id: 'p2', bezeichnung: 'Wasser', schluessel: 'verbrauch', herkunft: { externe_verteilung: { je_vertrag: {}, begruendung: 'x' } } }),
        position({ id: 'p3', bezeichnung: 'Grundsteuer' }),
      ],
    }))
    api.vorschau.mockResolvedValue(vorschau({ mieterabrechnungen: [mieter(), mieter({ mietvertrag: 'mv2', vertragsnummer: 'MV-2', mieter_name: 'Erika Muster', einheit_nr: '2' })] }))
    rendere('/abrechnung-wp/bk-mieter/ab1?schritt=extern')
    const zeilen = await screen.findAllByTestId('bk-extern-zeile')
    expect(zeilen).toHaveLength(2)
    expect(zeilen[0]).toHaveTextContent('Verteilung fehlt')
    expect(zeilen[1]).toHaveTextContent('Verteilung erfasst')
    const erfassen = within(zeilen[0]).getByTestId('bk-extern-erfassen')
    await waitFor(() => expect(erfassen).toBeEnabled())
    await user.click(erfassen)
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getAllByTestId('bk-ev-zeile')).toHaveLength(2)
  })

  it('Extern ohne solche Position: Hinweis', async () => {
    rendere('/abrechnung-wp/bk-mieter/ab1?schritt=extern')
    expect(await screen.findByTestId('bk-extern-leer')).toHaveTextContent('Keine Kostenpositionen mit Messdienst-Verteilung.')
  })

  it('Nutzer: Abschnitte je Einheit (Leerstand beim Vermieter), „neu ermitteln“ ruft die API, Vertrags-Hinweis öffnet den Vertragsdialog', async () => {
    const user = userEvent.setup()
    api.detail.mockResolvedValue(detail({
      nutzungsabschnitte: [
        { id: 'n1', einheit: 'e1', einheit_nr: '1', mietvertrag: 'mv1', vertragsnummer: 'MV-1', mieter_name: 'Max Mieter', leerstand: false, von: '2026-01-01', bis: '2026-06-30', tage: 181, personen: 2 },
        { id: 'n2', einheit: 'e1', einheit_nr: '1', mietvertrag: null, vertragsnummer: null, mieter_name: null, leerstand: true, von: '2026-07-01', bis: '2026-12-31', tage: 184, personen: '1.00' },
      ],
      hindernisse: [hinweis('personenzahl_fehlt', 'hindernis', { mietvertrag_id: 'mv1', meldung: 'Personenzahl fehlt für MV-1.' })],
    }))
    api.ermittleAbschnitte.mockResolvedValue(detail())
    rendere('/abrechnung-wp/bk-mieter/ab1?schritt=nutzer')
    const zeilen = await screen.findAllByTestId('bk-abschnitt-zeile')
    expect(zeilen[1]).toHaveTextContent('Leerstand (Vermieter)')
    await user.click(screen.getByTestId('bk-abschnitte-ermitteln'))
    await waitFor(() => expect(api.ermittleAbschnitte).toHaveBeenCalledWith('ab1'))
    const box = screen.getAllByTestId('bk-hinweise').find(e => e.closest('[data-testid="bk-schritt-nutzer"]'))!
    await user.click(within(box).getByRole('button', { name: 'Vertrag öffnen' }))
    expect(await screen.findByTestId('vertrag-dialog')).toHaveTextContent('mv1')
  })
})

describe('BKAbrechnungDetail: Hinweisliste im Kopf (onAktion)', () => {
  it('„Kosten neu ermitteln“ ermittelt die Kosten', async () => {
    const user = userEvent.setup()
    api.detail.mockResolvedValue(detail({ hindernisse: [hinweis('kosten_veraltet')] }))
    api.ermittleKosten.mockResolvedValue(detail())
    rendere('/abrechnung-wp/bk-mieter/ab1?schritt=zeitraum')
    await user.click(await screen.findByTestId('bk-hinweise-kopf'))
    await user.click(screen.getByRole('button', { name: 'Kosten neu ermitteln' }))
    await waitFor(() => expect(api.ermittleKosten).toHaveBeenCalledWith('ab1'))
  })

  it('„Zum Schritt Heizkosten/extern“ springt zum Schritt', async () => {
    const user = userEvent.setup()
    api.detail.mockResolvedValue(detail({ hindernisse: [hinweis('heizkosten_extern_ohne_daten')] }))
    rendere('/abrechnung-wp/bk-mieter/ab1?schritt=zeitraum')
    await user.click(await screen.findByTestId('bk-hinweise-kopf'))
    await user.click(screen.getByRole('button', { name: 'Zum Schritt „Heizkosten/extern“' }))
    expect(await screen.findByTestId('bk-schritt-extern')).toBeInTheDocument()
  })

  it('bei festem Status ist „Kosten neu ermitteln“ wirkungslos und nennt den Grund', async () => {
    const user = userEvent.setup()
    api.detail.mockResolvedValue(detail({ status: 'verbucht', hindernisse: [hinweis('kosten_veraltet')] }))
    rendere('/abrechnung-wp/bk-mieter/ab1?schritt=zeitraum')
    await user.click(await screen.findByTestId('bk-hinweise-kopf'))
    await user.click(screen.getByRole('button', { name: 'Kosten neu ermitteln' }))
    expect(api.ermittleKosten).not.toHaveBeenCalled()
    expect(await screen.findByRole('alert')).toHaveTextContent('Änderungen nur über eine Korrekturversion')
  })
})

describe('BKAbrechnungDetail: Vorschau', () => {
  it('steuerfreier Mieter ohne USt-Zahl, steuerpflichtiger mit netto/USt/brutto', async () => {
    api.detail.mockResolvedValue(detail({ kostenpositionen: [position()], berechenbar: true }))
    api.vorschau.mockResolvedValue(vorschau({
      mieterabrechnungen: [
        mieter({ umsatzsteuer_option: false, mieter_name: 'Frei Mieter', kosten_netto: '1190.00', kosten_ust: '0.00', kosten_brutto: '1190.00' }),
        mieter({
          mietvertrag: 'mv2', vertragsnummer: 'MV-2', umsatzsteuer_option: true, ust_satz: '19.00', mieter_name: 'Steuer Mieter', kosten_netto: '1000.00',
          kosten_ust: '190.00', kosten_brutto: '1190.00', vz_soll_netto: '800.00', vz_soll_ust: '152.00', ergebnis_brutto: '238.00',
        }),
      ],
    }))
    rendere('/abrechnung-wp/bk-mieter/ab1?schritt=vorschau')
    const zeilen = await screen.findAllByTestId('bk-mieter-zeile')
    const frei = zeilen[0]
    expect(frei).toHaveAttribute('data-steuerfrei', 'ja')
    expect(within(frei).getByTestId('bk-mieter-kosten')).toHaveTextContent('1.190,00')
    expect(within(frei).getByTestId('bk-mieter-kosten')).toHaveTextContent('steuerfrei')
    expect(frei).not.toHaveTextContent(/USt/)
    const pflicht = within(zeilen[1]).getByTestId('bk-mieter-kosten')
    expect(pflicht).toHaveTextContent('netto 1.000,00')
    expect(pflicht).toHaveTextContent('USt 190,00')
    expect(pflicht).toHaveTextContent('brutto 1.190,00')
    expect(within(zeilen[1]).getByTestId('bk-mieter-vz')).toHaveTextContent('USt 152,00')
    expect(within(frei).getByTestId('bk-mieter-ergebnis')).toHaveTextContent('Nachzahlung 238,00')
  })

  it('Ergebnis: Nachzahlung, Erstattung, ausgeglichen; ab V2 „bisher verbucht“ und Differenz', async () => {
    api.detail.mockResolvedValue(detail({ version: 2, ersetzt: 'ab0', kostenpositionen: [position()], berechenbar: true }))
    api.vorschau.mockResolvedValue(vorschau({
      mieterabrechnungen: [
        mieter({ ergebnis_brutto: '-178.50', vorher_verbucht_brutto: '-100.00', buchung_brutto: '-78.50' }),
        mieter({ mietvertrag: 'mv2', vertragsnummer: 'MV-2', ergebnis_brutto: '0.00' }),
      ],
    }))
    rendere('/abrechnung-wp/bk-mieter/ab1?schritt=vorschau')
    const ergebnisse = await screen.findAllByTestId('bk-mieter-ergebnis')
    expect(ergebnisse[0]).toHaveTextContent('Erstattung 178,50')
    expect(ergebnisse[1]).toHaveTextContent('ausgeglichen')
    expect(screen.getAllByTestId('bk-mieter-differenz')[0]).toHaveTextContent('-78,50')
  })

  it('Positionen sind aufklappbar; Vermieteranteil mit Gründen und Summenbox', async () => {
    const user = userEvent.setup()
    api.detail.mockResolvedValue(detail({ kostenpositionen: [position()], berechenbar: true }))
    api.vorschau.mockResolvedValue(vorschau({
      mieterabrechnungen: [mieter({ positionen: [{ kostenposition: 'p1', bezeichnung: '50100 Grundsteuer', kontonummer: '50100', wert_nutzer: '60', wert_gesamt: '100', tage: 365, anteil: '0.6', betrag_netto: '600.00', betrag_brutto: '600.00' }] })],
      vermieteranteil: [{ kostenposition: 'p1', bezeichnung: '50100 Grundsteuer', kontonummer: '50100', netto: '400.00', brutto: '400.00', gruende: { leerstand: { netto: '400.00', brutto: '400.00' } } }],
      summen: { kosten: '1000.00', umgelegt: '600.00', vermieteranteil: '400.00', vermieteranteil_netto: '400.00', nicht_umlagefaehig: '12.00' },
    }))
    rendere('/abrechnung-wp/bk-mieter/ab1?schritt=vorschau')
    await user.click(await screen.findByTestId('bk-mieter-details'))
    expect(screen.getByTestId('bk-mieter-positionen')).toHaveTextContent('50100 Grundsteuer')
    expect(screen.getByTestId('bk-vermieteranteil-zeile')).toHaveTextContent('Leerstand: 400,00')
    const box = screen.getByTestId('bk-summenbox')
    expect(box).toHaveTextContent('1.000,00')
    expect(box).toHaveTextContent('12,00')
  })

  it('Altsystem-VZ lässt sich im Entwurf erfassen (Dialog), bei festem Status nicht', async () => {
    const user = userEvent.setup()
    api.detail.mockResolvedValue(detail({ kostenpositionen: [position()], berechenbar: true }))
    api.vorschau.mockResolvedValue(vorschau({ mieterabrechnungen: [mieter()] }))
    const { unmount } = rendere('/abrechnung-wp/bk-mieter/ab1?schritt=vorschau')
    await user.click(await screen.findByTestId('bk-altsystem-oeffnen'))
    expect(await screen.findByRole('dialog', { name: /Vorauszahlung Altsystem/ })).toBeInTheDocument()
    unmount()
    api.detail.mockResolvedValue(detail({ status: 'verbucht', mieterabrechnungen: [mieter()] }))
    rendere('/abrechnung-wp/bk-mieter/ab1?schritt=vorschau')
    await screen.findByTestId('bk-mieter-zeile')
    expect(screen.queryByTestId('bk-altsystem-oeffnen')).not.toBeInTheDocument()
  })

  it('Berechnen: ruft die API; bei Hindernissen deaktiviert mit Grund', async () => {
    const user = userEvent.setup()
    api.detail.mockResolvedValue(detail({ kostenpositionen: [position()], berechenbar: true }))
    api.berechne.mockResolvedValue(detail({ status: 'berechnet', kostenpositionen: [position()], berechenbar: true }))
    const { unmount } = rendere('/abrechnung-wp/bk-mieter/ab1?schritt=vorschau')
    const berechnen = await screen.findByTestId('bk-berechnen')
    api.detail.mockResolvedValue(detail({ status: 'berechnet', kostenpositionen: [position()], berechenbar: true }))
    await user.click(berechnen)
    await waitFor(() => expect(api.berechne).toHaveBeenCalledWith('ab1'))
    expect(await screen.findByTestId('bk-status')).toHaveTextContent('Berechnet')
    unmount()

    api.detail.mockResolvedValue(detail({ kostenpositionen: [position()], berechenbar: false, hindernisse: [hinweis('personenzahl_fehlt')] }))
    rendere('/abrechnung-wp/bk-mieter/ab1?schritt=vorschau')
    const knopf = await screen.findByTestId('bk-berechnen')
    expect(knopf).toBeDisabled()
    expect(knopf).toHaveAttribute('title', expect.stringContaining('Hindernisse'))
  })

  it('Berechnen bei 400 zeigt die Hindernisliste des Backends', async () => {
    const user = userEvent.setup()
    api.detail.mockResolvedValue(detail({ kostenpositionen: [position()], berechenbar: true }))
    api.berechne.mockRejectedValue({
      response: { status: 400, data: { error: 'Die Abrechnung kann nicht berechnet werden.', hindernisse: [hinweis('schluessel_werte', 'hindernis', { meldung: 'Die Summe der Flächen ist 0.' })] } },
    })
    rendere('/abrechnung-wp/bk-mieter/ab1?schritt=vorschau')
    await user.click(await screen.findByTestId('bk-berechnen'))
    expect(await screen.findByTestId('bk-fehler-hindernisse')).toHaveTextContent('Die Summe der Flächen ist 0.')
  })
})

describe('BKAbrechnungDetail: Prüfen', () => {
  it('berechnet: „Als geprüft markieren“; bei 409 „veraltet“ Hinweis und Sprung zur Vorschau', async () => {
    const user = userEvent.setup()
    api.detail.mockResolvedValue(detail({ status: 'berechnet' }))
    api.pruefen.mockRejectedValue({ response: { status: 409, data: { error: 'Die Zahlen sind veraltet.', code: 'veraltet' } } })
    rendere()
    await user.click(await screen.findByTestId('bk-pruefen'))
    expect(await screen.findByTestId('bk-pruefen-veraltet')).toBeInTheDocument()
    await user.click(screen.getByTestId('bk-zur-vorschau'))
    expect(await screen.findByTestId('bk-schritt-vorschau')).toBeInTheDocument()
  })

  it('bei 409 kosten_veraltet erscheint „Kosten neu ermitteln“', async () => {
    const user = userEvent.setup()
    api.detail.mockResolvedValue(detail({ status: 'berechnet' }))
    api.pruefen.mockRejectedValue({ response: { status: 409, data: { error: 'Kosten veraltet.', code: 'kosten_veraltet' } } })
    api.ermittleKosten.mockResolvedValue(detail())
    rendere()
    await user.click(await screen.findByTestId('bk-pruefen'))
    await user.click(await screen.findByTestId('bk-pruefen-kosten-neu'))
    await waitFor(() => expect(api.ermittleKosten).toHaveBeenCalledWith('ab1'))
  })

  it('geprüft: Prüfung zurücknehmen; Warnungen werden gezeigt', async () => {
    const user = userEvent.setup()
    api.detail.mockResolvedValue(detail({ status: 'geprueft', geprueft_am: '2027-02-10T09:00:00Z', warnungen: [hinweis('frist_knapp', 'warnung', { meldung: 'Frist knapp.' })] }))
    api.pruefungZuruecknehmen.mockResolvedValue(detail({ status: 'berechnet' }))
    rendere('/abrechnung-wp/bk-mieter/ab1?schritt=pruefen')
    expect(await screen.findByTestId('bk-geprueft-am')).toHaveTextContent('10.02.2027')
    expect(screen.getByTestId('bk-pruefen-warnungen')).toHaveTextContent('Frist knapp.')
    expect(screen.queryByTestId('bk-pruefen')).not.toBeInTheDocument()
    await user.click(screen.getByTestId('bk-pruefung-zuruecknehmen'))
    await waitFor(() => expect(api.pruefungZuruecknehmen).toHaveBeenCalledWith('ab1'))
  })
})

describe('BKAbrechnungDetail: Kopfaktionen', () => {
  it('Zurücksetzen nur mit Bestätigung', async () => {
    const user = userEvent.setup()
    api.detail.mockResolvedValue(detail({ status: 'berechnet' }))
    api.zuruecksetzen.mockResolvedValue(detail({ status: 'entwurf' }))
    rendere()
    await user.click(await screen.findByTestId('bk-zuruecksetzen'))
    expect(api.zuruecksetzen).not.toHaveBeenCalled()
    await user.click(within(screen.getByRole('dialog')).getByTestId('bk-bestaetigen'))
    await waitFor(() => expect(api.zuruecksetzen).toHaveBeenCalledWith('ab1'))
  })

  it('Löschen nur im Entwurf: Bestätigung, danach zurück zur Liste', async () => {
    const user = userEvent.setup()
    api.loeschen.mockResolvedValue(undefined as never)
    rendere()
    expect(await screen.findByTestId('bk-zuruecksetzen')).toBeDisabled()
    await user.click(screen.getByTestId('bk-loeschen'))
    expect(api.loeschen).not.toHaveBeenCalled()
    await user.click(within(screen.getByRole('dialog')).getByTestId('bk-bestaetigen'))
    await waitFor(() => expect(api.loeschen).toHaveBeenCalledWith('ab1'))
    expect(await screen.findByTestId('listenseite')).toBeInTheDocument()
  })

  it('berechnet: „Löschen“ ist deaktiviert und nennt den Grund', async () => {
    api.detail.mockResolvedValue(detail({ status: 'berechnet' }))
    rendere()
    const knopf = await screen.findByTestId('bk-loeschen')
    expect(knopf).toBeDisabled()
    expect(knopf).toHaveAttribute('title', 'Nur ein Entwurf kann gelöscht werden.')
  })

  it('festes Detail: Bearbeiten-Buttons deaktiviert mit Grund', async () => {
    api.detail.mockResolvedValue(detail({ status: 'verbucht', kostenpositionen: [position()] }))
    rendere('/abrechnung-wp/bk-mieter/ab1?schritt=kosten')
    const ermitteln = await screen.findByTestId('bk-kosten-ermitteln')
    const grund = 'Die Abrechnung ist verbucht; Änderungen nur über eine Korrekturversion.'
    expect(ermitteln).toBeDisabled()
    expect(ermitteln).toHaveAttribute('title', grund)
    expect(screen.getByTestId('bk-position-neu')).toBeDisabled()
    expect(screen.getByTestId('bk-position-loeschen')).toBeDisabled()
    expect(screen.getByTestId('bk-zuruecksetzen')).toBeDisabled()
    expect(screen.getByTestId('bk-leiste-kosten')).toHaveAttribute('data-zustand', 'gesperrt')
  })

  it('Ladefehler wird angezeigt', async () => {
    api.detail.mockRejectedValue({ response: { status: 404, data: { detail: 'Nicht gefunden.' } } })
    rendere()
    expect(await screen.findByRole('alert')).toHaveTextContent('Nicht gefunden.')
  })
})

describe('BKAbrechnungDetail: Kette, Abstimmung, Korrektur und Storno (6e-3)', () => {
  const verbuchtV2 = () => detail({ id: 'ab2', version: 2, ersetzt: 'ab1', status: 'verbucht', abrechnungsdatum: '2027-03-01' })
  const kette = () => [
    abrechnung({ status: 'ersetzt', ersetzt_durch: 'ab2' }),
    abrechnung({ id: 'ab2', version: 2, ersetzt: 'ab1', status: 'verbucht', abrechnungsdatum: '2027-03-01' }),
  ]

  it('Kettenpanel: V1 ersetzt und V2 verbucht, die geöffnete Version ist markiert', async () => {
    api.detail.mockResolvedValue(verbuchtV2())
    api.liste.mockResolvedValue(kette())
    rendere('/abrechnung-wp/bk-mieter/ab2')
    const eintraege = await screen.findAllByTestId('bk-kette-eintrag')
    expect(eintraege).toHaveLength(2)
    expect(eintraege[0]).toHaveTextContent('V1')
    expect(eintraege[0]).toHaveTextContent('Ersetzt')
    expect(eintraege[0]).toHaveAttribute('data-aktuell', 'nein')
    expect(within(eintraege[0]).getByRole('link', { name: 'Öffnen' })).toHaveAttribute('href', '/abrechnung-wp/bk-mieter/ab1')
    expect(eintraege[1]).toHaveTextContent('Verbucht')
    expect(eintraege[1]).toHaveAttribute('data-aktuell', 'ja')
  })

  it('Abstimmungsbox: A-BK1 ok grün, A-BK2 Hinweis amber; ohne Einträge keine Box', async () => {
    api.detail.mockResolvedValue(detail({
      status: 'verbucht',
      abstimmung: [
        { kennung: 'A-BK1', titel: 'Erlöse gegen Umlage', status: 'ok', text: 'Stimmt überein.', betrag: null },
        { kennung: 'A-BK2', titel: 'Kostenbasis', status: 'hinweis', text: 'Buchungen haben sich geändert.', betrag: '12.50' },
      ],
    }))
    const { unmount } = rendere()
    const e = await screen.findAllByTestId('bk-abstimmung-eintrag')
    expect(screen.getByTestId('bk-abstimmung')).toHaveTextContent('Abstimmung (nur Hinweise)')
    expect(e[0]).toHaveAttribute('data-status', 'ok')
    expect(e[1]).toHaveAttribute('data-status', 'hinweis')
    expect(e[1]).toHaveTextContent('12,50')
    unmount()
    api.detail.mockResolvedValue(detail({ status: 'verbucht' }))
    rendere()
    await screen.findByTestId('bk-kette')
    expect(screen.queryByTestId('bk-abstimmung')).not.toBeInTheDocument()
  })

  it('verbucht: „Korrekturversion anlegen“ legt die neue Version an und navigiert zu ihr (201)', async () => {
    const user = userEvent.setup()
    api.detail.mockResolvedValue(detail({ status: 'verbucht' }))
    api.korrektur.mockResolvedValue(detail({ id: 'ab9', version: 2, ersetzt: 'ab1', status: 'entwurf' }))
    rendere()
    await user.click(await screen.findByTestId('bk-korrektur'))
    expect(api.korrektur).not.toHaveBeenCalled()
    expect(within(screen.getByRole('dialog')).getByTestId('bk-korrektur-text')).toHaveTextContent('V2')
    await user.click(screen.getByTestId('bk-korrektur-anlegen'))
    await waitFor(() => expect(api.korrektur).toHaveBeenCalledWith('ab1'))
    await waitFor(() => expect(screen.getByTestId('ort')).toHaveTextContent('/abrechnung-wp/bk-mieter/ab9'))
  })

  it('Korrektur ist bei vorhandener Folgeversion und im Entwurf deaktiviert (mit Grund)', async () => {
    api.detail.mockResolvedValue(detail({ status: 'verbucht', ersetzt_durch: 'ab2' }))
    const { unmount } = rendere()
    const k = await screen.findByTestId('bk-korrektur')
    expect(k).toBeDisabled()
    expect(k).toHaveAttribute('title', 'Es gibt bereits eine Folgeversion.')
    unmount()
    api.detail.mockResolvedValue(detail())
    rendere()
    expect(await screen.findByTestId('bk-korrektur')).toBeDisabled()
    expect(screen.getByTestId('bk-stornieren')).toBeDisabled()
  })

  it('Storno: erst der Schalterstand der Verbuchungsvorschau gibt den Button frei; Grund Pflicht, dann ruft es die API', async () => {
    const user = userEvent.setup()
    api.detail.mockResolvedValue(detail({ status: 'verbucht' }))
    api.stornieren.mockResolvedValue(detail({ status: 'storniert' }))
    rendere()
    const knopf = await screen.findByTestId('bk-stornieren')
    await waitFor(() => expect(knopf).toBeEnabled())
    await user.click(knopf)
    const dialog = screen.getByRole('dialog')
    expect(within(dialog).getByTestId('bk-storno-text')).toHaveTextContent('ganze Versionskette (V1…V1)')
    const bestaetigen = within(dialog).getByTestId('bk-storno-bestaetigen')
    expect(bestaetigen).toBeDisabled()
    await user.type(within(dialog).getByLabelText('Grund (Pflicht)'), 'Falsche Verteilung der Heizkosten')
    await user.click(bestaetigen)
    await waitFor(() => expect(api.stornieren).toHaveBeenCalledWith('ab1', 'Falsche Verteilung der Heizkosten'))
  })

  it('Storno ist gesperrt, solange das Backend das Verbuchen sperrt (folgestellen_fertig false); der Grund steht am Button', async () => {
    api.detail.mockResolvedValue(detail({ status: 'verbucht' }))
    api.verbuchungsvorschau.mockResolvedValue(verbuchungsvorschau({
      status: 'verbucht', schalter: { aktiv: true, ust_aktiv: true, folgestellen_fertig: false, ust_noetig: false, frei: false, grund: 'Technisch gesperrt (Folgestellen).' },
    }))
    rendere()
    const knopf = await screen.findByTestId('bk-stornieren')
    await waitFor(() => expect(knopf).toHaveAttribute('title', 'Technisch gesperrt (Folgestellen).'))
    expect(knopf).toBeDisabled()
  })

  it('Storno solange der Schalterstand lädt: deaktiviert mit „Schalterstand wird geladen…“', async () => {
    api.detail.mockResolvedValue(detail({ status: 'verbucht' }))
    api.verbuchungsvorschau.mockReturnValue(new Promise(() => undefined))
    rendere()
    const knopf = await screen.findByTestId('bk-stornieren')
    expect(knopf).toBeDisabled()
    expect(knopf).toHaveAttribute('title', 'Schalterstand wird geladen…')
  })
})
