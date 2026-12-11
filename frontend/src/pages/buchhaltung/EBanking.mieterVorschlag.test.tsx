import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, within, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { DetailSlideOver, EBanking } from './EBanking'
import { ampelFuer, vorgewaehltesMieterkonto } from './mieterVorschlag'
import { buchhaltungApi } from '../../api/buchhaltung'
import { useObjektStore } from '../../stores/objekt'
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
    eBankingBuchungen: vi.fn(),
    eBankingObjektUebersicht: vi.fn(),
    eBankingCamt054Liste: vi.fn(),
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

const DETAIL = {
  personenkonto_id: 'pk1', kontonummer: '5000', mietvertrag_id: 'mv1', mieter: 'Max Mieter',
  vertragsnummer: 'MV-12-0003', einheit_nr: '1', vertragsstatus: 'aktiv', vertragsstatus_anzeige: 'Aktiv',
  saldo: '-1190.00',
}

const VORSCHAU = {
  personenkonto_id: 'pk1', mietvertrag_id: 'mv1', betrag: '1500.00', guthaben: '310.00',
  hinweise: ['Guthaben auf einem Vertrag mit Umsatzsteuer-Option: Die USt entsteht erst bei der Verrechnung (J2).'],
  zeilen: [
    {
      sollstellung_id: 's1', opos_nr: 'OP-0001', typ: 'miete', periode: '2026-12-01', faellig_am: '2026-12-03',
      rest: '1190.00', vorgesehen: '1190.00', im_verwendungszweck_genannt: true,
    },
  ],
}

const ALT2 = {
  personenkonto_id: 'pk2', kontonummer: '5001', mietvertrag_id: 'mv2', mieter: 'Gerda Gewerbe',
  vertragsnummer: 'MV-12-0004', einheit_nr: '2', vertragsstatus: 'aktiv', vertragsstatus_anzeige: 'Aktiv',
  konfidenz: '0.50', signale: ['iban'],
}

const BASIS = {
  id: 'bb1', objekt: 'o1', betrag: '1500.00', buchungsdatum: '2026-12-05', auftraggeber_name: 'Max Mieter',
  auftraggeber_iban: '', verwendungszweck: 'Miete MV-12-0003', end_to_end_id: '', status: 'vorschlag',
  erkannt_gegenkonto: null, erkannt_gegenkonto_detail: null,
  erkannt_personenkonto: null, erkannt_personenkonto_detail: null, mieter_alternativen: [], mieter_tilgungsvorschau: null,
  erkennungs_quelle: 'keine', erkennungs_konfidenz: null,
  erkennungs_begruendung: '', verbucht_personenkonto_detail: null, notiz: '',
}

function umsatz(extra: Record<string, unknown>): BankBuchung {
  return { ...BASIS, ...extra } as unknown as BankBuchung
}

const EINDEUTIG = umsatz({
  erkennungs_quelle: 'miet_referenz', erkennungs_konfidenz: '0.95',
  erkennungs_begruendung: 'Vertragsnummer MV-12-0003 im Verwendungszweck',
  erkannt_personenkonto: 'pk1', erkannt_personenkonto_detail: DETAIL,
  mieter_alternativen: [], mieter_tilgungsvorschau: VORSCHAU,
})

const MEHRDEUTIG = umsatz({
  erkennungs_quelle: 'miet_mehrdeutig', erkennungs_konfidenz: '0.50',
  erkennungs_begruendung: 'Zwei Verträge derselben Person',
  erkannt_personenkonto: 'pk1', erkannt_personenkonto_detail: DETAIL,
  mieter_alternativen: [
    { ...ALT2, personenkonto_id: 'pk1', kontonummer: '5000', mieter: 'Max Mieter', vertragsnummer: 'MV-12-0003', einheit_nr: '1' },
    ALT2,
  ],
  mieter_tilgungsvorschau: VORSCHAU,
})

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
  api.konten.mockResolvedValue([
    { id: 'k13650', kontonummer: '13650', kontoname: 'Lastschrift-Clearing', kontoart: 'bestand', aktiv: true },
  ] as never)
  api.hausgeldSollstellungen.mockResolvedValue([])
  api.eBankingKreditorOPs.mockResolvedValue([])
  api.personenkontenMitSaldo.mockResolvedValue([
    pk({}),
    pk({ id: 'pk2', kontonummer: '5001', eigentuemer_name: 'Gerda Gewerbe', einheit_nr: '2' }),
  ])
})

