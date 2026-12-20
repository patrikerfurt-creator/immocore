import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { BKSchrittVerbuchen } from './BKSchrittVerbuchen'
import { mietBkAbrechnungApi, type BKBuchungszeile, type BKVerbuchungMieter } from '../../../../api/mietBkAbrechnung'
import { detail, hinweis, schalter, verbuchungsvorschau } from '../bkMieter.testdaten'

vi.mock('../../../../api/mietBkAbrechnung', () => ({
  mietBkAbrechnungApi: { verbuchungsvorschau: vi.fn(), verbuchen: vi.fn(), pruefungZuruecknehmen: vi.fn() },
}))
// Das Superuser-Flag kommt aus /me/; der Test setzt es direkt (verbindlich prüft das Backend).
const nutzer = vi.hoisted(() => ({ superuser: false }))
vi.mock('../../../../api/me', () => ({ useIstSuperuser: () => nutzer.superuser }))

const api = vi.mocked(mietBkAbrechnungApi)

const onWaehle = vi.fn()
const onVerbucht = vi.fn()

function rendere(a = detail({ status: 'geprueft' })) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <BKSchrittVerbuchen abrechnung={a} objektId="o1" onWaehle={onWaehle} onAenderung={vi.fn()} onVerbucht={onVerbucht} />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

const zeile = (o: Partial<BKBuchungszeile> = {}): BKBuchungszeile => ({
  art: 'erloes', betrag: '238.00', soll: 'Personenkonto 5000', haben: '41600 Erlöse BK-Abrechnung', steuer_kz: 'ust_frei_4_12', ust_satz: null, ba: '017',
  buchungsdatum: '2027-03-01', methode: 'soll', buchung: true, faellig_am: '2027-03-31', hinweis: '', ...o,
})
const mieterZeile = (o: Partial<BKVerbuchungMieter> = {}): BKVerbuchungMieter => ({
  mieterabrechnung: 'ma1', mietvertrag: 'mv1', vertragsnummer: 'MV-1', mieter_name: 'Max Mieter', personenkonto: 'pk1', personenkonto_nummer: '5000',
  art: 'nachzahlung', netto: '238.00', ust: '0.00', brutto: '238.00', umsatzsteuer_option: false, ust_satz: '0.00', ergebnis_netto: '238.00',
  ergebnis_ust: '0.00', ergebnis_brutto: '238.00', vorher_verbucht_netto: '0.00', vorher_verbucht_ust: '0.00', vorher_verbucht_brutto: '0.00',
  methode: 'soll', faellig_am: '2027-03-31', zeilen: [zeile()], ...o,
})

const verbuchenKnopf = () => screen.getByTestId('bk-verbuchen')
const haken = () => within(screen.getByTestId('bk-verbuchen-bestaetigung')).getByRole('checkbox')

beforeEach(() => {
  vi.clearAllMocks()
  nutzer.superuser = false
  api.verbuchungsvorschau.mockResolvedValue(verbuchungsvorschau({ mieter: [mieterZeile()] }))
})

