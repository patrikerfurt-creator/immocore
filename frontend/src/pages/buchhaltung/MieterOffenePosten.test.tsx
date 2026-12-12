import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, within, fireEvent, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { AxiosError } from 'axios'
import { MieterOffenePosten, MIETER_OP_MAHNHINWEIS, MIETER_OP_MAHNLINK_TEXT, MIETER_GUTHABEN_WARNUNG } from './MieterOffenePosten'
import { mietZahlungApi } from '../../api/mietZahlung'
import type { MietGuthabenUebersicht, MietOffenePostenAntwort } from '../../api/mietZahlung'
import { mietSaldovortragApi } from '../../api/mietSaldovortrag'
import { useObjektStore } from '../../stores/objekt'

vi.mock('../../api/mietSaldovortrag', () => ({
  mietSaldovortragApi: {
    liste: vi.fn().mockResolvedValue({ abstimmung: { anzahl: 0, summe_miete: '0.00', summe_nk: '0.00', summe_gesamt: '0.00', summe_buchungen_90080: null, abweichung: null }, saldovortraege: [] }),
    vorschau: vi.fn(), anlegen: vi.fn(),
  },
}))
vi.mock('../../api/mietZahlung', () => ({
  mietZahlungApi: {
    offenePosten: vi.fn(),
    guthabenUebersicht: vi.fn(),
    offenePostenExport: vi.fn(),
  },
}))

const api = vi.mocked(mietZahlungApi)
const svApi = vi.mocked(mietSaldovortragApi)
const ABST_LEER = { anzahl: 0, summe_miete: '0.00', summe_nk: '0.00', summe_gesamt: '0.00', summe_buchungen_90080: null, abweichung: null }

const OP: MietOffenePostenAntwort = {
  objekt_id: 'o1', stichtag: '2026-12-10', nur_ueberfaellig: false,
  posten: [
    {
      opos_nr: 'OPOS-M-0001', sollstellung_id: 's1', mietvertrag_id: 'mv1', vertragsnummer: 'MV-1', mieter_name: 'Max Mieter',
      einheit_nr: '1', personenkonto_id: 'pk1', periode: '2026-11-01', faellig_am: '2026-11-03',
      summe_brutto: '1190.00', ist_betrag: '500.00', rest: '690.00', tage_ueberfaellig: 37, buchungsmethode: 'soll',
    },
    {
      opos_nr: 'OPOS-M-0002', sollstellung_id: 's2', mietvertrag_id: 'mv1', vertragsnummer: 'MV-1', mieter_name: 'Max Mieter',
      einheit_nr: '1', personenkonto_id: 'pk1', periode: '2026-12-01', faellig_am: '2026-12-15',
      summe_brutto: '1190.00', ist_betrag: '0.00', rest: '1190.00', tage_ueberfaellig: 0, buchungsmethode: 'ist',
    },
  ],
  summen_je_mieter: [{
    mietvertrag_id: 'mv1', vertragsnummer: 'MV-1', mieter_name: 'Max Mieter', einheit_nr: '1', personenkonto_id: 'pk1',
    anzahl: 2, summe_brutto: '2380.00', ist_betrag: '500.00', rest: '1880.00', rest_ueberfaellig: '690.00',
  }],
  summe_gesamt: { anzahl: 2, summe_brutto: '2380.00', ist_betrag: '500.00', rest: '1880.00', rest_ueberfaellig: '690.00' },
}

const GUTHABEN: MietGuthabenUebersicht = {
  objekt_id: 'o1', stichtag: '2026-12-10', summe_guthaben: '238.00',
  guthaben: [{
    zahlung_id: 'z1', personenkonto_id: 'pk2', kontonummer: '5001', mietvertrag_id: 'mv2', vertragsnummer: 'MV-2',
    mieter_name: 'Gerda Gewerbe', zahlungsdatum: '2026-12-05', betrag: '1428.00', guthaben: '238.00',
    ust_satz: '19.00', buchungsmethode: 'ist',
  }],
}

