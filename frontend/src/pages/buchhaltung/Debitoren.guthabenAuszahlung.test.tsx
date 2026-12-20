import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { KontoauszugView } from './Debitoren'
import { buchhaltungApi } from '../../api/buchhaltung'
import { wirtschaftsjahreApi } from '../../api/wirtschaftsjahre'
import { mietGuthabenAuszahlungApi } from '../../api/mietGuthabenAuszahlung'
import type { PersonenkontoSaldo } from '../../types'
import {
  SCHALTER_AUS, SCHALTER_FREI, auszahlung, auszahlungsZeile, konto, umsatz, vorschau, zahlungsZeile,
} from './miet/guthabenAuszahlung.testdaten'

vi.mock('../../api/mietSaldovortrag', () => ({
  mietSaldovortragApi: {
    liste: vi.fn().mockResolvedValue({ abstimmung: { anzahl: 0, summe_miete: '0.00', summe_nk: '0.00', summe_gesamt: '0.00', summe_buchungen_90080: null, abweichung: null }, saldovortraege: [] }),
    vorschau: vi.fn(), anlegen: vi.fn(),
  },
}))
vi.mock('../../api/buchhaltung', () => ({
  buchhaltungApi: { personenkontenMitSaldo: vi.fn(), kontoauszug: vi.fn(), konten: vi.fn(), eBankingBuchungen: vi.fn() },
}))
vi.mock('../../api/personen', () => ({ personenApi: {} }))
vi.mock('../../api/wirtschaftsjahre', () => ({ wirtschaftsjahreApi: { list: vi.fn() } }))
vi.mock('../../api/mietSollstellung', () => ({ mietSollstellungApi: { sollstellungen: vi.fn().mockResolvedValue([]) } }))
vi.mock('../../api/mietMahnwesen', () => ({
  mietMahnwesenApi: { mahnungen: vi.fn().mockResolvedValue([]), mahnsperren: vi.fn().mockResolvedValue([]) },
}))
vi.mock('../../api/mietZahlung', () => ({ mietZahlungApi: {} }))
vi.mock('../../api/mietGuthabenAuszahlung', () => ({
  mietGuthabenAuszahlungApi: { abstimmung: vi.fn(), liste: vi.fn(), vorschau: vi.fn(), anlegen: vi.fn(), stornieren: vi.fn(), kandidaten: vi.fn() },
}))

const mAuszug = vi.mocked(buchhaltungApi.kontoauszug)
const api = vi.mocked(mietGuthabenAuszahlungApi)

const EIG = konto({ id: 'pk3', debitor_typ: 'eigentuemer', vertrag_id: 'ev1', mietvertrag_id: null, umsatzsteuer_option: null, kontonummer: '0001' })

function rendere(k: PersonenkontoSaldo = konto()) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <KontoauszugView konto={k} objektId="o1" wjId="" wjSelector={null} onBack={() => {}} onBuchungClick={() => {}} />
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.resetAllMocks()
  mAuszug.mockResolvedValue({ saldo_gesamt: 0, positionen: [] } as never)
  vi.mocked(wirtschaftsjahreApi.list).mockResolvedValue([{ id: 'wj1', jahr: 2026, status: 'offen' }] as never)
  vi.mocked(buchhaltungApi.konten).mockResolvedValue([{ id: 'b1', kontonummer: '18000', kontoname: 'Bank Giro', aktiv: true, kontoart: 'standard' }] as never)
  vi.mocked(buchhaltungApi.eBankingBuchungen).mockResolvedValue([umsatz()])
  api.abstimmung.mockResolvedValue({ objekt_id: 'o1', abstimmung: [] })
  api.liste.mockResolvedValue({ schalter: SCHALTER_FREI, auszahlungen: [auszahlung()] })
  api.vorschau.mockResolvedValue(vorschau())
  api.stornieren.mockResolvedValue({ ...auszahlung({ status: 'storniert' }), warnungen: [] })
})