describe('BKSchrittVerbuchen: harte Code-Sperre', () => {
  it('schalter.aktiv=false: Banner mit Grund, Button deaktiviert, title enthält den Grund, verbuchen nie aufgerufen', async () => {
    const user = userEvent.setup()
    const grund = 'Das Verbuchen der BK-Abrechnung ist nicht freigeschaltet (Schalter MIET_BK_ABRECHNUNG_AKTIV).'
    api.verbuchungsvorschau.mockResolvedValue(verbuchungsvorschau({
      mieter: [mieterZeile()], schalter: schalter({ aktiv: false, frei: false, grund }), verbuchbar: false,
    }))
    rendere()
    const banner = await screen.findByTestId('bk-verbuchen-gesperrt')
    expect(banner).toHaveTextContent('Verbuchen ist auf diesem System gesperrt')
    expect(banner).toHaveTextContent(grund)
    await user.click(haken())
    expect(verbuchenKnopf()).toBeDisabled()
    expect(verbuchenKnopf()).toHaveAttribute('title', grund)
    await user.click(verbuchenKnopf())
    expect(api.verbuchen).not.toHaveBeenCalled()
  })

  it('aktiv, aber folgestellen_fertig=false: Banner mit technischer Sperre, Button deaktiviert, verbuchen nie aufgerufen', async () => {
    const user = userEvent.setup()
    const grund = 'Die BK-Abrechnung ist technisch gesperrt.'
    api.verbuchungsvorschau.mockResolvedValue(verbuchungsvorschau({
      mieter: [mieterZeile()], schalter: schalter({ aktiv: true, folgestellen_fertig: false, frei: false, grund }), verbuchbar: false,
    }))
    rendere()
    const banner = await screen.findByTestId('bk-verbuchen-gesperrt')
    expect(banner).toHaveTextContent(grund)
    expect(banner).toHaveTextContent('Technische Sperre bis zur ausdrücklichen Freigabe')
    await user.click(haken())
    expect(verbuchenKnopf()).toBeDisabled()
    expect(verbuchenKnopf()).toHaveAttribute('title', grund)
    await user.click(verbuchenKnopf())
    expect(api.verbuchen).not.toHaveBeenCalled()
  })

  it('steuerpflichtig ohne UST-Freigabe: Zusatzzeile im Banner', async () => {
    api.verbuchungsvorschau.mockResolvedValue(verbuchungsvorschau({
      schalter: schalter({ ust_aktiv: false, ust_noetig: true, frei: false, grund: 'USt-Schalter aus.' }), verbuchbar: false,
    }))
    rendere()
    expect(await screen.findByTestId('bk-verbuchen-gesperrt')).toHaveTextContent('MIET_BK_ABRECHNUNG_UST_AKTIV')
  })
})

