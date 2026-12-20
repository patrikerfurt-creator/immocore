import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { KontoauszugView } from './Debitoren'
import { buchhaltungApi } from '../../api/buchhaltung'
import { wirtschaftsjahreApi } from '../../api/wirtschaftsjahre'
import { mietSollstellungApi } from '../../api/mietSollstellung'
import { mietZahlungApi } from '../../api/mietZahlung'
import { BK_STORNO_NUR_UEBER_ABRECHNUNG } from './mieterkonto'
import type { PersonenkontoSaldo } from '../../types'

vi.mock('../../api/mietSaldovortrag', () => ({
  mietSaldovortragApi: {
    liste: vi.fn().mockResolvedValue({ abstimmung: { anzahl: 0, summe_miete: '0.00', summe_nk: '0.00', summe_gesamt: '0.00', summe_buchungen_90080: null, abweichung: null }, saldovortraege: [] }),
    vorschau: vi.fn(), anlegen: vi.fn(),
  },
}))
vi.mock('../../api/buchhaltung', () => ({
  buchhaltungApi: { personenkontenMitSaldo: vi.fn(), kontoauszug: vi.fn(), konten: vi.fn() },
}))
vi.mock('../../api/personen', () => ({ personenApi: {} }))
vi.mock('../../api/mietGuthabenAuszahlung', () => ({
  mietGuthabenAuszahlungApi: { abstimmung: vi.fn().mockResolvedValue({ objekt_id: 'o1', abstimmung: [] }), liste: vi.fn() },
}))
vi.mock('../../api/wirtschaftsjahre', () => ({ wirtschaftsjahreApi: { list: vi.fn() } }))
vi.mock('../../api/mietSollstellung', () => ({ mietSollstellungApi: { sollstellungen: vi.fn() } }))
vi.mock('../../api/mietMahnwesen', () => ({
  mietMahnwesenApi: {
    mahnungen: vi.fn().mockResolvedValue([]), mahnsperren: vi.fn().mockResolvedValue([]),
    mahnungStornieren: vi.fn(), mahnsperreSetzen: vi.fn(), mahnsperreAufheben: vi.fn(), ruecklastschriftGebuehr: vi.fn(),
  },
}))
vi.mock('../../api/mietZahlung', () => ({
  mietZahlungApi: { zahlungseingang: vi.fn(), stornieren: vi.fn(), zuordnungAufheben: vi.fn(), verrechnen: vi.fn() },
}))

const mAuszug = vi.mocked(buchhaltungApi.kontoauszug)

const KONTO: PersonenkontoSaldo = {
  id: 'pk1', vertrag_id: null, debitor_typ: 'mieter', mietvertrag_id: 'mv1', umsatzsteuer_option: false,
  kontonummer: '5000', eigentuemer_id: 'p1', eigentuemer_name: 'Max Mieter', eigentuemer_ibans: [],
  einheit_nr: '1', status: 'aktiv', saldo_offen: 0, sepa_mandat: null,
}

const BK_SOLLSTELLUNG = {
  id: 's9', typ: 'sollstellung', sollstellungs_typ: 'bk_abrechnung', opos_nr: 'OPOS-M-0099', bu_nr: 'OPOS-M-0099', buchungsdatum: '2027-03-01',
  buchungstext: 'BK-Nachzahlung 01.01.2026–31.12.2026 (Korrektur v2)', soll: 238, haben: null, netto: 238, ust: 0, brutto: 238,
  buchungsmethode: 'soll', hat_detail: false, status: 'offen', ist_betrag: 0, storniert: false, storniert_am: null, storniert_grund: null, saldo: -238,
}
const BK_GUTSCHRIFT = {
  id: 'bu9', typ: 'buchung', opos_nr: null, bu_nr: 'MZ-0099', buchungsdatum: '2027-03-01', buchungstext: 'BK-Erstattung 01.01.2026–31.12.2026',
  soll: null, haben: 178.5, hat_detail: false, status: 'aktiv', ist_betrag: null, storniert: false, storniert_am: null, storniert_grund: null,
  zahlung_id: 'z9', guthaben: 178.5, betrag_zugeordnet: 0, saldo: 178.5, quelle: 'bk_erstattung', lastschrift_lauf_id: null,
}
const NORMALE_ZAHLUNG = {
  ...BK_GUTSCHRIFT, id: 'bu1', bu_nr: 'MZ-0001', buchungstext: 'Zahlung', zahlung_id: 'z1', quelle: 'manuell', betrag_zugeordnet: 100,
}

