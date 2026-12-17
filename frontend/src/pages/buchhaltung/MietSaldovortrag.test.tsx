import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { KontoauszugView } from './Debitoren'
import {
  SaldovortragAbstimmungBox, SaldovortragBox, SaldovortragDialog,
} from './MietSaldovortrag'
import {
  SALDOVORTRAG_FESTHINWEIS, SALDOVORTRAG_OHNE_BUCHUNG_HINWEIS, SALDOVORTRAG_STORNO_ZUORDNUNG_HINWEIS,
  SALDOVORTRAG_VORAUSSETZUNG,
} from './saldovortragMieter'
import { buchhaltungApi } from '../../api/buchhaltung'
import { mietSaldovortragApi } from '../../api/mietSaldovortrag'
import type { MietSaldovortragAbstimmung, MietSaldovortragVorschau } from '../../api/mietSaldovortrag'
import { mietSollstellungApi } from '../../api/mietSollstellung'
import type { MietSollstellung } from '../../api/mietSollstellung'
import type { PersonenkontoSaldo } from '../../types'

vi.mock('../../api/buchhaltung', () => ({
  buchhaltungApi: { kontoauszug: vi.fn(), personenkontenMitSaldo: vi.fn(), verfuegbareForderungsarten: vi.fn() },
}))
vi.mock('../../api/personen', () => ({ personenApi: {} }))
vi.mock('../../api/mietZahlung', () => ({ mietZahlungApi: {} }))
vi.mock('../../api/mietMahnwesen', () => ({
  mietMahnwesenApi: { mahnungen: vi.fn().mockResolvedValue([]), mahnsperren: vi.fn().mockResolvedValue([]) },
}))
vi.mock('../../api/mietSollstellung', () => ({
  mietSollstellungApi: { sollstellungStornieren: vi.fn(), sollstellungen: vi.fn().mockResolvedValue([]) },
}))
vi.mock('../../api/mietSaldovortrag', () => ({
  mietSaldovortragApi: { liste: vi.fn(), vorschau: vi.fn(), anlegen: vi.fn() },
}))

const mListe = vi.mocked(mietSaldovortragApi.liste)
const mVorschau = vi.mocked(mietSaldovortragApi.vorschau)
const mAnlegen = vi.mocked(mietSaldovortragApi.anlegen)
const mStorno = vi.mocked(mietSollstellungApi.sollstellungStornieren)
const mAuszug = vi.mocked(buchhaltungApi.kontoauszug)

const ABST_LEER: MietSaldovortragAbstimmung = {
  anzahl: 0, summe_miete: '0.00', summe_nk: '0.00', summe_gesamt: '0.00', summe_buchungen_90080: null, abweichung: null,
}

function konto(extra: Partial<PersonenkontoSaldo> = {}): PersonenkontoSaldo {
  return {
    id: 'pk1', vertrag_id: null, debitor_typ: 'mieter', mietvertrag_id: 'mv1', umsatzsteuer_option: false,
    kontonummer: '5000', eigentuemer_id: 'p1', eigentuemer_name: 'Max Mieter', eigentuemer_ibans: [],
    einheit_nr: '1', status: 'aktiv', saldo_offen: 0, sepa_mandat: null, ...extra,
  }
}

function vortrag(extra: Partial<MietSollstellung> = {}): MietSollstellung {
  return {
    id: 'ss1', opos_nr: 'OPOS-M-0042', typ: 'saldovortrag', periode: '2027-01-01', status: 'offen',
    storniert_am: null, ist_betrag: '0.00', summe_brutto: '1678.00', vortrag_referenz: 'Altsystem Beleg 77',
    positionen: [
      { id: 'p1', ba_nr: '015', brutto: '1428.00' }, { id: 'p2', ba_nr: '016', brutto: '250.00' },
    ],
    ...extra,
  } as unknown as MietSollstellung
}

function antwort(liste: MietSollstellung[], abstimmung: MietSaldovortragAbstimmung = ABST_LEER) {
  return { abstimmung, saldovortraege: liste }
}

