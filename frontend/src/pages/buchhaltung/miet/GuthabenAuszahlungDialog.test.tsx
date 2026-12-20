import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { GuthabenAuszahlungDialog } from './GuthabenAuszahlungDialog'
import { buchhaltungApi } from '../../../api/buchhaltung'
import { wirtschaftsjahreApi } from '../../../api/wirtschaftsjahre'
import { mietGuthabenAuszahlungApi } from '../../../api/mietGuthabenAuszahlung'
import {
  SCHALTER_AUS, SCHALTER_CODE_GESPERRT, SCHALTER_FREI, apiFehlerMit, auszahlung, hinweis, konto, umsatz, vorschau,
} from './guthabenAuszahlung.testdaten'

vi.mock('../../../api/mietGuthabenAuszahlung', () => ({
  mietGuthabenAuszahlungApi: { vorschau: vi.fn(), anlegen: vi.fn(), liste: vi.fn(), kandidaten: vi.fn(), abstimmung: vi.fn(), stornieren: vi.fn() },
}))
vi.mock('../../../api/buchhaltung', () => ({
  buchhaltungApi: { eBankingBuchungen: vi.fn(), eBankingBuchung: vi.fn(), konten: vi.fn(), personenkontenMitSaldo: vi.fn() },
}))
vi.mock('../../../api/wirtschaftsjahre', () => ({ wirtschaftsjahreApi: { list: vi.fn() } }))

const api = vi.mocked(mietGuthabenAuszahlungApi)
const bApi = vi.mocked(buchhaltungApi)
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/
const BUCHEN = 'Auszahlung buchen'
const onClose = vi.fn()
const onErfolg = vi.fn()

function bankKonto(id: string, nr: string, name: string) {
  return { id, kontonummer: nr, kontoname: name, aktiv: true, kontoart: 'standard' }
}

beforeEach(() => {
  vi.resetAllMocks()
  api.liste.mockResolvedValue({ schalter: SCHALTER_FREI, auszahlungen: [] })
  api.vorschau.mockResolvedValue(vorschau())
  api.anlegen.mockResolvedValue(auszahlung())
  api.kandidaten.mockResolvedValue({ schalter: SCHALTER_FREI, kandidaten: [] })
  bApi.eBankingBuchungen.mockResolvedValue([umsatz()])
  bApi.konten.mockResolvedValue([bankKonto('b1', '18000', 'Bank Giro'), bankKonto('b2', '18100', 'Kautionskonto'), bankKonto('b3', '18200', 'Bank Rücklage')] as never)
  bApi.personenkontenMitSaldo.mockResolvedValue([konto(), konto({ id: 'pk2', kontonummer: '5001', eigentuemer_name: 'Gerda Gewerbe' })])
  vi.mocked(wirtschaftsjahreApi.list).mockResolvedValue([{ id: 'wj1', jahr: 2026, status: 'offen' }] as never)
})

function rendere(props: Partial<React.ComponentProps<typeof GuthabenAuszahlungDialog>> = {}) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const invalidate = vi.spyOn(qc, 'invalidateQueries')
  const ui = render(
    <QueryClientProvider client={qc}>
      <GuthabenAuszahlungDialog objektId="o1" konto={konto()} guthaben={50} onClose={onClose} onErfolg={onErfolg} {...props} />
    </QueryClientProvider>,
  )
  return { ...ui, invalidate }
}

async function waehleAusgang(user: ReturnType<typeof userEvent.setup>) {
  const zeile = (await screen.findAllByTestId('ga-ausgang'))[0]
  await user.click(zeile)
}
const buchenKnopf = () => screen.getByRole('button', { name: BUCHEN })
const vorschauKnopf = () => screen.getByRole('button', { name: 'Vorschau' })

