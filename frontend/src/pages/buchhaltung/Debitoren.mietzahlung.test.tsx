import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, within, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { AxiosError } from 'axios'
import { KontoauszugView } from './Debitoren'
import {
  ZAHLUNG_HINWEIS_KAUTION, ZAHLUNG_HINWEIS_UEBERZAHLUNG, ZAHLUNG_HINWEIS_UST,
} from './MietZahlungDialoge'
import { buchhaltungApi } from '../../api/buchhaltung'
import { wirtschaftsjahreApi } from '../../api/wirtschaftsjahre'
import { mietSollstellungApi } from '../../api/mietSollstellung'
import { mietZahlungApi } from '../../api/mietZahlung'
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
  mietZahlungApi: {
    zahlungseingang: vi.fn(), stornieren: vi.fn(), zuordnungAufheben: vi.fn(), verrechnen: vi.fn(),
  },
}))

const mAuszug = vi.mocked(buchhaltungApi.kontoauszug)
const mKonten = vi.mocked(buchhaltungApi.konten)
const mWj = vi.mocked(wirtschaftsjahreApi.list)
const mSs = vi.mocked(mietSollstellungApi.sollstellungen)
const mZE = vi.mocked(mietZahlungApi.zahlungseingang)
const mStorno = vi.mocked(mietZahlungApi.stornieren)
const mAufheben = vi.mocked(mietZahlungApi.zuordnungAufheben)
const mVerr = vi.mocked(mietZahlungApi.verrechnen)

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/

function konto(extra: Partial<PersonenkontoSaldo>): PersonenkontoSaldo {
  return {
    id: 'pk1', vertrag_id: null, debitor_typ: 'mieter', mietvertrag_id: 'mv1', umsatzsteuer_option: false,
    kontonummer: '5000', eigentuemer_id: 'p1', eigentuemer_name: 'Max Mieter', eigentuemer_ibans: [],
    einheit_nr: '1', status: 'aktiv', saldo_offen: 0, sepa_mandat: null, ...extra,
  }
}
const M_FREI = konto({})
const M_UST = konto({ id: 'pk2', kontonummer: '5001', eigentuemer_name: 'Gerda Gewerbe', umsatzsteuer_option: true })
const EIG = konto({ id: 'pk3', debitor_typ: 'eigentuemer', vertrag_id: 'ev1', mietvertrag_id: null, umsatzsteuer_option: null, kontonummer: '0001' })

const SS_ZEILE = {
  id: 's1', typ: 'sollstellung', opos_nr: 'OPOS-M-0001', bu_nr: 'OPOS-M-0001', buchungsdatum: '2026-11-01',
  buchungstext: 'Miete 11/2026', soll: 1190, haben: null, netto: 1000, ust: 190, brutto: 1190,
  buchungsmethode: 'soll', hat_detail: true, status: 'teilbezahlt', ist_betrag: 500, storniert: false,
  storniert_am: null, storniert_grund: null, saldo: -1190,
}
const ZAHLUNG_ZEILE = {
  id: 'bu1', typ: 'buchung', opos_nr: null, bu_nr: 'MZ-0001', buchungsdatum: '2026-12-05', buchungstext: 'Zahlung',
  soll: null, haben: 1428, hat_detail: true, status: 'aktiv', ist_betrag: null, storniert: false,
  storniert_am: null, storniert_grund: null, zahlung_id: 'z1', guthaben: 238, betrag_zugeordnet: 1190, saldo: 238,
  quelle: 'manuell', lastschrift_lauf_id: null,
}
const ZAHLUNG_STORNIERT = {
  ...ZAHLUNG_ZEILE, id: 'bu2', bu_nr: 'MZ-0002', haben: 700, status: 'storniert', storniert: true,
  storniert_am: '2026-12-06', storniert_grund: 'Fehlbuchung', zahlung_id: 'z2', guthaben: 0, betrag_zugeordnet: 0,
}
const ZAHLUNG_OHNE_GUTHABEN = {
  ...ZAHLUNG_ZEILE, id: 'bu3', bu_nr: 'MZ-0003', haben: 100, zahlung_id: 'z3', guthaben: 0, betrag_zugeordnet: 100,
}

