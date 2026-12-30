import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { KontoauszugView, PersonenkontoListe } from './Debitoren'
import { buchhaltungApi } from '../../api/buchhaltung'
import type { PersonenkontoSaldo, SEPAMandat } from '../../types'

vi.mock('../../api/buchhaltung', () => ({
  buchhaltungApi: {
    personenkontenMitSaldo: vi.fn(),
    kontoauszug: vi.fn(),
    verfuegbareForderungsarten: vi.fn(),
    manuelleSollstellungAnlegen: vi.fn(),
  },
}))
vi.mock('../../api/personen', () => ({ personenApi: {} }))

const mockListe = vi.mocked(buchhaltungApi.personenkontenMitSaldo)
const mockAuszug = vi.mocked(buchhaltungApi.kontoauszug)
const mockBA = vi.mocked(buchhaltungApi.verfuegbareForderungsarten)

function konto(id: string, extra: Partial<PersonenkontoSaldo> = {}): PersonenkontoSaldo {
  return {
    id, vertrag_id: `ev-${id}`, debitor_typ: 'eigentuemer', mietvertrag_id: null, umsatzsteuer_option: null,
    kontonummer: id, eigentuemer_id: `p-${id}`, eigentuemer_name: `Name ${id}`, eigentuemer_ibans: [],
    einheit_nr: '1', status: 'aktiv', saldo_offen: 0, sepa_mandat: null, ...extra,
  } as PersonenkontoSaldo
}
function mitQuery(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>)
}

beforeEach(() => {
  vi.clearAllMocks()
  mockAuszug.mockResolvedValue({ saldo_gesamt: 0, positionen: [] } as never)
  mockBA.mockResolvedValue([])
})

function mandat(extra: Partial<SEPAMandat> = {}): SEPAMandat {
  return {
    id: 'm1', mandatsreferenz: 'REF-1', iban: 'DE89370400440532013000', bic: '',
    unterzeichnet_am: '2026-12-09', aktiv: true, quelle: 'verwaltung', ...extra,
  }
}
const PORTAL = konto('0001', { eigentuemer_name: 'Paula Portal', sepa_mandat: mandat({ quelle: 'portal' }) })
const VERWALTUNG = konto('0002', {
  eigentuemer_name: 'Viktor Verwaltung', sepa_mandat: mandat({ id: 'm2', unterzeichnet_am: '2026-01-02' }),
})
const OHNE = konto('0003', { eigentuemer_name: 'Olga Ohne' })
const INAKTIV = konto('0004', {
  eigentuemer_name: 'Ida Inaktiv', sepa_mandat: mandat({ id: 'm4', quelle: 'portal', aktiv: false }),
})

const zeile = (name: string) => within(screen.getByText(name).closest('tr')!)

describe('Debitoren — Herkunft des SEPA-Mandats', () => {
  it('Liste zeigt Datum bei jedem aktiven Mandat und „Portal“ nur bei Portal-Mandaten', async () => {
    mockListe.mockResolvedValue([PORTAL, VERWALTUNG, OHNE, INAKTIV])
    mitQuery(<PersonenkontoListe objektId="o1" wjId="" wjSelector={null} onSelect={() => {}} />)
    await screen.findByText('Paula Portal')
    expect(zeile('Paula Portal').getByText('Portal')).toBeInTheDocument()
    expect(zeile('Paula Portal').getByText('09.12.2026')).toBeInTheDocument()
    expect(zeile('Viktor Verwaltung').queryByText('Portal')).not.toBeInTheDocument()
    expect(zeile('Viktor Verwaltung').getByText('02.01.2026')).toBeInTheDocument()
    for (const name of ['Olga Ohne', 'Ida Inaktiv']) {
      expect(zeile(name).getByText('—')).toBeInTheDocument()
      expect(zeile(name).queryByText('Portal')).not.toBeInTheDocument()
    }
  })

  it('SEPA-Filter findet mit „portal“ nur Portal-Mandate, „ja“ weiterhin alle aktiven', async () => {
    const user = userEvent.setup()
    mockListe.mockResolvedValue([PORTAL, VERWALTUNG, OHNE, INAKTIV])
    mitQuery(<PersonenkontoListe objektId="o1" wjId="" wjSelector={null} onSelect={() => {}} />)
    await screen.findByText('Paula Portal')
    const felder = screen.getAllByRole('textbox')
    const sepa = felder[felder.length - 1]
    await user.type(sepa, 'Portal')
    expect(screen.getByText('Paula Portal')).toBeInTheDocument()
    expect(screen.queryByText('Viktor Verwaltung')).not.toBeInTheDocument()
    expect(screen.queryByText('Ida Inaktiv')).not.toBeInTheDocument()
    await user.clear(sepa)
    await user.type(sepa, 'ja')
    expect(screen.getByText('Paula Portal')).toBeInTheDocument()
    expect(screen.getByText('Viktor Verwaltung')).toBeInTheDocument()
    expect(screen.queryByText('Olga Ohne')).not.toBeInTheDocument()
  })

  it.each([[PORTAL, 'Portal'], [VERWALTUNG, 'Verwaltung']])('Kontoansicht nennt die Herkunft', async (k, text) => {
    mitQuery(
      <KontoauszugView konto={k} objektId="o1" wjId="" wjSelector={null} onBack={() => {}} onBuchungClick={() => {}} />,
    )
    expect(within(screen.getByText('Herkunft').parentElement!).getByText(text)).toBeInTheDocument()
    expect(await screen.findByText('Keine Buchungen vorhanden')).toBeInTheDocument()
  })
})