function rendere() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}><MemoryRouter><MieterOffenePosten /></MemoryRouter></QueryClientProvider>)
}

beforeEach(() => {
  vi.clearAllMocks()
  vi.useRealTimers()
  useObjektStore.setState({ selectedId: 'o1', selectedName: 'Haus', selectedNummer: 'H1', selectedTyp: 'ZH' })
  api.offenePosten.mockResolvedValue(OP)
  api.guthabenUebersicht.mockResolvedValue(GUTHABEN)
  svApi.liste.mockResolvedValue({ abstimmung: ABST_LEER, saldovortraege: [] })
})

afterEach(() => {
  vi.restoreAllMocks()
})

describe('MieterOffenePosten', () => {
  it('zeigt die Abstimmung der Saldovorträge des Objekts, wenn es aktive Vorträge gibt', async () => {
    svApi.liste.mockResolvedValue({
      abstimmung: {
        anzahl: 2, summe_miete: '2000.00', summe_nk: '300.00', summe_gesamt: '2300.00',
        summe_buchungen_90080: '2300.00', abweichung: '0.00',
      },
      saldovortraege: [],
    })
    rendere()
    expect(await screen.findByTestId('sv-abstimmung')).toBeInTheDocument()
    expect(svApi.liste).toHaveBeenCalledWith({ objekt: 'o1' })
    expect(screen.getByTestId('sv-abst-gesamt')).toHaveTextContent('2.300,00')
  })

  it('ohne Saldovorträge keine Abstimmungsbox', async () => {
    rendere()
    expect(await screen.findByText('OPOS-M-0001')).toBeInTheDocument()
    expect(screen.queryByTestId('sv-abstimmung')).not.toBeInTheDocument()
  })

  it('lädt mit Stichtag heute und zeigt Tabelle, Summen je Mieter und Gesamtsumme', async () => {
    rendere()
    expect(await screen.findByText('OPOS-M-0001')).toBeInTheDocument()
    const heute = new Date()
    const iso = `${heute.getFullYear()}-${String(heute.getMonth() + 1).padStart(2, '0')}-${String(heute.getDate()).padStart(2, '0')}`
    expect(screen.getByLabelText('Stichtag')).toHaveValue(iso)
    expect(api.offenePosten).toHaveBeenCalledWith({ objekt: 'o1', stichtag: iso, nur_ueberfaellig: false })

    const tabelle = screen.getByRole('table', { name: 'Offene Posten' })
    for (const name of ['OPOS-Nr.', 'Mieter', 'Einheit', 'Periode', 'Fällig', 'Brutto', 'Bezahlt', 'Rest', 'Tage überfällig', 'Methode']) {
      expect(within(tabelle).getByRole('columnheader', { name })).toBeInTheDocument()
    }
    const z1 = screen.getByText('OPOS-M-0001').closest('tr') as HTMLElement
    expect(z1).toHaveTextContent('11/2026')
    expect(z1).toHaveTextContent('03.11.2026')
    expect(z1).toHaveTextContent(/1\.190,00/)
    expect(z1).toHaveTextContent(/690,00/)
    expect(z1).toHaveTextContent('37')
    expect(z1).toHaveTextContent('Soll')
    expect(screen.getByText('OPOS-M-0002').closest('tr')).toHaveTextContent('Ist')

    expect(within(tabelle).getByText(/Gesamt \(2 Posten\)/)).toBeInTheDocument()
    expect(within(tabelle).getByText(/1\.880,00/)).toBeInTheDocument()
    const je = screen.getByRole('table', { name: 'Summen je Mieter' })
    expect(within(je).getByText('Max Mieter')).toBeInTheDocument()
    expect(je).toHaveTextContent(/2\.380,00/)
    expect(je).toHaveTextContent(/690,00/)
  })

  it('Filter "nur überfällig" und Stichtag laden neu', async () => {
    const user = userEvent.setup()
    rendere()
    await screen.findByText('OPOS-M-0001')
    await user.click(screen.getByLabelText('nur überfällig'))
    await waitFor(() => expect(api.offenePosten).toHaveBeenLastCalledWith(expect.objectContaining({ objekt: 'o1', nur_ueberfaellig: true })))
    fireEvent.change(screen.getByLabelText('Stichtag'), { target: { value: '2026-12-31' } })
    await waitFor(() => expect(api.offenePosten).toHaveBeenLastCalledWith({ objekt: 'o1', stichtag: '2026-12-31', nur_ueberfaellig: true }))
    await waitFor(() => expect(api.guthabenUebersicht).toHaveBeenLastCalledWith({ objekt: 'o1', stichtag: '2026-12-31' }))
  })

  it('leere Liste: Hinweis "Keine offenen Posten"', async () => {
    api.offenePosten.mockResolvedValue({
      ...OP, posten: [], summen_je_mieter: [],
      summe_gesamt: { anzahl: 0, summe_brutto: '0.00', ist_betrag: '0.00', rest: '0.00', rest_ueberfaellig: '0.00' },
    })
    rendere()
    expect(await screen.findByText('Keine offenen Posten')).toBeInTheDocument()
    expect(screen.queryByRole('table', { name: 'Summen je Mieter' })).not.toBeInTheDocument()
  })

  it('CSV exportieren: ruft den Export mit Stichtag/Filter auf und löst den Download aus', async () => {
    const user = userEvent.setup()
    const blob = new Blob(['a;b'])
    api.offenePostenExport.mockResolvedValue(blob)
    const createUrl = vi.fn(() => 'blob:x')
    const revokeUrl = vi.fn()
    Object.assign(URL, { createObjectURL: createUrl, revokeObjectURL: revokeUrl })
    const klick = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})

    rendere()
    await screen.findByText('OPOS-M-0001')
    fireEvent.change(screen.getByLabelText('Stichtag'), { target: { value: '2026-12-10' } })
    await user.click(screen.getByLabelText('nur überfällig'))
    await user.click(screen.getByRole('button', { name: 'CSV exportieren' }))

    await waitFor(() => expect(api.offenePostenExport).toHaveBeenCalledWith({ objekt: 'o1', stichtag: '2026-12-10', nur_ueberfaellig: true }))
    await waitFor(() => expect(klick).toHaveBeenCalledTimes(1))
    expect(createUrl).toHaveBeenCalledWith(blob)
    expect(revokeUrl).toHaveBeenCalledWith('blob:x')
  })

  it('CSV-Fehler wird mehrzeilig angezeigt', async () => {
    const user = userEvent.setup()
    const e = new AxiosError('x')
    e.response = { status: 400, data: { error: 'Export fehlgeschlagen\nStichtag ungültig' }, statusText: '', headers: {}, config: {} as never }
    api.offenePostenExport.mockRejectedValue(e)
    rendere()
    await screen.findByText('OPOS-M-0001')
    await user.click(screen.getByRole('button', { name: 'CSV exportieren' }))
    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toBe('Export fehlgeschlagen\nStichtag ungültig')
    expect(alert.className).toContain('whitespace-pre-line')
  })

  it('Guthaben-Abschnitt mit Warnhinweis (J2) und Summe', async () => {
    rendere()
    expect(await screen.findByText('Guthaben auf steuerpflichtigen Verträgen')).toBeInTheDocument()
    expect(screen.getByText(MIETER_GUTHABEN_WARNUNG)).toBeInTheDocument()
    expect(MIETER_GUTHABEN_WARNUNG).toContain('Steuerberater')
    const tabelle = await screen.findByRole('table', { name: 'Guthaben' })
    expect(within(tabelle).getByText('Gerda Gewerbe')).toBeInTheDocument()
    expect(tabelle).toHaveTextContent(/238,00/)
    expect(tabelle).toHaveTextContent('19.00 %')
    expect(within(tabelle).getByText('Summe Guthaben')).toBeInTheDocument()
  })

  it('leeres Guthaben: Hinweis statt Zeilen', async () => {
    api.guthabenUebersicht.mockResolvedValue({ ...GUTHABEN, guthaben: [], summe_guthaben: '0.00' })
    rendere()
    expect(await screen.findByText('Kein Guthaben auf steuerpflichtigen Verträgen')).toBeInTheDocument()
  })

  it('Mahnwesen-Hinweis', async () => {
    rendere()
    expect(screen.getByText(MIETER_OP_MAHNHINWEIS)).toBeInTheDocument()
    expect(MIETER_OP_MAHNHINWEIS).not.toMatch(/folgt/)
    expect(MIETER_OP_MAHNHINWEIS).toMatch(/Freigabe-Schalter/)
    expect(screen.getByRole('link', { name: MIETER_OP_MAHNLINK_TEXT })).toHaveAttribute('href', '/buchhaltung/mahnwesen-mieter')
    await screen.findByText('OPOS-M-0001')
  })

  it('Ladefehler wird angezeigt', async () => {
    const e = new AxiosError('x')
    e.response = { status: 400, data: { error: 'Objekt unbekannt' }, statusText: '', headers: {}, config: {} as never }
    api.offenePosten.mockRejectedValue(e)
    rendere()
    expect(await screen.findByText('Objekt unbekannt')).toBeInTheDocument()
  })

  it('WEG-Objekt: Hinweis, kein Backend-Aufruf', () => {
    useObjektStore.setState({ selectedTyp: 'WEG' })
    rendere()
    expect(screen.getByText(/nur für Zinshaus- \(ZH\) und SEV-Objekte/)).toBeInTheDocument()
    expect(api.offenePosten).not.toHaveBeenCalled()
    expect(api.guthabenUebersicht).not.toHaveBeenCalled()
  })

  it('SEV-Objekt ist zulässig', async () => {
    useObjektStore.setState({ selectedTyp: 'SEV' })
    rendere()
    expect(await screen.findByText('OPOS-M-0001')).toBeInTheDocument()
  })

  it('ohne Objekt: Auswahl-Hinweis', () => {
    useObjektStore.setState({ selectedId: null, selectedTyp: null })
    rendere()
    expect(screen.getByText(/Bitte zuerst ein Objekt/)).toBeInTheDocument()
    expect(api.offenePosten).not.toHaveBeenCalled()
  })
})