function rendere(k: PersonenkontoSaldo) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <KontoauszugView konto={k} objektId="o1" wjId="" wjSelector={null} onBack={() => {}} onBuchungClick={() => {}} />
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(wirtschaftsjahreApi.list).mockResolvedValue([{ id: 'wj1', jahr: 2027, status: 'offen' }] as never)
  vi.mocked(buchhaltungApi.konten).mockResolvedValue([] as never)
  vi.mocked(mietSollstellungApi.sollstellungen).mockResolvedValue([] as never)
  vi.mocked(mietZahlungApi.stornieren).mockResolvedValue({} as never)
})

describe('Mieterkonto — BK-Abrechnung (N70)', () => {
  it('BK-Nachzahlung trägt das Badge „BK-Nachzahlung“ (Text mit Korrekturversion kommt vom Backend)', async () => {
    mAuszug.mockResolvedValue({ saldo_gesamt: -238, positionen: [BK_SOLLSTELLUNG] } as never)
    rendere(KONTO)
    const zeile = (await screen.findByText('OPOS-M-0099')).closest('tr') as HTMLElement
    expect(within(zeile).getByTestId('bk-badge')).toHaveTextContent('BK-Nachzahlung')
    expect(zeile).toHaveTextContent('Korrektur v2')
  })

  it('BK-Gutschrift: Badge „BK-Erstattung (Gutschrift)“, „Stornieren“ gesperrt mit Grund; Verrechnen bleibt erlaubt', async () => {
    const user = userEvent.setup()
    mAuszug.mockResolvedValue({ saldo_gesamt: 178.5, positionen: [BK_GUTSCHRIFT] } as never)
    rendere(KONTO)
    const zeile = (await screen.findByText('MZ-0099')).closest('tr') as HTMLElement
    expect(within(zeile).getByTestId('bk-erstattung-badge')).toHaveTextContent('BK-Erstattung (Gutschrift)')
    const storno = within(zeile).getByTestId('storno-gesperrt-bk')
    expect(storno).toBeDisabled()
    expect(storno).toHaveAttribute('title', BK_STORNO_NUR_UEBER_ABRECHNUNG)
    await user.click(storno)
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(mietZahlungApi.stornieren).not.toHaveBeenCalled()
    expect(within(zeile).getByRole('button', { name: 'Guthaben verrechnen' })).toBeEnabled()
  })

  it('normale Zahlung bleibt stornierbar und ohne BK-Badge; „Zuordnung aufheben“ bleibt auch bei der BK-Gutschrift erlaubt', async () => {
    mAuszug.mockResolvedValue({
      saldo_gesamt: 0, positionen: [NORMALE_ZAHLUNG, { ...BK_GUTSCHRIFT, betrag_zugeordnet: 50 }],
    } as never)
    rendere(KONTO)
    const normal = (await screen.findByText('MZ-0001')).closest('tr') as HTMLElement
    expect(within(normal).getByRole('button', { name: 'Stornieren' })).toBeEnabled()
    expect(within(normal).queryByTestId('bk-erstattung-badge')).not.toBeInTheDocument()
    const bk = (await screen.findByText('MZ-0099')).closest('tr') as HTMLElement
    expect(within(bk).getByRole('button', { name: 'Zuordnung aufheben' })).toBeEnabled()
  })
})
