import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { DetailSlideOver } from './EBanking'
import { buchhaltungApi } from '../../api/buchhaltung'
import { mietKautionApi } from '../../api/mietKaution'
import { useObjektStore } from '../../stores/objekt'
import type { BankBuchung, Konto } from '../../types'
import {
  apiFehlerMit, kautionVorschau, kautionZeile, zinsVerteilungVorschau,
} from './mietKaution.testdaten'

vi.mock('../../api/buchhaltung', () => ({
  buchhaltungApi: {
    konten: vi.fn(), hausgeldSollstellungen: vi.fn(), personenkontenMitSaldo: vi.fn(), eBankingKreditorOPs: vi.fn(),
    eBankingVerbuchen: vi.fn(), eBankingStorno: vi.fn(), eBankingSpeichern: vi.fn(), eBankingErkennungNeu: vi.fn(),
  },
}))
vi.mock('../../api/objekte', () => ({ objekteApi: { list: vi.fn().mockResolvedValue([]) } }))
vi.mock('../../api/mietKaution', () => ({
  mietKautionApi: {
    liste: vi.fn(), eingangVorschau: vi.fn(), rueckzahlungVorschau: vi.fn(), zinsVorschau: vi.fn(), splitVorschau: vi.fn(),
    zinsVerteilungVorschau: vi.fn(),
  },
}))

const api = vi.mocked(buchhaltungApi)
const kApi = vi.mocked(mietKautionApi)
const TAB = 'Mietkaution'
const VERBUCHEN = 'Bestätigen & Verbuchen'

function konto(id: string, nr: string, name: string): Konto {
  return {
    id, wirtschaftsjahr: 'wj1', wirtschaftsjahr_jahr: 2027, kontonummer: nr, kontoname: name, abrechnungsart: null,
    direktes_buchen: true, verteilerschluessel: null, kontoart: 'standard', arge_konto: false, arge_kostenart: null, aktiv: true,
  }
}

function umsatz(betrag: string, extra: Record<string, unknown> = {}): BankBuchung {
  return {
    id: 'bb1', objekt: 'o1', betrag, buchungsdatum: '2027-03-01', auftraggeber_name: 'Max Mieter', auftraggeber_iban: '',
    verwendungszweck: 'Kaution 1. Rate', end_to_end_id: '', status: 'unklar', erkannt_gegenkonto: null, erkannt_gegenkonto_detail: null,
    erkannt_personenkonto: null, erkannt_personenkonto_detail: null, mieter_alternativen: [], mieter_tilgungsvorschau: null,
    erkennungs_quelle: 'keine', erkennungs_konfidenz: null, erkennungs_begruendung: '', verbucht_personenkonto_detail: null,
    notiz: '', ...extra,
  } as unknown as BankBuchung
}

function rendere(b: BankBuchung, objektTyp: string | null = 'ZH') {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <DetailSlideOver buchung={b} objektId="o1" objektTyp={objektTyp} onClose={() => {}} onSaved={() => {}} />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

const verbuchen = () => screen.getByRole('button', { name: VERBUCHEN })

async function waehleTab(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByRole('button', { name: TAB }))
}

beforeEach(() => {
  vi.clearAllMocks()
  useObjektStore.setState({ selectedId: null, selectedName: null, selectedNummer: null, selectedTyp: null })
  api.konten.mockResolvedValue([konto('k1', '41500', 'Mieterlöse'), konto('k2', '1650', 'Erhaltene Mietkautionen'), konto('k3', '18100', 'Kautionskonto')])
  api.hausgeldSollstellungen.mockResolvedValue([])
  api.eBankingKreditorOPs.mockResolvedValue([])
  api.personenkontenMitSaldo.mockResolvedValue([])
  api.eBankingVerbuchen.mockResolvedValue(umsatz('500.00', { status: 'verbucht' }))
  kApi.liste.mockResolvedValue({
    kaution_aktiv: true,
    kautionen: [kautionZeile(), kautionZeile({ id: 'k2', mietvertrag_id: 'mv2', vertragsnummer: 'MV-1-0002', mieter_name: 'Erika Muster', einheit_nr: '2' })],
  })
  kApi.eingangVorschau.mockResolvedValue(kautionVorschau())
  kApi.rueckzahlungVorschau.mockResolvedValue(kautionVorschau({ vorschau_hash: 'hash-rz', betrag: '2212.34' }))
  kApi.splitVorschau.mockResolvedValue(kautionVorschau({
    vorschau_hash: 'hash-split', kontoumsatz_betrag: '1500.00', kaution_betrag: '500.00', miet_betrag: '1000.00',
    tilgung: [], buchungszeilen: [
      { soll: '18000 Bank', haben: '1650 Erhaltene Mietkautionen', betrag: '500.00', buchungsart: '048', steuer_kz: '', buchungsdatum: '2027-03-01', text: 'Kaution' },
      { soll: '18000 Bank', haben: 'Mieterkonto (Mietzahlung)', betrag: '1000.00', buchungsart: '020', steuer_kz: '', buchungsdatum: '2027-03-01', text: 'Miete' },
    ],
  }))
  kApi.zinsVerteilungVorschau.mockResolvedValue(zinsVerteilungVorschau())
})