describe('GuthabenAuszahlungDialog: Mieterkonto, mit Kontoumsatz', () => {
  it('listet offene Ausgänge des Objekts, IBAN-Treffer zuerst; Eingänge und Verbuchte fehlen', async () => {
    bApi.eBankingBuchungen.mockResolvedValue([
      umsatz({ id: 'fremd', auftraggeber_iban: 'DE99', auftraggeber_name: 'Fremder', buchungsdatum: '2026-12-15' }),
      umsatz({ id: 'treffer' }),
      umsatz({ id: 'eingang', betrag: '50.00' }),
      umsatz({ id: 'erledigt', status: 'verbucht' }),
    ])
    rendere()
    const zeilen = await screen.findAllByTestId('ga-ausgang')
    expect(zeilen).toHaveLength(2)
    expect(within(zeilen[0]).getByText('IBAN-Treffer')).toBeInTheDocument()
    expect(zeilen[1]).toHaveTextContent('Fremder')
    expect(bApi.eBankingBuchungen).toHaveBeenCalledWith({ objekt: 'o1', status: 'importiert,erkannt,vorschlag,unklar' })
  })

  it('Hash-Flow: Vorschau zeigt Teile, Buchungszeile, Empfänger; gebucht wird erst nach Bestätigung mit vorschau_hash und Idempotenzschlüssel', async () => {
    const user = userEvent.setup()
    const { invalidate } = rendere()
    expect(vorschauKnopf()).toBeDisabled()
    expect(buchenKnopf()).toBeDisabled()
    await waehleAusgang(user)
    await user.click(vorschauKnopf())

    expect(api.vorschau).toHaveBeenCalledWith({ personenkonto: 'pk1', kontoumsatz: 'ku1' })
    const v = await screen.findByTestId('ga-vorschau')
    expect(within(v).getByText('MZ-2026-000001')).toBeInTheDocument()
    expect(within(v).getByTestId('ga-buchungszeile')).toHaveTextContent('Personenkonto 5000 Max Mieter')
    expect(within(v).getByTestId('ga-buchungszeile')).toHaveTextContent('18000 Bank Giro')
    expect(within(v).getByTestId('ga-empfaenger')).toHaveTextContent('DE02120300000000202051')
    expect(within(v).getByTestId('ga-empfaenger')).toHaveTextContent('Guthaben-Auszahlung MV-1 Max Mieter')

    // ohne Bestätigung kein Buchen
    expect(buchenKnopf()).toBeDisabled()
    await user.click(buchenKnopf())
    expect(api.anlegen).not.toHaveBeenCalled()

    await user.click(within(screen.getByTestId('ga-bestaetigung')).getByRole('checkbox'))
    expect(buchenKnopf()).toBeEnabled()
    await user.click(buchenKnopf())

    await waitFor(() => expect(api.anlegen).toHaveBeenCalledTimes(1))
    const body = api.anlegen.mock.calls[0][0]
    expect(body).toMatchObject({ personenkonto: 'pk1', kontoumsatz: 'ku1', vorschau_hash: 'hash-1' })
    expect(body.idempotenz_schluessel).toMatch(UUID)
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    expect(onErfolg).toHaveBeenCalledWith(expect.objectContaining({ id: 'a1' }))
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ['kontoauszug'] })
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ['miet-guthaben-auszahlung'] })
  })

  it('jede Änderung der Eingabe nimmt Vorschau und Bestätigung zurück', async () => {
    const user = userEvent.setup()
    bApi.eBankingBuchungen.mockResolvedValue([umsatz(), umsatz({ id: 'ku2', buchungsdatum: '2026-12-01' })])
    rendere()
    await waehleAusgang(user)
    await user.click(vorschauKnopf())
    await user.click(within(await screen.findByTestId('ga-bestaetigung')).getByRole('checkbox'))
    expect(buchenKnopf()).toBeEnabled()
    await user.click((await screen.findAllByTestId('ga-ausgang'))[1])
    expect(screen.getByTestId('ga-vorschau-veraltet')).toBeInTheDocument()
    expect(screen.queryByTestId('ga-vorschau')).not.toBeInTheDocument()
    expect(buchenKnopf()).toBeDisabled()
  })

  it('409 veraltet: Vorschau wird neu geladen, gebucht wird erst nach neuer Bestätigung mit dem neuen Hash', async () => {
    const user = userEvent.setup()
    api.anlegen.mockRejectedValueOnce(apiFehlerMit(409, { error: 'Die Vorschau ist veraltet (Daten haben sich geändert) — bitte die Vorschau neu abrufen.', fehlercode: 'veraltet' }))
    api.vorschau.mockResolvedValueOnce(vorschau()).mockResolvedValueOnce(vorschau({ vorschau_hash: 'hash-2' }))
    rendere()
    await waehleAusgang(user)
    await user.click(vorschauKnopf())
    await user.click(within(await screen.findByTestId('ga-bestaetigung')).getByRole('checkbox'))
    await user.click(buchenKnopf())

    await waitFor(() => expect(api.vorschau).toHaveBeenCalledTimes(2))
    expect(await screen.findByTestId('ga-info')).toHaveTextContent(/veraltet/)
    expect(onClose).not.toHaveBeenCalled()
    // Bestätigung wurde zurückgesetzt
    const box = await screen.findByTestId('ga-bestaetigung')
    expect(within(box).getByRole('checkbox')).not.toBeChecked()
    expect(buchenKnopf()).toBeDisabled()

    await user.click(within(box).getByRole('checkbox'))
    await user.click(buchenKnopf())
    await waitFor(() => expect(api.anlegen).toHaveBeenCalledTimes(2))
    expect(api.anlegen.mock.calls[1][0]).toMatchObject({ vorschau_hash: 'hash-2' })
    // derselbe Idempotenzschlüssel je Dialogöffnung
    expect(api.anlegen.mock.calls[1][0].idempotenz_schluessel).toBe(api.anlegen.mock.calls[0][0].idempotenz_schluessel)
  })

  it('anderer 409 (Kontoumsatz inzwischen verbucht): verständlicher Text, Vorschau verworfen, Dialog bleibt offen', async () => {
    const user = userEvent.setup()
    api.anlegen.mockRejectedValueOnce(apiFehlerMit(409, { error: 'Dieser Kontoumsatz ist bereits verbucht.', fehlercode: 'ku_verbucht' }))
    rendere()
    await waehleAusgang(user)
    await user.click(vorschauKnopf())
    await user.click(within(await screen.findByTestId('ga-bestaetigung')).getByRole('checkbox'))
    await user.click(buchenKnopf())
    expect(await screen.findByRole('alert')).toHaveTextContent(/bereits verbucht/)
    expect(screen.getByRole('alert')).toHaveTextContent(/anderen offenen Ausgang/)
    expect(screen.queryByTestId('ga-vorschau')).not.toBeInTheDocument()
    expect(onClose).not.toHaveBeenCalled()
  })
})