describe('BKSchrittVerbuchen: freigegeben', () => {
  it('Bestätigen und Verbuchen sendet vorschau_hash und das abrechnungsdatum der Antwort; danach Sprung zu „Versand“', async () => {
    const user = userEvent.setup()
    api.verbuchen.mockResolvedValue(detail({ status: 'verbucht' }))
    rendere()
    await screen.findByTestId('bk-buchungszeilen')
    expect(screen.queryByTestId('bk-verbuchen-gesperrt')).not.toBeInTheDocument()
    expect(verbuchenKnopf()).toBeDisabled()
    expect(verbuchenKnopf()).toHaveAttribute('title', 'Bitte bestätigen, dass die Buchungszeilen geprüft wurden.')
    await user.click(haken())
    expect(verbuchenKnopf()).toBeEnabled()
    await user.click(verbuchenKnopf())
    await waitFor(() => expect(api.verbuchen).toHaveBeenCalledTimes(1))
    expect(api.verbuchen).toHaveBeenCalledWith('ab1', { vorschau_hash: 'vh1', abrechnungsdatum: '2027-03-01' })
    await waitFor(() => expect(onWaehle).toHaveBeenCalledWith('versand'))
    expect(onVerbucht).toHaveBeenCalled()
  })

  it('Datumswechsel lädt die Vorschau neu (mit dem Datum) und setzt die Bestätigung zurück', async () => {
    const user = userEvent.setup()
    rendere()
    await screen.findByTestId('bk-buchungszeilen')
    await user.click(haken())
    expect(haken()).toBeChecked()
    const eingabe = screen.getByTestId('bk-abrechnungsdatum')
    expect(eingabe).toHaveAttribute('max')
    expect(eingabe).toHaveAttribute('min', '2027-01-01')
    api.verbuchungsvorschau.mockResolvedValue(verbuchungsvorschau({ abrechnungsdatum: '2027-02-15', mieter: [mieterZeile()] }))
    await user.clear(eingabe)
    await user.type(eingabe, '2027-02-15')
    await waitFor(() => expect(api.verbuchungsvorschau).toHaveBeenLastCalledWith('ab1', '2027-02-15'))
    await screen.findByTestId('bk-buchungszeilen')
    expect(haken()).not.toBeChecked()
    expect(verbuchenKnopf()).toBeDisabled()
  })

  it('Buchungszeilen: Nebenbuchzeile ist gekennzeichnet; steuerfrei ohne USt-Zahl', async () => {
    api.verbuchungsvorschau.mockResolvedValue(verbuchungsvorschau({
      mieter: [mieterZeile({
        methode: 'ist',
        zeilen: [zeile({ art: 'nebenbuch', buchung: false, steuer_kz: '', haben: '', hinweis: 'Forderung im Nebenbuch; Erlös erst bei Zahlung.' })],
      })],
    }))
    rendere()
    const z = await screen.findByTestId('bk-buchungszeile')
    expect(z).toHaveAttribute('data-nebenbuch', 'ja')
    expect(z).toHaveTextContent('nur Nebenbuch')
    expect(z).toHaveClass('italic')
    const kopf = screen.getByTestId('bk-buchung-mieter')
    expect(kopf).toHaveTextContent('steuerfrei')
    expect(kopf).not.toHaveTextContent('USt')
    expect(kopf).not.toHaveTextContent('Umsatzsteuer')
  })

  it('steuerpflichtig zeigt netto, USt und brutto sowie die USt-Zeile', async () => {
    api.verbuchungsvorschau.mockResolvedValue(verbuchungsvorschau({
      mieter: [mieterZeile({
        umsatzsteuer_option: true, ust_satz: '19.00', netto: '200.00', ust: '38.00', brutto: '238.00',
        zeilen: [zeile({ betrag: '200.00', ust_satz: '19.00', steuer_kz: 'ust_pflichtig' }), zeile({ art: 'ust', betrag: '38.00', ust_satz: '19.00', steuer_kz: 'ust_pflichtig' })],
      })],
    }))
    rendere()
    const kopf = await screen.findByTestId('bk-buchung-betrag')
    expect(kopf).toHaveTextContent('netto 200,00')
    expect(kopf).toHaveTextContent('USt 38,00')
    expect(kopf).toHaveTextContent('brutto 238,00')
    expect(screen.getAllByTestId('bk-buchungszeile')).toHaveLength(2)
    expect(screen.getAllByText('19 %').length).toBeGreaterThan(0)
  })

  it('Fehler 409 veraltet: Meldung, Bestätigung zurückgesetzt, Vorschau wird neu geladen', async () => {
    const user = userEvent.setup()
    api.verbuchen.mockRejectedValue({ response: { status: 409, data: { error: 'Die Zahlen sind veraltet.', code: 'veraltet' } } })
    rendere()
    await screen.findByTestId('bk-buchungszeilen')
    await user.click(haken())
    const vorher = api.verbuchungsvorschau.mock.calls.length
    await user.click(verbuchenKnopf())
    expect(await screen.findByTestId('bk-fehler')).toHaveTextContent('Bitte neu berechnen.')
    await waitFor(() => expect(api.verbuchungsvorschau.mock.calls.length).toBeGreaterThan(vorher))
    await waitFor(() => expect(haken()).not.toBeChecked())
    expect(onWaehle).not.toHaveBeenCalled()
  })

  it('Fehler 403 zeigt den Administrator-Hinweis', async () => {
    const user = userEvent.setup()
    api.verbuchen.mockRejectedValue({ response: { status: 403, data: { error: 'Keine Berechtigung.' } } })
    rendere()
    await screen.findByTestId('bk-buchungszeilen')
    await user.click(haken())
    await user.click(verbuchenKnopf())
    expect(await screen.findByTestId('bk-fehler')).toHaveTextContent('Nur ein Administrator darf diese Ausnahme erteilen.')
  })

  it('veraltete Zahlen: roter Hinweis, „Prüfung zurücknehmen“, Verbuchen gesperrt', async () => {
    const user = userEvent.setup()
    api.verbuchungsvorschau.mockResolvedValue(verbuchungsvorschau({ veraltet: true, mieter: [mieterZeile()] }))
    api.pruefungZuruecknehmen.mockResolvedValue(detail({ status: 'berechnet' }))
    rendere()
    expect(await screen.findByTestId('bk-verbuchen-veraltet')).toBeInTheDocument()
    await user.click(haken())
    expect(verbuchenKnopf()).toBeDisabled()
    await user.click(screen.getByTestId('bk-verbuchen-zuruecknehmen'))
    await waitFor(() => expect(api.pruefungZuruecknehmen).toHaveBeenCalledWith('ab1'))
  })

  it('fremdes Hindernis sperrt den Button und nennt die Anzahl', async () => {
    const user = userEvent.setup()
    api.verbuchungsvorschau.mockResolvedValue(verbuchungsvorschau({
      mieter: [mieterZeile()], hindernisse: [hinweis('personenkonto_fehlt', 'hindernis', { meldung: 'Personenkonto fehlt.' })], verbuchbar: false,
    }))
    rendere()
    await screen.findByTestId('bk-buchungszeilen')
    await user.click(haken())
    expect(verbuchenKnopf()).toBeDisabled()
    expect(verbuchenKnopf()).toHaveAttribute('title', '1 Hindernis verhindert das Verbuchen.')
    expect(screen.getByTestId('bk-hindernisse')).toHaveTextContent('Personenkonto fehlt.')
  })
})

