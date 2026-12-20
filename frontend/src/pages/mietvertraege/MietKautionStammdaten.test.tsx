import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MietvertragDialog } from './MietvertragDialog'
import { MietKautionStammdaten } from './MietKautionStammdaten'
import { KAUTION_GESPERRT_HINWEIS, KAUTION_WIZARD_HINWEIS } from './mietKautionFormular'
import { mietvertraegeApi, type Mietvertrag } from '../../api/mietvertraege'
import { personenApi } from '../../api/personen'
import { buchhaltungApi } from '../../api/buchhaltung'
import { mietKautionApi } from '../../api/mietKaution'
import { wirtschaftsjahreApi } from '../../api/wirtschaftsjahre'
import { apiFehlerMit, kautionDetail, kautionZeile } from '../buchhaltung/mietKaution.testdaten'

vi.mock('../../api/mietvertraege', () => ({
  mietvertraegeApi: { create: vi.fn(), update: vi.fn(), warnungen: vi.fn() },
  mietvertragPersonenApi: { liste: vi.fn().mockResolvedValue([]), anlegen: vi.fn(), loeschen: vi.fn() },
}))
// Betriebskosten-Abschnitt der Maske (Stufe 6e): Kostenarten für die Auswahl.
vi.mock('../../api/mietBkStammdaten', () => ({ mietBkStammdatenApi: { kostenarten: vi.fn().mockResolvedValue([]) } }))
vi.mock('../../api/personen', () => ({ personenApi: { list: vi.fn() } }))
vi.mock('../../api/buchhaltung', () => ({ buchhaltungApi: { konten: vi.fn() } }))
vi.mock('../../api/wirtschaftsjahre', () => ({ wirtschaftsjahreApi: { list: vi.fn() } }))
vi.mock('../../api/mietKaution', () => ({
  mietKautionApi: { liste: vi.fn(), detail: vi.fn(), vorbelegung: vi.fn(), anlegen: vi.fn(), aendern: vi.fn() },
}))

const k = vi.mocked(mietKautionApi)

function vertrag(patch: Partial<Mietvertrag> = {}): Mietvertrag {
  return {
    id: 'mv1', einheit: 'e-1', mieter: 'p-1', beginn: '2027-01-01', ende: null, kaltmiete: '1000.00', nebenkosten_vorauszahlung: '0',
    umsatzsteuer_option: false, ust_satz: '19.00', kaution: '3000.00', status: 'aktiv', vertragsnummer: 'MV-1-0001', vertragsabschluss: null,
    kuendigungsverzicht_bis: null, staffeln: [], warnungen: [], personenkonto_id: null, personenkonto_nr: null, mieter_name: 'Max Mieter',
    einheit_nr: '1', objekt_id: 'o1', objekt_bezeichnung: 'Haus', objekt_nummer: 'H1', ...patch,
  }
}

const VORBELEGUNG = {
  mietvertrag_id: 'mv1', vertragsnummer: 'MV-1-0001', objekt_typ: 'ZH', vorhanden: false, wohnraum: true, soll_betrag: '3000.00',
  raten_vorschlag: [
    { nr: 1, faellig_am: '2027-01-01', betrag: '1000.00' }, { nr: 2, faellig_am: '2027-02-01', betrag: '1000.00' },
    { nr: 3, faellig_am: '2027-03-01', betrag: '1000.00' },
  ],
  warnungen: [{ code: 'obergrenze', text: 'Die Kaution übersteigt drei Nettokaltmieten (§ 551 BGB).' }], kaution_aktiv: true,
}

function mitClient(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>)
}

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(mietvertraegeApi.warnungen).mockResolvedValue({ warnungen: [] })
  vi.mocked(personenApi.list).mockResolvedValue([] as never)
  vi.mocked(wirtschaftsjahreApi.list).mockResolvedValue([{ id: 'wj1', jahr: 2027, status: 'offen' }] as never)
  vi.mocked(buchhaltungApi.konten).mockResolvedValue([
    { id: 'kto-18100', kontonummer: '18100', kontoname: 'Kautionskonto', aktiv: true, kontoart: 'standard' },
  ] as never)
})