describe('GuthabenAuszahlungDialog: Schalter- und Code-Sperre ohne Umgehung', () => {
  it('Umgebungsschalter aus: Banner mit Grund schon beim Öffnen, Vorschau geht, Buchen bleibt gesperrt', async () => {
    const user = userEvent.setup()
    api.liste.mockResolvedValue({ schalter: SCHALTER_AUS, auszahlungen: [] })
    api.vorschau.mockResolvedValue(vorschau({ schalter: SCHALTER_AUS }))
    rendere()
    const banner = await screen.findByTestId('ga-sperre')
    expect(banner).toHaveTextContent('MIET_GUTHABEN_AUSZAHLUNG_AKTIV')
    await waehleAusgang(user)
    await user.click(vorschauKnopf())
    await screen.findByTestId('ga-vorschau')
    // keine Bestätigung, kein Buchen
    expect(screen.queryByTestId('ga-bestaetigung')).not.toBeInTheDocument()
    expect(buchenKnopf()).toBeDisabled()
    expect(buchenKnopf()).toHaveAttribute('title', 'Noch nicht freigegeben')
    await user.click(buchenKnopf())
    expect(api.anlegen).not.toHaveBeenCalled()
  })

  it('harte Code-Sperre: auch bei aktivem Umgebungsschalter nur Banner und deaktivierter Knopf', async () => {
    const user = userEvent.setup()
    api.liste.mockResolvedValue({ schalter: SCHALTER_CODE_GESPERRT, auszahlungen: [] })
    api.vorschau.mockResolvedValue(vorschau({ schalter: SCHALTER_CODE_GESPERRT }))
    rendere()
    expect(await screen.findByTestId('ga-sperre')).toHaveTextContent('technisch gesperrt')
    await waehleAusgang(user)
    await user.click(vorschauKnopf())
    await screen.findByTestId('ga-vorschau')
    expect(screen.getByTestId('ga-sperre')).toBeInTheDocument()
    expect(buchenKnopf()).toBeDisabled()
    expect(api.anlegen).not.toHaveBeenCalled()
  })

  it('409 schalter_aus beim Buchen (Stand hat sich geändert): Meldung „Noch nicht freigegeben“, nichts gebucht', async () => {
    const user = userEvent.setup()
    api.anlegen.mockRejectedValueOnce(apiFehlerMit(409, { error: 'Die Guthaben-Auszahlung ist bis zur ausdrücklichen Freigabe technisch gesperrt.', fehlercode: 'schalter_aus' }))
    rendere()
    await waehleAusgang(user)
    await user.click(vorschauKnopf())
    await user.click(within(await screen.findByTestId('ga-bestaetigung')).getByRole('checkbox'))
    await user.click(buchenKnopf())
    expect(await screen.findByRole('alert')).toHaveTextContent('Noch nicht freigegeben: Die Guthaben-Auszahlung ist bis zur ausdrücklichen Freigabe technisch gesperrt.')
    expect(onClose).not.toHaveBeenCalled()
  })

  it('freier Schalter: kein Banner', async () => {
    rendere()
    await screen.findAllByTestId('ga-ausgang')
    expect(screen.queryByTestId('ga-sperre')).not.toBeInTheDocument()
  })
})

