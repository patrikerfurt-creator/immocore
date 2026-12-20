import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, within, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { AxiosError } from 'axios'
import { KontoauszugView } from './Debitoren'
import { RUECKLASTSCHRIFT_HINWEIS } from './MietZahlungDialoge'
import { buchhaltungApi } from '../../api/buchhaltung'
import { wirtschaftsjahreApi } from '../../api/wirtschaftsjahre'
import { mietLastschriftApi } from '../../api/mietLastschrift'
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
vi.mock('../../api/mietSollstellung', () => ({ mietSollstellungApi: { sollstellungen: vi.fn().mockResolvedValue([]) } }))
vi.mock('../../api/mietZahlung', () => ({
  mietZahlungApi: {
    zahlungseingang: vi.fn(), stornieren: vi.fn(), zuordnungAufheben: vi.fn(), verrechnen: vi.fn(),
  },
}))
vi.mock('../../api/mietLastschrift', () => ({ mietLastschriftApi: { ruecklastschrift: vi.fn() } }))
vi.mock('../../api/mietMahnwesen', () => ({
  mietMahnwesenApi: {
    mahnungen: vi.fn().mockResolvedValue([]), mahnsperren: vi.fn().mockResolvedValue([]),
    mahnungStornieren: vi.fn(), mahnsperreSetzen: vi.fn(), mahnsperreAufheben: vi.fn(), ruecklastschriftGebuehr: vi.fn(),
  },
}))

const mAuszug = vi.mocked(buchhaltungApi.kontoauszug)
const mKonten = vi.mocked(buchhaltungApi.konten)
const mWj = vi.mocked(wirtschaftsjahreApi.list)
const mRls = vi.mocked(mietLastschriftApi.ruecklastschrift)

const KONTO: PersonenkontoSaldo = {
  id: 'pk1', vertrag_id: null, debitor_typ: 'mieter', mietvertrag_id: 'mv1', umsatzsteuer_option: false,
  kontonummer: '5000', eigentuemer_id: 'p1', eigentuemer_name: 'Max Mieter', eigentuemer_ibans: [],
  einheit_nr: '1', status: 'aktiv', saldo_offen: 0, sepa_mandat: null,
}

function zeile(extra: Record<string, unknown>) {
  return {
    id: 'bu', typ: 'buchung', opos_nr: null, bu_nr: 'MZ-0001', buchungsdatum: '2026-12-15', buchungstext: 'Zahlung',
    soll: null, haben: 690, hat_detail: true, status: 'aktiv', ist_betrag: null, storniert: false,
    storniert_am: null, storniert_grund: null, zahlung_id: 'z1', guthaben: 0, betrag_zugeordnet: 690, saldo: 0,
    quelle: 'manuell', lastschrift_lauf_id: null, ...extra,
  }
}
const LASTSCHRIFT = zeile({ id: 'bu1', bu_nr: 'LS-0001', zahlung_id: 'z-ls', quelle: 'lastschrift', lastschrift_lauf_id: 'l1' })
const MANUELL = zeile({ id: 'bu2', bu_nr: 'MZ-0002', zahlung_id: 'z-man' })
const ZURUECK = zeile({
  id: 'bu3', bu_nr: 'LS-0003', zahlung_id: 'z-rls', status: 'zurueckgegeben', storniert: true, storniert_am: '2026-12-20',
  quelle: 'lastschrift', lastschrift_lauf_id: 'l1',
  storniert_grund: 'Konto aufgelöst', betrag_zugeordnet: 0,
})

function axiosFehler(error: string) {
  const e = new AxiosError('Request failed with status code 400')
  e.response = { status: 400, data: { error }, statusText: '', headers: {}, config: {} as never }
  return e
}

function rendere() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const invalidate = vi.spyOn(qc, 'invalidateQueries')
  render(
    <QueryClientProvider client={qc}>
      <KontoauszugView konto={KONTO} objektId="o1" wjId="" wjSelector={null} onBack={() => {}} onBuchungClick={() => {}} />
    </QueryClientProvider>,
  )
  return { invalidate }
}

beforeEach(() => {
  vi.clearAllMocks()
  mWj.mockResolvedValue([{ id: 'wj1', jahr: 2026, status: 'offen' }] as never)
  mKonten.mockResolvedValue([
    { id: 'b1', kontonummer: '18000', kontoname: 'Bank Giro', aktiv: true, kontoart: 'standard' },
    { id: 'b2', kontonummer: '18100', kontoname: 'Bank Zweit', aktiv: true, kontoart: 'standard' },
    { id: 'l1', kontonummer: '13650', kontoname: 'DCL-Debitor', aktiv: true, kontoart: 'standard' },
  ] as never)
  mAuszug.mockResolvedValue({ saldo_gesamt: 0, positionen: [LASTSCHRIFT, MANUELL, ZURUECK] } as never)
  mRls.mockResolvedValue({} as never)
})

