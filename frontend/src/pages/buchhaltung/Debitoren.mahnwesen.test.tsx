import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, within, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { AxiosError } from 'axios'
import { KontoauszugView } from './Debitoren'
import { RLG_VERTRETEN_HINWEIS } from './MietZahlungDialoge'
import { MAHNUNG_STORNO_HINWEIS, gesamtforderung, istSperreAktiv } from './MieterMahnhistorie'
import { buchhaltungApi } from '../../api/buchhaltung'
import { wirtschaftsjahreApi } from '../../api/wirtschaftsjahre'
import { mietSollstellungApi } from '../../api/mietSollstellung'
import { mietMahnwesenApi, type MietMahnung } from '../../api/mietMahnwesen'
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
vi.mock('../../api/mietZahlung', () => ({
  mietZahlungApi: { zahlungseingang: vi.fn(), stornieren: vi.fn(), zuordnungAufheben: vi.fn(), verrechnen: vi.fn() },
}))
vi.mock('../../api/mietLastschrift', () => ({ mietLastschriftApi: { ruecklastschrift: vi.fn() } }))
vi.mock('../../api/mietMahnwesen', () => ({
  mietMahnwesenApi: {
    mahnungen: vi.fn(), mahnsperren: vi.fn(), mahnungStornieren: vi.fn(), mahnsperreSetzen: vi.fn(),
    mahnsperreAufheben: vi.fn(), ruecklastschriftGebuehr: vi.fn(),
  },
}))

const mAuszug = vi.mocked(buchhaltungApi.kontoauszug)
const mKonten = vi.mocked(buchhaltungApi.konten)
const mWj = vi.mocked(wirtschaftsjahreApi.list)
const mSs = vi.mocked(mietSollstellungApi.sollstellungen)
const api = vi.mocked(mietMahnwesenApi)

const KONTO: PersonenkontoSaldo = {
  id: 'pk1', vertrag_id: null, debitor_typ: 'mieter', mietvertrag_id: 'mv1', umsatzsteuer_option: false,
  kontonummer: '5000', eigentuemer_id: 'p1', eigentuemer_name: 'Max Mieter', eigentuemer_ibans: [],
  einheit_nr: '1', status: 'aktiv', saldo_offen: 0, sepa_mandat: null,
}
const EIGENTUEMERKONTO: PersonenkontoSaldo = { ...KONTO, id: 'pk9', debitor_typ: 'eigentuemer', mietvertrag_id: null, vertrag_id: 'ev1' }

function zahlung(extra: Record<string, unknown>) {
  return {
    id: 'bu', typ: 'buchung', opos_nr: null, bu_nr: 'MZ-0001', buchungsdatum: '2026-12-15', buchungstext: 'Zahlung',
    soll: null, haben: 690, hat_detail: true, status: 'aktiv', ist_betrag: null, storniert: false,
    storniert_am: null, storniert_grund: null, zahlung_id: 'z1', guthaben: 0, betrag_zugeordnet: 690, saldo: 0,
    quelle: 'manuell', lastschrift_lauf_id: null, ...extra,
  }
}
function sollstellung(extra: Record<string, unknown>) {
  return {
    id: 'ss', typ: 'sollstellung', sollstellungs_typ: 'miete', opos_nr: 'OPOS-1', bu_nr: 'OPOS-1', buchungsdatum: '2026-12-01',
    buchungstext: 'Miete 12/2026', soll: 690, haben: null, netto: 690, ust: 0, brutto: 690, buchungsmethode: 'ist',
    hat_detail: true, status: 'offen', ist_betrag: 0, storniert: false, storniert_am: null, storniert_grund: null, saldo: 690,
    ...extra,
  }
}

const RLS_ZURUECK = zahlung({
  id: 'bu3', bu_nr: 'LS-0003', zahlung_id: 'z-rls', status: 'zurueckgegeben', storniert: true, storniert_am: '2026-12-20',
  quelle: 'lastschrift', lastschrift_lauf_id: 'l1', betrag_zugeordnet: 0,
})
const MANUELL_ZURUECK = zahlung({ id: 'bu4', bu_nr: 'MZ-0009', zahlung_id: 'z-man', status: 'zurueckgegeben', storniert: true, quelle: 'manuell' })
const LS_AKTIV = zahlung({ id: 'bu1', bu_nr: 'LS-0001', zahlung_id: 'z-ls', quelle: 'lastschrift', lastschrift_lauf_id: 'l1' })

