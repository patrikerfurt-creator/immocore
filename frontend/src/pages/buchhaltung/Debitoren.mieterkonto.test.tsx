import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { KontoauszugView, PersonenkontoListe } from './Debitoren'
import { ManuelleSollstellungDialog } from './ManuelleSollstellungDialog'
import { buchhaltungApi } from '../../api/buchhaltung'
import type { PersonenkontoSaldo } from '../../types'

vi.mock('../../api/mietSaldovortrag', () => ({
  mietSaldovortragApi: {
    liste: vi.fn().mockResolvedValue({ abstimmung: { anzahl: 0, summe_miete: '0.00', summe_nk: '0.00', summe_gesamt: '0.00', summe_buchungen_90080: null, abweichung: null }, saldovortraege: [] }),
    vorschau: vi.fn(), anlegen: vi.fn(),
  },
}))
vi.mock('../../api/buchhaltung', () => ({
  buchhaltungApi: {
    personenkontenMitSaldo: vi.fn(),
    kontoauszug: vi.fn(),
    verfuegbareForderungsarten: vi.fn(),
    manuelleSollstellungAnlegen: vi.fn(),
  },
}))
vi.mock('../../api/personen', () => ({ personenApi: {} }))
vi.mock('../../api/mietGuthabenAuszahlung', () => ({
  mietGuthabenAuszahlungApi: { abstimmung: vi.fn().mockResolvedValue({ objekt_id: 'o1', abstimmung: [] }), liste: vi.fn() },
}))
vi.mock('../../api/mietZahlung', () => ({ mietZahlungApi: {} }))
vi.mock('../../api/mietMahnwesen', () => ({
  mietMahnwesenApi: {
    mahnungen: vi.fn().mockResolvedValue([]), mahnsperren: vi.fn().mockResolvedValue([]),
    mahnungStornieren: vi.fn(), mahnsperreSetzen: vi.fn(), mahnsperreAufheben: vi.fn(), ruecklastschriftGebuehr: vi.fn(),
  },
}))

const mockListe = vi.mocked(buchhaltungApi.personenkontenMitSaldo)
const mockAuszug = vi.mocked(buchhaltungApi.kontoauszug)
const mockBA = vi.mocked(buchhaltungApi.verfuegbareForderungsarten)

const HINWEIS =
  'Abgang und manuelle Buchungen sind für Mieterkonten nicht möglich. Den Saldovortrag (Altbestand) übernehmen Sie bei steuerfreien Verträgen am Mieterkonto über „Saldovortrag“. SEPA-Lastschrift ist unter „Mieter-Lastschrift“, das Mahnwesen unter „Mahnwesen Mieter“ möglich.'

function konto(id: string, extra: Partial<PersonenkontoSaldo> = {}): PersonenkontoSaldo {
  return {
    id, vertrag_id: `ev-${id}`, debitor_typ: 'eigentuemer', mietvertrag_id: null, umsatzsteuer_option: null,
    kontonummer: id, eigentuemer_id: `p-${id}`, eigentuemer_name: `Name ${id}`, eigentuemer_ibans: [],
    einheit_nr: '1', status: 'aktiv', saldo_offen: 0, sepa_mandat: null, ...extra,
  }
}
const EIG = konto('0001', { eigentuemer_name: 'Erika Eigentümer' })
const M_FREI = konto('5000', {
  eigentuemer_name: 'Max Mieter', debitor_typ: 'mieter', vertrag_id: null, mietvertrag_id: 'mv1', umsatzsteuer_option: false,
})
const M_UST = konto('5001', {
  eigentuemer_name: 'Gerda Gewerbe', debitor_typ: 'mieter', vertrag_id: null, mietvertrag_id: 'mv2', umsatzsteuer_option: true,
})

function mitQuery(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>)
}

beforeEach(() => {
  vi.clearAllMocks()
  mockAuszug.mockResolvedValue({ saldo_gesamt: 0, positionen: [] } as never)
  mockBA.mockResolvedValue([])
})