describe('Mieterkonto: Zahlungszeilen mit Auszahlung', () => {
  it('Zahlungszeile zeigt „ausgezahlt“ und das verbleibende Guthaben; ohne Auszahlung kein Badge', async () => {
    mAuszug.mockResolvedValue({
      saldo_gesamt: 0,
      positionen: [
        zahlungsZeile({ guthaben: 30, betrag_ausgezahlt: 50 }),
        zahlungsZeile({ id: 'bu2', bu_nr: 'MZ-0002', zahlung_id: 'z2', guthaben: 10, betrag_ausgezahlt: 0 }),
      ],
    } as never)
    rendere()
    const z1 = (await screen.findByText('MZ-0001')).closest('tr') as HTMLElement
    expect(within(z1).getByTestId('ausgezahlt-badge')).toHaveTextContent('ausgezahlt 50,00')
    expect(within(z1).getByText(/Guthaben 30,00/)).toBeInTheDocument()
    const z2 = screen.getByText('MZ-0002').closest('tr') as HTMLElement
    expect(within(z2).queryByTestId('ausgezahlt-badge')).not.toBeInTheDocument()
  })

  it('Zahlung mit Auszahlung: Stornieren gesperrt mit Hinweis „erst die Guthaben-Auszahlung stornieren“', async () => {
    mAuszug.mockResolvedValue({ saldo_gesamt: 0, positionen: [zahlungsZeile({ betrag_ausgezahlt: 50, guthaben: 0 })] } as never)
    rendere()
    const zeile = (await screen.findByText('MZ-0001')).closest('tr') as HTMLElement
    const knopf = within(zeile).getByTestId('storno-gesperrt-auszahlung')
    expect(knopf).toBeDisabled()
    expect(knopf).toHaveAttribute('title', expect.stringMatching(/erst die Guthaben-Auszahlung stornieren/))
  })

  it('Auszahlungszeile (typ buchung): Soll-Betrag, Badge „Guthaben-Auszahlung“, Aktion „Auszahlung stornieren“', async () => {
    mAuszug.mockResolvedValue({ saldo_gesamt: 0, positionen: [zahlungsZeile({ guthaben: 0, betrag_ausgezahlt: 50 }), auszahlungsZeile()] } as never)
    rendere()
    const zeile = (await screen.findByText('MZ-2026-000009')).closest('tr') as HTMLElement
    expect(within(zeile).getByTestId('auszahlung-badge')).toHaveTextContent('Guthaben-Auszahlung')
    expect(zeile).toHaveTextContent(/50,00/)
    expect(within(zeile).getByRole('button', { name: 'Auszahlung stornieren' })).toBeInTheDocument()
  })

  it('stornierte Auszahlung: sichtbar, durchgestrichen, mit „storniert“-Badge, ohne Aktion', async () => {
    mAuszug.mockResolvedValue({
      saldo_gesamt: 50,
      positionen: [auszahlungsZeile({ storniert: true, status: 'storniert', storniert_am: '2026-12-12', storniert_grund: 'Fehlbuchung' })],
    } as never)
    rendere()
    const zeile = (await screen.findByText('MZ-2026-000009')).closest('tr') as HTMLElement
    expect(zeile.className).toContain('text-gray-400')
    expect(screen.getByText('MZ-2026-000009').className).toContain('line-through')
    expect(within(zeile).getByText(/storniert/)).toBeInTheDocument()
    expect(within(zeile).queryByRole('button')).not.toBeInTheDocument()
  })
})