describe('GuthabenAuszahlungDialog: ohne Kontoumsatz', () => {
  async function wechsleOhne(user: ReturnType<typeof userEvent.setup>) {
    await user.click(screen.getByRole('radio', { name: /ohne Kontoumsatz/ }))
  }

  it('Pflichtfelder: Bank-Sachkonto (ohne Kautionskonto 18100) und Begründung ab 10 Zeichen; Hinweis „Kontoumsatz später NICHT zusätzlich buchen“', async () => {
    const user = userEvent.setup()
    rendere()
    await wechsleOhne(user)
    expect(screen.getByTestId('ga-ohne-hinweis')).toHaveTextContent('Kontoumsatz dieser Überweisung später NICHT zusätzlich buchen')
    expect(vorschauKnopf()).toBeDisabled()
    // Betrag ist mit dem Guthaben vorbelegt, das Datum mit heute
    expect(screen.getByLabelText(/Betrag \(EUR\)/)).toHaveValue('50,00')

    const bank = screen.getByLabelText(/Bank-Sachkonto/)
    await waitFor(() => expect(within(bank).getAllByRole('option').length).toBeGreaterThan(1))
    expect(within(bank).queryByText(/18100/)).not.toBeInTheDocument()
    await user.selectOptions(bank, 'b1')
    await user.type(screen.getByLabelText(/Begründung \/ Beleg/), 'zu kurz 9')
    expect(vorschauKnopf()).toBeDisabled()
    expect(screen.getByTestId('ga-fehlend')).toHaveTextContent('mindestens 10 Zeichen')
    await user.type(screen.getByLabelText(/Begründung \/ Beleg/), 'x')
    expect(vorschauKnopf()).toBeEnabled()
  })

  it('Betrag über dem Guthaben sperrt die Vorschau', async () => {
    const user = userEvent.setup()
    rendere()
    await wechsleOhne(user)
    const bank = screen.getByLabelText(/Bank-Sachkonto/)
    await waitFor(() => expect(within(bank).getAllByRole('option').length).toBeGreaterThan(1))
    await user.selectOptions(bank, 'b1')
    await user.type(screen.getByLabelText(/Begründung \/ Beleg/), 'Barauszahlung gegen Quittung')
    const betrag = screen.getByLabelText(/Betrag \(EUR\)/)
    await user.clear(betrag)
    await user.type(betrag, '50,01')
    expect(vorschauKnopf()).toBeDisabled()
    expect(screen.getByTestId('ga-fehlend')).toHaveTextContent('übersteigt das Guthaben')
  })

  it('Vorschau und Buchen mit Bank, Grund, Betrag und Datum; die Bestätigung nennt den späteren Kontoumsatz', async () => {
    const user = userEvent.setup()
    api.vorschau.mockResolvedValue(vorschau({ kontoumsatz_id: null, ohne_kontoumsatz_grund: 'Barauszahlung gegen Quittung 17', warnungen: [hinweis('ohne_kontoumsatz', '', 'warnung')] }))
    rendere()
    await wechsleOhne(user)
    const bank = screen.getByLabelText(/Bank-Sachkonto/)
    await waitFor(() => expect(within(bank).getAllByRole('option').length).toBeGreaterThan(1))
    await user.selectOptions(bank, 'b1')
    await user.type(screen.getByLabelText(/Begründung \/ Beleg/), 'Barauszahlung gegen Quittung 17')
    await user.click(vorschauKnopf())
    const heute = new Date()
    const heuteIso = `${heute.getFullYear()}-${String(heute.getMonth() + 1).padStart(2, '0')}-${String(heute.getDate()).padStart(2, '0')}`
    expect(api.vorschau).toHaveBeenCalledWith({
      personenkonto: 'pk1', betrag: '50.00', datum: heuteIso, bank_sachkonto: 'b1', ohne_kontoumsatz_grund: 'Barauszahlung gegen Quittung 17',
    })
    expect(await screen.findByTestId('ga-warnungen')).toHaveTextContent('NICHT zusätzlich buchen')
    const box = screen.getByTestId('ga-bestaetigung')
    expect(box).toHaveTextContent('Kontoumsatz später nicht zusätzlich gebucht')
    await user.click(within(box).getByRole('checkbox'))
    await user.click(buchenKnopf())
    await waitFor(() => expect(api.anlegen).toHaveBeenCalledWith(expect.objectContaining({
      personenkonto: 'pk1', betrag: '50.00', bank_sachkonto: 'b1', vorschau_hash: 'hash-1',
    })))
  })
})

