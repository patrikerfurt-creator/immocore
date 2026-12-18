import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { EBanking, DetailSlideOver } from './EBanking'
import { AutobuchungUmsatzHinweis, AutobuchungZaehlerBanner } from './EBankingAutobuchung'
import { buchhaltungApi } from '../../api/buchhaltung'
import { mietAutobuchungApi } from '../../api/mietAutobuchung'
import { useObjektStore } from '../../stores/objekt'
import { apiFehlerMit, entscheid } from './mietAutobuchung.testdaten'
import type { BankBuchung } from '../../types'

vi.mock('../../api/buchhaltung', () => ({
  buchhaltungApi: {
    eBankingBuchungen: vi.fn(), eBankingObjektUebersicht: vi.fn(), eBankingCamt054Liste: vi.fn(), konten: vi.fn(), hausgeldSollstellungen: vi.fn(),
    personenkontenMitSaldo: vi.fn(), eBankingKreditorOPs: vi.fn(),
  },
}))
vi.mock('../../api/mietRuecklastschriftHinweise', () => ({ mietRuecklastschriftHinweiseApi: { liste: vi.fn().mockResolvedValue([]) } }))
vi.mock('../../api/objekte', () => ({ objekteApi: { list: vi.fn().mockResolvedValue([]) } }))
vi.mock('../../api/mietAutobuchung', () => ({ mietAutobuchungApi: { zaehler: vi.fn(), entscheide: vi.fn() } }))

const api = vi.mocked(mietAutobuchungApi)
const bank = vi.mocked(buchhaltungApi)

const BUCHUNG = {
  id: 'ku1', objekt: 'o1', betrag: '1190.00', buchungsdatum: '2027-03-01', auftraggeber_name: 'Max Mieter', auftraggeber_iban: '',
  verwendungszweck: 'Miete', end_to_end_id: '', status: 'verbucht', erkannt_gegenkonto: null, erkannt_gegenkonto_detail: null,
  erkennungs_quelle: 'keine', erkennungs_konfidenz: null, erkennungs_begruendung: '', verbucht_personenkonto_detail: null, notiz: '',
} as unknown as BankBuchung

function mitClient(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}><MemoryRouter>{ui}</MemoryRouter></QueryClientProvider>)
}

beforeEach(() => {
  vi.clearAllMocks()
  useObjektStore.setState({ selectedId: 'o1', selectedName: 'Haus', selectedNummer: 'H1', selectedTyp: 'ZH' })
  api.zaehler.mockResolvedValue({ gesamt: 0, je_objekt: {} })
  api.entscheide.mockResolvedValue([])
  bank.eBankingBuchungen.mockResolvedValue([])
  bank.eBankingCamt054Liste.mockResolvedValue([])
  bank.konten.mockResolvedValue([])
  bank.hausgeldSollstellungen.mockResolvedValue([])
  bank.personenkontenMitSaldo.mockResolvedValue([])
  bank.eBankingKreditorOPs.mockResolvedValue([])
})

describe('E-Banking: Zähler-Banner der Auto-Buchung', () => {
  it('zeigt „X automatisch gebuchte Zahlungen warten auf Prüfung“ mit Link zur Prüfliste des Objekts', async () => {
    api.zaehler.mockResolvedValue({ gesamt: 3, je_objekt: { o1: 3 } })
    mitClient(<AutobuchungZaehlerBanner objektId="o1" />)
    expect(await screen.findByTestId('autobuchung-zaehler-banner')).toHaveTextContent('3 automatisch gebuchte Zahlungen warten auf Prüfung')
    expect(screen.getByTestId('autobuchung-zaehler-link')).toHaveAttribute('href', '/buchhaltung/auto-buchung-mieter?objekt=o1')
    expect(api.zaehler).toHaveBeenCalledWith('o1')
  })

  it('Einzahl; bei 0 und bei Fehler kein Banner', async () => {
    api.zaehler.mockResolvedValue({ gesamt: 1, je_objekt: { o1: 1 } })
    const a = mitClient(<AutobuchungZaehlerBanner objektId="o1" />)
    expect(await screen.findByTestId('autobuchung-zaehler-banner')).toHaveTextContent('1 automatisch gebuchte Zahlung wartet auf Prüfung')
    a.unmount()
    api.zaehler.mockResolvedValue({ gesamt: 0, je_objekt: {} })
    const b = mitClient(<AutobuchungZaehlerBanner objektId="o1" />)
    await waitFor(() => expect(api.zaehler).toHaveBeenCalledTimes(2))
    expect(screen.queryByTestId('autobuchung-zaehler-banner')).not.toBeInTheDocument()
    b.unmount()
    api.zaehler.mockRejectedValue(apiFehlerMit(500, {}))
    mitClient(<AutobuchungZaehlerBanner objektId="o1" />)
    await waitFor(() => expect(api.zaehler).toHaveBeenCalledTimes(3))
    expect(screen.queryByTestId('autobuchung-zaehler-banner')).not.toBeInTheDocument()
  })

  it('Seite E-Banking: Banner bei Miet-Objekt, nicht bei WEG (dann auch kein Zähleraufruf)', async () => {
    api.zaehler.mockResolvedValue({ gesamt: 2, je_objekt: { o1: 2 } })
    const a = mitClient(<EBanking />)
    expect(await screen.findByTestId('autobuchung-zaehler-banner')).toHaveTextContent('2 automatisch gebuchte Zahlungen')
    a.unmount()
    api.zaehler.mockClear()
    useObjektStore.setState({ selectedTyp: 'WEG' })
    mitClient(<EBanking />)
    await waitFor(() => expect(bank.eBankingBuchungen).toHaveBeenCalled())
    expect(screen.queryByTestId('autobuchung-zaehler-banner')).not.toBeInTheDocument()
    expect(api.zaehler).not.toHaveBeenCalled()
  })
})

