import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, within, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { AxiosError } from 'axios'
import { DetailSlideOver } from './EBanking'
import { buchhaltungApi } from '../../api/buchhaltung'
import type { BankBuchung, PersonenkontoSaldo } from '../../types'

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

const api = vi.mocked(buchhaltungApi)

function pk(extra: Partial<PersonenkontoSaldo>): PersonenkontoSaldo {
  return {
    id: 'pk1', vertrag_id: null, debitor_typ: 'mieter', mietvertrag_id: 'mv1', umsatzsteuer_option: false,
    kontonummer: '5000', eigentuemer_id: 'p1', eigentuemer_name: 'Max Mieter', eigentuemer_ibans: [],
    einheit_nr: '1', status: 'aktiv', saldo_offen: -1190, sepa_mandat: null, ...extra,
  }
}

const BUCHUNG = {
  id: 'bb1', objekt: 'o1', betrag: '1190.00', buchungsdatum: '2026-12-05', auftraggeber_name: 'Max Mieter',
  auftraggeber_iban: '', verwendungszweck: 'Miete', end_to_end_id: '', status: 'unklar',
  erkannt_gegenkonto: null, erkannt_gegenkonto_detail: null, erkennungs_quelle: 'keine', erkennungs_konfidenz: null,
  erkennungs_begruendung: '', verbucht_personenkonto_detail: null, notiz: '',
} as unknown as BankBuchung

function rendere(buchung: BankBuchung) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <DetailSlideOver buchung={buchung} objektId="o1" onClose={() => {}} onSaved={() => {}} />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  api.konten.mockResolvedValue([])
  api.hausgeldSollstellungen.mockResolvedValue([])
  api.eBankingKreditorOPs.mockResolvedValue([])
  api.personenkontenMitSaldo.mockResolvedValue([
    pk({}),
    pk({ id: 'pk2', kontonummer: '5001', eigentuemer_name: 'Gerda Gewerbe', umsatzsteuer_option: true, einheit_nr: '2' }),
    pk({ id: 'pk9', kontonummer: '5009', eigentuemer_name: 'Archiv Alt', status: 'archiviert' }),
    pk({ id: 'pk3', debitor_typ: 'eigentuemer', vertrag_id: 'ev1', mietvertrag_id: null, umsatzsteuer_option: null, kontonummer: '0001', eigentuemer_name: 'Erika Eigentümer' }),
  ])
})

describe('E-Banking — Debitor-Auswahl mit Mieterkonten', () => {
  it('Eingang: Mieterkonten (nur aktive Mieter) sind wählbar und werden als personenkonto_id verbucht', async () => {
    const user = userEvent.setup()
    api.eBankingVerbuchen.mockResolvedValue({ ...BUCHUNG, status: 'verbucht' } as never)
    rendere(BUCHUNG)

    const tabelle = await screen.findByRole('table', { name: 'Mieterkonten' })
    expect(api.personenkontenMitSaldo).toHaveBeenCalledWith('o1', { debitor_typ: 'mieter' })
    expect(within(tabelle).getByText('Max Mieter')).toBeInTheDocument()
    expect(within(tabelle).getByText('Gerda Gewerbe')).toBeInTheDocument()
    expect(within(tabelle).getByText('USt')).toBeInTheDocument()
    expect(within(tabelle).queryByText('Archiv Alt')).not.toBeInTheDocument()
    expect(within(tabelle).queryByText('Erika Eigentümer')).not.toBeInTheDocument()

    const verbuchen = screen.getByRole('button', { name: 'Bestätigen & Verbuchen' })
    expect(verbuchen).toBeDisabled()
    await user.click(within(tabelle).getByText('Gerda Gewerbe'))
    expect(verbuchen).toBeEnabled()
    await user.click(verbuchen)
    await waitFor(() => expect(api.eBankingVerbuchen).toHaveBeenCalledWith('bb1', {
      buchungs_typ: 'debitor', personenkonto_id: 'pk2', notiz: undefined,
    }))
  })

  it('Mehrzeilige Backend-Fehler beim Verbuchen bleiben erhalten', async () => {
    const user = userEvent.setup()
    const e = new AxiosError('x')
    e.response = { status: 400, data: { error: 'Betrag passt nicht\nbitte prüfen' }, statusText: '', headers: {}, config: {} as never }
    api.eBankingVerbuchen.mockRejectedValue(e)
    rendere(BUCHUNG)
    const tabelle = await screen.findByRole('table', { name: 'Mieterkonten' })
    await user.click(within(tabelle).getByText('Max Mieter'))
    await user.click(screen.getByRole('button', { name: 'Bestätigen & Verbuchen' }))
    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toBe('Betrag passt nicht\nbitte prüfen')
    expect(alert.className).toContain('whitespace-pre-line')
  })

  it('Objekt ohne Mieterkonten (WEG): keine Mieter-Tabelle', async () => {
    api.personenkontenMitSaldo.mockResolvedValue([])
    rendere(BUCHUNG)
    await waitFor(() => expect(api.personenkontenMitSaldo).toHaveBeenCalled())
    expect(screen.queryByRole('table', { name: 'Mieterkonten' })).not.toBeInTheDocument()
  })

  it('Storno einer verbuchten Zeile: Hinweis "gesamte Zahlung", Begründung Pflicht', async () => {
    const user = userEvent.setup()
    api.eBankingStorno.mockResolvedValue({ ...BUCHUNG, status: 'storniert' } as never)
    rendere({
      ...BUCHUNG, status: 'verbucht',
      verbucht_personenkonto_detail: { id: 'pk1', nummer: '5000', name: 'Max Mieter', einheit_nr: '1' },
    } as BankBuchung)
    await user.click(await screen.findByRole('button', { name: 'Storno' }))
    expect(screen.getByText('Bei Mietzahlungen wird die gesamte Zahlung storniert.')).toBeInTheDocument()
    const ok = screen.getByRole('button', { name: 'Storno bestätigen' })
    expect(ok).toBeDisabled()
    await user.type(screen.getByPlaceholderText('Begründung für Storno (Pflicht)'), 'Fehlbuchung')
    await user.click(ok)
    await waitFor(() => expect(api.eBankingStorno).toHaveBeenCalledWith('bb1', 'Fehlbuchung'))
  })
})