describe('GuthabenAuszahlungDialog: Hindernisse und optionale Felder', () => {
  it('Hindernis offene_posten: Text sichtbar, Buchen gesperrt; Bestätigungsfeld erscheint und lädt die Vorschau mit trotz_offener_posten neu', async () => {
    const user = userEvent.setup()
    api.vorschau
      .mockResolvedValueOnce(vorschau({
        ausfuehrbar: false, offene_posten_faellig: '800.00',
        hindernisse: [hinweis('offene_posten', 'Der Mieter hat fällige offene Posten über 800,00 €. Das Guthaben sollte zuerst verrechnet werden.')],
      }))
      .mockResolvedValueOnce(vorschau({ trotz_offener_posten: true, warnungen: [hinweis('offene_posten', 'Auszahlung ausdrücklich bestätigt.', 'warnung')], vorschau_hash: 'hash-2' }))
    rendere()
    await waehleAusgang(user)
    expect(screen.queryByTestId('ga-trotz')).not.toBeInTheDocument()
    await user.click(vorschauKnopf())
    expect(await screen.findByTestId('ga-hindernisse')).toHaveTextContent('Fällige offene Posten')
    expect(screen.getByTestId('ga-hindernisse')).toHaveTextContent('800,00')
    expect(screen.queryByTestId('ga-bestaetigung')).not.toBeInTheDocument()
    expect(buchenKnopf()).toBeDisabled()

    await user.click(within(screen.getByTestId('ga-trotz')).getByRole('checkbox'))
    await waitFor(() => expect(api.vorschau).toHaveBeenCalledTimes(2))
    expect(api.vorschau).toHaveBeenLastCalledWith({ personenkonto: 'pk1', kontoumsatz: 'ku1', trotz_offener_posten: true })
    expect(await screen.findByTestId('ga-warnungen')).toHaveTextContent('ausdrücklich bestätigt')
    await user.click(within(await screen.findByTestId('ga-bestaetigung')).getByRole('checkbox'))
    await user.click(buchenKnopf())
    await waitFor(() => expect(api.anlegen).toHaveBeenCalledWith(expect.objectContaining({ trotz_offener_posten: true, vorschau_hash: 'hash-2' })))
  })

  it('Hindernis empfaenger_fremd: Begründungsfeld erscheint erst auf Meldung und geht mit der nächsten Vorschau mit', async () => {
    const user = userEvent.setup()
    api.vorschau
      .mockResolvedValueOnce(vorschau({ ausfuehrbar: false, hindernisse: [hinweis('empfaenger_fremd', 'Die IBAN des Kontoumsatzes (DE02…2051) gehört nicht zum Mieter.')] }))
      .mockResolvedValueOnce(vorschau({ empfaenger: { iban: 'DE02120300000000202051', name: 'Erika Mieter', verwendungszweck_vorschlag: 'x', abweichend: true } }))
    rendere()
    await waehleAusgang(user)
    expect(screen.queryByTestId('ga-abweichend')).not.toBeInTheDocument()
    await user.click(vorschauKnopf())
    expect(await screen.findByTestId('ga-hindernisse')).toHaveTextContent('Empfänger-IBAN gehört nicht zum Mieter')
    await user.type(within(screen.getByTestId('ga-abweichend')).getByRole('textbox'), 'Konto der Ehefrau, Mieter bittet darum')
    await user.click(vorschauKnopf())
    await waitFor(() => expect(api.vorschau).toHaveBeenCalledTimes(2))
    expect(api.vorschau).toHaveBeenLastCalledWith({
      personenkonto: 'pk1', kontoumsatz: 'ku1', abweichender_empfaenger_begruendung: 'Konto der Ehefrau, Mieter bittet darum',
    })
    expect(await screen.findByTestId('ga-empfaenger')).toHaveTextContent('abweichend, begründet')
  })

  it('steuerpflichtiger Vertrag: Hinweis beim Öffnen; Vorschau ust_schalter_aus erklärt den eigenen Schalter und SB-A, Buchen gesperrt', async () => {
    const user = userEvent.setup()
    api.vorschau.mockResolvedValue(vorschau({
      ust_noetig: true, ausfuehrbar: false,
      hindernisse: [hinweis('ust_schalter_aus', '')],
    }))
    rendere({ konto: konto({ umsatzsteuer_option: true }) })
    expect(screen.getByTestId('ga-ust-vertrag')).toHaveTextContent('Umsatzsteuer-Option')
    expect(screen.getByTestId('ga-ust-vertrag')).toHaveTextContent('SB-A')
    await waehleAusgang(user)
    await user.click(vorschauKnopf())
    const h = await screen.findByTestId('ga-hindernisse')
    expect(h).toHaveTextContent('Steuerpflichtiger Vertrag: noch nicht freigegeben')
    expect(h).toHaveTextContent('eigenen Schalter')
    expect(screen.getByTestId('ga-ust-noetig')).toHaveTextContent('Steuerberater')
    expect(buchenKnopf()).toBeDisabled()
  })

  it('steuerfreier Vertrag: kein USt-Hinweis', async () => {
    rendere()
    await screen.findAllByTestId('ga-ausgang')
    expect(screen.queryByTestId('ga-ust-vertrag')).not.toBeInTheDocument()
  })

  it('Vorschau-Fehler (400): Meldung sichtbar, keine Vorschau', async () => {
    const user = userEvent.setup()
    api.vorschau.mockRejectedValueOnce(apiFehlerMit(400, { error: 'Der Kontoumsatz hat den Status „Verbucht“.', fehlercode: 'ku_nicht_offen' }))
    rendere()
    await waehleAusgang(user)
    await user.click(vorschauKnopf())
    expect(await screen.findByRole('alert')).toHaveTextContent('Status „Verbucht“')
    expect(screen.queryByTestId('ga-vorschau')).not.toBeInTheDocument()
  })
})