function axiosFehler(error: string) {
  const e = new AxiosError('Request failed with status code 400')
  e.response = { status: 400, data: { error }, statusText: '', headers: {}, config: {} as never }
  return e
}

function rendere(k: PersonenkontoSaldo) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const invalidate = vi.spyOn(qc, 'invalidateQueries')
  const ui = render(
    <QueryClientProvider client={qc}>
      <KontoauszugView konto={k} objektId="o1" wjId="" wjSelector={null} onBack={() => {}} onBuchungClick={() => {}} />
    </QueryClientProvider>,
  )
  return { ...ui, invalidate }
}

const OFFENE_SS = [
  { id: 's1', opos_nr: 'OPOS-M-0001', periode: '2026-11-01', summe_brutto: '1190.00', ist_betrag: '500.00', status: 'teilbezahlt', storniert_am: null },
  { id: 's2', opos_nr: 'OPOS-M-0002', periode: '2026-12-01', summe_brutto: '1190.00', ist_betrag: '0.00', status: 'offen', storniert_am: null },
  { id: 's3', opos_nr: 'OPOS-M-0000', periode: '2026-10-01', summe_brutto: '1190.00', ist_betrag: '1190.00', status: 'ausgeglichen', storniert_am: null },
]

beforeEach(() => {
  vi.clearAllMocks()
  mAuszug.mockResolvedValue({ saldo_gesamt: 0, positionen: [] } as never)
  mWj.mockResolvedValue([{ id: 'wj1', jahr: 2026, status: 'offen' }] as never)
  mKonten.mockResolvedValue([
    { id: 'b1', kontonummer: '18000', kontoname: 'Bank Giro', aktiv: true, kontoart: 'standard' },
    { id: 'x1', kontonummer: '41000', kontoname: 'Erlöse', aktiv: true, kontoart: 'standard' },
  ] as never)
  mSs.mockResolvedValue(OFFENE_SS as never)
  mZE.mockResolvedValue({} as never)
  mStorno.mockResolvedValue({} as never)
  mAufheben.mockResolvedValue({} as never)
  mVerr.mockResolvedValue({} as never)
})

