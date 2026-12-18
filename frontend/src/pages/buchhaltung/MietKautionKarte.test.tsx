import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MietKautionKarte } from './MietKautionKarte'
import { buchhaltungApi } from '../../api/buchhaltung'
import { mietKautionApi } from '../../api/mietKaution'
import { mietSollstellungApi } from '../../api/mietSollstellung'
import { wirtschaftsjahreApi } from '../../api/wirtschaftsjahre'
import { apiFehlerMit, kautionDetail, kautionVorschau, kautionZeile, mieterKonto } from './mietKaution.testdaten'
import { LISTE_STICHTAG_HINWEIS, STORNO_HINWEIS, VERRECHNUNG_HINWEIS, ZINS_ABGESCHLOSSEN_HINWEIS } from './mietKaution'

vi.mock('../../api/buchhaltung', () => ({ buchhaltungApi: { konten: vi.fn() } }))
vi.mock('../../api/wirtschaftsjahre', () => ({ wirtschaftsjahreApi: { list: vi.fn() } }))
vi.mock('../../api/mietSollstellung', () => ({ mietSollstellungApi: { sollstellungen: vi.fn() } }))
vi.mock('../../api/mietKaution', () => ({
  mietKautionApi: {
    liste: vi.fn(), detail: vi.fn(), eingangVorschau: vi.fn(), eingang: vi.fn(), rueckzahlungVorschau: vi.fn(), rueckzahlung: vi.fn(),
    zinsVorschau: vi.fn(), zins: vi.fn(), eroeffnungVorschau: vi.fn(), eroeffnung: vi.fn(), verrechnungVorschau: vi.fn(),
    verrechnung: vi.fn(), phase: vi.fn(), stornieren: vi.fn(),
  },
}))

const k = vi.mocked(mietKautionApi)

function rendere(konto = mieterKonto()) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}><MietKautionKarte konto={konto} /></QueryClientProvider>)
}

function lade(detail = kautionDetail()) {
  k.liste.mockResolvedValue({ kaution_aktiv: detail.kaution_aktiv, kautionen: [kautionZeile({ id: detail.id })] })
  k.detail.mockResolvedValue(detail)
}

const aktion = (name: string) => screen.findByTestId(`kaution-aktion-${name}`)

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(wirtschaftsjahreApi.list).mockResolvedValue([{ id: 'wj1', jahr: 2027, status: 'offen' }] as never)
  vi.mocked(buchhaltungApi.konten).mockResolvedValue([
    { id: 'kto-18100', kontonummer: '18100', kontoname: 'Kautionskonto', aktiv: true, kontoart: 'standard' },
    { id: 'kto-1650', kontonummer: '1650', kontoname: 'Erhaltene Mietkautionen', aktiv: true, kontoart: 'standard' },
  ] as never)
  vi.mocked(mietSollstellungApi.sollstellungen).mockResolvedValue([])
})