describe('Mieterkonto — Rücklastschrift', () => {
  it('Aktion nur bei Zahlungen aus Lastschrift mit Status aktiv; zurückgegebene Zeile grau mit Badge', async () => {
    rendere()
    const ls = (await screen.findByText('LS-0001')).closest('tr') as HTMLElement
    await waitFor(() => expect(within(ls).getByRole('button', { name: 'Rücklastschrift erfassen' })).toBeInTheDocument())
    const man = screen.getByText('MZ-0002').closest('tr') as HTMLElement
    expect(within(man).queryByRole('button', { name: 'Rücklastschrift erfassen' })).not.toBeInTheDocument()
    expect(within(man).getByRole('button', { name: 'Stornieren' })).toBeInTheDocument()

    const rls = screen.getByText('LS-0003').closest('tr') as HTMLElement
    expect(rls.className).toContain('text-gray-400')
    expect(within(rls).getByText('Zurückgegeben')).toBeInTheDocument()
    // Keine Storno-/Rücklastschrift-Aktion mehr; einzig die Gebührenweiterbelastung (Stufe 4d) bleibt möglich.
    expect(within(rls).queryByRole('button', { name: 'Stornieren' })).not.toBeInTheDocument()
    expect(within(rls).queryByRole('button', { name: 'Rücklastschrift erfassen' })).not.toBeInTheDocument()
    expect(within(rls).getAllByRole('button').map(b => b.textContent)).toEqual(['Rücklastschriftgebühr weiterbelasten'])
  })

  async function oeffne() {
    const user = userEvent.setup()
    const r = rendere()
    const ls = (await screen.findByText('LS-0001')).closest('tr') as HTMLElement
    await user.click(await within(ls).findByRole('button', { name: 'Rücklastschrift erfassen' }))
    const dialog = await screen.findByRole('dialog', { name: 'Rücklastschrift erfassen' })
    await within(dialog).findByRole('option', { name: /18000/ })
    return { user, dialog, ...r }
  }

  it('Dialog: Hinweis zu Gebühr/Weiterbelastung, Bank nur 18xxx (nicht 13650), Pflichtfelder sperren Buchen', async () => {
    const { user, dialog } = await oeffne()
    expect(within(dialog).getByText(RUECKLASTSCHRIFT_HINWEIS)).toBeInTheDocument()
    expect(RUECKLASTSCHRIFT_HINWEIS).toContain('Bankgebühr separat buchen')
    expect(RUECKLASTSCHRIFT_HINWEIS).toContain('Rücklastschriftgebühr weiterbelasten')
    expect(within(dialog).queryByRole('option', { name: /13650/ })).not.toBeInTheDocument()
    expect(within(dialog).getByLabelText('Datum *')).not.toHaveValue('')

    const buchen = within(dialog).getByRole('button', { name: 'Rücklastschrift buchen' })
    expect(buchen).toBeDisabled()
    await user.selectOptions(within(dialog).getByLabelText('Bankkonto (18xxx) *'), 'b2')
    expect(buchen).toBeDisabled()
    await user.type(within(dialog).getByLabelText('Begründung (Pflichtfeld)'), '   ')
    expect(buchen).toBeDisabled()
    await user.type(within(dialog).getByLabelText('Begründung (Pflichtfeld)'), 'Konto aufgelöst')
    expect(buchen).toBeEnabled()
    expect(mRls).not.toHaveBeenCalled()
  })

  it('Buchen sendet Zahlung, Grund, Bank, Datum und invalidiert die Mieter-Queries', async () => {
    const { user, dialog, invalidate } = await oeffne()
    await user.selectOptions(within(dialog).getByLabelText('Bankkonto (18xxx) *'), 'b2')
    await user.type(within(dialog).getByLabelText('Begründung (Pflichtfeld)'), ' Konto aufgelöst ')
    await user.click(within(dialog).getByRole('button', { name: 'Rücklastschrift buchen' }))
    await waitFor(() => expect(mRls).toHaveBeenCalledTimes(1))
    const [id, body] = mRls.mock.calls[0]
    expect(id).toBe('z-ls')
    expect(body).toMatchObject({ grund: 'Konto aufgelöst', bank_sachkonto_id: 'b2' })
    expect(body.datum).toMatch(/^\d{4}-\d{2}-\d{2}$/)
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    for (const key of ['kontoauszug', 'personenkonten-saldo', 'miet-sollstellungen', 'miet-zahlungen', 'miet-lastschriftlaeufe', 'miet-offene-posten']) {
      expect(invalidate).toHaveBeenCalledWith({ queryKey: [key] })
    }
  })

  it('Backend-Fehler wird mehrzeilig angezeigt, Dialog bleibt offen', async () => {
    mRls.mockRejectedValue(axiosFehler('Rücklastschrift nicht möglich\nPeriode gesperrt'))
    const { user, dialog } = await oeffne()
    await user.selectOptions(within(dialog).getByLabelText('Bankkonto (18xxx) *'), 'b1')
    await user.type(within(dialog).getByLabelText('Begründung (Pflichtfeld)'), 'RC01')
    await user.click(within(dialog).getByRole('button', { name: 'Rücklastschrift buchen' }))
    const alert = await within(dialog).findByRole('alert')
    expect(alert.textContent).toBe('Rücklastschrift nicht möglich\nPeriode gesperrt')
    expect(alert.className).toContain('whitespace-pre-line')
    expect(screen.getByRole('dialog')).toBeInTheDocument()
  })
})