const MAHNUNG: MietMahnung = {
  id: 'm1', lauf: 'l1', personenkonto: 'pk1', eigentuemer_name: 'Max Mieter', mahnstufe: 1,
  offene_posten_summe: '1190.00', gebuehr: '5.00', zinsen: '12.34', versandt_am: null,
  mahndatum: '2026-12-10', zins_aufschlag: '5.00', storniert_am: null, storniert_grund: '',
}
const MAHNUNG_STORNIERT: MietMahnung = {
  ...MAHNUNG, id: 'm0', mahndatum: '2026-11-10', mahnstufe: 1, storniert_am: '2026-11-12T08:00:00Z', storniert_grund: 'Irrtum',
}

function axiosFehler(error: string) {
  const e = new AxiosError('Request failed with status code 400')
  e.response = { status: 400, data: { error }, statusText: '', headers: {}, config: {} as never }
  return e
}

function rendere(konto: PersonenkontoSaldo = KONTO) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const invalidate = vi.spyOn(qc, 'invalidateQueries')
  render(
    <QueryClientProvider client={qc}>
      <KontoauszugView konto={konto} objektId="o1" wjId="" wjSelector={null} onBack={() => {}} onBuchungClick={() => {}} />
    </QueryClientProvider>,
  )
  return { invalidate }
}

beforeEach(() => {
  vi.clearAllMocks()
  mWj.mockResolvedValue([{ id: 'wj1', jahr: 2026, status: 'offen' }] as never)
  mKonten.mockResolvedValue([] as never)
  mAuszug.mockResolvedValue({ saldo_gesamt: 0, positionen: [] } as never)
  mSs.mockResolvedValue([])
  api.mahnungen.mockResolvedValue([MAHNUNG, MAHNUNG_STORNIERT])
  api.mahnsperren.mockResolvedValue([])
})