describe('BKSchrittVerbuchen: Fristausnahme (nur Superuser)', () => {
  const abgelaufen = () => verbuchungsvorschau({
    mieter: [mieterZeile()], verbuchbar: false,
    hindernisse: [hinweis('frist_abgelaufen', 'hindernis', { meldung: 'Die Abrechnungsfrist ist abgelaufen.' })],
  })

  it('Nicht-Superuser sieht kein Ausnahmefeld, nur den Hinweis; Verbuchen gesperrt', async () => {
    const user = userEvent.setup()
    api.verbuchungsvorschau.mockResolvedValue(abgelaufen())
    rendere()
    expect(await screen.findByTestId('bk-frist-ausnahme-gesperrt')).toHaveTextContent('nur ein Administrator')
    expect(screen.queryByTestId('bk-frist-ausnahme')).not.toBeInTheDocument()
    await user.click(haken())
    expect(verbuchenKnopf()).toBeDisabled()
    await user.click(verbuchenKnopf())
    expect(api.verbuchen).not.toHaveBeenCalled()
  })

  it('Superuser: Feld erscheint, 9 Zeichen sperren, 10 Zeichen senden frist_ausnahme_begruendung', async () => {
    const user = userEvent.setup()
    nutzer.superuser = true
    api.verbuchungsvorschau.mockResolvedValue(abgelaufen())
    api.verbuchen.mockResolvedValue(detail({ status: 'verbucht' }))
    rendere()
    const feld = await screen.findByLabelText(/Ausnahme von der Abrechnungsfrist/)
    await user.click(haken())
    await user.type(feld, '123456789')
    expect(verbuchenKnopf()).toBeDisabled()
    expect(verbuchenKnopf()).toHaveAttribute('title', 'Bitte die Ausnahme mit mindestens 10 Zeichen begründen.')
    await user.type(feld, '0')
    expect(verbuchenKnopf()).toBeEnabled()
    await user.click(verbuchenKnopf())
    await waitFor(() => expect(api.verbuchen).toHaveBeenCalledWith('ab1', {
      vorschau_hash: 'vh1', abrechnungsdatum: '2027-03-01', frist_ausnahme_begruendung: '1234567890',
    }))
  })

  it('Superuser ohne Fristproblem: kein Ausnahmefeld und es wird keine Ausnahme gesendet', async () => {
    const user = userEvent.setup()
    nutzer.superuser = true
    api.verbuchen.mockResolvedValue(detail({ status: 'verbucht' }))
    rendere()
    await screen.findByTestId('bk-buchungszeilen')
    expect(screen.queryByTestId('bk-frist-ausnahme')).not.toBeInTheDocument()
    await user.click(haken())
    await user.click(verbuchenKnopf())
    await waitFor(() => expect(api.verbuchen).toHaveBeenCalledWith('ab1', { vorschau_hash: 'vh1', abrechnungsdatum: '2027-03-01' }))
  })

  it('Ausnahmefeld erscheint nicht, wenn neben frist_abgelaufen ein weiteres Hindernis besteht', async () => {
    nutzer.superuser = true
    api.verbuchungsvorschau.mockResolvedValue(verbuchungsvorschau({
      mieter: [mieterZeile()], verbuchbar: false,
      hindernisse: [hinweis('frist_abgelaufen'), hinweis('personenkonto_fehlt')],
    }))
    rendere()
    await screen.findByTestId('bk-buchungszeilen')
    expect(screen.queryByTestId('bk-frist-ausnahme')).not.toBeInTheDocument()
  })
})

