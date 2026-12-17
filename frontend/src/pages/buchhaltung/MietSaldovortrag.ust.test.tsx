import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { KontoauszugView } from './Debitoren'
import { MieterOffenePosten } from './MieterOffenePosten'
import { SaldovortragAbstimmungBox, SaldovortragBox, SaldovortragDialog } from './MietSaldovortrag'
import { SALDOVORTRAG_UST_NICHT_FREIGEGEBEN } from './saldovortragMieter'
import { buchhaltungApi } from '../../api/buchhaltung'
import { mietSaldovortragApi } from '../../api/mietSaldovortrag'
import type { MietSaldovortragAbstimmung, MietSaldovortragVorschau } from '../../api/mietSaldovortrag'
import { mietvertraegeApi } from '../../api/mietvertraege'
import { mietZahlungApi } from '../../api/mietZahlung'
import type { MietSollstellung } from '../../api/mietSollstellung'
import { useObjektStore } from '../../stores/objekt'
import type { PersonenkontoSaldo } from '../../types'

vi.mock('../../api/buchhaltung', () => ({
  buchhaltungApi: { kontoauszug: vi.fn(), personenkontenMitSaldo: vi.fn(), verfuegbareForderungsarten: vi.fn() },
}))
vi.mock('../../api/personen', () => ({ personenApi: {} }))
vi.mock('../../api/mietZahlung', () => ({
  mietZahlungApi: { offenePosten: vi.fn(), guthabenUebersicht: vi.fn(), offenePostenExport: vi.fn() },
}))
vi.mock('../../api/mietMahnwesen', () => ({
  mietMahnwesenApi: { mahnungen: vi.fn().mockResolvedValue([]), mahnsperren: vi.fn().mockResolvedValue([]) },
}))
vi.mock('../../api/mietSollstellung', () => ({
  mietSollstellungApi: { sollstellungStornieren: vi.fn(), sollstellungen: vi.fn().mockResolvedValue([]) },
}))
vi.mock('../../api/mietvertraege', () => ({ mietvertraegeApi: { get: vi.fn() } }))
vi.mock('../../api/mietSaldovortrag', () => ({
  mietSaldovortragApi: { liste: vi.fn(), vorschau: vi.fn(), anlegen: vi.fn() },
}))

const mListe = vi.mocked(mietSaldovortragApi.liste)
const mVorschau = vi.mocked(mietSaldovortragApi.vorschau)
const mAnlegen = vi.mocked(mietSaldovortragApi.anlegen)
const mVertrag = vi.mocked(mietvertraegeApi.get)
const mAuszug = vi.mocked(buchhaltungApi.kontoauszug)
const mOp = vi.mocked(mietZahlungApi.offenePosten)

const ABST_LEER: MietSaldovortragAbstimmung = {
  anzahl: 0, summe_miete: '0.00', summe_nk: '0.00', summe_gesamt: '0.00', summe_buchungen_90080: null, abweichung: null,
}

const BESTAETIGUNG_IST =
  'Ich bestätige: Die Umsatzsteuer auf diesen Altbestand wurde bisher NICHT angemeldet (Ist-Versteuerung); sie wird bei Zahlung im Zahlungsmonat gemeldet.'
const METHODENHINWEIS_IST =
  'Ist-Methode: keine Hauptbuchbuchung; die Umsatzsteuer entsteht erst bei der Zahlung (im Zahlungsmonat, anteilig je Teilzahlung): Erlös netto und Umsatzsteuer werden dann gebucht.'

function konto(extra: Partial<PersonenkontoSaldo> = {}): PersonenkontoSaldo {
  return {
    id: 'pk1', vertrag_id: null, debitor_typ: 'mieter', mietvertrag_id: 'mv1', umsatzsteuer_option: false,
    kontonummer: '5000', eigentuemer_id: 'p1', eigentuemer_name: 'Max Mieter', eigentuemer_ibans: [],
    einheit_nr: '1', status: 'aktiv', saldo_offen: 0, sepa_mandat: null, ...extra,
  }
}
const KONTO_UST = () => konto({ umsatzsteuer_option: true })