describe('E-Banking: Hinweis am Umsatz', () => {
  it.each([
    ['gebucht', 'Auto-gebucht – bitte prüfen'],
    ['wuerde_buchen', 'Würde automatisch buchen (Probelauf)'],
    ['rueckgaengig', 'Auto-Buchung rückgängig gemacht – nur noch manuell'],
  ] as const)('Ergebnis %s zeigt „%s“', async (ergebnis, text) => {
    api.entscheide.mockResolvedValue([entscheid({ ergebnis })])
    mitClient(<AutobuchungUmsatzHinweis kontoumsatzId="ku1" objektId="o1" />)
    expect(await screen.findByTestId('autobuchung-umsatz-badge')).toHaveTextContent(text)
    expect(api.entscheide).toHaveBeenCalledWith({ kontoumsatz: 'ku1' })
  })

  it('abgelehnt: Badge plus lesbare Gründe; ohne Entscheid nichts', async () => {
    api.entscheide.mockResolvedValue([entscheid({ ergebnis: 'abgelehnt', gruende: ['guthaben'], gruende_texte: ['Es würde Guthaben entstehen'] })])
    const a = mitClient(<AutobuchungUmsatzHinweis kontoumsatzId="ku1" objektId="o1" />)
    expect(await screen.findByTestId('autobuchung-umsatz-hinweis')).toHaveTextContent('Auto-Buchung abgelehnt')
    expect(screen.getByTestId('autobuchung-umsatz-hinweis')).toHaveTextContent('Es würde Guthaben entstehen')
    a.unmount()
    api.entscheide.mockResolvedValue([])
    mitClient(<AutobuchungUmsatzHinweis kontoumsatzId="ku2" objektId="o1" />)
    await waitFor(() => expect(api.entscheide).toHaveBeenCalledWith({ kontoumsatz: 'ku2' }))
    expect(screen.queryByTestId('autobuchung-umsatz-hinweis')).not.toBeInTheDocument()
  })

  it('Detail-Ansicht: Hinweis bei Miet-Objekt und Zugang; bei WEG und bei Abgängen keine Abfrage', async () => {
    api.entscheide.mockResolvedValue([entscheid({ ergebnis: 'wuerde_buchen' })])
    const a = mitClient(<DetailSlideOver buchung={BUCHUNG} objektId="o1" onClose={() => {}} onSaved={() => {}} />)
    expect(await screen.findByTestId('autobuchung-umsatz-badge')).toHaveTextContent('Würde automatisch buchen (Probelauf)')
    a.unmount()
    api.entscheide.mockClear()
    mitClient(<DetailSlideOver buchung={{ ...BUCHUNG, betrag: '-50.00' }} objektId="o1" onClose={() => {}} onSaved={() => {}} />)
    useObjektStore.setState({ selectedTyp: 'WEG' })
    mitClient(<DetailSlideOver buchung={BUCHUNG} objektId="o1" onClose={() => {}} onSaved={() => {}} />)
    await new Promise(r => setTimeout(r, 50))
    expect(api.entscheide).not.toHaveBeenCalled()
  })
})