describe('Kautionsstammdaten am Mietvertrag', () => {
  it('ohne Kaution: Vorbelegung mit Soll, Wohnraum und § 551-Warnung (nicht blockierend); Anlegen mit 3-Raten-Vorschlag', async () => {
    const user = userEvent.setup()
    k.liste.mockResolvedValue({ kaution_aktiv: true, kautionen: [] })
    k.vorbelegung.mockResolvedValue(VORBELEGUNG)
    k.anlegen.mockResolvedValue(kautionDetail())
    mitClient(<MietKautionStammdaten vertrag={vertrag()} />)
    expect(await screen.findByLabelText(/Soll-Betrag/)).toHaveValue('3000,00')
    expect(screen.getByLabelText(/Wohnraummiete/)).toBeChecked()
    expect(screen.getByTestId('kaution-stamm-warnungen')).toHaveTextContent(/drei Nettokaltmieten/)
    await user.selectOptions(screen.getByLabelText('Raten'), 'vorschlag')
    await user.selectOptions(screen.getByLabelText(/Anlage-Bank-Konto/), 'kto-18100')
    await user.click(screen.getByRole('button', { name: 'Mietkaution anlegen' }))
    await waitFor(() => expect(k.anlegen).toHaveBeenCalledTimes(1))
    expect(k.anlegen).toHaveBeenCalledWith(expect.objectContaining({
      mietvertrag: 'mv1', soll_betrag: '3000.00', wohnraum: true, raten_vorschlag: true, anlage_bank_sachkonto: 'kto-18100',
    }))
    expect(await screen.findByTestId('kaution-stamm-gespeichert')).toBeInTheDocument()
  })

  it('„3-Raten-Vorschlag übernehmen“ füllt eigene Raten, Summe gegen Soll sichtbar', async () => {
    const user = userEvent.setup()
    k.liste.mockResolvedValue({ kaution_aktiv: true, kautionen: [] })
    k.vorbelegung.mockResolvedValue(VORBELEGUNG)
    mitClient(<MietKautionStammdaten vertrag={vertrag()} />)
    await user.click(await screen.findByRole('button', { name: '3-Raten-Vorschlag übernehmen' }))
    expect(screen.getByLabelText('Rate 3 Betrag')).toHaveValue('1000,00')
    expect(screen.getByTestId('kaution-stamm-ratensumme')).toHaveTextContent(/3\.000,00.*3\.000,00/)
  })

  it('ungültige Eingabe: lokale Fehlerliste, kein Aufruf; 400 vom Backend lesbar', async () => {
    const user = userEvent.setup()
    k.liste.mockResolvedValue({ kaution_aktiv: true, kautionen: [] })
    k.vorbelegung.mockResolvedValue({ ...VORBELEGUNG, soll_betrag: null, warnungen: [] })
    k.anlegen.mockRejectedValueOnce(apiFehlerMit(400, { error: 'Die Summe der Raten entspricht nicht dem Soll-Betrag.' }))
    mitClient(<MietKautionStammdaten vertrag={vertrag({ kaution: '0' })} />)
    await user.click(await screen.findByRole('button', { name: 'Mietkaution anlegen' }))
    expect(await screen.findByTestId('kaution-stamm-fehler')).toHaveTextContent(/Soll-Betrag/)
    expect(k.anlegen).not.toHaveBeenCalled()
    await user.type(screen.getByLabelText(/Soll-Betrag/), '3000')
    await user.click(screen.getByRole('button', { name: 'Mietkaution anlegen' }))
    expect(await screen.findByText('Die Summe der Raten entspricht nicht dem Soll-Betrag.')).toBeInTheDocument()
  })

  it('Schalter aus: Hinweis „noch nicht freigegeben“, Speichern gesperrt', async () => {
    k.liste.mockResolvedValue({ kaution_aktiv: false, kautionen: [] })
    k.vorbelegung.mockResolvedValue({ ...VORBELEGUNG, kaution_aktiv: false })
    mitClient(<MietKautionStammdaten vertrag={vertrag()} />)
    expect(await screen.findByTestId('kaution-nicht-freigegeben')).toHaveTextContent(/noch nicht freigegeben/)
    expect(screen.getByRole('button', { name: 'Mietkaution anlegen' })).toBeDisabled()
  })

  it('vorhandene Kaution: Formular aus den Daten, Warnungen aus dem Detail, Änderung des Soll nach Bewegung braucht Grund', async () => {
    const user = userEvent.setup()
    k.liste.mockResolvedValue({ kaution_aktiv: true, kautionen: [kautionZeile()] })
    k.detail.mockResolvedValue(kautionDetail({ warnungen: [{ code: 'rate', text: 'Mehr als drei Raten.' }] }))
    k.vorbelegung.mockResolvedValue({ ...VORBELEGUNG, vorhanden: true })
    k.aendern.mockResolvedValue(kautionDetail())
    mitClient(<MietKautionStammdaten vertrag={vertrag()} />)
    const soll = await screen.findByLabelText(/Soll-Betrag/)
    expect(soll).toHaveValue('3000,00')
    expect(screen.getByTestId('kaution-stamm-warnungen')).toHaveTextContent('Mehr als drei Raten.')
    expect(screen.queryByLabelText(/Begründung der Änderung/)).not.toBeInTheDocument()
    await user.clear(soll)
    await user.type(soll, '2000')
    expect(await screen.findByLabelText(/Begründung der Änderung/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Mietkaution speichern' }))
    expect(await screen.findByTestId('kaution-stamm-fehler')).toHaveTextContent(/begründen/)
    expect(k.aendern).not.toHaveBeenCalled()
    await user.type(screen.getByLabelText(/Begründung der Änderung/), 'Nachtrag zum Vertrag')
    await user.click(screen.getByRole('button', { name: 'Mietkaution speichern' }))
    await waitFor(() => expect(k.aendern).toHaveBeenCalledTimes(1))
    expect(k.aendern).toHaveBeenCalledWith('k1', expect.objectContaining({ soll_betrag: '2000.00', grund: 'Nachtrag zum Vertrag' }))
  })

  it('Phase nicht laufend: Stammdaten schreibgeschützt', async () => {
    k.liste.mockResolvedValue({ kaution_aktiv: true, kautionen: [kautionZeile({ phase: 'abrechnung' })] })
    k.detail.mockResolvedValue(kautionDetail({ phase: 'abrechnung' }))
    k.vorbelegung.mockResolvedValue({ ...VORBELEGUNG, vorhanden: true })
    mitClient(<MietKautionStammdaten vertrag={vertrag()} />)
    expect(await screen.findByText(/nur im laufenden Mietverhältnis änderbar/)).toBeInTheDocument()
    expect(screen.getByLabelText(/Soll-Betrag/)).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Mietkaution speichern' })).toBeDisabled()
  })
})

describe('Mietvertrag-Dialog: Feld „Kaution“', () => {
  function dialog(v?: Mietvertrag) {
    mitClient(<MietvertragDialog einheit={{ id: 'e-1', einheit_nr: '1' }} objektUmsatzsteuerPflichtig={false} vertrag={v} onClose={() => {}} onGespeichert={() => {}} />)
  }

  it('Anlegen (Wizard-Fall): nur Betrag, Hinweis auf Nachpflege, kein Kautionsabschnitt', async () => {
    dialog()
    expect(await screen.findByTestId('kaution-feld-hinweis')).toHaveTextContent(KAUTION_WIZARD_HINWEIS)
    expect(screen.getByLabelText('Kaution')).not.toHaveAttribute('readonly')
    expect(screen.queryByTestId('kaution-stammdaten')).not.toBeInTheDocument()
    expect(k.liste).not.toHaveBeenCalled()
  })

  it('Bearbeiten mit vorhandener Mietkaution: Feld „Kaution“ schreibgeschützt mit Hinweis, Kautionsabschnitt eingebettet, kaution nicht im Payload', async () => {
    const user = userEvent.setup()
    k.liste.mockResolvedValue({ kaution_aktiv: true, kautionen: [kautionZeile()] })
    k.detail.mockResolvedValue(kautionDetail())
    k.vorbelegung.mockResolvedValue({ ...VORBELEGUNG, vorhanden: true })
    vi.mocked(mietvertraegeApi.update).mockResolvedValue(vertrag())
    dialog(vertrag())
    await waitFor(() => expect(screen.getByLabelText('Kaution')).toHaveAttribute('readonly'))
    expect(screen.getByTestId('kaution-feld-hinweis')).toHaveTextContent(KAUTION_GESPERRT_HINWEIS)
    expect(await screen.findByTestId('kaution-stammdaten')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Speichern' }))
    await waitFor(() => expect(mietvertraegeApi.update).toHaveBeenCalled())
    expect(vi.mocked(mietvertraegeApi.update).mock.calls[0][1]).not.toHaveProperty('kaution')
  })

  it('Bearbeiten ohne Mietkaution: Feld bleibt änderbar und wird gesendet', async () => {
    const user = userEvent.setup()
    k.liste.mockResolvedValue({ kaution_aktiv: true, kautionen: [] })
    k.vorbelegung.mockResolvedValue(VORBELEGUNG)
    vi.mocked(mietvertraegeApi.update).mockResolvedValue(vertrag())
    dialog(vertrag())
    await screen.findByLabelText(/Soll-Betrag/)
    expect(screen.getByLabelText('Kaution')).not.toHaveAttribute('readonly')
    await user.click(screen.getByRole('button', { name: 'Speichern' }))
    await waitFor(() => expect(mietvertraegeApi.update).toHaveBeenCalled())
    expect(vi.mocked(mietvertraegeApi.update).mock.calls[0][1]).toHaveProperty('kaution')
  })
})
