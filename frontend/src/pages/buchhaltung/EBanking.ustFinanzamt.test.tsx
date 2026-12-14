import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, within, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { AxiosError } from 'axios'
import { DetailSlideOver } from './EBanking'
import { buchhaltungApi } from '../../api/buchhaltung'
import { ustVoranmeldungApi } from '../../api/ustVoranmeldung'
import type { UStVoranmeldung } from '../../api/ustVoranmeldung'
import { useObjektStore } from '../../stores/objekt'
import type { BankBuchung, Konto } from '../../types'

vi.mock('../../api/buchhaltung', () => ({
  buchhaltungApi: {
    konten: vi.fn(),
    hausgeldSollstellungen: vi.fn(),
    personenkontenMitSaldo: vi.fn(),
    eBankingKreditorOPs: vi.fn(),
    eBankingVerbuchen: vi.fn(),
    eBankingStorno: vi.fn(),
    eBankingSpeichern: vi.fn(),
    eBankingErkennungNeu: vi.fn(),
  },
}))
vi.mock('../../api/objekte', () => ({ objekteApi: { list: vi.fn().mockResolvedValue([]) } }))
vi.mock('../../api/ustVoranmeldung', () => ({
  ustVoranmeldungApi: { liste: vi.fn() },
}))

const api = vi.mocked(buchhaltungApi)
const uApi = vi.mocked(ustVoranmeldungApi)

const TAB = 'USt-Zahlung/Erstattung Finanzamt'

function konto(id: string, nr: string, name: string): Konto {
  return {
    id, wirtschaftsjahr: 'wj1', wirtschaftsjahr_jahr: 2027, kontonummer: nr, kontoname: name, abrechnungsart: null,
    direktes_buchen: true, verteilerschluessel: null, kontoart: 'standard', arge_konto: false, arge_kostenart: null, aktiv: true,
  }
}

const KONTEN = [
  konto('k1', '41500', 'Mieterlöse'), konto('k2', '1776', 'Umsatzsteuer 19 %'), konto('k3', '1576', 'Vorsteuer'),
  konto('k4', '1780', 'Verrechnung Finanzamt'), konto('k5', '60100', 'Instandhaltung'),
]

function buchung(betrag: string, extra: Partial<BankBuchung> = {}): BankBuchung {
  return {
    id: 'bb1', objekt: 'o1', betrag, buchungsdatum: '2027-04-08', auftraggeber_name: 'Finanzamt', auftraggeber_iban: '',
    verwendungszweck: 'USt', end_to_end_id: '', status: 'unklar', erkannt_gegenkonto: null, erkannt_gegenkonto_detail: null,
    erkennungs_quelle: 'keine', erkennungs_konfidenz: null, erkennungs_begruendung: '', verbucht_personenkonto_detail: null,
    notiz: '', ...extra,
  } as unknown as BankBuchung
}

function va(extra: Partial<UStVoranmeldung>): UStVoranmeldung {
  return {
    id: 'va1', objekt_id: 'o1', objekt_bezeichnung: 'Haus', zeitraum_von: '2027-01-01', zeitraum_bis: '2027-03-31',
    zeitraum_art: 'quartal', versteuerung: 'soll', status: 'verbucht', berichtigung: false, ersetzt_id: null,
    kennzahlen: {} as never, ust_betrag: '1900.00', vorsteuer_betrag: '0.00', zahllast: '1900.00', offener_betrag: '1900.00',
    vorschau_hash: 'h', erstellt_von_name: null, erstellt_am: '2027-04-02T10:00:00Z', storniert_von_name: null,
    storniert_am: null, storno_grund: '', ...extra,
  }
}

function rendere(b: BankBuchung, objektTyp?: string | null) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <DetailSlideOver buchung={b} objektId="o1" objektTyp={objektTyp} onClose={() => {}} onSaved={() => {}} />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  useObjektStore.setState({ selectedId: null, selectedName: null, selectedNummer: null, selectedTyp: null })
  api.konten.mockResolvedValue(KONTEN)
  api.hausgeldSollstellungen.mockResolvedValue([])
  api.eBankingKreditorOPs.mockResolvedValue([])
  api.personenkontenMitSaldo.mockResolvedValue([])
  uApi.liste.mockResolvedValue([
    va({}),
    va({ id: 'va2', zeitraum_von: '2027-04-01', zeitraum_bis: '2027-06-30', offener_betrag: '-80.00', zahllast: '-80.00' }),
    va({ id: 'va3', zeitraum_von: '2026-10-01', zeitraum_bis: '2026-12-31', offener_betrag: '0.00' }),
  ])
})