describe('Mieterkonto: Knopf „Guthaben auszahlen“', () => {
  it('nur bei Guthaben > 0 und nur an Mieterkonten', async () => {
    mAuszug.mockResolvedValue({ saldo_gesamt: 0, positionen: [zahlungsZeile({ guthaben: 0, betrag_zugeordnet: 850 })] } as never)
    const r = rendere()
    await screen.findByText('MZ-0001')
    expect(screen.queryByRole('button', { name: 'Guthaben auszahlen' })).not.toBeInTheDocument()
    r.unmount()

    mAuszug.mockResolvedValue({ saldo_gesamt: 50, positionen: [zahlungsZeile()] } as never)
    const r2 = rendere()
    expect(await screen.findByRole('button', { name: 'Guthaben auszahlen' })).toBeInTheDocument()
    r2.unmount()

    rendere(EIG)
    await screen.findByText('MZ-0001')
    expect(screen.queryByRole('button', { name: 'Guthaben auszahlen' })).not.toBeInTheDocument()
  })

  it('öffnet den Dialog mit Konto und Guthaben; bei gesperrter Auszahlung nur Banner und deaktivierter Knopf', async () => {
    const user = userEvent.setup()
    api.liste.mockResolvedValue({ schalter: SCHALTER_AUS, auszahlungen: [] })
    api.vorschau.mockResolvedValue(vorschau({ schalter: SCHALTER_AUS }))
    mAuszug.mockResolvedValue({ saldo_gesamt: 50, positionen: [zahlungsZeile()] } as never)
    rendere()
    await user.click(await screen.findByRole('button', { name: 'Guthaben auszahlen' }))
    const dialog = await screen.findByRole('dialog', { name: 'Guthaben auszahlen' })
    expect(within(dialog).getByTestId('ga-kopf')).toHaveTextContent('5000')
    expect(within(dialog).getByTestId('ga-kopf')).toHaveTextContent('Guthaben 50,00')
    expect(await within(dialog).findByTestId('ga-sperre')).toHaveTextContent('nicht freigeschaltet')
    await user.click((await within(dialog).findAllByTestId('ga-ausgang'))[0])
    await user.click(within(dialog).getByRole('button', { name: 'Vorschau' }))
    await within(dialog).findByTestId('ga-vorschau')
    expect(within(dialog).getByRole('button', { name: 'Auszahlung buchen' })).toBeDisabled()
    expect(api.anlegen).not.toHaveBeenCalled()
  })

  it('bucht nach Vorschau und Bestätigung; Kontoauszug und Auszahlungen werden danach neu geladen', async () => {
    const user = userEvent.setup()
    api.anlegen.mockResolvedValue(auszahlung())
    mAuszug.mockResolvedValue({ saldo_gesamt: 50, positionen: [zahlungsZeile()] } as never)
    rendere()
    await user.click(await screen.findByRole('button', { name: 'Guthaben auszahlen' }))
    const dialog = await screen.findByRole('dialog', { name: 'Guthaben auszahlen' })
    await user.click((await within(dialog).findAllByTestId('ga-ausgang'))[0])
    await user.click(within(dialog).getByRole('button', { name: 'Vorschau' }))
    await user.click(within(await within(dialog).findByTestId('ga-bestaetigung')).getByRole('checkbox'))
    await user.click(within(dialog).getByRole('button', { name: 'Auszahlung buchen' }))
    await waitFor(() => expect(api.anlegen).toHaveBeenCalledWith(expect.objectContaining({ personenkonto: 'pk1', kontoumsatz: 'ku1', vorschau_hash: 'hash-1' })))
    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Guthaben auszahlen' })).not.toBeInTheDocument())
    await waitFor(() => expect(mAuszug.mock.calls.length).toBeGreaterThan(1))
  })
})