describe('MieterOffenePosten — Nebenforderungen (Stufe 4d)', () => {
  it('kennzeichnet Mahngebühr, Verzugszinsen und Rücklastschriftgebühr mit Typ-Badge; Miete bleibt ohne', async () => {
    const basis = OP.posten[0]
    api.offenePosten.mockResolvedValue({
      ...OP,
      posten: [
        { ...basis, opos_nr: 'OPOS-M-0001', typ: 'miete' },
        { ...basis, sollstellung_id: 's3', opos_nr: 'OPOS-M-0003', typ: 'mahngebuehr' },
        { ...basis, sollstellung_id: 's4', opos_nr: 'OPOS-M-0004', typ: 'verzugszinsen' },
        { ...basis, sollstellung_id: 's5', opos_nr: 'OPOS-M-0005', typ: 'ruecklastschriftgebuehr' },
      ],
    })
    rendere()
    const zeile = async (nr: string) => (await screen.findByText(nr)).closest('tr') as HTMLElement
    expect(within(await zeile('OPOS-M-0003')).getByTestId('nebenforderung-badge')).toHaveTextContent('Mahngebühr')
    expect(within(await zeile('OPOS-M-0004')).getByTestId('nebenforderung-badge')).toHaveTextContent('Verzugszinsen')
    expect(within(await zeile('OPOS-M-0005')).getByTestId('nebenforderung-badge')).toHaveTextContent('Rücklastschriftgebühr')
    expect(within(await zeile('OPOS-M-0001')).queryByTestId('nebenforderung-badge')).not.toBeInTheDocument()
  })
})