describe('E-Banking — USt-Zahlung/Erstattung Finanzamt', () => {
  it('wird nur für ZH/SEV angeboten (Prop oder gewähltes Objekt), nie bei WEG oder unbekanntem Typ', async () => {
    const { unmount } = rendere(buchung('-1900.00'), 'ZH')
    expect(await screen.findByRole('button', { name: TAB })).toBeInTheDocument()
    unmount()

    const sev = rendere(buchung('-1900.00'), 'SEV')
    expect(await screen.findByRole('button', { name: TAB })).toBeInTheDocument()
    sev.unmount()

    const weg = rendere(buchung('-1900.00'), 'WEG')
    expect(await screen.findByRole('button', { name: 'Sachkontobuchung' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: TAB })).not.toBeInTheDocument()
    weg.unmount()

    const unbekannt = rendere(buchung('-1900.00'))
    expect(await screen.findByRole('button', { name: 'Sachkontobuchung' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: TAB })).not.toBeInTheDocument()
    unbekannt.unmount()

    // Fallback: Typ des in der Seitenleiste gewählten Objekts
    useObjektStore.setState({ selectedTyp: 'ZH' })
    rendere(buchung('-1900.00'))
    expect(await screen.findByRole('button', { name: TAB })).toBeInTheDocument()
  })

  it('zeigt nur verbuchte Voranmeldungen mit offenem Betrag und den Richtungshinweis (Ausgang)', async () => {
    const user = userEvent.setup()
    rendere(buchung('-1900.00'), 'ZH')
    await user.click(await screen.findByRole('button', { name: TAB }))

    expect(uApi.liste).toHaveBeenCalledWith({ objekt: 'o1', status: 'verbucht' })
    const tabelle = await screen.findByRole('table', { name: 'Offene Voranmeldungen' })
    expect(await within(tabelle).findByText('1. Quartal 2027')).toBeInTheDocument()
    expect(within(tabelle).getByText('2. Quartal 2027')).toBeInTheDocument()
    expect(within(tabelle).queryByText('4. Quartal 2026')).not.toBeInTheDocument()
    expect(within(tabelle).getByText(/1\.900,00.*noch zu zahlen/)).toBeInTheDocument()
    expect(within(tabelle).getByText(/80,00.*Erstattung offen/)).toBeInTheDocument()

    const hinweis = screen.getByTestId('ust-finanzamt-richtung')
    expect(hinweis).toHaveTextContent('Bankausgang')
    expect(hinweis).toHaveTextContent('Zahllast')
    expect(screen.getByText(/Säumnis- und Verspätungszuschläge werden hier nicht gebucht/)).toBeInTheDocument()
  })

  it('Ausgang + Zahllast: sendet buchungs_typ ust_finanzamt, zeitraum_von und objekt', async () => {
    const user = userEvent.setup()
    api.eBankingVerbuchen.mockResolvedValue({ ...buchung('-1900.00'), status: 'verbucht' } as never)
    rendere(buchung('-1900.00'), 'ZH')
    await user.click(await screen.findByRole('button', { name: TAB }))
    const tabelle = await screen.findByRole('table', { name: 'Offene Voranmeldungen' })

    const verbuchen = screen.getByRole('button', { name: 'Bestätigen & Verbuchen' })
    expect(verbuchen).toBeDisabled()
    // Erstattungszeitraum passt nicht zu einem Bankausgang -> nicht wählbar
    await user.click(await within(tabelle).findByText('2. Quartal 2027'))
    expect(verbuchen).toBeDisabled()
    await user.click(within(tabelle).getByText('1. Quartal 2027'))
    expect(verbuchen).toBeEnabled()
    await user.click(verbuchen)

    await waitFor(() => expect(api.eBankingVerbuchen).toHaveBeenCalledWith('bb1', {
      buchungs_typ: 'ust_finanzamt', zeitraum_von: '2027-01-01', objekt: 'o1', notiz: undefined,
    }))
  })

  it('Eingang + Erstattung: nur der Erstattungszeitraum ist wählbar', async () => {
    const user = userEvent.setup()
    api.eBankingVerbuchen.mockResolvedValue({ ...buchung('80.00'), status: 'verbucht' } as never)
    rendere(buchung('80.00'), 'SEV')
    await user.click(await screen.findByRole('button', { name: TAB }))
    const tabelle = await screen.findByRole('table', { name: 'Offene Voranmeldungen' })
    expect(screen.getByTestId('ust-finanzamt-richtung')).toHaveTextContent('Bankeingang')

    await user.click(await within(tabelle).findByText('1. Quartal 2027'))
    expect(screen.getByRole('button', { name: 'Bestätigen & Verbuchen' })).toBeDisabled()
    await user.click(within(tabelle).getByText('2. Quartal 2027'))
    await user.click(screen.getByRole('button', { name: 'Bestätigen & Verbuchen' }))
    await waitFor(() => expect(api.eBankingVerbuchen).toHaveBeenCalledWith('bb1', {
      buchungs_typ: 'ust_finanzamt', zeitraum_von: '2027-04-01', objekt: 'o1', notiz: undefined,
    }))
  })

  it('Backend-Fehler (400) werden angezeigt', async () => {
    const user = userEvent.setup()
    const e = new AxiosError('x')
    e.response = { status: 400, data: { error: 'Der Betrag übersteigt den offenen Betrag.' }, statusText: '', headers: {}, config: {} as never }
    api.eBankingVerbuchen.mockRejectedValue(e)
    rendere(buchung('-1900.00'), 'ZH')
    await user.click(await screen.findByRole('button', { name: TAB }))
    const tabelle = await screen.findByRole('table', { name: 'Offene Voranmeldungen' })
    await user.click(await within(tabelle).findByText('1. Quartal 2027'))
    await user.click(screen.getByRole('button', { name: 'Bestätigen & Verbuchen' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Der Betrag übersteigt den offenen Betrag.')
  })

  it('ohne offene Voranmeldung: Hinweis statt Auswahl', async () => {
    const user = userEvent.setup()
    uApi.liste.mockResolvedValue([])
    rendere(buchung('-10.00'), 'ZH')
    await user.click(await screen.findByRole('button', { name: TAB }))
    expect(await screen.findByText('Keine verbuchte Voranmeldung mit offenem Betrag')).toBeInTheDocument()
  })
})

describe('E-Banking — Sachkonto-Auswahl und gesperrte USt-Konten', () => {
  async function kontenImSelect(user: ReturnType<typeof userEvent.setup>) {
    await user.click(await screen.findByRole('button', { name: 'Sachkontobuchung' }))
    const select = await screen.findByRole('combobox')
    await waitFor(() => expect(within(select).getAllByRole('option').length).toBeGreaterThan(1))
    return within(select).getAllByRole('option').map(o => o.textContent ?? '')
  }

  it('ZH/SEV: 1776, 1576 und 1780 werden nicht angeboten, übrige Konten bleiben', async () => {
    const user = userEvent.setup()
    rendere(buchung('-50.00'), 'ZH')
    const optionen = await kontenImSelect(user)
    expect(optionen.some(t => t.startsWith('41500'))).toBe(true)
    expect(optionen.some(t => t.startsWith('60100'))).toBe(true)
    for (const nr of ['1776', '1576', '1780']) expect(optionen.some(t => t.startsWith(nr))).toBe(false)
  })

  it('WEG: Kontenauswahl unverändert (inkl. 1776/1576/1780)', async () => {
    const user = userEvent.setup()
    rendere(buchung('-50.00'), 'WEG')
    const optionen = await kontenImSelect(user)
    for (const nr of ['1776', '1576', '1780']) expect(optionen.some(t => t.startsWith(nr))).toBe(true)
  })

  it('ZH: ein vorbelegtes (erkanntes) gesperrtes Gegenkonto gilt als nicht gewählt', async () => {
    const user = userEvent.setup()
    rendere(buchung('-50.00', { erkannt_gegenkonto: 'k2' }), 'ZH')
    await kontenImSelect(user)
    expect(screen.getByRole('combobox')).toHaveValue('')
    expect(screen.getByRole('button', { name: 'Bestätigen & Verbuchen' })).toBeDisabled()
  })

  it('WEG: ein vorbelegtes Gegenkonto bleibt gewählt und verbuchbar', async () => {
    const user = userEvent.setup()
    api.eBankingVerbuchen.mockResolvedValue({ ...buchung('-50.00'), status: 'verbucht' } as never)
    rendere(buchung('-50.00', { erkannt_gegenkonto: 'k2' }), 'WEG')
    await kontenImSelect(user)
    expect(screen.getByRole('combobox')).toHaveValue('k2')
    await user.click(screen.getByRole('button', { name: 'Bestätigen & Verbuchen' }))
    await waitFor(() => expect(api.eBankingVerbuchen).toHaveBeenCalledWith('bb1', expect.objectContaining({
      buchungs_typ: 'sachkonto', gegenkonto_id: 'k2',
    })))
  })
})

describe('E-Banking — bereits verbuchter Finanzamt-Umsatz', () => {
  it('Anzeige bricht nicht (Verbucht-Info ohne Personenkonto/Gegenkonto, Storno verfügbar)', async () => {
    rendere(buchung('-1900.00', { status: 'verbucht', verbucht_am: '2027-04-08T10:00:00Z', verbucht_von_username: 'admin' }), 'ZH')
    expect(await screen.findByText('Verbuchung')).toBeInTheDocument()
    expect(screen.getByText(/Von: admin/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Storno' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: TAB })).not.toBeInTheDocument()
  })
})