function vortragUst(extra: Partial<MietSollstellung> = {}): MietSollstellung {
  return {
    id: 'ss1', opos_nr: 'OPOS-M-0042', typ: 'saldovortrag', periode: '2027-01-01', status: 'offen',
    storniert_am: null, ist_betrag: '0.00', summe_brutto: '2856.00', summe_netto: '2400.00', summe_ust: '456.00',
    ust_satz: '19.00', vortrag_ust_behandlung: 'bei_zahlung', vortrag_ust_bestaetigt_am: '2027-01-05T10:00:00Z',
    vortrag_referenz: 'Altsystem 77',
    positionen: [{ id: 'p1', ba_nr: '015', brutto: '2380.00' }, { id: 'p2', ba_nr: '016', brutto: '476.00' }],
    ...extra,
  } as unknown as MietSollstellung
}

const VORSCHAU_UST: MietSaldovortragVorschau = {
  mietvertrag_id: 'mv1', vertragsnummer: 'MV-1', objekt_id: 'o1', stichtag: '2027-01-01',
  buchungsmethode: 'ist', variante: 'ist', betrag_miete: '2380.00', betrag_nk: '476.00', summe: '2856.00',
  positionen: [
    { ba_nr: '015', bezeichnung: 'Miete', betrag: '2380.00', erloeskonto_nr: '41500', brutto: '2380.00', netto: '2000.00', ust: '380.00', ust_rechnerisch: '380.00' },
    { ba_nr: '016', bezeichnung: 'Nebenkostenvorauszahlung', betrag: '476.00', erloeskonto_nr: '41600', brutto: '476.00', netto: '400.00', ust: '76.00', ust_rechnerisch: '76.00' },
  ],
  buchungszeilen: [], saldo_nach_vortrag: '-2856.00', hinweise: [METHODENHINWEIS_IST],
  ust_satz: '19.00', vortrag_ust_behandlung: 'bei_zahlung', summe_netto: '2400.00', summe_ust: '456.00',
  warnungen: ['Der Steuersatz (19 %) weicht vom Satz des Vertrags (7 %) ab.'],
  bestaetigung_text: BESTAETIGUNG_IST, bestaetigung_behandlung_erwartet: 'bei_zahlung',
}

function fehler400(error: string) {
  return { response: { status: 400, data: { error } }, message: 'Request failed with status code 400' }
}

function mitQuery(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}><MemoryRouter>{ui}</MemoryRouter></QueryClientProvider>)
}

function auszug(k: PersonenkontoSaldo) {
  return mitQuery(
    <KontoauszugView konto={k} objektId="o1" wjId="" wjSelector={null} onBack={() => {}} onBuchungClick={() => {}} />,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  mListe.mockResolvedValue({ abstimmung: ABST_LEER, saldovortraege: [] })
  mAuszug.mockResolvedValue({ saldo_gesamt: 0, positionen: [] } as never)
  mVertrag.mockResolvedValue({ ust_satz: '19.00' } as never)
})

async function fuelle(user: ReturnType<typeof userEvent.setup>, miete = '2.380,00', nk = '476') {
  fireEvent.change(screen.getByLabelText(/Stichtag/), { target: { value: '2027-01-01' } })
  await user.type(screen.getByLabelText(/^Miete/), miete)
  if (nk) await user.type(screen.getByLabelText(/^Nebenkosten-Vorauszahlung/), nk)
}

// ---------------------------------------------------------------------------