describe('GuthabenAuszahlungDialog: Einstieg aus dem E-Banking (fester Kontoumsatz)', () => {
  it('ein Kandidat mit IBAN-Treffer ist vorbelegt; Vorschau mit Kontoumsatz und Kandidat; gebucht erst nach Bestätigung', async () => {
    const user = userEvent.setup()
    api.kandidaten.mockResolvedValue({
      schalter: SCHALTER_FREI,
      kandidaten: [{ personenkonto_id: 'pk1', kontonummer: '5000', mietvertrag_id: 'mv1', vertragsnummer: 'MV-1', mieter_name: 'Max Mieter', guthaben: '80.00' }],
    })
    rendere({ konto: undefined, guthaben: null, kontoumsatz: umsatz() })
    expect(api.kandidaten).toHaveBeenCalledWith('ku1')
    const kand = await screen.findByTestId('ga-kandidat')
    expect(within(kand).getByRole('radio')).toBeChecked()
    expect(screen.getByTestId('ga-umsatz')).toHaveTextContent('Max Mieter')
    expect(screen.queryByTestId('ga-ausgang')).not.toBeInTheDocument()
    expect(bApi.eBankingBuchungen).not.toHaveBeenCalled()

    await user.click(vorschauKnopf())
    expect(api.vorschau).toHaveBeenCalledWith({ personenkonto: 'pk1', kontoumsatz: 'ku1' })
    await user.click(within(await screen.findByTestId('ga-bestaetigung')).getByRole('checkbox'))
    await user.click(buchenKnopf())
    await waitFor(() => expect(api.anlegen).toHaveBeenCalledWith(expect.objectContaining({ personenkonto: 'pk1', kontoumsatz: 'ku1', vorschau_hash: 'hash-1' })))
  })

  it('mehrere Kandidaten: nichts vorausgewählt, Auswahl nötig', async () => {
    const user = userEvent.setup()
    api.kandidaten.mockResolvedValue({
      schalter: SCHALTER_FREI,
      kandidaten: [
        { personenkonto_id: 'pk1', kontonummer: '5000', mietvertrag_id: 'mv1', vertragsnummer: 'MV-1', mieter_name: 'Max Mieter', guthaben: '80.00' },
        { personenkonto_id: 'pk2', kontonummer: '5001', mietvertrag_id: 'mv2', vertragsnummer: 'MV-2', mieter_name: 'Max Mieter jun.', guthaben: '60.00' },
      ],
    })
    rendere({ konto: undefined, guthaben: null, kontoumsatz: umsatz() })
    const kand = await screen.findAllByTestId('ga-kandidat')
    expect(kand).toHaveLength(2)
    kand.forEach(k => expect(within(k).getByRole('radio')).not.toBeChecked())
    expect(vorschauKnopf()).toBeDisabled()
    await user.click(within(kand[1]).getByRole('radio'))
    expect(vorschauKnopf()).toBeEnabled()
    await user.click(vorschauKnopf())
    expect(api.vorschau).toHaveBeenCalledWith({ personenkonto: 'pk2', kontoumsatz: 'ku1' })
  })

  it('kein Kandidat: Hinweis, anderes Mieterkonto wählbar', async () => {
    const user = userEvent.setup()
    rendere({ konto: undefined, guthaben: null, kontoumsatz: umsatz() })
    expect(await screen.findByTestId('ga-keine-kandidaten')).toBeInTheDocument()
    expect(vorschauKnopf()).toBeDisabled()
    await user.click(screen.getByRole('checkbox', { name: /Anderes Mieterkonto/ }))
    const sel = await screen.findByLabelText('Anderes Mieterkonto')
    await waitFor(() => expect(within(sel).getAllByRole('option')).toHaveLength(3))
    await user.selectOptions(sel, 'pk2')
    expect(vorschauKnopf()).toBeEnabled()
  })
})