describe('E-Banking — Buchungsart „Mietkaution“', () => {
  it('wird nur für ZH/SEV angeboten, nie bei WEG oder unbekanntem Typ', async () => {
    const { unmount } = rendere(umsatz('500.00'), 'ZH')
    expect(await screen.findByRole('button', { name: TAB })).toBeInTheDocument()
    unmount()
    const sev = rendere(umsatz('500.00'), 'SEV')
    expect(await screen.findByRole('button', { name: TAB })).toBeInTheDocument()
    sev.unmount()
    const weg = rendere(umsatz('500.00'), 'WEG')
    expect(await screen.findByRole('button', { name: 'Sachkontobuchung' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: TAB })).not.toBeInTheDocument()
    weg.unmount()
    rendere(umsatz('500.00'), null)
    expect(await screen.findByRole('button', { name: 'Sachkontobuchung' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: TAB })).not.toBeInTheDocument()
  })

  it('Eingang: Vertrag ist Pflicht und nie vorgewählt; Verbuchen erst nach aktueller Vorschau, mit Hash', async () => {
    const user = userEvent.setup()
    rendere(umsatz('500.00'))
    await waehleTab(user)
    const tabelle = await screen.findByRole('table', { name: 'Mietkautionen des Objekts' })
    await within(tabelle).findByText('MV-1-0001')
    expect(within(tabelle).getAllByRole('radio').every(r => !(r as HTMLInputElement).checked)).toBe(true)
    expect(verbuchen()).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Vorschau' })).toBeDisabled()
    expect(screen.getByTestId('ebanking-kaution-fehlend')).toHaveTextContent('Bitte den Mietvertrag wählen')

    await user.click(screen.getByLabelText('Vertrag MV-1-0001'))
    expect(verbuchen()).toBeDisabled()   // noch keine Vorschau
    await user.click(screen.getByRole('button', { name: 'Vorschau' }))
    expect(kApi.eingangVorschau).toHaveBeenCalledWith('k1', { kontoumsatz: 'bb1' })
    const vorschau = await screen.findByTestId('kaution-vorschau')
    expect(within(vorschau).getByText('1650 Erhaltene Mietkautionen')).toBeInTheDocument()
    expect(within(vorschau).getByTestId('kaution-bestand-vorschau')).toHaveTextContent(/1\.000,00.*1\.500,00/)
    expect(verbuchen()).toBeEnabled()

    await user.click(verbuchen())
    expect(api.eBankingVerbuchen).toHaveBeenCalledWith('bb1', {
      buchungs_typ: 'mietkaution', art: 'eingang', mietvertrag_id: 'mv1', vorschau_hash: 'hash-1', notiz: undefined,
    })
  })

  it('Änderung der Auswahl nach der Vorschau macht sie ungültig: Verbuchen wieder gesperrt', async () => {
    const user = userEvent.setup()
    rendere(umsatz('500.00'))
    await waehleTab(user)
    await user.click(await screen.findByLabelText('Vertrag MV-1-0001'))
    await user.click(screen.getByRole('button', { name: 'Vorschau' }))
    await screen.findByTestId('kaution-vorschau')
    expect(verbuchen()).toBeEnabled()
    await user.click(screen.getByLabelText('Vertrag MV-1-0002'))
    expect(verbuchen()).toBeDisabled()
    expect(screen.queryByTestId('kaution-vorschau')).not.toBeInTheDocument()
    expect(screen.getByTestId('kaution-vorschau-veraltet')).toBeInTheDocument()
  })

  it('Vorschau-Fehler (400) und Verbuchen-Fehler (409, veraltet) bleiben lesbar', async () => {
    const user = userEvent.setup()
    kApi.eingangVorschau
      .mockRejectedValueOnce(apiFehlerMit(400, { error: 'Der Betrag (500,00 €) übersteigt die offene Kaution (200,00 €).' }))
      .mockResolvedValue(kautionVorschau())
    rendere(umsatz('500.00'))
    await waehleTab(user)
    await user.click(await screen.findByLabelText('Vertrag MV-1-0001'))
    await user.click(screen.getByRole('button', { name: 'Vorschau' }))
    expect(await screen.findByText(/übersteigt die offene Kaution/)).toBeInTheDocument()
    expect(verbuchen()).toBeDisabled()

    await user.click(screen.getByRole('button', { name: 'Vorschau' }))
    await screen.findByTestId('kaution-vorschau')
    api.eBankingVerbuchen.mockRejectedValueOnce(apiFehlerMit(409, { error: 'Die Vorschau ist veraltet (Daten haben sich geändert) — bitte die Vorschau neu abrufen.' }))
    await user.click(verbuchen())
    expect(await screen.findByText(/Die Vorschau ist veraltet/)).toBeInTheDocument()
  })

  it('Schalter aus: grauer Hinweis „noch nicht freigegeben“, Vorschau bleibt möglich; 409 beim Verbuchen ist lesbar', async () => {
    const user = userEvent.setup()
    kApi.liste.mockResolvedValue({ kaution_aktiv: false, kautionen: [kautionZeile()] })
    rendere(umsatz('500.00'))
    await waehleTab(user)
    expect(await screen.findByTestId('kaution-nicht-freigegeben')).toHaveTextContent(/noch nicht freigegeben/)
    await user.click(await screen.findByLabelText('Vertrag MV-1-0001'))
    await user.click(screen.getByRole('button', { name: 'Vorschau' }))
    await screen.findByTestId('kaution-vorschau')
    api.eBankingVerbuchen.mockRejectedValueOnce(apiFehlerMit(409, {
      error: 'Die Mietkaution ist noch nicht freigegeben (Schalter MIET_KAUTION_AKTIV ist ausgeschaltet).',
    }))
    await user.click(verbuchen())
    expect(await screen.findByText(/MIET_KAUTION_AKTIV/)).toBeInTheDocument()
  })

  it('Ausgang: nur Rückzahlung, Vorschau über die Rückzahlungs-Vorschau', async () => {
    const user = userEvent.setup()
    rendere(umsatz('-2212.34', { verwendungszweck: 'Kautionsrückzahlung' }))
    await waehleTab(user)
    expect(await screen.findByText('Rückzahlung an den Mieter')).toBeInTheDocument()
    expect(screen.queryByLabelText('Art der Kautionsbuchung')).not.toBeInTheDocument()
    await user.click(await screen.findByLabelText('Vertrag MV-1-0001'))
    await user.click(screen.getByRole('button', { name: 'Vorschau' }))
    await screen.findByTestId('kaution-vorschau')
    expect(kApi.rueckzahlungVorschau).toHaveBeenCalledWith('k1', { kontoumsatz: 'bb1' })
    await user.click(verbuchen())
    expect(api.eBankingVerbuchen).toHaveBeenCalledWith('bb1', expect.objectContaining({
      buchungs_typ: 'mietkaution', art: 'rueckzahlung', mietvertrag_id: 'mv1', vorschau_hash: 'hash-rz',
    }))
  })

  it('Aufteilung Kaution + Miete: Kautionsanteil Pflicht, beide Buchungssätze in der Vorschau, Anteil im Body', async () => {
    const user = userEvent.setup()
    rendere(umsatz('1500.00'))
    await waehleTab(user)
    await user.selectOptions(await screen.findByLabelText('Art der Kautionsbuchung'), 'split')
    await user.click(await screen.findByLabelText('Vertrag MV-1-0001'))
    expect(screen.getByRole('button', { name: 'Vorschau' })).toBeDisabled()
    await user.type(screen.getByLabelText(/Kautionsanteil \(EUR\)/), '500,00')
    await user.click(screen.getByRole('button', { name: 'Vorschau' }))
    expect(kApi.splitVorschau).toHaveBeenCalledWith('k1', { kontoumsatz: 'bb1', kaution_betrag: '500.00' })
    const v = await screen.findByTestId('kaution-vorschau')
    expect(within(v).getAllByTestId('kaution-buchungszeile')).toHaveLength(2)
    expect(within(v).getByTestId('kaution-split-summe')).toHaveTextContent(/1\.500,00.*500,00.*1\.000,00/)
    await user.click(verbuchen())
    expect(api.eBankingVerbuchen).toHaveBeenCalledWith('bb1', expect.objectContaining({
      art: 'split', mietvertrag_id: 'mv1', kaution_betrag: '500.00', vorschau_hash: 'hash-split',
    }))
  })

  it('Sammelzins-Verteilung: kein Vertrag nötig, Pflichtbestätigung vor dem Verbuchen, Anteile in der Vorschau', async () => {
    const user = userEvent.setup()
    rendere(umsatz('10.00', { verwendungszweck: 'Zinsen 2027' }))
    await waehleTab(user)
    await user.selectOptions(await screen.findByLabelText('Art der Kautionsbuchung'), 'zins_verteilung')
    await user.type(screen.getByLabelText('Zinszeitraum von *'), '2027-01-01')
    await user.type(screen.getByLabelText('Zinszeitraum bis *'), '2027-12-31')
    await user.click(screen.getByRole('button', { name: 'Vorschau' }))
    expect(kApi.zinsVerteilungVorschau).toHaveBeenCalledWith({
      kontoumsatz: 'bb1', zinszeitraum_von: '2027-01-01', zinszeitraum_bis: '2027-12-31', kaution_ids: [], kapest_info: '',
    })
    const v = await screen.findByTestId('kaution-zinsverteilung-vorschau')
    expect(within(v).getAllByTestId('kaution-zinsanteil')).toHaveLength(2)
    expect(within(v).getByTestId('kaution-zins-summe')).toHaveTextContent('10,00')
    expect(verbuchen()).toBeDisabled()   // Pflichtbestätigung fehlt
    await user.click(within(screen.getByTestId('kaution-bestaetigung')).getByRole('checkbox'))
    expect(verbuchen()).toBeEnabled()
    await user.click(verbuchen())
    const body = api.eBankingVerbuchen.mock.calls[0][1]
    expect(body).toMatchObject({
      buchungs_typ: 'mietkaution', art: 'zins_verteilung', vorschau_hash: 'hash-zins', bestaetigt: true,
      zinszeitraum_von: '2027-01-01', zinszeitraum_bis: '2027-12-31',
    })
    expect(body).not.toHaveProperty('mietvertrag_id')
    expect(body).not.toHaveProperty('kaution_ids')
  })
})