describe('Karte „Kaution“ am Mieterkonto', () => {
  it('zeigt Soll, Bestand, Offen, Zinsen, Anlage, Raten mit Rückstand und Bewegungen', async () => {
    lade()
    rendere()
    expect(await screen.findByTestId('kaution-karte')).toBeInTheDocument()
    expect(screen.getByTestId('kaution-phase')).toHaveTextContent('Laufendes Mietverhältnis')
    expect(screen.getByTestId('kaution-soll')).toHaveTextContent('3.000,00')
    expect(screen.getByTestId('kaution-bestand')).toHaveTextContent('1.000,00')
    expect(screen.getByTestId('kaution-zinsen')).toHaveTextContent('12,34')
    expect(screen.getByTestId('kaution-anlage')).toHaveTextContent(/Sparkasse.*Konto 18100/)
    expect(screen.getAllByTestId('kaution-rate')).toHaveLength(3)
    expect(screen.getByTestId('kaution-rueckstand')).toHaveTextContent('1.000,00')   // Rate 2 fällig, nicht gedeckt
    expect(screen.getAllByTestId('kaution-bewegung')).toHaveLength(1)
  })

  it('nicht für Eigentümerkonten und ohne Vertrag; ohne Kaution nur ein Hinweis', async () => {
    const { unmount } = rendere(mieterKonto({ debitor_typ: 'eigentuemer' as never }))
    expect(screen.queryByTestId('kaution-karte')).not.toBeInTheDocument()
    expect(k.liste).not.toHaveBeenCalled()
    unmount()
    k.liste.mockResolvedValue({ kaution_aktiv: true, kautionen: [] })
    rendere()
    expect(await screen.findByTestId('kaution-keine')).toHaveTextContent(/keine angelegt/)
  })

  it('Phase laufend: Eingang/Zins/Rückzahlung aktiv, Verrechnung gesperrt mit Hinweis, Phasenwechsel zur Abrechnung', async () => {
    lade()
    rendere()
    expect(await aktion('eingang')).toBeEnabled()
    expect(await aktion('zins')).toBeEnabled()
    expect(await aktion('rueckzahlung')).toBeEnabled()
    const verr = await aktion('verrechnung')
    expect(verr).toBeDisabled()
    expect(verr).toHaveAttribute('title', expect.stringMatching(/Abrechnungsphase/))
    expect(await aktion('abrechnung')).toBeEnabled()
    expect(screen.queryByTestId('kaution-aktion-abschliessen')).not.toBeInTheDocument()
  })

  it('Phase Abrechnung: Verrechnung und Hinweis „kein automatischer Abschluss“, Abschluss nur bei Bestand 0', async () => {
    lade(kautionDetail({ phase: 'abrechnung' }))
    rendere()
    expect(await aktion('verrechnung')).toBeEnabled()
    expect(await aktion('eingang')).toBeDisabled()
    expect(await aktion('abschliessen')).toBeDisabled()
    expect(screen.getByText(VERRECHNUNG_HINWEIS)).toBeInTheDocument()
    expect(VERRECHNUNG_HINWEIS).toMatch(/nicht automatisch/)
    expect(VERRECHNUNG_HINWEIS).toMatch(/fällige/)
  })

  it('Phase abgeschlossen: keine Zinsen, Hinweis dazu sichtbar', async () => {
    lade(kautionDetail({ phase: 'abgeschlossen', bestand: '0.00' }))
    rendere()
    expect(await aktion('zins')).toBeDisabled()
    expect(screen.getByTestId('kaution-abgeschlossen-hinweis')).toHaveTextContent(ZINS_ABGESCHLOSSEN_HINWEIS)
  })

  it('Schalter aus: grauer Hinweis „noch nicht freigegeben“, Phasenwechsel gesperrt', async () => {
    lade(kautionDetail({ kaution_aktiv: false }))
    rendere()
    expect(await screen.findByTestId('kaution-nicht-freigegeben')).toHaveTextContent(/noch nicht freigegeben/)
    expect(await aktion('abrechnung')).toBeDisabled()
  })

  it('steuerpflichtiger Vertrag: Verrechnung in der Abrechnungsphase gesperrt (SB2), solange der Schalter aus ist', async () => {
    lade(kautionDetail({ phase: 'abrechnung' }))
    rendere(mieterKonto({ umsatzsteuer_option: true }))
    const verr = await aktion('verrechnung')
    expect(verr).toBeDisabled()
    expect(verr).toHaveAttribute('title', expect.stringMatching(/SB2/))
  })
})