describe('Saldovortrag UST — steuerfreier Vertrag: unverändert zu 4f-4', () => {
  it('keine USt-Felder in der Oberfläche, Requests ohne USt-Schlüssel, keine Checkbox', async () => {
    const user = userEvent.setup()
    mVorschau.mockResolvedValue({
      ...VORSCHAU_UST, buchungsmethode: 'soll', variante: 'soll', betrag_miete: '1428.50', betrag_nk: '0.00', summe: '1428.50',
      positionen: [{ ba_nr: '015', bezeichnung: 'Miete', betrag: '1428.50', erloeskonto_nr: '90080' }],
      ust_satz: null, vortrag_ust_behandlung: '', summe_netto: '1428.50', summe_ust: '0.00', warnungen: [],
      bestaetigung_text: '', bestaetigung_behandlung_erwartet: '', hinweise: [],
    })
    mAnlegen.mockResolvedValue(vortragUst())
    mitQuery(<SaldovortragDialog konto={konto()} onClose={() => {}} />)
    expect(screen.queryByLabelText(/USt-Satz/)).not.toBeInTheDocument()
    expect(screen.queryByTestId('sv-ust-abweichend')).not.toBeInTheDocument()
    expect(screen.getByLabelText('Miete (BA 015, EUR)')).toBeInTheDocument()

    await fuelle(user, '1.428,50', '')
    await user.click(screen.getByRole('button', { name: 'Vorschau' }))
    await screen.findByTestId('sv-vorschau')
    expect(screen.queryByTestId('sv-ust-vorschau')).not.toBeInTheDocument()
    expect(screen.queryByTestId('sv-bestaetigung')).not.toBeInTheDocument()
    const anlegen = screen.getByRole('button', { name: 'Saldovortrag anlegen' })
    await waitFor(() => expect(anlegen).toBeEnabled())
    await user.click(anlegen)

    await waitFor(() => expect(mAnlegen).toHaveBeenCalled())
    expect(Object.keys(mVorschau.mock.calls[0][0]).sort()).toEqual(['betrag_miete', 'betrag_nk', 'mietvertrag', 'stichtag', 'text'])
    expect(Object.keys(mAnlegen.mock.calls[0][0]).sort()).toEqual(['betrag_miete', 'betrag_nk', 'mietvertrag', 'referenz', 'stichtag', 'text'])
    expect(mVertrag).not.toHaveBeenCalled()
  })

  it('steuerfreies Konto: kein Label mit USt, auch wenn der Vortrag ust-Felder trüge', async () => {
    mListe.mockResolvedValue({ abstimmung: ABST_LEER, saldovortraege: [vortragUst({ vortrag_ust_behandlung: '', ust_satz: '0.00' })] })
    mitQuery(<SaldovortragBox konto={konto()} />)
    const box = await screen.findByTestId('sv-aktiv')
    expect(box).toHaveTextContent('Saldovortrag (Altbestand)')
    expect(box).not.toHaveTextContent('USt')
    expect(screen.queryByTestId('sv-box-ust')).not.toBeInTheDocument()
  })
})

// ---------------------------------------------------------------------------