describe('Debitoren — Kontoauszug: Gating bei Mieterkonten', () => {
  it('Mieterkonto: "Forderung erfassen" deaktiviert mit Hinweis, Mandat-Bereich ausgeblendet', async () => {
    mitQuery(
      <KontoauszugView konto={M_UST} objektId="o1" wjId="" wjSelector={null} onBack={() => {}} onBuchungClick={() => {}} />,
    )
    const btn = screen.getByRole('button', { name: 'Forderung erfassen' })
    expect(btn).toBeDisabled()
    expect(btn).toHaveAttribute('title', HINWEIS)
    expect(screen.getByText(HINWEIS)).toBeInTheDocument()
    expect(screen.queryByText('Lastschriftmandat')).not.toBeInTheDocument()
    expect(screen.getByText('Mieter')).toBeInTheDocument()
    expect(screen.getByText('USt')).toBeInTheDocument()
    // Kontoauszug bleibt abrufbar (leer)
    expect(await screen.findByText('Keine Buchungen vorhanden')).toBeInTheDocument()
  })

  it('Eigentümerkonto: unverändert aktiv, ohne Mieter-Hinweis', async () => {
    const user = userEvent.setup()
    mitQuery(
      <KontoauszugView konto={EIG} objektId="o1" wjId="" wjSelector={null} onBack={() => {}} onBuchungClick={() => {}} />,
    )
    const btn = screen.getByRole('button', { name: 'Forderung erfassen' })
    expect(btn).toBeEnabled()
    expect(screen.queryByText(HINWEIS)).not.toBeInTheDocument()
    expect(screen.getByText('Lastschriftmandat')).toBeInTheDocument()
    await user.click(btn)
    expect(await screen.findByText('Manuelle Sollstellung')).toBeInTheDocument()
  })
})

describe('Debitoren — Liste', () => {
  it('Nur Eigentümerkonten (WEG): kein Debitorenart-Filter, Spalte heißt "Kontoinhaber"', async () => {
    mockListe.mockResolvedValue([EIG])
    mitQuery(<PersonenkontoListe objektId="o1" wjId="" wjSelector={null} onSelect={() => {}} />)
    expect(await screen.findByText('Erika Eigentümer')).toBeInTheDocument()
    expect(screen.queryByLabelText('Debitorenart:')).not.toBeInTheDocument()
    expect(screen.getByText(/Kontoinhaber/)).toBeInTheDocument()
    expect(screen.queryByText('Mieter')).not.toBeInTheDocument()
  })

  it('Gemischtes Objekt: Badges und Filter Alle/Eigentümer/Mieter + steuerfrei/steuerpflichtig', async () => {
    const user = userEvent.setup()
    mockListe.mockResolvedValue([EIG, M_FREI, M_UST])
    mitQuery(<PersonenkontoListe objektId="o1" wjId="" wjSelector={null} onSelect={() => {}} />)
    expect(await screen.findByText('Max Mieter')).toBeInTheDocument()
    expect(screen.getByText('Erika Eigentümer')).toBeInTheDocument()
    expect(screen.getAllByText('Mieter', { selector: 'span' })).toHaveLength(2) // Badge je Mieterkonto
    expect(screen.getAllByText('USt', { selector: 'span' })).toHaveLength(1)

    const art = screen.getByLabelText('Debitorenart:')
    await user.selectOptions(art, 'mieter')
    expect(screen.queryByText('Erika Eigentümer')).not.toBeInTheDocument()
    expect(screen.getByText('Max Mieter')).toBeInTheDocument()

    await user.selectOptions(screen.getByLabelText('Umsatzsteuer (Mieter)'), 'steuerpflichtig')
    expect(screen.queryByText('Max Mieter')).not.toBeInTheDocument()
    expect(screen.getByText('Gerda Gewerbe')).toBeInTheDocument()

    await user.selectOptions(art, 'eigentuemer')
    expect(screen.getByText('Erika Eigentümer')).toBeInTheDocument()
    expect(screen.queryByText('Gerda Gewerbe')).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Umsatzsteuer (Mieter)')).not.toBeInTheDocument()
  })
})