describe('Mieterkonto — Kontoauszug mit Zahlungszeilen', () => {
  it('Zahlungszeile: Belegnr, Betrag im Haben, Status-Badge, Guthaben-Hinweis und Aktionen', async () => {
    mAuszug.mockResolvedValue({ saldo_gesamt: 238, positionen: [SS_ZEILE, ZAHLUNG_ZEILE] } as never)
    rendere(M_UST)
    const zeile = (await screen.findByText('MZ-0001')).closest('tr') as HTMLElement
    expect(zeile).toHaveTextContent(/1\.428,00/)
    expect(within(zeile).getByText('Aktiv')).toBeInTheDocument()
    expect(within(zeile).getByText(/Guthaben 238,00/)).toBeInTheDocument()
    expect(within(zeile).getByRole('button', { name: 'Stornieren' })).toBeInTheDocument()
    expect(within(zeile).getByRole('button', { name: 'Zuordnung aufheben' })).toBeInTheDocument()
    expect(within(zeile).getByRole('button', { name: 'Guthaben verrechnen' })).toBeInTheDocument()
  })

  it('Zahlung ohne Guthaben: kein "Guthaben verrechnen"; ohne Zuordnung: kein "Zuordnung aufheben"', async () => {
    mAuszug.mockResolvedValue({
      saldo_gesamt: 0,
      positionen: [ZAHLUNG_OHNE_GUTHABEN, { ...ZAHLUNG_OHNE_GUTHABEN, id: 'bu4', bu_nr: 'MZ-0004', zahlung_id: 'z4', guthaben: 50, betrag_zugeordnet: 0 }],
    } as never)
    rendere(M_FREI)
    const z3 = (await screen.findByText('MZ-0003')).closest('tr') as HTMLElement
    expect(within(z3).queryByRole('button', { name: 'Guthaben verrechnen' })).not.toBeInTheDocument()
    expect(within(z3).getByRole('button', { name: 'Zuordnung aufheben' })).toBeInTheDocument()
    const z4 = screen.getByText('MZ-0004').closest('tr') as HTMLElement
    expect(within(z4).queryByRole('button', { name: 'Zuordnung aufheben' })).not.toBeInTheDocument()
    expect(within(z4).getByRole('button', { name: 'Guthaben verrechnen' })).toBeInTheDocument()
  })

  it('stornierte Zahlung: grau/durchgestrichen, Status-Badge, keine Aktionen, kein Guthaben-Hinweis', async () => {
    mAuszug.mockResolvedValue({ saldo_gesamt: 0, positionen: [ZAHLUNG_STORNIERT] } as never)
    rendere(M_FREI)
    const zeile = (await screen.findByText('MZ-0002')).closest('tr') as HTMLElement
    expect(zeile.className).toContain('text-gray-400')
    expect(screen.getByText('MZ-0002').className).toContain('line-through')
    expect(within(zeile).getByText('Storniert')).toBeInTheDocument()
    expect(within(zeile).queryByRole('button')).not.toBeInTheDocument()
  })

  it('OP-Spalte zeigt den zugeordneten Betrag (ist_betrag) nur bei Sollstellungszeilen', async () => {
    mAuszug.mockResolvedValue({ saldo_gesamt: 238, positionen: [SS_ZEILE, ZAHLUNG_ZEILE] } as never)
    rendere(M_FREI)
    expect(await screen.findByRole('columnheader', { name: 'OP bezahlt' })).toBeInTheDocument()
    const ss = screen.getByText('OPOS-M-0001').closest('tr') as HTMLElement
    expect(ss).toHaveTextContent(/500,00/)
    const zahlung = screen.getByText('MZ-0001').closest('tr') as HTMLElement
    const zellen = within(zahlung).getAllByRole('cell')
    // Netto, USt, Brutto, OP bezahlt sind bei Zahlungszeilen leer
    expect(zellen.slice(3, 7).map(z => z.textContent)).toEqual(['', '', '', ''])
    // Sollstellungszeile hat keine Zahlungsaktionen
    expect(within(ss).queryByRole('button')).not.toBeInTheDocument()
  })

  it('Eigentümerkonto unverändert: keine Zahlungsbuttons, keine OP-/Aktionsspalte', async () => {
    mAuszug.mockResolvedValue({
      saldo_gesamt: -300,
      positionen: [{ ...SS_ZEILE, id: 'hs1', opos_nr: 'OPOS-H-1', bu_nr: 'OPOS-H-1', netto: undefined, ust: undefined, brutto: undefined }],
    } as never)
    rendere(EIG)
    expect(await screen.findByText('OPOS-H-1')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Zahlung erfassen' })).not.toBeInTheDocument()
    expect(screen.queryByRole('columnheader', { name: 'OP bezahlt' })).not.toBeInTheDocument()
    expect(screen.queryByRole('columnheader', { name: 'Aktionen' })).not.toBeInTheDocument()
    expect(screen.getAllByRole('columnheader')).toHaveLength(7)
  })
})

describe('Mieterkonto — Zahlung erfassen', () => {
  async function oeffne(k = M_FREI) {
    const user = userEvent.setup()
    const r = rendere(k)
    await user.click(await screen.findByRole('button', { name: 'Zahlung erfassen' }))
    const dialog = await screen.findByRole('dialog', { name: 'Zahlung erfassen' })
    // Bankkonten geladen (nur 18xxx)
    await within(dialog).findByRole('option', { name: /18000/ })
    return { user, dialog, ...r }
  }

  it('Hinweise: Kaution, Überzahlung; USt-Warnung nur bei Vertrag mit USt-Option', async () => {
    const { dialog } = await oeffne(M_FREI)
    expect(within(dialog).getByText(ZAHLUNG_HINWEIS_KAUTION)).toBeInTheDocument()
    expect(within(dialog).getByText(ZAHLUNG_HINWEIS_UEBERZAHLUNG)).toBeInTheDocument()
    expect(within(dialog).queryByText(ZAHLUNG_HINWEIS_UST)).not.toBeInTheDocument()
  })

  it('USt-Option: Warnhinweis zur Vereinnahmung/Vorauszahlung', async () => {
    const { dialog } = await oeffne(M_UST)
    expect(within(dialog).getByText(ZAHLUNG_HINWEIS_UST)).toBeInTheDocument()
    expect(ZAHLUNG_HINWEIS_UST).toContain('Vorauszahlung')
    expect(ZAHLUNG_HINWEIS_UST).toContain('Steuerberater')
  })

  it('Bankkonto: nur 18xxx wählbar; Pflichtfelder halten den Buchen-Button gesperrt', async () => {
    const { user, dialog } = await oeffne()
    expect(within(dialog).queryByRole('option', { name: /41000/ })).not.toBeInTheDocument()
    const buchen = within(dialog).getByRole('button', { name: 'Zahlung buchen' })
    expect(buchen).toBeDisabled()
    await user.selectOptions(within(dialog).getByLabelText(/Bankkonto/), 'b1')
    expect(buchen).toBeDisabled() // Betrag fehlt
    await user.type(within(dialog).getByLabelText(/Betrag/), 'abc')
    expect(buchen).toBeDisabled() // ungültig
    await user.clear(within(dialog).getByLabelText(/Betrag/))
    await user.type(within(dialog).getByLabelText(/Betrag/), '0')
    expect(buchen).toBeDisabled() // 0 nicht erlaubt
    await user.clear(within(dialog).getByLabelText(/Betrag/))
    await user.type(within(dialog).getByLabelText(/Betrag/), '10')
    expect(buchen).toBeEnabled()
    expect(mZE).not.toHaveBeenCalled()
  })

  it('sendet Betrag als String, ISO-Datum, UUID-Idempotenzschlüssel und gezielte Sollstellungen; invalidiert Queries', async () => {
    const { user, dialog, invalidate } = await oeffne()
    await user.selectOptions(within(dialog).getByLabelText(/Bankkonto/), 'b1')
    await user.type(within(dialog).getByLabelText(/Betrag/), '1.428,5')
    await user.clear(within(dialog).getByLabelText(/Zahlungsdatum/))
    await user.type(within(dialog).getByLabelText(/Zahlungsdatum/), '2026-12-05')
    await user.type(within(dialog).getByLabelText(/Buchungstext/), 'Miete Dez')
    // nur offene/teilbezahlte Sollstellungen wählbar
    expect(within(dialog).queryByText('OPOS-M-0000')).not.toBeInTheDocument()
    await user.click(within(dialog).getByRole('checkbox', { name: /OPOS-M-0002/ }))
    await user.click(within(dialog).getByRole('button', { name: 'Zahlung buchen' }))

    await waitFor(() => expect(mZE).toHaveBeenCalledTimes(1))
    const [pkId, body] = mZE.mock.calls[0]
    expect(pkId).toBe('pk1')
    expect(body).toMatchObject({
      bank_sachkonto_id: 'b1', betrag: '1428.50', buchungsdatum: '2026-12-05',
      buchungstext: 'Miete Dez', sollstellungs_ids: ['s2'],
    })
    expect(typeof body.betrag).toBe('string')
    expect(body.idempotenz_schluessel).toMatch(UUID)

    const keys = invalidate.mock.calls.map(c => (c[0] as { queryKey: string[] }).queryKey[0])
    for (const k of ['kontoauszug', 'personenkonten-saldo', 'miet-sollstellungen', 'miet-zahlungen', 'miet-laeufe']) {
      expect(keys).toContain(k)
    }
    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Zahlung erfassen' })).not.toBeInTheDocument())
  })

  it('ohne Sollstellungsauswahl: keine sollstellungs_ids', async () => {
    const { user, dialog } = await oeffne()
    await user.selectOptions(within(dialog).getByLabelText(/Bankkonto/), 'b1')
    await user.type(within(dialog).getByLabelText(/Betrag/), '50')
    await user.click(within(dialog).getByRole('button', { name: 'Zahlung buchen' }))
    await waitFor(() => expect(mZE).toHaveBeenCalled())
    expect(mZE.mock.calls[0][1].sollstellungs_ids).toBeUndefined()
    expect(mZE.mock.calls[0][1].betrag).toBe('50.00')
  })

  it('Fehler: mehrzeilig erhalten, Dialog bleibt offen, Wiederholung nutzt denselben Idempotenzschlüssel', async () => {
    mZE.mockRejectedValueOnce(axiosFehler('Zeile 1: Kontensatz fehlt\nZeile 2: bitte prüfen'))
    const { user, dialog } = await oeffne()
    await user.selectOptions(within(dialog).getByLabelText(/Bankkonto/), 'b1')
    await user.type(within(dialog).getByLabelText(/Betrag/), '50')
    await user.click(within(dialog).getByRole('button', { name: 'Zahlung buchen' }))

    const alert = await within(dialog).findByRole('alert')
    expect(alert).toHaveTextContent('Zeile 1: Kontensatz fehlt')
    expect(alert.textContent).toBe('Zeile 1: Kontensatz fehlt\nZeile 2: bitte prüfen')
    expect(alert.className).toContain('whitespace-pre-line')
    expect(screen.getByRole('dialog', { name: 'Zahlung erfassen' })).toBeInTheDocument()

    await user.click(within(dialog).getByRole('button', { name: 'Zahlung buchen' }))
    await waitFor(() => expect(mZE).toHaveBeenCalledTimes(2))
    expect(mZE.mock.calls[1][1].idempotenz_schluessel).toBe(mZE.mock.calls[0][1].idempotenz_schluessel)
  })

  it('neuer Dialog = neuer Idempotenzschlüssel', async () => {
    const { user, dialog } = await oeffne()
    await user.selectOptions(within(dialog).getByLabelText(/Bankkonto/), 'b1')
    await user.type(within(dialog).getByLabelText(/Betrag/), '50')
    await user.click(within(dialog).getByRole('button', { name: 'Zahlung buchen' }))
    await waitFor(() => expect(mZE).toHaveBeenCalledTimes(1))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())

    await user.click(screen.getByRole('button', { name: 'Zahlung erfassen' }))
    const d2 = await screen.findByRole('dialog', { name: 'Zahlung erfassen' })
    await within(d2).findByRole('option', { name: /18000/ })
    await user.selectOptions(within(d2).getByLabelText(/Bankkonto/), 'b1')
    await user.type(within(d2).getByLabelText(/Betrag/), '50')
    await user.click(within(d2).getByRole('button', { name: 'Zahlung buchen' }))
    await waitFor(() => expect(mZE).toHaveBeenCalledTimes(2))
    expect(mZE.mock.calls[1][1].idempotenz_schluessel).toMatch(UUID)
    expect(mZE.mock.calls[1][1].idempotenz_schluessel).not.toBe(mZE.mock.calls[0][1].idempotenz_schluessel)
  })
})