describe('BKSchrittVerbuchen: andere Status', () => {
  it('verbucht: nur Information, keine Verbuchungsvorschau, kein Button', async () => {
    rendere(detail({ status: 'verbucht', abrechnungsdatum: '2027-03-01', verbucht_am: '2027-03-02T10:00:00Z' }))
    expect(await screen.findByTestId('bk-verbuchen-fest')).toHaveTextContent('verbucht')
    expect(screen.queryByTestId('bk-verbuchen')).not.toBeInTheDocument()
    expect(api.verbuchungsvorschau).not.toHaveBeenCalled()
  })

  it('berechnet: Vorschau sichtbar, Button gesperrt mit „Nur eine geprüfte Abrechnung…“', async () => {
    api.verbuchungsvorschau.mockResolvedValue(verbuchungsvorschau({ status: 'berechnet', mieter: [mieterZeile()] }))
    rendere(detail({ status: 'berechnet' }))
    await screen.findByTestId('bk-buchungszeilen')
    expect(verbuchenKnopf()).toBeDisabled()
    expect(verbuchenKnopf()).toHaveAttribute('title', 'Nur eine geprüfte Abrechnung kann verbucht werden.')
  })

  it('Warnung vermieter_steuerangaben_fehlen: als Warnung mit Zusatztext und Link zum Objekt, blockiert das Verbuchen nicht', async () => {
    const user = userEvent.setup()
    api.verbuchungsvorschau.mockResolvedValue(verbuchungsvorschau({
      mieter: [mieterZeile()], verbuchbar: true,
      warnungen: [hinweis('vermieter_steuerangaben_fehlen', 'warnung', { meldung: 'Vertrag MV-1: Am Objekt fehlen Vermieterangaben.', fehlend: ['name'], mietvertrag_id: 'mv1' })],
    }))
    rendere()
    const w = await screen.findByTestId('bk-warnungen')
    expect(w).toHaveTextContent('Am Objekt fehlen Vermieterangaben.')
    expect(screen.getByTestId('bk-hinweis-zusatz')).toHaveTextContent('Vermieter-Name, -Anschrift und Steuernummer oder USt-IdNr.')
    expect(screen.getByTestId('bk-hinweis-zusatz')).toHaveTextContent('wird für steuerpflichtige BK-Abrechnungen benötigt')
    expect(screen.getByTestId('bk-hinweis-objekt')).toHaveAttribute('href', '/objekte/o1')
    expect(screen.queryByTestId('bk-hindernisse')).not.toBeInTheDocument()
    await user.click(haken())
    expect(verbuchenKnopf()).toBeEnabled()
  })
})