describe('Dialoge der Karte', () => {
  it('Eingang: Vorschau ist Pflicht, Buchen erst danach, Hash wird mitgesendet', async () => {
    const user = userEvent.setup()
    lade()
    k.eingangVorschau.mockResolvedValue(kautionVorschau())
    k.eingang.mockResolvedValue(kautionDetail())
    rendere()
    await user.click(await aktion('eingang'))
    const buchen = await screen.findByRole('button', { name: 'Eingang buchen' })
    expect(buchen).toBeDisabled()
    await user.click(screen.getByRole('button', { name: 'Vorschau' }))   // Pflichtangaben fehlen: noch keine Anfrage
    expect(k.eingangVorschau).not.toHaveBeenCalled()
    await user.selectOptions(await screen.findByLabelText(/Bank-Sachkonto/), 'kto-18100')
    await user.type(screen.getByLabelText(/Begründung \/ Beleg/), 'Quittung 77')
    await user.click(screen.getByRole('button', { name: 'Vorschau' }))
    expect(await screen.findByTestId('kaution-vorschau')).toBeInTheDocument()
    expect(k.eingangVorschau).toHaveBeenCalledWith('k1', expect.objectContaining({
      betrag: '2000.00', bank_sachkonto: 'kto-18100', ohne_kontoumsatz_grund: 'Quittung 77',
    }))
    expect(buchen).toBeEnabled()
    await user.click(buchen)
    expect(k.eingang).toHaveBeenCalledWith('k1', expect.objectContaining({ vorschau_hash: 'hash-1', bank_sachkonto: 'kto-18100' }))
  })

  it('Eingabeänderung nach der Vorschau verwirft sie', async () => {
    const user = userEvent.setup()
    lade()
    k.eingangVorschau.mockResolvedValue(kautionVorschau())
    rendere()
    await user.click(await aktion('eingang'))
    await user.selectOptions(await screen.findByLabelText(/Bank-Sachkonto/), 'kto-18100')
    await user.type(screen.getByLabelText(/Begründung \/ Beleg/), 'Beleg')
    await user.click(screen.getByRole('button', { name: 'Vorschau' }))
    await screen.findByTestId('kaution-vorschau')
    await user.type(screen.getByLabelText(/Begründung \/ Beleg/), ' x')
    expect(screen.queryByTestId('kaution-vorschau')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Eingang buchen' })).toBeDisabled()
    expect(screen.getByTestId('kaution-vorschau-veraltet')).toBeInTheDocument()
  })

  it('409 „Schalter aus“ und 400 beim Buchen bleiben lesbar', async () => {
    const user = userEvent.setup()
    lade()
    k.eingangVorschau.mockResolvedValue(kautionVorschau())
    k.eingang
      .mockRejectedValueOnce(apiFehlerMit(409, { error: 'Die Mietkaution ist noch nicht freigegeben (Schalter MIET_KAUTION_AKTIV ist ausgeschaltet).' }))
      .mockRejectedValueOnce(apiFehlerMit(400, { error: 'Der Betrag übersteigt die offene Kaution.' }))
    rendere()
    await user.click(await aktion('eingang'))
    await user.selectOptions(await screen.findByLabelText(/Bank-Sachkonto/), 'kto-18100')
    await user.type(screen.getByLabelText(/Begründung \/ Beleg/), 'Beleg')
    await user.click(screen.getByRole('button', { name: 'Vorschau' }))
    await screen.findByTestId('kaution-vorschau')
    await user.click(screen.getByRole('button', { name: 'Eingang buchen' }))
    expect(await screen.findByText(/MIET_KAUTION_AKTIV/)).toBeInTheDocument()
    expect(screen.getByText(/Noch nicht freigegeben/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Eingang buchen' }))
    expect(await screen.findByText('Der Betrag übersteigt die offene Kaution.')).toBeInTheDocument()
  })

  it('veraltete Vorschau (409): Vorschau wird verworfen, Hinweis zum erneuten Erstellen', async () => {
    const user = userEvent.setup()
    lade()
    k.eingangVorschau.mockResolvedValue(kautionVorschau())
    k.eingang.mockRejectedValueOnce(apiFehlerMit(409, { error: 'Die Vorschau ist veraltet (Bestand hat sich geändert).' }))
    rendere()
    await user.click(await aktion('eingang'))
    await user.selectOptions(await screen.findByLabelText(/Bank-Sachkonto/), 'kto-18100')
    await user.type(screen.getByLabelText(/Begründung \/ Beleg/), 'Beleg')
    await user.click(screen.getByRole('button', { name: 'Vorschau' }))
    await screen.findByTestId('kaution-vorschau')
    await user.click(screen.getByRole('button', { name: 'Eingang buchen' }))
    expect(await screen.findByText(/erneut erstellen/)).toBeInTheDocument()
    expect(screen.queryByTestId('kaution-vorschau')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Eingang buchen' })).toBeDisabled()
  })

  it('Altbestand: Pflichtbestätigung vor dem Buchen, bestaetigt + Hash im Aufruf', async () => {
    const user = userEvent.setup()
    lade()
    k.eroeffnungVorschau.mockResolvedValue(kautionVorschau({
      vorschau_hash: 'hash-eroeffnung', bestaetigung_text: 'Ich bestätige den Altbestand laut Altsystem.',
    }))
    k.eroeffnung.mockResolvedValue(kautionDetail())
    rendere()
    await user.click(await aktion('eroeffnung'))
    const betrag = await screen.findByLabelText(/Bestand laut Altsystem/)
    await user.clear(betrag)
    await user.type(betrag, '1.000,00')
    await user.type(screen.getByLabelText(/Stichtag/), '2027-01-01')
    await user.click(screen.getByRole('button', { name: 'Vorschau' }))
    await screen.findByTestId('kaution-vorschau')
    const buchen = screen.getByRole('button', { name: 'Eröffnungsbestand buchen' })
    expect(buchen).toBeDisabled()
    await user.click(within(screen.getByTestId('kaution-bestaetigung')).getByRole('checkbox'))
    expect(buchen).toBeEnabled()
    await user.click(buchen)
    expect(k.eroeffnung).toHaveBeenCalledWith('k1', expect.objectContaining({ vorschau_hash: 'hash-eroeffnung', bestaetigt: true }))
  })

  it('Verrechnung: Hinweis „nur fällige Miet-Posten“, Zielposten wählbar, Bestätigung + Hash', async () => {
    const user = userEvent.setup()
    lade(kautionDetail({ phase: 'abrechnung' }))
    vi.mocked(mietSollstellungApi.sollstellungen).mockResolvedValue([{
      id: 'ss1', opos_nr: 'OPOS-M-0001', typ: 'miete', periode: '2027-02-01', faellig_am: '2027-02-03', status: 'offen', storniert_am: null,
      ist_betrag: '0.00', summe_brutto: '800.00',
    }] as never)
    k.verrechnungVorschau.mockResolvedValue(kautionVorschau({
      vorschau_hash: 'hash-verr', bestaetigung_text: 'Ich bestätige die Verrechnung.',
      tilgung: [{ sollstellung_id: 'ss1', opos_nr: 'OPOS-M-0001', typ: 'miete', periode: '2027-02-01', faellig_am: '2027-02-03', rest: '800.00', tilgung: '800.00' }],
    } as never))
    k.verrechnung.mockResolvedValue(kautionDetail())
    rendere()
    await user.click(await aktion('verrechnung'))
    expect(await screen.findByTestId('kaution-verrechnung-hinweis')).toHaveTextContent(VERRECHNUNG_HINWEIS)
    await user.click(await screen.findByLabelText('Posten OPOS-M-0001'))
    await user.clear(screen.getByLabelText(/Verrechnungsbetrag/))
    await user.type(screen.getByLabelText(/Verrechnungsbetrag/), '800,00')
    await user.click(screen.getByRole('button', { name: 'Vorschau' }))
    await screen.findByTestId('kaution-vorschau')
    const buchen = screen.getByRole('button', { name: 'Verrechnung buchen' })
    expect(buchen).toBeDisabled()
    await user.click(within(screen.getByTestId('kaution-bestaetigung')).getByRole('checkbox'))
    await user.click(buchen)
    expect(k.verrechnungVorschau).toHaveBeenCalledWith('k1', { betrag: '800.00', datum: expect.any(String), sollstellungs_ids: ['ss1'] })
    expect(k.verrechnung).toHaveBeenCalledWith('k1', expect.objectContaining({ vorschau_hash: 'hash-verr', bestaetigt: true, sollstellungs_ids: ['ss1'] }))
  })

  it('Phase wechseln: Bestätigung, Aufruf mit Zielphase', async () => {
    const user = userEvent.setup()
    lade()
    k.phase.mockResolvedValue(kautionDetail({ phase: 'abrechnung' }))
    rendere()
    await user.click(await aktion('abrechnung'))
    expect(await screen.findByTestId('kaution-phase-wechsel')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Phase wechseln' }))
    expect(k.phase).toHaveBeenCalledWith('k1', 'abrechnung')
  })

  it('Storno: Pflichtgrund, Hinweis Fehlbuchung vs. Rückzahlung, Aufruf mit Bewegung und Grund', async () => {
    const user = userEvent.setup()
    lade()
    k.stornieren.mockResolvedValue(kautionDetail())
    rendere()
    await user.click(await screen.findByRole('button', { name: /Eingang.*stornieren/ }))
    expect(await screen.findByTestId('kaution-storno-hinweis')).toHaveTextContent(STORNO_HINWEIS)
    expect(STORNO_HINWEIS).toMatch(/Fehlbuchung/)
    expect(STORNO_HINWEIS).toMatch(/Rückzahlung/)
    const ok = screen.getByRole('button', { name: 'Stornieren' })
    expect(ok).toBeDisabled()
    await user.type(screen.getByLabelText(/Begründung/), 'Falsch zugeordnet')
    await user.click(ok)
    expect(k.stornieren).toHaveBeenCalledWith('k1', 'b1', 'Falsch zugeordnet')
  })

  it('Hinweistext zum Stichtag ist im Helfer vorhanden (Storno erscheint ab Stornodatum)', () => {
    expect(LISTE_STICHTAG_HINWEIS).toMatch(/Storno/)
  })
})