describe('Mieterkonto — Stornieren / Zuordnung aufheben / Guthaben verrechnen', () => {
  beforeEach(() => {
    mAuszug.mockResolvedValue({ saldo_gesamt: 238, positionen: [ZAHLUNG_ZEILE] } as never)
  })

  it('Stornodialog: Begründung ist Pflicht, ruft stornieren(zahlung_id, grund) und invalidiert', async () => {
    const user = userEvent.setup()
    const { invalidate } = rendere(M_FREI)
    await user.click(await screen.findByRole('button', { name: 'Stornieren' }))
    const dialog = await screen.findByRole('dialog', { name: 'Zahlung stornieren' })
    const ok = within(dialog).getByRole('button', { name: 'Zahlung stornieren' })
    expect(ok).toBeDisabled()
    await user.type(within(dialog).getByLabelText(/Begründung/), '   ')
    expect(ok).toBeDisabled()
    await user.type(within(dialog).getByLabelText(/Begründung/), 'Fehlbuchung')
    expect(ok).toBeEnabled()
    await user.click(ok)
    await waitFor(() => expect(mStorno).toHaveBeenCalledWith('z1', 'Fehlbuchung'))
    const keys = invalidate.mock.calls.map(c => (c[0] as { queryKey: string[] }).queryKey[0])
    expect(keys).toEqual(expect.arrayContaining(['kontoauszug', 'personenkonten-saldo', 'miet-zahlungen']))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })

  it('Stornofehler: mehrzeilig, Dialog bleibt offen', async () => {
    mStorno.mockRejectedValueOnce(axiosFehler('Storno nicht möglich:\n- Wirtschaftsjahr abgeschlossen'))
    const user = userEvent.setup()
    rendere(M_FREI)
    await user.click(await screen.findByRole('button', { name: 'Stornieren' }))
    const dialog = await screen.findByRole('dialog', { name: 'Zahlung stornieren' })
    await user.type(within(dialog).getByLabelText(/Begründung/), 'Irrtum')
    await user.click(within(dialog).getByRole('button', { name: 'Zahlung stornieren' }))
    const alert = await within(dialog).findByRole('alert')
    expect(alert.textContent).toBe('Storno nicht möglich:\n- Wirtschaftsjahr abgeschlossen')
    expect(alert.className).toContain('whitespace-pre-line')
  })

  it('Zuordnung aufheben: Begründung Pflicht, ruft zuordnungAufheben', async () => {
    const user = userEvent.setup()
    rendere(M_FREI)
    await user.click(await screen.findByRole('button', { name: 'Zuordnung aufheben' }))
    const dialog = await screen.findByRole('dialog', { name: 'Zuordnung aufheben' })
    const ok = within(dialog).getByRole('button', { name: 'Zuordnung aufheben' })
    expect(ok).toBeDisabled()
    await user.type(within(dialog).getByLabelText(/Begründung/), 'falsche Periode')
    await user.click(ok)
    await waitFor(() => expect(mAufheben).toHaveBeenCalledWith('z1', 'falsche Periode'))
    expect(mStorno).not.toHaveBeenCalled()
  })

  it('Guthaben verrechnen: Datum + optionale Sollstellungen; ohne Auswahl keine IDs', async () => {
    const user = userEvent.setup()
    rendere(M_FREI)
    await user.click(await screen.findByRole('button', { name: 'Guthaben verrechnen' }))
    const dialog = await screen.findByRole('dialog', { name: 'Guthaben verrechnen' })
    expect(dialog).toHaveTextContent(/238,00/)
    await user.clear(within(dialog).getByLabelText('Verrechnungsdatum'))
    await user.type(within(dialog).getByLabelText('Verrechnungsdatum'), '2026-12-10')
    await user.click(await within(dialog).findByRole('checkbox', { name: /OPOS-M-0002/ }))
    await user.click(within(dialog).getByRole('button', { name: 'Verrechnen' }))
    await waitFor(() => expect(mVerr).toHaveBeenCalledWith('z1', { verrechnungsdatum: '2026-12-10', sollstellungs_ids: ['s2'] }))
  })

  it('Guthaben verrechnen ohne Auswahl: sollstellungs_ids fehlt; Fehler mehrzeilig', async () => {
    mVerr.mockRejectedValueOnce(axiosFehler('Keine offenen Posten.\nNichts zu verrechnen.'))
    const user = userEvent.setup()
    rendere(M_UST)
    await user.click(await screen.findByRole('button', { name: 'Guthaben verrechnen' }))
    const dialog = await screen.findByRole('dialog', { name: 'Guthaben verrechnen' })
    expect(within(dialog).getByText(ZAHLUNG_HINWEIS_UST)).toBeInTheDocument()
    await user.click(within(dialog).getByRole('button', { name: 'Verrechnen' }))
    const alert = await within(dialog).findByRole('alert')
    expect(alert.textContent).toBe('Keine offenen Posten.\nNichts zu verrechnen.')
    expect(mVerr.mock.calls[0][1]).toMatchObject({ sollstellungs_ids: undefined })
  })
})