describe('ManuelleSollstellungDialog — Personenkonto-Auswahl', () => {
  it('bietet Mieterkonten nicht zur Auswahl an', async () => {
    mockListe.mockResolvedValue([EIG, M_FREI])
    mitQuery(<ManuelleSollstellungDialog objektId="o1" onClose={() => {}} />)
    expect(await screen.findByRole('option', { name: /Name 0001|0001/ })).toBeInTheDocument()
    expect(screen.queryByRole('option', { name: /5000/ })).not.toBeInTheDocument()
  })
})

describe('Debitoren — Kontoauszug: Miet-Sollstellungszeilen', () => {
  const MIET_ZEILE = {
    id: 'ms1', typ: 'sollstellung', opos_nr: 'OPOS-M-0001', bu_nr: 'OPOS-M-0001',
    buchungsdatum: '2026-12-01', buchungstext: 'Miete 12/2026',
    soll: 1190, haben: null, netto: 1000, ust: 190, brutto: 1190, buchungsmethode: 'ist',
    hat_detail: true, status: 'offen', ist_betrag: 0, storniert: false, storniert_am: null,
    storniert_grund: null, saldo: -1190,
  }
  const EIG_ZEILE = {
    id: 'hs1', typ: 'sollstellung', opos_nr: 'OPOS-H-0001', bu_nr: 'OPOS-H-0001',
    buchungsdatum: '2026-12-01', buchungstext: 'Hausgeld 12/2026',
    soll: 300, haben: null, hat_detail: true, status: 'offen', ist_betrag: 0, storniert: false,
    storniert_am: null, storniert_grund: null, saldo: -300,
  }

  it('Mieterkonto: Spalten Netto/USt/Brutto, OPOS-Nr. und Buchungsmethode; Saldo negativ = Rückstand', async () => {
    mockAuszug.mockResolvedValue({ saldo_gesamt: -1190, positionen: [MIET_ZEILE] } as never)
    mitQuery(
      <KontoauszugView konto={M_UST} objektId="o1" wjId="" wjSelector={null} onBack={() => {}} onBuchungClick={() => {}} />,
    )
    expect(await screen.findByText('OPOS-M-0001')).toBeInTheDocument()
    for (const name of ['Netto', 'USt', 'Brutto', 'OPOS-Nr.']) {
      expect(screen.getByRole('columnheader', { name })).toBeInTheDocument()
    }
    const zeile = screen.getByText('OPOS-M-0001').closest('tr') as HTMLElement
    expect(zeile).toHaveTextContent(/1\.000,00/)
    expect(zeile).toHaveTextContent(/190,00/)
    expect(zeile).toHaveTextContent(/1\.190,00/)
    expect(screen.getByText('Ist-Vers.')).toBeInTheDocument()
    expect(zeile.querySelector('.text-red-600')).not.toBeNull() // negativer Saldo = Rückstand (rot)
  })

  it('Eigentümerkonto: keine zusätzlichen Spalten (Ansicht unverändert)', async () => {
    mockAuszug.mockResolvedValue({ saldo_gesamt: -300, positionen: [EIG_ZEILE] } as never)
    mitQuery(
      <KontoauszugView konto={EIG} objektId="o1" wjId="" wjSelector={null} onBack={() => {}} onBuchungClick={() => {}} />,
    )
    expect(await screen.findByText('OPOS-H-0001')).toBeInTheDocument()
    for (const name of ['Netto', 'USt', 'Brutto']) {
      expect(screen.queryByRole('columnheader', { name })).not.toBeInTheDocument()
    }
    expect(screen.queryByText('Soll-Vers.')).not.toBeInTheDocument()
    expect(screen.queryByText('Ist-Vers.')).not.toBeInTheDocument()
    expect(screen.getAllByRole('columnheader')).toHaveLength(7)
  })

  it('Mieterkonto: leerer Kontoauszug füllt alle Spalten (colSpan)', async () => {
    mitQuery(
      <KontoauszugView konto={M_FREI} objektId="o1" wjId="" wjSelector={null} onBack={() => {}} onBuchungClick={() => {}} />,
    )
    const zelle = await screen.findByText('Keine Buchungen vorhanden')
    expect(zelle).toHaveAttribute('colspan', '12')
  })
})