const VORSCHAU_SOLL: MietSaldovortragVorschau = {
  mietvertrag_id: 'mv1', vertragsnummer: 'MV-1', objekt_id: 'o1', stichtag: '2027-01-01',
  buchungsmethode: 'soll', variante: 'soll', betrag_miete: '1428.50', betrag_nk: '0.00', summe: '1428.50',
  positionen: [{ ba_nr: '015', bezeichnung: 'Miete', betrag: '1428.50', erloeskonto_nr: '90080' }],
  buchungszeilen: [{
    soll: 'Personenkonto', haben: '90080', betrag: '1428.50', buchungsart: '99', steuer_kz: '',
    buchungsdatum: '2027-01-01', text: 'Saldovortrag zum 01.01.2027 MV-1 — Miete',
  }],
  saldo_nach_vortrag: '-1428.50', hinweise: [],
}
const VORSCHAU_IST: MietSaldovortragVorschau = {
  ...VORSCHAU_SOLL, buchungsmethode: 'ist', variante: 'ist', buchungszeilen: [],
  positionen: [{ ba_nr: '015', bezeichnung: 'Miete', betrag: '1428.50', erloeskonto_nr: '41500' }],
}

function fehler400(error: string) {
  return { response: { status: 400, data: { error } }, message: 'Request failed with status code 400' }
}

function mitQuery(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>)
}

beforeEach(() => {
  vi.clearAllMocks()
  mListe.mockResolvedValue(antwort([]))
  mAuszug.mockResolvedValue({ saldo_gesamt: 0, positionen: [] } as never)
})

function auszug(k: PersonenkontoSaldo) {
  return mitQuery(
    <KontoauszugView konto={k} objektId="o1" wjId="" wjSelector={null} onBack={() => {}} onBuchungClick={() => {}} />,
  )
}

// ---------------------------------------------------------------------------

describe('Saldovortrag — Sichtbarkeit der Schaltfläche im Mieterkonto', () => {
  it('steuerfreier Vertrag ohne aktiven Vortrag: Schaltfläche sichtbar, öffnet den Dialog', async () => {
    const user = userEvent.setup()
    auszug(konto())
    const btn = await screen.findByRole('button', { name: 'Saldovortrag' })
    expect(mListe).toHaveBeenCalledWith({ mietvertrag: 'mv1' })
    await user.click(btn)
    expect(screen.getByRole('dialog', { name: 'Saldovortrag (Altbestand) übernehmen' })).toBeInTheDocument()
  })

  // Seit 4f-5b bewusst geändert: steuerpflichtige Verträge bekommen die Schaltfläche; ob angelegt werden darf,
  // entscheidet der Schalter `ust_vortrag_aktiv` im Dialog (siehe MietSaldovortrag.ust.test.tsx).
  it('steuerpflichtiger Vertrag (USt-Option), Schalter aus: Schaltfläche öffnet Dialog mit grauem Hinweis', async () => {
    const user = userEvent.setup()
    auszug(konto({ umsatzsteuer_option: true }))
    await waitFor(() => expect(mListe).toHaveBeenCalled())
    await user.click(await screen.findByRole('button', { name: 'Saldovortrag' }))
    expect(screen.getByTestId('sv-ust-gesperrt')).toBeInTheDocument()
  })

  it('aktiver Saldovortrag vorhanden: keine Schaltfläche, dafür die Anzeige mit Stornieren', async () => {
    mListe.mockResolvedValue(antwort([vortrag()]))
    auszug(konto())
    const box = await screen.findByTestId('sv-aktiv')
    expect(screen.queryByRole('button', { name: 'Saldovortrag' })).not.toBeInTheDocument()
    expect(within(box).getByText('OPOS-M-0042')).toBeInTheDocument()
    expect(within(box).getByRole('button', { name: 'Stornieren' })).toBeEnabled()
  })

  it('nur stornierter Saldovortrag: Schaltfläche wieder sichtbar, keine Anzeige', async () => {
    mListe.mockResolvedValue(antwort([vortrag({ storniert_am: '2027-01-05T10:00:00Z', status: 'storniert' })]))
    auszug(konto())
    expect(await screen.findByRole('button', { name: 'Saldovortrag' })).toBeInTheDocument()
    expect(screen.queryByTestId('sv-aktiv')).not.toBeInTheDocument()
  })

  it('Eigentümerkonto: keine Schaltfläche, kein Abruf', async () => {
    auszug(konto({ debitor_typ: 'eigentuemer', vertrag_id: 'ev1', mietvertrag_id: null, umsatzsteuer_option: null }))
    await screen.findByText('Keine Buchungen vorhanden')
    expect(screen.queryByRole('button', { name: 'Saldovortrag' })).not.toBeInTheDocument()
    expect(mListe).not.toHaveBeenCalled()
  })
})