describe('Saldovortrag UST — Schalter (ust_vortrag_aktiv)', () => {
  it('Schalter aus: Schaltfläche da, Dialog zeigt grauen Hinweis, keine Felder, Vorschau/Anlegen gesperrt', async () => {
    const user = userEvent.setup()
    mListe.mockResolvedValue({ abstimmung: ABST_LEER, saldovortraege: [], ust_vortrag_aktiv: false })
    auszug(KONTO_UST())
    await user.click(await screen.findByRole('button', { name: 'Saldovortrag' }))
    expect(screen.getByTestId('sv-ust-gesperrt')).toHaveTextContent(SALDOVORTRAG_UST_NICHT_FREIGEGEBEN)
    expect(SALDOVORTRAG_UST_NICHT_FREIGEGEBEN).toBe(
      'Saldovortrag für steuerpflichtige Verträge ist noch nicht freigegeben (Steuerberater-Abstimmung).')
    expect(screen.queryByLabelText(/Stichtag/)).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Vorschau' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Saldovortrag anlegen' })).toBeDisabled()
    expect(mVorschau).not.toHaveBeenCalled()
  })

  it('Antwort ohne ust_vortrag_aktiv gilt als aus', async () => {
    const user = userEvent.setup()
    auszug(KONTO_UST())
    await user.click(await screen.findByRole('button', { name: 'Saldovortrag' }))
    expect(screen.getByTestId('sv-ust-gesperrt')).toBeInTheDocument()
  })

  it('Schalter an: Dialog mit Feldern, Satz mit Vertragssatz vorbelegt, kein Hinweis', async () => {
    const user = userEvent.setup()
    mListe.mockResolvedValue({ abstimmung: ABST_LEER, saldovortraege: [], ust_vortrag_aktiv: true })
    auszug(KONTO_UST())
    await user.click(await screen.findByRole('button', { name: 'Saldovortrag' }))
    expect(screen.queryByTestId('sv-ust-gesperrt')).not.toBeInTheDocument()
    expect(mVertrag).toHaveBeenCalledWith('mv1')
    await waitFor(() => expect(screen.getByLabelText(/^USt-Satz/)).toHaveValue('19'))
    expect(screen.getByLabelText(/^Miete/)).toHaveAccessibleName(/brutto \(inkl\. USt\)/)
    expect(screen.getByLabelText(/^Nebenkosten-Vorauszahlung/)).toHaveAccessibleName(/brutto \(inkl\. USt\)/)
    expect(screen.getByTestId('sv-ust-abweichend')).toBeInTheDocument()
  })

  it('Backend-400 „nicht freigegeben“ der Vorschau wird unverändert angezeigt', async () => {
    const user = userEvent.setup()
    mVorschau.mockRejectedValue(fehler400(SALDOVORTRAG_UST_NICHT_FREIGEGEBEN))
    mitQuery(<SaldovortragDialog konto={KONTO_UST()} onClose={() => {}} ustVortragAktiv />)
    await fuelle(user)
    await user.click(screen.getByRole('button', { name: 'Vorschau' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(SALDOVORTRAG_UST_NICHT_FREIGEGEBEN)
    expect(screen.getByRole('button', { name: 'Saldovortrag anlegen' })).toBeDisabled()
  })
})

// ---------------------------------------------------------------------------

describe('Saldovortrag UST — Vorschau, Pflichtbestätigung, Anlage', () => {
  it('Vorschau: Tabelle Brutto/Netto/USt, Satz, Summen, Warnungen, Methodenhinweis, Checkbox mit Backend-Text', async () => {
    const user = userEvent.setup()
    mVorschau.mockResolvedValue(VORSCHAU_UST)
    mitQuery(<SaldovortragDialog konto={KONTO_UST()} onClose={() => {}} ustVortragAktiv />)
    await waitFor(() => expect(screen.getByLabelText(/^USt-Satz/)).toHaveValue('19'))
    await fuelle(user)
    await user.click(screen.getByRole('button', { name: 'Vorschau' }))

    expect(mVorschau).toHaveBeenCalledWith({
      mietvertrag: 'mv1', stichtag: '2027-01-01', betrag_miete: '2380.00', betrag_nk: '476.00', text: '', ust_satz: '19.00',
    })
    const v = await screen.findByTestId('sv-vorschau')
    expect(within(v).getByTestId('sv-ust-satz')).toHaveTextContent('19 %')
    const zeilen = within(v).getAllByTestId('sv-ust-zeile')
    expect(zeilen).toHaveLength(2)
    expect(zeilen[0]).toHaveTextContent('Miete')
    expect(zeilen[0]).toHaveTextContent('2.380,00')
    expect(zeilen[0]).toHaveTextContent('2.000,00')
    expect(zeilen[0]).toHaveTextContent('380,00')
    expect(zeilen[1]).toHaveTextContent('476,00')
    expect(zeilen[1]).toHaveTextContent('400,00')
    expect(zeilen[1]).toHaveTextContent('76,00')
    const summe = within(v).getByTestId('sv-ust-summe')
    expect(summe).toHaveTextContent('2.856,00')
    expect(summe).toHaveTextContent('2.400,00')
    expect(summe).toHaveTextContent('456,00')
    expect(within(v).getByTestId('sv-warnungen')).toHaveTextContent('weicht vom Satz des Vertrags (7 %) ab')
    expect(within(v).getByTestId('sv-hinweise')).toHaveTextContent(METHODENHINWEIS_IST)
    expect(within(v).getByTestId('sv-ohne-buchung')).toBeInTheDocument()
    expect(screen.getByTestId('sv-bestaetigung')).toHaveTextContent(BESTAETIGUNG_IST)
    expect(screen.getByRole('checkbox')).not.toBeChecked()
  })

  it('Soll (bereits versteuert): Buchungszeilen und Methodenhinweis des Backends werden übernommen', async () => {
    const user = userEvent.setup()
    const hinweis = 'Soll-Methode: je Position eine Buchung Personenkonto an 90080 (BA 99) über den Bruttobetrag.'
    mVorschau.mockResolvedValue({
      ...VORSCHAU_UST, buchungsmethode: 'soll', variante: 'soll', vortrag_ust_behandlung: 'bereits_versteuert',
      bestaetigung_behandlung_erwartet: 'bereits_versteuert', hinweise: [hinweis],
      bestaetigung_text: 'Ich bestätige: Die Umsatzsteuer auf diesen Altbestand wurde bereits angemeldet (Soll-Versteuerung); es wird keine Umsatzsteuer gebucht.',
      buchungszeilen: [{
        soll: 'Personenkonto', haben: '90080', betrag: '2380.00', buchungsart: '99', steuer_kz: '',
        buchungsdatum: '2027-01-01', text: 'Saldovortrag — Miete (inkl. 19 % USt 380,00)',
      }],
    })
    mAnlegen.mockResolvedValue(vortragUst({ vortrag_ust_behandlung: 'bereits_versteuert' }))
    mitQuery(<SaldovortragDialog konto={KONTO_UST()} onClose={() => {}} ustVortragAktiv />)
    await fuelle(user)
    await user.click(screen.getByRole('button', { name: 'Vorschau' }))
    const v = await screen.findByTestId('sv-vorschau')
    expect(v).toHaveTextContent('Soll-Versteuerung')
    expect(within(v).getByTestId('sv-buchungszeile')).toHaveTextContent('inkl. 19 % USt 380,00')
    expect(within(v).getByTestId('sv-hinweise')).toHaveTextContent(hinweis)
    expect(screen.getByTestId('sv-bestaetigung')).toHaveTextContent('bereits angemeldet (Soll-Versteuerung)')
    await user.click(screen.getByRole('checkbox'))
    await user.click(screen.getByRole('button', { name: 'Saldovortrag anlegen' }))
    await waitFor(() => expect(mAnlegen).toHaveBeenCalled())
    expect(mAnlegen.mock.calls[0][0]).toMatchObject({ bestaetigung_ust: true, bestaetigung_behandlung: 'bereits_versteuert' })
  })

  it('Anlegen nur mit Vorschau UND Checkbox; sendet ust_satz, bestaetigung_ust und bestaetigung_behandlung (erwartet)', async () => {
    const user = userEvent.setup()
    const onClose = vi.fn()
    mVorschau.mockResolvedValue(VORSCHAU_UST)
    mAnlegen.mockResolvedValue(vortragUst())
    mitQuery(<SaldovortragDialog konto={KONTO_UST()} onClose={onClose} ustVortragAktiv />)
    await waitFor(() => expect(screen.getByLabelText(/^USt-Satz/)).toHaveValue('19'))
    const anlegen = screen.getByRole('button', { name: 'Saldovortrag anlegen' })
    expect(anlegen).toBeDisabled()
    await fuelle(user)
    await user.type(screen.getByLabelText(/^Referenz/), 'Altsystem 77')
    await user.click(screen.getByRole('button', { name: 'Vorschau' }))
    await screen.findByTestId('sv-vorschau')
    expect(anlegen).toBeDisabled()                       // Vorschau da, Checkbox fehlt
    await user.click(screen.getByRole('checkbox'))
    await waitFor(() => expect(anlegen).toBeEnabled())
    await user.click(anlegen)

    await waitFor(() => expect(onClose).toHaveBeenCalled())
    expect(mAnlegen).toHaveBeenCalledTimes(1)
    expect(mAnlegen).toHaveBeenCalledWith({
      mietvertrag: 'mv1', stichtag: '2027-01-01', betrag_miete: '2380.00', betrag_nk: '476.00', text: '', ust_satz: '19.00',
      referenz: 'Altsystem 77', bestaetigung_ust: true, bestaetigung_behandlung: 'bei_zahlung',
    })
  })

  it('Fallback: ohne bestaetigung_behandlung_erwartet wird vortrag_ust_behandlung gesendet', async () => {
    const user = userEvent.setup()
    const { bestaetigung_behandlung_erwartet: _weg, ...ohneErwartet } = VORSCHAU_UST
    void _weg
    mVorschau.mockResolvedValue(ohneErwartet)
    mAnlegen.mockResolvedValue(vortragUst())
    mitQuery(<SaldovortragDialog konto={KONTO_UST()} onClose={() => {}} ustVortragAktiv />)
    await fuelle(user)
    await user.click(screen.getByRole('button', { name: 'Vorschau' }))
    await user.click(await screen.findByRole('checkbox'))
    await user.click(screen.getByRole('button', { name: 'Saldovortrag anlegen' }))
    await waitFor(() => expect(mAnlegen).toHaveBeenCalled())
    expect(mAnlegen.mock.calls[0][0]).toMatchObject({ bestaetigung_behandlung: 'bei_zahlung', bestaetigung_ust: true })
  })

  it('abweichender Satz und USt je Position: Dezimal-Strings; leere Positionen werden nicht gesendet', async () => {
    const user = userEvent.setup()
    mVorschau.mockResolvedValue(VORSCHAU_UST)
    mAnlegen.mockResolvedValue(vortragUst())
    mitQuery(<SaldovortragDialog konto={KONTO_UST()} onClose={() => {}} ustVortragAktiv />)
    await waitFor(() => expect(screen.getByLabelText(/^USt-Satz/)).toHaveValue('19'))
    await fuelle(user)
    await user.clear(screen.getByLabelText(/^USt-Satz/))
    await user.type(screen.getByLabelText(/^USt-Satz/), '7,5')
    await user.type(screen.getByLabelText(/^USt Miete/), '380,10')
    await user.click(screen.getByRole('button', { name: 'Vorschau' }))
    await screen.findByTestId('sv-vorschau')
    expect(mVorschau).toHaveBeenCalledWith({
      mietvertrag: 'mv1', stichtag: '2027-01-01', betrag_miete: '2380.00', betrag_nk: '476.00', text: '',
      ust_satz: '7.50', ust_miete: '380.10',
    })
    expect(Object.keys(mVorschau.mock.calls[0][0])).not.toContain('ust_nk')
    await user.click(screen.getByRole('checkbox'))
    await user.click(screen.getByRole('button', { name: 'Saldovortrag anlegen' }))
    await waitFor(() => expect(mAnlegen).toHaveBeenCalled())
    expect(mAnlegen.mock.calls[0][0]).toMatchObject({ ust_satz: '7.50', ust_miete: '380.10' })
    expect(Object.keys(mAnlegen.mock.calls[0][0])).not.toContain('ust_nk')
  })

  it('ungültiger Satz oder ungültige USt sperrt die Vorschau mit Hinweis', async () => {
    const user = userEvent.setup()
    mitQuery(<SaldovortragDialog konto={KONTO_UST()} onClose={() => {}} ustVortragAktiv />)
    await fuelle(user)
    const btn = screen.getByRole('button', { name: 'Vorschau' })
    await waitFor(() => expect(btn).toBeEnabled())
    await user.clear(screen.getByLabelText(/^USt-Satz/))
    await user.type(screen.getByLabelText(/^USt-Satz/), '0')
    expect(btn).toBeDisabled()
    expect(screen.getByTestId('sv-eingabefehler')).toHaveTextContent('USt-Satz')
    await user.clear(screen.getByLabelText(/^USt-Satz/))
    await user.type(screen.getByLabelText(/^USt-Satz/), '19')
    await user.type(screen.getByLabelText(/^USt Nebenkosten-Vorauszahlung/), 'abc')
    expect(btn).toBeDisabled()
    expect(screen.getByTestId('sv-eingabefehler')).toHaveTextContent('USt Nebenkosten-Vorauszahlung')
  })

  it('Änderung eines Feldes verwirft Vorschau und setzt die Checkbox zurück', async () => {
    const user = userEvent.setup()
    mVorschau.mockResolvedValue(VORSCHAU_UST)
    mitQuery(<SaldovortragDialog konto={KONTO_UST()} onClose={() => {}} ustVortragAktiv />)
    await fuelle(user)
    await user.click(screen.getByRole('button', { name: 'Vorschau' }))
    await user.click(await screen.findByRole('checkbox'))
    const anlegen = screen.getByRole('button', { name: 'Saldovortrag anlegen' })
    await waitFor(() => expect(anlegen).toBeEnabled())

    await user.clear(screen.getByLabelText(/^Miete/))                 // Änderung -> Vorschau und Haken weg
    await user.type(screen.getByLabelText(/^Miete/), '2.380,50')
    expect(anlegen).toBeDisabled()
    expect(screen.queryByTestId('sv-bestaetigung')).not.toBeInTheDocument()
    expect(screen.getByTestId('sv-vorschau-veraltet')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Vorschau' }))
    expect(await screen.findByRole('checkbox')).not.toBeChecked()    // neue Vorschau: Haken nicht übernommen
    expect(anlegen).toBeDisabled()
  })

  it('Änderung des Satzes oder der USt-Angabe setzt ebenfalls zurück', async () => {
    const user = userEvent.setup()
    mVorschau.mockResolvedValue(VORSCHAU_UST)
    mitQuery(<SaldovortragDialog konto={KONTO_UST()} onClose={() => {}} ustVortragAktiv />)
    await waitFor(() => expect(screen.getByLabelText(/^USt-Satz/)).toHaveValue('19'))
    await fuelle(user)
    await user.click(screen.getByRole('button', { name: 'Vorschau' }))
    await user.click(await screen.findByRole('checkbox'))
    await user.type(screen.getByLabelText(/^USt Miete/), '380')
    expect(screen.queryByTestId('sv-vorschau')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Saldovortrag anlegen' })).toBeDisabled()
  })

  it('Backend-400 der Vorschau (z. B. Toleranz) und der Anlage sind lesbar; Dialog bleibt offen', async () => {
    const user = userEvent.setup()
    const onClose = vi.fn()
    mVorschau.mockRejectedValueOnce(fehler400('ust_miete: Die angegebene USt (380.50) weicht um 0.50 vom Rechenwert (380.00) ab; zulässig sind höchstens 0.10 €.'))
    mitQuery(<SaldovortragDialog konto={KONTO_UST()} onClose={onClose} ustVortragAktiv />)
    await fuelle(user)
    await user.click(screen.getByRole('button', { name: 'Vorschau' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('zulässig sind höchstens 0.10 €')

    mVorschau.mockResolvedValue(VORSCHAU_UST)
    mAnlegen.mockRejectedValue(fehler400('Die Bestätigung passt nicht zur Steuerbehandlung dieses Vortrags.'))
    await user.click(screen.getByRole('button', { name: 'Vorschau' }))
    await user.click(await screen.findByRole('checkbox'))
    await user.click(screen.getByRole('button', { name: 'Saldovortrag anlegen' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Die Bestätigung passt nicht zur Steuerbehandlung')
    expect(onClose).not.toHaveBeenCalled()
  })
})

// ---------------------------------------------------------------------------

describe('Saldovortrag UST — Anzeige (Label „inkl. x % USt“)', () => {
  it('aktiver Vortrag am Mieterkonto: Label mit Satz, Netto/USt, Behandlung, Bestätigungsdatum', async () => {
    mListe.mockResolvedValue({ abstimmung: ABST_LEER, saldovortraege: [vortragUst()] })
    mitQuery(<SaldovortragBox konto={KONTO_UST()} />)
    const box = await screen.findByTestId('sv-aktiv')
    expect(box).toHaveTextContent('Saldovortrag (inkl. 19 % USt)')
    const ust = within(box).getByTestId('sv-box-ust')
    expect(ust).toHaveTextContent('2.400,00')
    expect(ust).toHaveTextContent('456,00')
    expect(ust).toHaveTextContent('USt entsteht erst bei Zahlung')
    expect(ust).toHaveTextContent('05.01.2027')
  })

  it('Kontoauszug: Badge „Saldovortrag (inkl. 19 % USt)“ nur bei steuerpflichtigem Vortrag', async () => {
    mListe.mockResolvedValue({ abstimmung: ABST_LEER, saldovortraege: [vortragUst()], ust_vortrag_aktiv: true })
    mAuszug.mockResolvedValue({
      saldo_gesamt: 0,
      positionen: [{
        id: 'ss1', typ: 'sollstellung', sollstellungs_typ: 'saldovortrag', opos_nr: 'OPOS-M-0042', bu_nr: 'OPOS-M-0042',
        buchungsdatum: '2027-01-01', buchungstext: 'Saldovortrag', soll: 2856, haben: null, hat_detail: false, status: 'offen',
        ist_betrag: 0, storniert: false, storniert_am: null, storniert_grund: null, saldo: 2856,
      }],
    } as never)
    auszug(KONTO_UST())
    expect(await screen.findByTestId('saldovortrag-badge')).toHaveTextContent('Saldovortrag (inkl. 19 % USt)')
  })

  it('Kontoauszug steuerfreier Vortrag: Badge bleibt „Saldovortrag“', async () => {
    mListe.mockResolvedValue({
      abstimmung: ABST_LEER, saldovortraege: [vortragUst({ vortrag_ust_behandlung: '', ust_satz: '0.00' })],
    })
    mAuszug.mockResolvedValue({
      saldo_gesamt: 0,
      positionen: [{
        id: 'ss1', typ: 'sollstellung', sollstellungs_typ: 'saldovortrag', opos_nr: 'OPOS-M-0042', bu_nr: 'OPOS-M-0042',
        buchungsdatum: '2027-01-01', buchungstext: 'Saldovortrag', soll: 1428, haben: null, hat_detail: false, status: 'offen',
        ist_betrag: 0, storniert: false, storniert_am: null, storniert_grund: null, saldo: 1428,
      }],
    } as never)
    auszug(konto())
    expect((await screen.findByTestId('saldovortrag-badge')).textContent).toBe('Saldovortrag')
  })

  it('OP-Liste: Badge „Saldovortrag (inkl. 19 % USt)“ über die Vorträge des Objekts', async () => {
    useObjektStore.setState({ selectedId: 'o1', selectedName: 'Haus', selectedNummer: 'H1', selectedTyp: 'ZH' })
    mOp.mockResolvedValue({
      objekt_id: 'o1', stichtag: '2027-02-10', nur_ueberfaellig: false,
      posten: [{
        opos_nr: 'OPOS-M-0042', sollstellung_id: 'ss1', typ: 'saldovortrag', mietvertrag_id: 'mv1', vertragsnummer: 'MV-1',
        mieter_name: 'Max Mieter', einheit_nr: '1', personenkonto_id: 'pk1', periode: '2027-01-01', faellig_am: '2027-01-01',
        summe_brutto: '2856.00', ist_betrag: '0.00', rest: '2856.00', tage_ueberfaellig: 40, buchungsmethode: 'ist',
      }],
      summen_je_mieter: [],
      summe_gesamt: { anzahl: 1, summe_brutto: '2856.00', ist_betrag: '0.00', rest: '2856.00', rest_ueberfaellig: '2856.00' },
    } as never)
    vi.mocked(mietZahlungApi.guthabenUebersicht).mockResolvedValue({
      objekt_id: 'o1', stichtag: '2027-02-10', summe_guthaben: '0.00', guthaben: [],
    } as never)
    mListe.mockResolvedValue({ abstimmung: ABST_LEER, saldovortraege: [vortragUst()] })
    mitQuery(<MieterOffenePosten />)
    expect(await screen.findByTestId('saldovortrag-badge')).toHaveTextContent('Saldovortrag (inkl. 19 % USt)')
    await waitFor(() => expect(mListe).toHaveBeenCalledWith({ objekt: 'o1' }))
  })
})

// ---------------------------------------------------------------------------

describe('Saldovortrag UST — Abstimmungsbox', () => {
  const MIT_UST: MietSaldovortragAbstimmung = {
    anzahl: 2, summe_miete: '3000.00', summe_nk: '500.00', summe_gesamt: '3500.00',
    summe_buchungen_90080: null, abweichung: null,
    summe_netto: '2941.18', summe_ust: '558.82',
    ust_je_satz: [
      { ust_satz: '7.00', netto: '467.29', ust: '32.71', brutto: '500.00' },
      { ust_satz: '19.00', netto: '2000.00', ust: '380.00', brutto: '2380.00' },
    ],
    ust_offen_ist: '312.50', summe_ust_bereits_versteuert: '146.32',
  }

  it('zeigt „USt je Satz“, „USt entsteht noch bei Zahlung“ und „USt bereits versteuert“', async () => {
    mListe.mockResolvedValue({ abstimmung: MIT_UST, saldovortraege: [] })
    mitQuery(<SaldovortragAbstimmungBox objektId="o1" />)
    await screen.findByTestId('sv-abstimmung')
    const zeilen = screen.getAllByTestId('sv-abst-ust-satz')
    expect(zeilen).toHaveLength(2)
    expect(zeilen[0]).toHaveTextContent('7 %')
    expect(zeilen[0]).toHaveTextContent('32,71')
    expect(zeilen[1]).toHaveTextContent('19 %')
    expect(zeilen[1]).toHaveTextContent('380,00')
    expect(zeilen[1]).toHaveTextContent('2.000,00')
    expect(screen.getByText('USt entsteht noch bei Zahlung')).toBeInTheDocument()
    expect(screen.getByTestId('sv-abst-ust-offen')).toHaveTextContent('312,50')
    expect(screen.getByText('USt bereits versteuert')).toBeInTheDocument()
    expect(screen.getByTestId('sv-abst-ust-versteuert')).toHaveTextContent('146,32')
  })

  it('ohne USt-Angaben oder mit 0: keine der neuen Zeilen (steuerfrei unverändert)', async () => {
    mListe.mockResolvedValue({
      abstimmung: {
        ...MIT_UST, ust_je_satz: [], ust_offen_ist: '0.00', summe_ust_bereits_versteuert: '0.00',
      },
      saldovortraege: [],
    })
    mitQuery(<SaldovortragAbstimmungBox objektId="o1" />)
    await screen.findByTestId('sv-abstimmung')
    expect(screen.queryByTestId('sv-abst-ust-satz')).not.toBeInTheDocument()
    expect(screen.queryByText('USt entsteht noch bei Zahlung')).not.toBeInTheDocument()
    expect(screen.queryByText('USt bereits versteuert')).not.toBeInTheDocument()
  })
})