describe('Mieterkonto: Auszahlung stornieren', () => {
  it('öffnet den Storno-Dialog zur Auszahlung der Zeile und storniert mit Pflichtgrund', async () => {
    const user = userEvent.setup()
    mAuszug.mockResolvedValue({ saldo_gesamt: 0, positionen: [zahlungsZeile({ guthaben: 0, betrag_ausgezahlt: 50 }), auszahlungsZeile()] } as never)
    rendere()
    await user.click(await screen.findByRole('button', { name: 'Auszahlung stornieren' }))
    const dialog = await screen.findByRole('dialog', { name: 'Guthaben-Auszahlung stornieren' })
    expect(within(dialog).getByTestId('ga-storno-kopf')).toHaveTextContent('MZ-2026-000009')
    await user.type(within(dialog).getByLabelText(/Begründung/), 'Überweisung wurde nicht ausgeführt')
    await user.click(within(dialog).getByRole('button', { name: 'Stornieren' }))
    await waitFor(() => expect(api.stornieren).toHaveBeenCalledWith('a1', { grund: 'Überweisung wurde nicht ausgeführt' }))
    expect(api.liste).toHaveBeenCalledWith({ personenkonto: 'pk1' })
  })

  it('Sperre ohne Umgehung: bei nicht freigegebener Auszahlung Banner und deaktivierter Storno-Knopf', async () => {
    const user = userEvent.setup()
    api.liste.mockResolvedValue({ schalter: SCHALTER_AUS, auszahlungen: [auszahlung()] })
    mAuszug.mockResolvedValue({ saldo_gesamt: 0, positionen: [auszahlungsZeile()] } as never)
    rendere()
    await user.click(await screen.findByRole('button', { name: 'Auszahlung stornieren' }))
    const dialog = await screen.findByRole('dialog', { name: 'Guthaben-Auszahlung stornieren' })
    expect(within(dialog).getByTestId('ga-sperre')).toBeInTheDocument()
    await user.type(within(dialog).getByLabelText(/Begründung/), 'Überweisung wurde nicht ausgeführt')
    expect(within(dialog).getByRole('button', { name: 'Stornieren' })).toBeDisabled()
    expect(api.stornieren).not.toHaveBeenCalled()
  })
})

describe('Mieterkonto: Abstimmung A-GA1', () => {
  it('zeigt die Hinweise mit Differenz; nur Anzeige (keine Aktion)', async () => {
    api.abstimmung.mockResolvedValue({
      objekt_id: 'o1',
      abstimmung: [
        { kennung: 'A-GA1a', titel: 'Ausgezahlt je Zahlung gegen Auszahlungsteile', status: 'ok', text: 'Summe 50,00 gleich Teile 50,00.', betrag: '0.00' },
        { kennung: 'A-GA1b', titel: 'Hauptbuch BA 019 gegen aktive Auszahlungen', status: 'hinweis', text: 'Hauptbuch 40,00; Auszahlungen 50,00.', betrag: '-10.00' },
      ],
    })
    rendere()
    const box = await screen.findByTestId('ga-abstimmung')
    expect(api.abstimmung).toHaveBeenCalledWith('o1')
    const eintraege = within(box).getAllByTestId('ga-abstimmung-eintrag')
    expect(eintraege).toHaveLength(2)
    expect(eintraege[0]).toHaveAttribute('data-status', 'ok')
    expect(eintraege[1]).toHaveAttribute('data-status', 'hinweis')
    expect(eintraege[1]).toHaveTextContent('Differenz')
    expect(eintraege[1]).toHaveTextContent('10,00')
    expect(within(box).queryByRole('button')).not.toBeInTheDocument()
  })

  it('ohne Eintrag oder bei Eigentümerkonten keine Box', async () => {
    rendere()
    await waitFor(() => expect(api.abstimmung).toHaveBeenCalled())
    expect(screen.queryByTestId('ga-abstimmung')).not.toBeInTheDocument()
  })

  it('Eigentümerkonto: Abstimmung wird nicht einmal geladen', async () => {
    mAuszug.mockResolvedValue({ saldo_gesamt: 0, positionen: [] } as never)
    rendere(EIG)
    await screen.findByText('Keine Buchungen vorhanden')
    expect(api.abstimmung).not.toHaveBeenCalled()
  })
})