// ---------------------------------------------------------------------------

async function fuelleDialog(user: ReturnType<typeof userEvent.setup>, werte: { miete?: string; nk?: string; referenz?: string } = {}) {
  fireEvent.change(screen.getByLabelText(/Stichtag/), { target: { value: '2027-01-01' } })
  await user.type(screen.getByLabelText(/^Miete/), werte.miete ?? '1.428,50')
  if (werte.nk) await user.type(screen.getByLabelText(/^Nebenkosten-Vorauszahlung/), werte.nk)
  if (werte.referenz) await user.type(screen.getByLabelText(/^Referenz/), werte.referenz)
}

describe('Saldovortrag — Anlage-Dialog', () => {
  it('zeigt die Festhinweise (nicht mahnbar/Zinsen/Lastschrift/Storno, Voraussetzung Altsystem)', () => {
    mitQuery(<SaldovortragDialog konto={konto()} onClose={() => {}} />)
    const box = screen.getByTestId('sv-festhinweise')
    expect(box).toHaveTextContent(SALDOVORTRAG_FESTHINWEIS)
    expect(box).toHaveTextContent(SALDOVORTRAG_VORAUSSETZUNG)
    expect(SALDOVORTRAG_FESTHINWEIS).toMatch(/nicht mahnbar/)
    expect(SALDOVORTRAG_FESTHINWEIS).toMatch(/keine Verzugszinsen/)
    expect(SALDOVORTRAG_FESTHINWEIS).toMatch(/nicht per Lastschrift eingezogen/)
    expect(SALDOVORTRAG_FESTHINWEIS).toMatch(/nur per Storno/)
    expect(SALDOVORTRAG_VORAUSSETZUNG).toMatch(/nicht schon als Erlös gebucht/)
  })

  it('Anlegen erst nach Vorschau; gesendete Bodys; schließt und lädt nach Erfolg neu', async () => {
    const user = userEvent.setup()
    const onClose = vi.fn()
    mVorschau.mockResolvedValue(VORSCHAU_SOLL)
    mAnlegen.mockResolvedValue(vortrag())
    mitQuery(<SaldovortragDialog konto={konto()} onClose={onClose} />)

    const anlegen = screen.getByRole('button', { name: 'Saldovortrag anlegen' })
    const vorschauBtn = screen.getByRole('button', { name: 'Vorschau' })
    expect(anlegen).toBeDisabled()
    expect(vorschauBtn).toBeDisabled()

    await fuelleDialog(user, { referenz: 'Altsystem Beleg 77' })
    await user.type(screen.getByLabelText(/^Text/), 'Altmiete')
    expect(anlegen).toBeDisabled()            // gefüllt, aber noch keine Vorschau
    await user.click(vorschauBtn)

    expect(mVorschau).toHaveBeenCalledWith({
      mietvertrag: 'mv1', stichtag: '2027-01-01', betrag_miete: '1428.50', betrag_nk: '0.00', text: 'Altmiete',
    })
    expect(await screen.findByTestId('sv-vorschau')).toBeInTheDocument()
    await waitFor(() => expect(anlegen).toBeEnabled())
    expect(mAnlegen).not.toHaveBeenCalled()

    await user.click(anlegen)
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    expect(mAnlegen).toHaveBeenCalledWith({
      mietvertrag: 'mv1', stichtag: '2027-01-01', betrag_miete: '1428.50', betrag_nk: '0.00',
      text: 'Altmiete', referenz: 'Altsystem Beleg 77',
    })
  })

  it('sendet die Nebenkosten-Vorauszahlung, wenn angegeben', async () => {
    const user = userEvent.setup()
    mVorschau.mockResolvedValue(VORSCHAU_SOLL)
    mitQuery(<SaldovortragDialog konto={konto()} onClose={() => {}} />)
    await fuelleDialog(user, { miete: '900', nk: '250,5' })
    await user.click(screen.getByRole('button', { name: 'Vorschau' }))
    expect(mVorschau).toHaveBeenCalledWith({
      mietvertrag: 'mv1', stichtag: '2027-01-01', betrag_miete: '900.00', betrag_nk: '250.50', text: '',
    })
  })

  it('Vorschau Soll: Variante, Buchungszeilen (Personenkonto an 90080) und Saldo danach', async () => {
    const user = userEvent.setup()
    mVorschau.mockResolvedValue(VORSCHAU_SOLL)
    mitQuery(<SaldovortragDialog konto={konto()} onClose={() => {}} />)
    await fuelleDialog(user)
    await user.click(screen.getByRole('button', { name: 'Vorschau' }))
    const v = await screen.findByTestId('sv-vorschau')
    expect(v).toHaveTextContent('Soll-Versteuerung')
    const zeile = within(v).getByTestId('sv-buchungszeile')
    expect(zeile).toHaveTextContent('Personenkonto')
    expect(zeile).toHaveTextContent('90080')
    expect(zeile).toHaveTextContent('Saldovortrag zum 01.01.2027 MV-1 — Miete')
    expect(within(v).getByTestId('sv-saldo-danach')).toHaveTextContent('-1.428,50')
    expect(within(v).queryByTestId('sv-ohne-buchung')).not.toBeInTheDocument()
  })

  it('Vorschau Ist: Hinweis "keine Buchung, Erlös erst bei Zahlung" statt Buchungszeilen', async () => {
    const user = userEvent.setup()
    mVorschau.mockResolvedValue(VORSCHAU_IST)
    mitQuery(<SaldovortragDialog konto={konto()} onClose={() => {}} />)
    await fuelleDialog(user)
    await user.click(screen.getByRole('button', { name: 'Vorschau' }))
    const v = await screen.findByTestId('sv-vorschau')
    expect(v).toHaveTextContent('Ist-Versteuerung')
    expect(within(v).getByTestId('sv-ohne-buchung')).toHaveTextContent(SALDOVORTRAG_OHNE_BUCHUNG_HINWEIS)
    expect(SALDOVORTRAG_OHNE_BUCHUNG_HINWEIS).toBe('Keine Buchung, Erlös erst bei Zahlung.')
    expect(within(v).queryByTestId('sv-buchungszeile')).not.toBeInTheDocument()
  })

  it('geänderte Eingabe verwirft die Vorschau (Anlegen wieder gesperrt); Referenz ändert nichts', async () => {
    const user = userEvent.setup()
    mVorschau.mockResolvedValue(VORSCHAU_SOLL)
    mitQuery(<SaldovortragDialog konto={konto()} onClose={() => {}} />)
    await fuelleDialog(user)
    await user.click(screen.getByRole('button', { name: 'Vorschau' }))
    const anlegen = screen.getByRole('button', { name: 'Saldovortrag anlegen' })
    await waitFor(() => expect(anlegen).toBeEnabled())

    await user.type(screen.getByLabelText(/^Referenz/), 'X1')
    expect(anlegen).toBeEnabled()

    await user.type(screen.getByLabelText(/^Miete/), '0')
    expect(anlegen).toBeDisabled()
    expect(screen.queryByTestId('sv-vorschau')).not.toBeInTheDocument()
    expect(screen.getByTestId('sv-vorschau-veraltet')).toBeInTheDocument()
  })

  it('Stichtag, der kein Monatserster ist, und Summe 0 sperren die Vorschau mit Hinweis', async () => {
    const user = userEvent.setup()
    mitQuery(<SaldovortragDialog konto={konto()} onClose={() => {}} />)
    fireEvent.change(screen.getByLabelText(/Stichtag/), { target: { value: '2027-01-15' } })
    await user.type(screen.getByLabelText(/^Miete/), '100')
    expect(screen.getByRole('button', { name: 'Vorschau' })).toBeDisabled()
    expect(screen.getByTestId('sv-eingabefehler')).toHaveTextContent('Der Stichtag muss ein Monatserster sein.')

    fireEvent.change(screen.getByLabelText(/Stichtag/), { target: { value: '2027-01-01' } })
    await user.clear(screen.getByLabelText(/^Miete/))
    await user.type(screen.getByLabelText(/^Miete/), '0')
    expect(screen.getByRole('button', { name: 'Vorschau' })).toBeDisabled()
    expect(screen.getByTestId('sv-eingabefehler')).toHaveTextContent('größer 0')
  })

  it('Backend-Fehler der Vorschau (z. B. steuerpflichtig) werden angezeigt, kein Anlegen möglich', async () => {
    const user = userEvent.setup()
    mVorschau.mockRejectedValue(fehler400('Steuerpflichtige Verträge: Saldovortrag folgt mit 4f-5.'))
    mitQuery(<SaldovortragDialog konto={konto()} onClose={() => {}} />)
    await fuelleDialog(user)
    await user.click(screen.getByRole('button', { name: 'Vorschau' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Steuerpflichtige Verträge: Saldovortrag folgt mit 4f-5.')
    expect(screen.getByRole('button', { name: 'Saldovortrag anlegen' })).toBeDisabled()
  })

  it('Backend-Fehler beim Anlegen werden angezeigt, Dialog bleibt offen', async () => {
    const user = userEvent.setup()
    const onClose = vi.fn()
    mVorschau.mockResolvedValue(VORSCHAU_SOLL)
    mAnlegen.mockRejectedValue(fehler400('Für diesen Vertrag existiert bereits ein Saldovortrag zum 01.01.2027 (OPOS-Nr. OPOS-M-0042). Zum Ändern zuerst stornieren und neu anlegen.'))
    mitQuery(<SaldovortragDialog konto={konto()} onClose={onClose} />)
    await fuelleDialog(user)
    await user.click(screen.getByRole('button', { name: 'Vorschau' }))
    const anlegen = screen.getByRole('button', { name: 'Saldovortrag anlegen' })
    await waitFor(() => expect(anlegen).toBeEnabled())
    await user.click(anlegen)
    expect(await screen.findByRole('alert')).toHaveTextContent('existiert bereits ein Saldovortrag')
    expect(onClose).not.toHaveBeenCalled()
  })
})

// ---------------------------------------------------------------------------

describe('Saldovortrag — Anzeige und Storno', () => {
  it('Anzeige: OPOS-Nr., Stichtag, Beträge, Referenz', async () => {
    mListe.mockResolvedValue(antwort([vortrag()]))
    mitQuery(<SaldovortragBox konto={konto()} />)
    const box = await screen.findByTestId('sv-aktiv')
    expect(box).toHaveTextContent('OPOS-M-0042')
    expect(box).toHaveTextContent('01.01.2027')
    expect(box).toHaveTextContent('1.428,00')
    expect(box).toHaveTextContent('250,00')
    expect(box).toHaveTextContent('1.678,00')
    expect(box).toHaveTextContent('Altsystem Beleg 77')
    expect(screen.queryByTestId('sv-box-zuordnung')).not.toBeInTheDocument()
  })

  it('Storno: Begründung ist Pflicht; sendet Sollstellungs-Storno mit Grund; lädt neu', async () => {
    const user = userEvent.setup()
    mListe.mockResolvedValue(antwort([vortrag()]))
    mStorno.mockResolvedValue(vortrag({ storniert_am: '2027-01-05T10:00:00Z' }))
    mitQuery(<SaldovortragBox konto={konto()} />)
    await user.click(await screen.findByRole('button', { name: 'Stornieren' }))
    const dlg = screen.getByRole('dialog', { name: 'Saldovortrag stornieren' })
    const ok = within(dlg).getByRole('button', { name: 'Saldovortrag stornieren' })
    expect(ok).toBeDisabled()
    await user.type(within(dlg).getByLabelText(/Begründung/), '   ')
    expect(ok).toBeDisabled()
    await user.type(within(dlg).getByLabelText(/Begründung/), 'Betrag falsch erfasst')
    expect(ok).toBeEnabled()
    const aufrufeVorher = mListe.mock.calls.length
    await user.click(ok)
    await waitFor(() => expect(mStorno).toHaveBeenCalledWith('ss1', 'Betrag falsch erfasst'))
    await waitFor(() => expect(mListe.mock.calls.length).toBeGreaterThan(aufrufeVorher))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })

  it('Storno-Fehler des Backends wird angezeigt', async () => {
    const user = userEvent.setup()
    mListe.mockResolvedValue(antwort([vortrag()]))
    mStorno.mockRejectedValue(fehler400('Der Saldovortrag ist nicht mehr stornierbar.'))
    mitQuery(<SaldovortragBox konto={konto()} />)
    await user.click(await screen.findByRole('button', { name: 'Stornieren' }))
    await user.type(screen.getByLabelText(/Begründung/), 'Test')
    await user.click(screen.getByRole('button', { name: 'Saldovortrag stornieren' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Der Saldovortrag ist nicht mehr stornierbar.')
  })

  it('Zahlung bereits zugeordnet: Stornieren gesperrt mit Hinweis "erst Zuordnung aufheben"', async () => {
    mListe.mockResolvedValue(antwort([vortrag({ ist_betrag: '500.00', status: 'teilbezahlt' })]))
    mitQuery(<SaldovortragBox konto={konto()} />)
    const btn = await screen.findByRole('button', { name: 'Stornieren' })
    expect(btn).toBeDisabled()
    expect(screen.getByTestId('sv-box-zuordnung')).toHaveTextContent(SALDOVORTRAG_STORNO_ZUORDNUNG_HINWEIS)
    expect(SALDOVORTRAG_STORNO_ZUORDNUNG_HINWEIS).toMatch(/Zuordnung .*aufheben/)
  })
})

// ---------------------------------------------------------------------------

describe('Saldovortrag — Abstimmungsbox je Objekt', () => {
  it('Soll-Objekt: Anzahl, Summen, 90080 und Abweichung 0', async () => {
    mListe.mockResolvedValue(antwort([], {
      anzahl: 3, summe_miete: '3000.00', summe_nk: '450.00', summe_gesamt: '3450.00',
      summe_buchungen_90080: '3450.00', abweichung: '0.00',
    }))
    mitQuery(<SaldovortragAbstimmungBox objektId="o1" />)
    expect(await screen.findByTestId('sv-abstimmung')).toBeInTheDocument()
    expect(mListe).toHaveBeenCalledWith({ objekt: 'o1' })
    expect(screen.getByTestId('sv-abst-anzahl')).toHaveTextContent('3')
    expect(screen.getByTestId('sv-abst-miete')).toHaveTextContent('3.000,00')
    expect(screen.getByTestId('sv-abst-nk')).toHaveTextContent('450,00')
    expect(screen.getByTestId('sv-abst-gesamt')).toHaveTextContent('3.450,00')
    expect(screen.getByTestId('sv-abst-90080')).toHaveTextContent('3.450,00')
    expect(screen.getByTestId('sv-abst-abweichung')).toHaveTextContent('0,00')
    expect(screen.queryByTestId('sv-abst-warnung')).not.toBeInTheDocument()
  })

  it('Abweichung ungleich 0 wird als Warnung hervorgehoben', async () => {
    mListe.mockResolvedValue(antwort([], {
      anzahl: 2, summe_miete: '2000.00', summe_nk: '0.00', summe_gesamt: '2000.00',
      summe_buchungen_90080: '1500.00', abweichung: '-500.00',
    }))
    mitQuery(<SaldovortragAbstimmungBox objektId="o1" />)
    expect(await screen.findByTestId('sv-abst-warnung')).toBeInTheDocument()
    expect(screen.getByTestId('sv-abst-abweichung')).toHaveTextContent('-500,00')
  })

  it('Ist-Objekt: kein 90080-Abgleich, Hinweis statt Abweichung', async () => {
    mListe.mockResolvedValue(antwort([], {
      anzahl: 1, summe_miete: '900.00', summe_nk: '0.00', summe_gesamt: '900.00',
      summe_buchungen_90080: null, abweichung: null,
    }))
    mitQuery(<SaldovortragAbstimmungBox objektId="o1" />)
    expect(await screen.findByTestId('sv-abst-ist')).toBeInTheDocument()
    expect(screen.queryByTestId('sv-abst-90080')).not.toBeInTheDocument()
    expect(screen.queryByTestId('sv-abst-abweichung')).not.toBeInTheDocument()
  })

  it('ohne aktive Saldovorträge erscheint keine Box', async () => {
    mitQuery(<SaldovortragAbstimmungBox objektId="o1" />)
    await waitFor(() => expect(mListe).toHaveBeenCalled())
    expect(screen.queryByTestId('sv-abstimmung')).not.toBeInTheDocument()
  })
})