describe('E-Banking — Erkennungsquelle miet_kaution (nur Vorschlag)', () => {
  const ALT = {
    personenkonto_id: 'pk1', kontonummer: '5000', mietvertrag_id: 'mv1', mieter: 'Max Mieter', vertragsnummer: 'MV-1-0001',
    einheit_nr: '1', vertragsstatus: 'aktiv', vertragsstatus_anzeige: 'Aktiv', konfidenz: '0.90', signale: ['kaution_stichwort', 'iban'],
  }
  const KAUTION = umsatz('1000.00', {
    erkennungs_quelle: 'miet_kaution', erkennungs_konfidenz: '0.90', status: 'vorschlag',
    erkennungs_begruendung: 'Der Verwendungszweck nennt „Kaution“ und führt auf einen Vertrag.',
    erkannt_personenkonto: null, erkannt_personenkonto_detail: null, mieter_alternativen: [ALT],
  })

  it('zeigt den Hinweis „Verwendungszweck nennt Kaution“, wählt nichts vor und bucht nichts', async () => {
    const user = userEvent.setup()
    rendere(KAUTION)
    const box = await screen.findByTestId('mieter-vorschlag')
    expect(within(box).getByTestId('mieter-kaution-hinweis')).toHaveTextContent('Verwendungszweck nennt Kaution')
    expect(within(box).getByTestId('mieter-kaution-badge')).toBeInTheDocument()
    expect(within(box).queryByTestId('mieter-ampel')).not.toBeInTheDocument()
    // keine Mieterkonto-Vorauswahl, kein Ein-Klick-Buchen
    expect(verbuchen()).toBeDisabled()
    expect(api.eBankingVerbuchen).not.toHaveBeenCalled()
    expect(within(box).getByRole('button', { name: /Max Mieter/ })).toHaveAttribute('title', expect.stringMatching(/Mietkaution/))
    // ausdrückliche Wahl des Vertrags wechselt nur die Art; gebucht wird erst nach Vorschau
    await user.click(within(box).getByRole('button', { name: /Max Mieter/ }))
    expect(await screen.findByTestId('ebanking-mietkaution')).toBeInTheDocument()
    expect(await screen.findByLabelText('Vertrag MV-1-0001')).toBeChecked()
    expect(verbuchen()).toBeDisabled()
    expect(api.eBankingVerbuchen).not.toHaveBeenCalled()
  })

  it('normaler Mietvorschlag mit Stichwort „Kaution“: Warnhinweis, Vorauswahl der Mieterkonten-Logik bleibt unverändert', async () => {
    rendere(umsatz('1000.00', {
      erkennungs_quelle: 'miet_referenz', erkennungs_konfidenz: '0.90', verwendungszweck: 'Miete MV-1-0001 inkl. Kaution',
      erkannt_personenkonto: 'pk1', mieter_alternativen: [],
      erkannt_personenkonto_detail: {
        personenkonto_id: 'pk1', kontonummer: '5000', mietvertrag_id: 'mv1', mieter: 'Max Mieter', vertragsnummer: 'MV-1-0001',
        einheit_nr: '1', vertragsstatus: 'aktiv', vertragsstatus_anzeige: 'Aktiv', saldo: '0.00',
      },
    }))
    const box = await screen.findByTestId('mieter-vorschlag')
    expect(within(box).getByTestId('mieter-kaution-hinweis')).toHaveTextContent('Verwendungszweck nennt Kaution')
    expect(within(box).getByTestId('mieter-ampel')).toBeInTheDocument()
  })
})