function mieterTabelle() {
  return screen.findByRole('table', { name: 'Mieterkonten' })
}

describe('E-Banking — Mieter-Vorschlag (Stufe 4b-3)', () => {
  it('eindeutiger Vorschlag: Box mit Mieter, Vertragsnummer, Einheit, Status, Saldo (Rückstand rot), Ampel grün', async () => {
    rendere(EINDEUTIG)
    const box = await screen.findByTestId('mieter-vorschlag')
    expect(within(box).getByText('Max Mieter (PK 5000)')).toBeInTheDocument()
    expect(within(box).getByText('MV-12-0003')).toBeInTheDocument()
    expect(within(box).getByText('Aktiv')).toBeInTheDocument()
    const saldo = within(box).getByTestId('mieter-saldo')
    expect(saldo.textContent).toContain('Rückstand')
    expect(saldo.className).toContain('text-red-600')
    expect(within(box).getByTestId('mieter-ampel')).toHaveAttribute('data-ampel', 'gruen')
    expect(screen.getByText('Mieter: Referenz')).toBeInTheDocument()
    expect(screen.getByText('Vertragsnummer MV-12-0003 im Verwendungszweck')).toBeInTheDocument()
  })

  it('beendeter/gekündigter Vertrag wird deutlich gekennzeichnet', async () => {
    rendere(umsatz({
      ...EINDEUTIG,
      erkannt_personenkonto_detail: { ...DETAIL, vertragsstatus: 'beendet', vertragsstatus_anzeige: 'Beendet' },
    }))
    const warnung = await screen.findByTestId('vertragsstatus-warnung')
    expect(warnung.textContent).toBe('Vertrag beendet')
  })

  it('Referenz: Mieterkonto wird vorselektiert und per Bestätigen als personenkonto_id verbucht', async () => {
    const user = userEvent.setup()
    api.eBankingVerbuchen.mockResolvedValue({ ...EINDEUTIG, status: 'verbucht' } as never)
    rendere(EINDEUTIG)
    const tabelle = await mieterTabelle()
    const radio = within(tabelle).getByRole('radio', { name: 'Mieterkonto 5000' })
    await waitFor(() => expect(radio).toBeChecked())
    const verbuchen = screen.getByRole('button', { name: 'Bestätigen & Verbuchen' })
    await waitFor(() => expect(verbuchen).toBeEnabled())
    await user.click(verbuchen)
    await waitFor(() => expect(api.eBankingVerbuchen).toHaveBeenCalledWith('bb1', {
      buchungs_typ: 'debitor', personenkonto_id: 'pk1', notiz: undefined,
    }))
  })

  it('IBAN: Mieterkonto wird vorselektiert', async () => {
    rendere(umsatz({ ...EINDEUTIG, erkennungs_quelle: 'miet_iban', erkennungs_konfidenz: '0.90' }))
    const tabelle = await mieterTabelle()
    await waitFor(() => expect(within(tabelle).getByRole('radio', { name: 'Mieterkonto 5000' })).toBeChecked())
    expect(screen.getByText('Mieter: IBAN')).toBeInTheDocument()
  })

  it('Konto nicht in der Mieterkonten-Liste: keine Vorselektion', async () => {
    api.personenkontenMitSaldo.mockResolvedValue([pk({ id: 'pk2', kontonummer: '5001', eigentuemer_name: 'Gerda Gewerbe' })])
    rendere(EINDEUTIG)
    const tabelle = await mieterTabelle()
    expect(within(tabelle).getByRole('radio', { name: 'Mieterkonto 5001' })).not.toBeChecked()
    expect(screen.getByRole('button', { name: 'Bestätigen & Verbuchen' })).toBeDisabled()
  })

  it('mehrdeutig: nichts vorselektiert, Bestätigen gesperrt, Ampel rot, Vorschau erst nach Wahl', async () => {
    const user = userEvent.setup()
    rendere(MEHRDEUTIG)
    const tabelle = await mieterTabelle()
    expect(within(tabelle).getByRole('radio', { name: 'Mieterkonto 5000' })).not.toBeChecked()
    expect(within(tabelle).getByRole('radio', { name: 'Mieterkonto 5001' })).not.toBeChecked()
    expect(screen.getByRole('button', { name: 'Bestätigen & Verbuchen' })).toBeDisabled()
    expect(screen.getByTestId('mieter-ampel')).toHaveAttribute('data-ampel', 'rot')
    expect(screen.getByText('Mieter: mehrdeutig')).toBeInTheDocument()
    // Vorschau gehört zur ersten Alternative und erscheint erst, wenn genau dieses Konto gewählt ist
    expect(screen.queryByRole('table', { name: 'Tilgungsvorschau' })).not.toBeInTheDocument()
    const alternativen = screen.getByRole('list', { name: 'Alternativen' })
    await user.click(within(alternativen).getByRole('button', { name: /Max Mieter/ }))
    expect(await screen.findByRole('table', { name: 'Tilgungsvorschau' })).toBeInTheDocument()
  })

  it('Klick auf eine Alternative wählt das Konto im Radio-Dialog vor', async () => {
    const user = userEvent.setup()
    rendere(MEHRDEUTIG)
    const tabelle = await mieterTabelle()
    const alternativen = screen.getByRole('list', { name: 'Alternativen' })
    await user.click(within(alternativen).getByRole('button', { name: /Gerda Gewerbe/ }))
    expect(within(tabelle).getByRole('radio', { name: 'Mieterkonto 5001' })).toBeChecked()
    expect(within(tabelle).getByRole('radio', { name: 'Mieterkonto 5000' })).not.toBeChecked()
    expect(screen.getByRole('button', { name: 'Bestätigen & Verbuchen' })).toBeEnabled()
  })

  it('Tilgungsvorschau: Tabelle, Marker, Guthaben, Hinweise und fester Vorschau-Text', async () => {
    rendere(EINDEUTIG)
    const tabelle = await screen.findByRole('table', { name: 'Tilgungsvorschau' })
    expect(within(tabelle).getByText('OP-0001')).toBeInTheDocument()
    expect(within(tabelle).getByText('im Verwendungszweck genannt')).toBeInTheDocument()
    expect(within(tabelle).getByText('Miete')).toBeInTheDocument()
    expect(within(tabelle).getByText('12.2026')).toBeInTheDocument()
    expect(within(tabelle).getByText(/Guthaben/)).toBeInTheDocument()
    expect(screen.getByText(/Umsatzsteuer-Option.*\(J2\)/)).toBeInTheDocument()
    expect(screen.getByText(
      'Vorschau – verbucht wird erst mit Bestätigen. Die Tilgung folgt der Standardreihenfolge.',
    )).toBeInTheDocument()
  })

  it('miet_ls_einzel: kein Wechsel auf Debitor, Gegenkonto 13650 bleibt sichtbar und vorbelegt, keine Mieter-Box', async () => {
    rendere(umsatz({
      erkennungs_quelle: 'miet_ls_einzel', erkennungs_konfidenz: '0.90',
      erkannt_gegenkonto: 'k13650',
      erkannt_gegenkonto_detail: { id: 'k13650', kontonummer: '13650', kontoname: 'Lastschrift-Clearing' },
    }))
    expect(await screen.findByText('Mieter-Lastschrift (Einzelgutschrift)')).toBeInTheDocument()
    expect(screen.getByText('Erkanntes Gegenkonto')).toBeInTheDocument()
    expect(screen.getByText('13650 — Lastschrift-Clearing')).toBeInTheDocument()
    // Sachkonto-Modus: Gegenkonto-Auswahl statt Mieterkonten-Tabelle
    expect(await screen.findByRole('combobox')).toHaveValue('k13650')
    expect(screen.queryByRole('table', { name: 'Mieterkonten' })).not.toBeInTheDocument()
    expect(screen.queryByTestId('mieter-vorschlag')).not.toBeInTheDocument()
    expect(api.personenkontenMitSaldo).not.toHaveBeenCalled()
  })

  it('Eigentümer-Umsatz: keine Mieter-Box, kein Mieter-Label', async () => {
    rendere(umsatz({ erkennungs_quelle: 'iban_ev', erkennungs_konfidenz: '0.95' }))
    expect(await screen.findByText('IBAN/Eigentümer')).toBeInTheDocument()
    expect(screen.queryByTestId('mieter-vorschlag')).not.toBeInTheDocument()
    await waitFor(() => expect(api.personenkontenMitSaldo).toHaveBeenCalled())
    // keine Vorselektion ohne Mieter-Quelle
    expect(screen.getByRole('button', { name: 'Bestätigen & Verbuchen' })).toBeDisabled()
  })

  it('nachgetragene Quellen haben deutsche Labels', async () => {
    rendere(umsatz({ erkennungs_quelle: 'zahllauf_clearing', erkennungs_konfidenz: '0.90' }))
    expect(await screen.findByText('Zahllauf-Clearing')).toBeInTheDocument()
  })
})

