import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, within, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { KautionAbstimmungBox, MietKautionen } from './MietKautionen'
import { mietKautionApi, type KautionAbstimmung, type KautionsListe } from '../../api/mietKaution'
import { useObjektStore } from '../../stores/objekt'
import { apiFehlerMit, kautionZeile } from './mietKaution.testdaten'
import { LISTE_STICHTAG_HINWEIS } from './mietKaution'

vi.mock('../../api/mietKaution', () => ({
  mietKautionApi: { liste: vi.fn(), kautionsliste: vi.fn(), listeExport: vi.fn() },
}))

const k = vi.mocked(mietKautionApi)

const ABST_OK: KautionAbstimmung = {
  anzahl_kautionen: 2,
  k1: { hauptbuch_1650: '3000.00', nebenbuch_summe: '3000.00', abweichung: '0.00', status: 'ok', text: '' },
  k3: { anzahl: 0, status: 'ok', text: '' },
  k2: { bar_bestand: '3000.00', kautionsbank_konten: ['18100'], kautionsbank_saldo: '3000.00', abweichung: '0.00', status: 'ok', text: '' },
}

const LISTE: KautionsListe = {
  objekt_id: 'o1', stichtag: '2027-06-30',
  kautionen: [{
    kaution_id: 'k1', mietvertrag_id: 'mv1', vertragsnummer: 'MV-1-0001', mieter_name: 'Max Mieter', einheit_nr: '1', mietbeginn: '2027-01-01',
    mietende: null, wohnraum: true, anlageart: 'bar_treuhand_sammel', anlage_iban: '', anlage_institut: 'Sparkasse', phase: 'laufend',
    soll_betrag: '3000.00', bestand: '1000.00', offen: '2000.00', zahlstatus: 'teilweise', ratenrueckstand: '1000.00', zinsen_kumuliert: '5.00',
  }],
  summen: { soll: '3000.00', bestand: '1000.00', offen: '2000.00', rueckstand: '1000.00', zinsen: '5.00' },
}

function rendere() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}><MemoryRouter><MietKautionen /></MemoryRouter></QueryClientProvider>)
}

beforeEach(() => {
  vi.clearAllMocks()
  useObjektStore.setState({ selectedId: 'o1', selectedName: 'Haus', selectedNummer: 'H1', selectedTyp: 'ZH' })
  k.liste.mockResolvedValue({ kaution_aktiv: true, kautionen: [kautionZeile()], abstimmung: ABST_OK })
  k.kautionsliste.mockResolvedValue(LISTE)
})

