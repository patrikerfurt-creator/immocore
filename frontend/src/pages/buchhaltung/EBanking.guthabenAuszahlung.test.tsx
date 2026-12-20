import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { DetailSlideOver } from './EBanking'
import { buchhaltungApi } from '../../api/buchhaltung'
import { mietGuthabenAuszahlungApi } from '../../api/mietGuthabenAuszahlung'
import { wirtschaftsjahreApi } from '../../api/wirtschaftsjahre'
import type { BankBuchung } from '../../types'
import { SCHALTER_FREI, auszahlung, umsatz, vorschau } from './miet/guthabenAuszahlung.testdaten'

vi.mock('../../api/buchhaltung', () => ({
  buchhaltungApi: {
    konten: vi.fn(), hausgeldSollstellungen: vi.fn(), personenkontenMitSaldo: vi.fn(), eBankingKreditorOPs: vi.fn(),
    eBankingVerbuchen: vi.fn(), eBankingStorno: vi.fn(), eBankingSpeichern: vi.fn(), eBankingErkennungNeu: vi.fn(), eBankingBuchung: vi.fn(),
    eBankingBuchungen: vi.fn(),
  },
}))
vi.mock('../../api/objekte', () => ({ objekteApi: { list: vi.fn().mockResolvedValue([]) } }))
vi.mock('../../api/wirtschaftsjahre', () => ({ wirtschaftsjahreApi: { list: vi.fn() } }))
vi.mock('../../api/mietGuthabenAuszahlung', () => ({
  mietGuthabenAuszahlungApi: { vorschau: vi.fn(), anlegen: vi.fn(), liste: vi.fn(), kandidaten: vi.fn(), abstimmung: vi.fn(), stornieren: vi.fn() },
}))

const bApi = vi.mocked(buchhaltungApi)
const api = vi.mocked(mietGuthabenAuszahlungApi)
const onSaved = vi.fn()

beforeEach(() => {
  vi.resetAllMocks()
  bApi.konten.mockResolvedValue([] as never)
  bApi.hausgeldSollstellungen.mockResolvedValue([] as never)
  bApi.personenkontenMitSaldo.mockResolvedValue([])
  bApi.eBankingKreditorOPs.mockResolvedValue([] as never)
  vi.mocked(wirtschaftsjahreApi.list).mockResolvedValue([{ id: 'wj1', jahr: 2026, status: 'offen' }] as never)
  api.kandidaten.mockResolvedValue({
    schalter: SCHALTER_FREI,
    kandidaten: [{ personenkonto_id: 'pk1', kontonummer: '5000', mietvertrag_id: 'mv1', vertragsnummer: 'MV-1', mieter_name: 'Max Mieter', guthaben: '80.00' }],
  })
  api.liste.mockResolvedValue({ schalter: SCHALTER_FREI, auszahlungen: [] })
  api.vorschau.mockResolvedValue(vorschau())
  api.anlegen.mockResolvedValue(auszahlung())
})

function rendere(b: BankBuchung, objektTyp: string | null = 'ZH') {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <DetailSlideOver buchung={b} objektId="o1" objektTyp={objektTyp} onClose={() => {}} onSaved={onSaved} />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

const KNOPF = 'Als Guthaben-Auszahlung an Mieter buchen'

describe('E-Banking: Ausgang als Guthaben-Auszahlung an Mieter', () => {
  it('Einstieg bei offenem Ausgang eines Mietobjekts (ZH und SEV)', () => {
    rendere(umsatz())
    expect(screen.getByRole('button', { name: KNOPF })).toBeInTheDocument()
  })

  it('kein Einstieg bei Eingang, verbuchtem Umsatz oder WEG-Objekt', () => {
    const r1 = rendere(umsatz({ betrag: '50.00' }))
    expect(screen.queryByRole('button', { name: KNOPF })).not.toBeInTheDocument()
    r1.unmount()
    const r2 = rendere(umsatz({ status: 'verbucht' }))
    expect(screen.queryByRole('button', { name: KNOPF })).not.toBeInTheDocument()
    r2.unmount()
    rendere(umsatz(), 'WEG')
    expect(screen.queryByRole('button', { name: KNOPF })).not.toBeInTheDocument()
  })

  it('öffnet den Dialog mit festem Kontoumsatz und IBAN-Kandidat, bucht über den Endpunkt der Auszahlung und lädt den Umsatz neu', async () => {
    const user = userEvent.setup()
    const verbucht = umsatz({ status: 'verbucht' })
    bApi.eBankingBuchung.mockResolvedValue(verbucht)
    rendere(umsatz())
    await user.click(screen.getByRole('button', { name: KNOPF }))
    const dialog = await screen.findByRole('dialog', { name: 'Guthaben auszahlen' })
    expect(within(dialog).getByTestId('ga-umsatz')).toHaveTextContent('Max Mieter')
    expect(api.kandidaten).toHaveBeenCalledWith('ku1')
    await within(dialog).findByTestId('ga-kandidat')

    await user.click(within(dialog).getByRole('button', { name: 'Vorschau' }))
    await user.click(within(await within(dialog).findByTestId('ga-bestaetigung')).getByRole('checkbox'))
    await user.click(within(dialog).getByRole('button', { name: 'Auszahlung buchen' }))
    await waitFor(() => expect(api.anlegen).toHaveBeenCalledWith(expect.objectContaining({ personenkonto: 'pk1', kontoumsatz: 'ku1', vorschau_hash: 'hash-1' })))
    // gebucht wurde über die Auszahlung, nicht über „Verbuchen“ des Umsatzes
    expect(bApi.eBankingVerbuchen).not.toHaveBeenCalled()
    await waitFor(() => expect(onSaved).toHaveBeenCalledWith(verbucht))
  })
})