describe('mieterVorschlag Helfer', () => {
  it('Ampel: >=0.90 grün, >=0.75 gelb, sonst rot; mehrdeutig immer rot', () => {
    expect(ampelFuer('0.95')).toBe('gruen')
    expect(ampelFuer('0.90')).toBe('gruen')
    expect(ampelFuer('0.75')).toBe('gelb')
    expect(ampelFuer('0.50')).toBe('rot')
    expect(ampelFuer(null)).toBe('rot')
    expect(ampelFuer('0.95', 'miet_mehrdeutig')).toBe('rot')
  })

  it('Vorselektion: nur Eingang + eindeutige Quelle + Konto in Liste', () => {
    expect(vorgewaehltesMieterkonto(EINDEUTIG, ['pk1'])).toBe('pk1')
    expect(vorgewaehltesMieterkonto(EINDEUTIG, ['pk2'])).toBe('')
    expect(vorgewaehltesMieterkonto(MEHRDEUTIG, ['pk1'])).toBe('')
    expect(vorgewaehltesMieterkonto(umsatz({ ...EINDEUTIG, betrag: '-10.00' }), ['pk1'])).toBe('')
  })
})

describe('E-Banking — Filter Mieter-Vorschläge', () => {
  it('Schalter setzt mieter_vorschlag=1 im Listenaufruf; ohne Schalter wird der Parameter nicht gesendet', async () => {
    const user = userEvent.setup()
    useObjektStore.setState({ selectedId: 'o1', selectedName: 'Haus', selectedNummer: 'H1', selectedTyp: 'ZH' })
    api.eBankingBuchungen.mockResolvedValue([])
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter><EBanking /></MemoryRouter>
      </QueryClientProvider>,
    )
    await waitFor(() => expect(api.eBankingBuchungen).toHaveBeenCalled())
    expect(api.eBankingBuchungen.mock.calls[0][0]).toEqual({
      objekt: 'o1', status: 'erkannt,vorschlag,unklar,importiert',
    })

    await user.click(screen.getByRole('checkbox', { name: 'Mieter-Vorschläge' }))
    await waitFor(() => expect(api.eBankingBuchungen).toHaveBeenLastCalledWith({
      objekt: 'o1', status: 'erkannt,vorschlag,unklar,importiert', mieter_vorschlag: '1',
    }))

    await user.click(screen.getByRole('button', { name: 'Filter zurücksetzen' }))
    await waitFor(() => expect(api.eBankingBuchungen).toHaveBeenLastCalledWith({
      objekt: 'o1', status: 'erkannt,vorschlag,unklar,importiert',
    }))
  })
})