describe('Mieterkonto — Mahnhistorie', () => {
  it('zeigt Mahnungen mit Datum, Stufe, Gesamtforderung, Gebühr, Zinsen und Status (storniert)', async () => {
    rendere()
    const tabelle = await screen.findByRole('table', { name: 'Mahnungen' })
    expect(api.mahnungen).toHaveBeenCalledWith('pk1')
    const aktiv = within(tabelle).getByText('10.12.2026').closest('tr') as HTMLElement
    expect(within(aktiv).getByText('1. Mahnung')).toBeInTheDocument()
    expect(within(aktiv).getByText(/1\.207,34/)).toBeInTheDocument()   // 1190 + 5 + 12,34
    expect(within(aktiv).getByText(/5,00/)).toBeInTheDocument()
    expect(within(aktiv).getByText(/12,34/)).toBeInTheDocument()
    expect(within(aktiv).getByRole('button', { name: 'Mahnung stornieren' })).toBeInTheDocument()

    const storniert = within(tabelle).getByText('10.11.2026').closest('tr') as HTMLElement
    expect(within(storniert).getByText(/storniert 12\.11\.2026/)).toBeInTheDocument()
    expect(within(storniert).queryByRole('button', { name: 'Mahnung stornieren' })).not.toBeInTheDocument()
  })

  it('zeigt bei Eigentümerkonten keinen Mahnungs-Abschnitt (WEG unverändert)', async () => {
    rendere(EIGENTUEMERKONTO)
    await waitFor(() => expect(mAuszug).toHaveBeenCalled())
    expect(screen.queryByRole('table', { name: 'Mahnungen' })).not.toBeInTheDocument()
    expect(api.mahnungen).not.toHaveBeenCalled()
  })

  it('Storno-Dialog: Pflichtgrund, ruft Storno und lädt neu', async () => {
    api.mahnungStornieren.mockResolvedValue(MAHNUNG)
    const user = userEvent.setup()
    const { invalidate } = rendere()
    await user.click(await screen.findByRole('button', { name: 'Mahnung stornieren' }))
    const dialog = screen.getByRole('dialog', { name: 'Mahnung stornieren' })
    expect(within(dialog).getByText(MAHNUNG_STORNO_HINWEIS)).toBeInTheDocument()
    const ok = within(dialog).getByRole('button', { name: 'Mahnung stornieren' })
    expect(ok).toBeDisabled()
    await user.type(within(dialog).getByLabelText('Begründung (Pflichtfeld)'), '   ')
    expect(ok).toBeDisabled()
    await user.type(within(dialog).getByLabelText('Begründung (Pflichtfeld)'), 'Zahlung war schon da')
    expect(ok).toBeEnabled()
    await user.click(ok)
    await waitFor(() => expect(api.mahnungStornieren).toHaveBeenCalledWith('m1', 'Zahlung war schon da'))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ['mahnungen'] })
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ['kontoauszug'] })
  })

  it('Storno-Dialog zeigt den Backend-Fehlertext (Gebühr bezahlt -> zuerst Zuordnung aufheben) und bleibt offen', async () => {
    api.mahnungStornieren.mockRejectedValue(axiosFehler(
      'Die Mahnung kann nicht storniert werden – auf Mahngebühr OPOS-7 sind bereits Zahlungen zugeordnet.\nZuerst die Zuordnung am Mieterkonto aufheben.',
    ))
    const user = userEvent.setup()
    rendere()
    await user.click(await screen.findByRole('button', { name: 'Mahnung stornieren' }))
    const dialog = screen.getByRole('dialog', { name: 'Mahnung stornieren' })
    await user.type(within(dialog).getByLabelText('Begründung (Pflichtfeld)'), 'Irrtum')
    await user.click(within(dialog).getByRole('button', { name: 'Mahnung stornieren' }))
    const alert = await within(dialog).findByRole('alert')
    expect(alert).toHaveTextContent('Zuerst die Zuordnung am Mieterkonto aufheben.')
    expect(alert.className).toContain('whitespace-pre-line')
    expect(screen.getByRole('dialog', { name: 'Mahnung stornieren' })).toBeInTheDocument()
  })

  it('Mahnsperre: setzen (Pflichtfelder) und aufheben', async () => {
    api.mahnsperreSetzen.mockResolvedValue({} as never)
    const user = userEvent.setup()
    rendere()
    await user.click(await screen.findByRole('button', { name: 'Mahnsperre setzen' }))
    const dialog = screen.getByRole('dialog', { name: 'Mahnsperre setzen' })
    const ok = within(dialog).getByRole('button', { name: 'Mahnsperre setzen' })
    expect(ok).toBeDisabled()
    await user.type(within(dialog).getByLabelText('Grund *'), 'Ratenzahlung vereinbart')
    expect(ok).toBeDisabled()
    await user.type(within(dialog).getByLabelText('Gesperrt bis *'), '2999-01-31')
    expect(ok).toBeEnabled()
    await user.click(ok)
    await waitFor(() => expect(api.mahnsperreSetzen).toHaveBeenCalledWith({
      personenkonto: 'pk1', gesperrt_bis: '2999-01-31', grund: 'Ratenzahlung vereinbart',
    }))
  })

  it('zeigt eine aktive Mahnsperre mit Aufheben; abgelaufene/aufgehobene zählen nicht', async () => {
    api.mahnsperren.mockResolvedValue([
      { id: 's1', personenkonto: 'pk1', gesperrt_bis: '2999-01-31', grund: 'Ratenzahlung', gesetzt_am: '2026-12-01T00:00:00Z', aufgehoben_am: null },
      { id: 's2', personenkonto: 'pk1', gesperrt_bis: '2999-02-28', grund: 'alt', gesetzt_am: '2026-11-01T00:00:00Z', aufgehoben_am: '2026-11-02T00:00:00Z' },
    ])
    api.mahnsperreAufheben.mockResolvedValue({} as never)
    const user = userEvent.setup()
    rendere()
    expect(await screen.findByText(/Mahnsperre bis 31\.01\.2999/)).toBeInTheDocument()
    expect(screen.queryByText('alt')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Mahnsperre aufheben' }))
    await waitFor(() => expect(api.mahnsperreAufheben).toHaveBeenCalledWith('s1'))
  })

  it('Hilfsfunktionen: Gesamtforderung und aktive Sperre', () => {
    expect(gesamtforderung(MAHNUNG)).toBeCloseTo(1207.34, 2)
    const s = { id: 's', personenkonto: 'p', gesperrt_bis: '2026-12-10', grund: 'x', gesetzt_am: '', aufgehoben_am: null }
    expect(istSperreAktiv(s, '2026-12-10')).toBe(true)
    expect(istSperreAktiv(s, '2026-12-11')).toBe(false)
    expect(istSperreAktiv({ ...s, aufgehoben_am: '2026-12-01' }, '2026-12-01')).toBe(false)
  })
})