describe('Seite „Mietkautionen“', () => {
  it('ohne Objekt und bei WEG: freundlicher Hinweis, keine Abfrage', () => {
    useObjektStore.setState({ selectedId: null, selectedTyp: null })
    const a = rendere()
    expect(screen.getByText(/zuerst ein Objekt/)).toBeInTheDocument()
    a.unmount()
    useObjektStore.setState({ selectedId: 'o1', selectedTyp: 'WEG' })
    rendere()
    expect(screen.getByTestId('kaution-nur-mietobjekt')).toBeInTheDocument()
    expect(k.liste).not.toHaveBeenCalled()
  })

  it('zeigt Kautionsliste mit Summenzeile und Abstimmung ohne Fehler', async () => {
    rendere()
    const zeile = await screen.findByTestId('kaution-liste-zeile')
    expect(zeile).toHaveTextContent('MV-1-0001')
    expect(zeile).toHaveTextContent('Max Mieter')
    expect(screen.getByTestId('kaution-liste-summe')).toHaveTextContent('3.000,00')
    expect(await screen.findByTestId('kaution-abstimmung')).toBeInTheDocument()
    expect(screen.queryByTestId('kaution-abst-k1-fehler')).not.toBeInTheDocument()
    expect(k.kautionsliste).toHaveBeenCalledWith('o1', expect.any(String))
  })

  it('Stichtag in der Vergangenheit: Hinweis zum Storno-Datum, neue Abfrage mit dem Stichtag', async () => {
    const user = userEvent.setup()
    rendere()
    await screen.findByTestId('kaution-liste-zeile')
    expect(screen.queryByTestId('kaution-liste-stichtag-hinweis')).not.toBeInTheDocument()
    const feld = screen.getByLabelText('Stichtag')
    await user.clear(feld)
    await user.type(feld, '2026-03-31')
    expect(await screen.findByTestId('kaution-liste-stichtag-hinweis')).toHaveTextContent(LISTE_STICHTAG_HINWEIS)
    await waitFor(() => expect(k.kautionsliste).toHaveBeenCalledWith('o1', '2026-03-31'))
  })

  it('Schalter aus: Hinweis „noch nicht freigegeben“; Ladefehler lesbar', async () => {
    k.liste.mockResolvedValue({ kaution_aktiv: false, kautionen: [], abstimmung: ABST_OK })
    k.kautionsliste.mockRejectedValue(apiFehlerMit(400, { error: 'Der Stichtag ist ungültig.' }))
    rendere()
    expect(await screen.findByTestId('kaution-nicht-freigegeben')).toBeInTheDocument()
    expect(await screen.findByText('Der Stichtag ist ungültig.')).toBeInTheDocument()
  })

  it('CSV-Export ruft den Export mit Objekt und Stichtag auf', async () => {
    const user = userEvent.setup()
    k.listeExport.mockResolvedValue(new Blob(['x']))
    const url = vi.fn(() => 'blob:x')
    Object.assign(URL, { createObjectURL: url, revokeObjectURL: vi.fn() })
    rendere()
    await screen.findByTestId('kaution-liste-zeile')
    await user.click(screen.getByRole('button', { name: 'CSV-Export' }))
    await waitFor(() => expect(k.listeExport).toHaveBeenCalledWith('o1', expect.any(String)))
    expect(url).toHaveBeenCalled()
  })

  it('CSV-Export-Fehler bleibt lesbar', async () => {
    const user = userEvent.setup()
    k.listeExport.mockRejectedValue(apiFehlerMit(400, { error: 'Export nicht möglich.' }))
    rendere()
    await screen.findByTestId('kaution-liste-zeile')
    await user.click(screen.getByRole('button', { name: 'CSV-Export' }))
    expect(await screen.findByText('Export nicht möglich.')).toBeInTheDocument()
  })
})

describe('Abstimmungsbox K1 (Fehler), K2 (Hinweis), K3 (Fehler)', () => {
  it('K1 und K3 als Fehler (rot, role=alert), K2 als Hinweis', () => {
    render(<KautionAbstimmungBox a={{
      anzahl_kautionen: 2,
      k1: { hauptbuch_1650: '3000.00', nebenbuch_summe: '2900.00', abweichung: '100.00', status: 'fehler', text: 'Differenz 100,00 EUR.' },
      k3: { anzahl: 1, status: 'fehler', text: 'Verrechnung ohne Zahlung.' },
      k2: { bar_bestand: '3000.00', kautionsbank_konten: ['18100'], kautionsbank_saldo: '2800.00', abweichung: '200.00', status: 'hinweis', text: 'Saldo weicht ab.' },
    }} />)
    expect(screen.getByTestId('kaution-abst-k1-fehler')).toHaveTextContent(/Fehler K1.*Differenz 100,00/)
    expect(screen.getByTestId('kaution-abst-k1-fehler')).toHaveAttribute('role', 'alert')
    expect(screen.getByTestId('kaution-abst-k3-fehler')).toHaveTextContent(/Fehler K3.*1 aktive/)
    const k2 = screen.getByTestId('kaution-abst-k2-hinweis')
    expect(k2).toHaveTextContent('Hinweis K2: Saldo weicht ab.')
    expect(k2).not.toHaveAttribute('role', 'alert')
  })

  it('K2 nicht prüfbar: eigener Hinweis ohne Saldozeile', () => {
    render(<KautionAbstimmungBox a={{
      ...ABST_OK, k2: { bar_bestand: '0.00', kautionsbank_konten: [], kautionsbank_saldo: null, abweichung: null, status: 'nicht_pruefbar', text: '' },
    }} />)
    const box = screen.getByTestId('kaution-abstimmung')
    expect(within(box).getByTestId('kaution-abst-k2-nicht-pruefbar')).toBeInTheDocument()
    expect(within(box).queryByTestId('kaution-abst-k2-saldo')).not.toBeInTheDocument()
  })
})