describe('Mieterkonto — Typ-Badges der Nebenforderungen', () => {
  it('kennzeichnet Mahngebühr, Verzugszinsen und Rücklastschriftgebühr; normale Miete bleibt ohne Badge', async () => {
    mAuszug.mockResolvedValue({
      saldo_gesamt: 0,
      positionen: [
        sollstellung({ id: 'a', opos_nr: 'OPOS-1' }),
        sollstellung({ id: 'b', opos_nr: 'OPOS-2', sollstellungs_typ: 'mahngebuehr', buchungstext: 'Mahngebühr' }),
        sollstellung({ id: 'c', opos_nr: 'OPOS-3', sollstellungs_typ: 'verzugszinsen', buchungstext: 'Verzugszinsen' }),
        sollstellung({ id: 'd', opos_nr: 'OPOS-4', sollstellungs_typ: 'ruecklastschriftgebuehr', buchungstext: 'Rücklastschrift' }),
      ],
    } as never)
    rendere()
    const zeile = async (nr: string) => (await screen.findByText(nr)).closest('tr') as HTMLElement
    expect(within(await zeile('OPOS-2')).getByTestId('nebenforderung-badge')).toHaveTextContent('Mahngebühr')
    expect(within(await zeile('OPOS-3')).getByTestId('nebenforderung-badge')).toHaveTextContent('Verzugszinsen')
    expect(within(await zeile('OPOS-4')).getByTestId('nebenforderung-badge')).toHaveTextContent('Rücklastschriftgebühr')
    expect(within(await zeile('OPOS-1')).queryByTestId('nebenforderung-badge')).not.toBeInTheDocument()
  })
})

describe('Mieterkonto — Rücklastschriftgebühr weiterbelasten', () => {
  it('Aktion nur an zurückgegebenen Lastschrift-Zahlungen (nicht aktiv, nicht manuell)', async () => {
    mAuszug.mockResolvedValue({ saldo_gesamt: 0, positionen: [LS_AKTIV, RLS_ZURUECK, MANUELL_ZURUECK] } as never)
    rendere()
    const rls = (await screen.findByText('LS-0003')).closest('tr') as HTMLElement
    expect(await within(rls).findByRole('button', { name: 'Rücklastschriftgebühr weiterbelasten' })).toBeInTheDocument()
    const aktiv = screen.getByText('LS-0001').closest('tr') as HTMLElement
    expect(within(aktiv).queryByRole('button', { name: 'Rücklastschriftgebühr weiterbelasten' })).not.toBeInTheDocument()
    const manuell = screen.getByText('MZ-0009').closest('tr') as HTMLElement
    expect(within(manuell).queryByRole('button', { name: 'Rücklastschriftgebühr weiterbelasten' })).not.toBeInTheDocument()
  })

  it('bereits weiterbelastete Gebühr: Hinweis statt Aktion', async () => {
    mAuszug.mockResolvedValue({ saldo_gesamt: 0, positionen: [RLS_ZURUECK] } as never)
    mSs.mockResolvedValue([{
      id: 'ss9', typ: 'ruecklastschriftgebuehr', bezug_zahlung_id: 'z-rls', storniert_am: null,
    }] as never)
    rendere()
    const rls = (await screen.findByText('LS-0003')).closest('tr') as HTMLElement
    expect(await within(rls).findByText('Gebühr weiterbelastet')).toBeInTheDocument()
    expect(within(rls).queryByRole('button', { name: 'Rücklastschriftgebühr weiterbelasten' })).not.toBeInTheDocument()
  })

  async function oeffne() {
    mAuszug.mockResolvedValue({ saldo_gesamt: 0, positionen: [RLS_ZURUECK] } as never)
    const user = userEvent.setup()
    const r = rendere()
    const zeile = (await screen.findByText('LS-0003')).closest('tr') as HTMLElement
    await user.click(await within(zeile).findByRole('button', { name: 'Rücklastschriftgebühr weiterbelasten' }))
    const dialog = await screen.findByRole('dialog', { name: 'Rücklastschriftgebühr weiterbelasten' })
    return { user, dialog, ...r }
  }

  it('Dialog: Hinweis „nur wenn der Mieter die Rückgabe zu vertreten hat“, Pflichtfelder sperren Buchen', async () => {
    const { user, dialog } = await oeffne()
    expect(within(dialog).getByText(RLG_VERTRETEN_HINWEIS)).toBeInTheDocument()
    expect(RLG_VERTRETEN_HINWEIS).toContain('Nur wenn der Mieter die Rückgabe zu vertreten hat')
    expect(RLG_VERTRETEN_HINWEIS).toContain('Einzug vor Fälligkeit')
    expect(within(dialog).getByLabelText('Datum *')).not.toHaveValue('')
    // Grund-Dropdown mit Klartext
    for (const t of ['Keine Deckung auf dem Konto', 'Unberechtigter Widerspruch des Mieters', 'Konto erloschen / aufgelöst', 'Sonstiger, vom Mieter zu vertretender Grund']) {
      expect(within(dialog).getByRole('option', { name: t })).toBeInTheDocument()
    }
    const ok = within(dialog).getByRole('button', { name: 'Gebühr weiterbelasten' })
    expect(ok).toBeDisabled()
    await user.type(within(dialog).getByLabelText('Betrag (EUR) *'), '6,50')
    expect(ok).toBeDisabled()
    await user.selectOptions(within(dialog).getByLabelText('Grund *'), 'keine_deckung')
    expect(ok).toBeDisabled()
    await user.type(within(dialog).getByLabelText('Beleg-Hinweis zur Bankgebühr *'), '   ')
    expect(ok).toBeDisabled()
    await user.type(within(dialog).getByLabelText('Beleg-Hinweis zur Bankgebühr *'), 'Kontoauszug 12/2026')
    expect(ok).toBeEnabled()
  })

  it('bucht mit String-Betrag, grund_code, Datum und Beleg-Hinweis und lädt neu', async () => {
    api.ruecklastschriftGebuehr.mockResolvedValue({} as never)
    const { user, dialog, invalidate } = await oeffne()
    await user.type(within(dialog).getByLabelText('Betrag (EUR) *'), '6,50')
    await user.selectOptions(within(dialog).getByLabelText('Grund *'), 'konto_erloschen')
    await user.type(within(dialog).getByLabelText('Beleg-Hinweis zur Bankgebühr *'), ' Kontoauszug 12/2026 ')
    await user.click(within(dialog).getByRole('button', { name: 'Gebühr weiterbelasten' }))
    await waitFor(() => expect(api.ruecklastschriftGebuehr).toHaveBeenCalledTimes(1))
    const [id, body] = api.ruecklastschriftGebuehr.mock.calls[0]
    expect(id).toBe('z-rls')
    expect(body).toMatchObject({ betrag: '6.50', grund_code: 'konto_erloschen', beleg_hinweis: 'Kontoauszug 12/2026' })
    expect(body.datum).toMatch(/^\d{4}-\d{2}-\d{2}$/)
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ['miet-sollstellungen'] })
  })

  it('zeigt den Backend-Fehlertext (z. B. Betrag über der Bankgebühr) und bleibt offen', async () => {
    api.ruecklastschriftGebuehr.mockRejectedValue(axiosFehler('Der Betrag übersteigt die tatsächlich belastete Bankgebühr.'))
    const { user, dialog } = await oeffne()
    await user.type(within(dialog).getByLabelText('Betrag (EUR) *'), '60')
    await user.selectOptions(within(dialog).getByLabelText('Grund *'), 'keine_deckung')
    await user.type(within(dialog).getByLabelText('Beleg-Hinweis zur Bankgebühr *'), 'Beleg')
    await user.click(within(dialog).getByRole('button', { name: 'Gebühr weiterbelasten' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Der Betrag übersteigt die tatsächlich belastete Bankgebühr.')
    expect(screen.getByRole('dialog', { name: 'Rücklastschriftgebühr weiterbelasten' })).toBeInTheDocument()
  })
})
