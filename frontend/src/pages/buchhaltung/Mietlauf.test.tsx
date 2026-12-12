import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { AxiosError } from 'axios'
import { Mietlauf, MIETLAUF_ZAHLUNG_HINWEIS } from './Mietlauf'
import { mietSollstellungApi } from '../../api/mietSollstellung'
import type { MietLauf, MietSimulation, MietSollstellung } from '../../api/mietSollstellung'
import { useObjektStore } from '../../stores/objekt'

vi.mock('../../api/mietSollstellung', () => ({
  mietSollstellungApi: {
    laeufe: vi.fn(),
    simulieren: vi.fn(),
    ausfuehren: vi.fn(),
    laufStornieren: vi.fn(),
    sollstellungen: vi.fn(),
    sollstellungStornieren: vi.fn(),
  },
}))

const api = vi.mocked(mietSollstellungApi)

function axiosFehler(error: string) {
  const e = new AxiosError('Request failed with status code 400')
  e.response = { status: 400, data: { error }, statusText: '', headers: {}, config: {} as never }
  return e
}

function berechnung(netto: string, ust: string, brutto: string, teilmonat = false) {
  return {
    periode: '2026-12-01', leistung_von: '2026-12-01', leistung_bis: '2026-12-31',
    tage_anteil: teilmonat ? 15 : 31, tage_monat: 31, teilmonat,
    positionen: [], summe_netto: netto, summe_ust: ust, summe_brutto: brutto,
  }
}

const SIM: MietSimulation = {
  objekt_id: 'o1', periode: '2026-12', anzahl: 2,
  summe_netto: '1700.00', summe_ust: '228.00', summe_brutto: '1928.00',
  vertraege: [
    {
      mietvertrag_id: 'mv1', vertragsnummer: 'MV-1', mieter: 'Max Mieter', einheit: '1',
      status: 'ok', meldung: '', buchungsmethode: 'soll', berechnung: berechnung('1000.00', '190.00', '1190.00'),
    },
    {
      mietvertrag_id: 'mv2', vertragsnummer: 'MV-2', mieter: 'Gerda Gewerbe', einheit: '2',
      status: 'hinweis', meldung: 'Einzug im Monat', buchungsmethode: 'ist', berechnung: berechnung('700.00', '38.00', '738.00', true),
    },
    {
      mietvertrag_id: 'mv3', vertragsnummer: 'MV-3', mieter: 'Fritz Fehler', einheit: '3',
      status: 'fehler', meldung: 'Kein Erlöskonto', buchungsmethode: null, berechnung: null,
    },
  ],
  fehler: [], hinweise: [],
}

const NUR_FEHLER: MietSimulation = {
  ...SIM, anzahl: 0, summe_netto: '0.00', summe_ust: '0.00', summe_brutto: '0.00',
  vertraege: [SIM.vertraege[2]],
}

const LAUF: MietLauf = {
  id: 'l1', objekt_id: 'o1', objekt_bezeichnung: 'Haus', periode: '2026-11-01', status: 'commited',
  anzahl: 2, summe_brutto: '1928.00',
  fehler_details: [
    { art: 'fehler', mietvertrag_id: 'mv3', vertragsnummer: 'MV-3', mieter: 'Fritz Fehler', einheit: '3', meldung: 'Kein Erlöskonto' },
    { art: 'hinweis', mietvertrag_id: 'mv2', vertragsnummer: 'MV-2', mieter: 'Gerda Gewerbe', einheit: '2', meldung: 'Teilmonat' },
  ],
  erstellt_am: '2026-11-01T08:00:00Z', erstellt_von_name: 'Admin',
  storniert_am: null, storniert_von_name: null, storniert_grund: null,
}

const SS = {
  id: 's1', opos_nr: 'OPOS-0001', mieter_name: 'Max Mieter', einheit_nr: '1',
  summe_netto: '1000.00', summe_ust: '190.00', summe_brutto: '1190.00', status: 'offen', storniert_grund: null,
} as unknown as MietSollstellung

function rendere() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}><Mietlauf /></QueryClientProvider>)
}

function setzePeriode() {
  fireEvent.change(screen.getByLabelText('Periode (Monat/Jahr)'), { target: { value: '2026-12' } })
}

beforeEach(() => {
  vi.clearAllMocks()
  useObjektStore.setState({ selectedId: 'o1', selectedName: 'Haus', selectedNummer: 'H1', selectedTyp: 'ZH' })
  api.laeufe.mockResolvedValue([LAUF])
  api.sollstellungen.mockResolvedValue([SS])
  api.simulieren.mockResolvedValue(SIM)
})

describe('Mietlauf — Zugang', () => {
  it('zeigt den Zahlungs-Hinweis deutlich (Zahlungseingang möglich, Rest gesperrt)', async () => {
    rendere()
    expect(screen.getByText(MIETLAUF_ZAHLUNG_HINWEIS)).toBeInTheDocument()
    expect(MIETLAUF_ZAHLUNG_HINWEIS).not.toMatch(/Stufe 4/)
    expect(MIETLAUF_ZAHLUNG_HINWEIS).toContain('Abgang und manuelle Buchungen sind für Mieterkonten nicht möglich')
    expect(MIETLAUF_ZAHLUNG_HINWEIS).toContain('Saldovortrag')
    expect(MIETLAUF_ZAHLUNG_HINWEIS).not.toContain('Abgang, Saldovortrag')
    expect(MIETLAUF_ZAHLUNG_HINWEIS).not.toContain('folgt')
    expect(await screen.findByText('Bisherige Läufe')).toBeInTheDocument()
  })

  it('WEG-Objekt: nicht nutzbar, kein Backend-Aufruf', () => {
    useObjektStore.setState({ selectedTyp: 'WEG' })
    rendere()
    expect(screen.getByText(/nur für Zinshaus- \(ZH\) und SEV-Objekte/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Vorschau' })).not.toBeInTheDocument()
    expect(api.laeufe).not.toHaveBeenCalled()
  })

  it('ohne Objekt: Auswahlhinweis', () => {
    useObjektStore.setState({ selectedId: null, selectedTyp: null })
    rendere()
    expect(screen.getByText(/Bitte zuerst ein Objekt/)).toBeInTheDocument()
  })

  it('SEV-Objekt ist nutzbar', async () => {
    useObjektStore.setState({ selectedTyp: 'SEV' })
    rendere()
    expect(screen.getByRole('button', { name: 'Vorschau' })).toBeInTheDocument()
    expect(await screen.findByText('Bisherige Läufe')).toBeInTheDocument()
  })

  it('Periode ist standardmäßig der aktuelle Monat', () => {
    rendere()
    const d = new Date()
    const erwartet = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`
    expect(screen.getByLabelText('Periode (Monat/Jahr)')).toHaveValue(erwartet)
  })
})

describe('Mietlauf — Vorschau und Ausführen', () => {
  it('Vorschau zeigt Zeilen, Status-Badges, Teilmonat, Summen und Buchungsmethoden', async () => {
    const user = userEvent.setup()
    rendere()
    setzePeriode()
    await user.click(screen.getByRole('button', { name: 'Vorschau' }))

    expect(api.simulieren).toHaveBeenCalledWith({ objekt: 'o1', periode: '2026-12' })
    expect(await screen.findByText('Max Mieter')).toBeInTheDocument()
    expect(screen.getByText('Gerda Gewerbe')).toBeInTheDocument()
    expect(screen.getByText('OK')).toBeInTheDocument()
    expect(screen.getByText('Hinweis')).toBeInTheDocument()
    expect(screen.getByText('Fehler', { selector: 'span' })).toBeInTheDocument()
    expect(screen.getByText('Kein Erlöskonto')).toBeInTheDocument()
    expect(screen.getByText('Teilmonat: 15/31 Tage')).toBeInTheDocument()

    const summe = screen.getByText(/^Summe \(2 Sollstellungen\)/).closest('tr') as HTMLElement
    expect(within(summe).getByText(/1\.700,00/)).toBeInTheDocument()
    expect(within(summe).getByText(/228,00/)).toBeInTheDocument()
    expect(within(summe).getByText(/1\.928,00/)).toBeInTheDocument()

    expect(screen.getByText('Soll-Versteuerung: wird sofort gebucht')).toBeInTheDocument()
    expect(screen.getByText('Ist-Versteuerung: nur Nebenbuch')).toBeInTheDocument()
  })

  it('Ausführen ist erst nach einer Vorschau möglich', async () => {
    const user = userEvent.setup()
    rendere()
    const btn = screen.getByRole('button', { name: 'Sollstellung ausführen' })
    expect(btn).toBeDisabled()
    setzePeriode()
    await user.click(screen.getByRole('button', { name: 'Vorschau' }))
    await screen.findByText('Max Mieter')
    expect(btn).toBeEnabled()
  })

  it('Ausführen bleibt gesperrt, wenn die Vorschau nur aus Fehlern besteht', async () => {
    api.simulieren.mockResolvedValue(NUR_FEHLER)
    const user = userEvent.setup()
    rendere()
    setzePeriode()
    await user.click(screen.getByRole('button', { name: 'Vorschau' }))
    await screen.findByText('Fritz Fehler')
    expect(screen.getByRole('button', { name: 'Sollstellung ausführen' })).toBeDisabled()
  })

  it('Periodenwechsel verwirft die Vorschau (Ausführen wieder gesperrt)', async () => {
    const user = userEvent.setup()
    rendere()
    setzePeriode()
    await user.click(screen.getByRole('button', { name: 'Vorschau' }))
    await screen.findByText('Max Mieter')
    fireEvent.change(screen.getByLabelText('Periode (Monat/Jahr)'), { target: { value: '2027-01' } })
    expect(screen.queryByText('Max Mieter')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Sollstellung ausführen' })).toBeDisabled()
  })

  it('Ausführen: Bestätigungsdialog, dann Ergebnis mit erzeugt, Fehler- und Hinweisliste', async () => {
    api.ausfuehren.mockResolvedValue({
      lauf: { ...LAUF, periode: '2026-12-01' }, erzeugt: 2,
      fehler: [{ art: 'fehler', mietvertrag_id: 'mv3', vertragsnummer: 'MV-3', mieter: 'Fritz Fehler', einheit: '3', meldung: 'Kein Erlöskonto' }],
      hinweise: [{ art: 'hinweis', mietvertrag_id: 'mv2', vertragsnummer: 'MV-2', mieter: 'Gerda Gewerbe', einheit: '2', meldung: 'Teilmonat 15/31' }],
    })
    const user = userEvent.setup()
    rendere()
    setzePeriode()
    await user.click(screen.getByRole('button', { name: 'Vorschau' }))
    await screen.findByText('Max Mieter')
    await user.click(screen.getByRole('button', { name: 'Sollstellung ausführen' }))

    const dialog = screen.getByRole('dialog', { name: 'Sollstellung ausführen' })
    expect(api.ausfuehren).not.toHaveBeenCalled()
    await user.click(within(dialog).getByRole('button', { name: 'Jetzt ausführen' }))

    expect(api.ausfuehren).toHaveBeenCalledWith({ objekt: 'o1', periode: '2026-12' })
    const erg = await screen.findByTestId('mietlauf-ergebnis')
    expect(within(erg).getByText(/2 Sollstellungen erzeugt/)).toBeInTheDocument()
    expect(within(erg).getByText('Fehler (1)')).toBeInTheDocument()
    expect(within(erg).getByText(/Kein Erlöskonto/)).toBeInTheDocument()
    expect(within(erg).getByText('Hinweise (1)')).toBeInTheDocument()
    expect(within(erg).getByText(/Teilmonat 15\/31/)).toBeInTheDocument()
    // Vorschau ist danach verbraucht
    expect(screen.getByRole('button', { name: 'Sollstellung ausführen' })).toBeDisabled()
  })

  it('Backend-Fehler (400) bei der Vorschau wird mehrzeilig dargestellt', async () => {
    api.simulieren.mockRejectedValue(axiosFehler('Zeile eins\nZeile zwei'))
    const user = userEvent.setup()
    rendere()
    setzePeriode()
    await user.click(screen.getByRole('button', { name: 'Vorschau' }))
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveClass('whitespace-pre-line')
    expect(alert.textContent).toContain('Zeile eins\nZeile zwei')
  })

  it('Backend-Fehler (400) beim Ausführen wird angezeigt', async () => {
    api.ausfuehren.mockRejectedValue(axiosFehler('Periode bereits ausgeführt\nBitte Lauf stornieren'))
    const user = userEvent.setup()
    rendere()
    setzePeriode()
    await user.click(screen.getByRole('button', { name: 'Vorschau' }))
    await screen.findByText('Max Mieter')
    await user.click(screen.getByRole('button', { name: 'Sollstellung ausführen' }))
    await user.click(screen.getByRole('button', { name: 'Jetzt ausführen' }))
    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toContain('Periode bereits ausgeführt\nBitte Lauf stornieren')
  })
})

describe('Mietlauf — Läufe und Storno', () => {
  it('listet Läufe mit Periode, Status, Anzahl, Summe brutto und Fehler-Anzahl', async () => {
    rendere()
    const zeile = (await screen.findByText('11/2026')).closest('tr') as HTMLElement
    expect(within(zeile).getByText('Ausgeführt')).toBeInTheDocument()
    expect(within(zeile).getByText('2')).toBeInTheDocument() // Anzahl
    expect(within(zeile).getByText(/1\.928,00/)).toBeInTheDocument()
    expect(within(zeile).getByText('1')).toBeInTheDocument() // Fehler (nur art=fehler)
    expect(api.laeufe).toHaveBeenCalledWith({ objekt: 'o1' })
  })

  it('Lauf-Storno braucht eine Begründung', async () => {
    api.laufStornieren.mockResolvedValue({ ...LAUF, status: 'storniert' })
    const user = userEvent.setup()
    rendere()
    await user.click(await screen.findByRole('button', { name: 'Lauf stornieren' }))
    const dialog = screen.getByRole('dialog', { name: 'Lauf 11/2026 stornieren' })
    const ok = within(dialog).getByRole('button', { name: 'Stornieren' })
    expect(ok).toBeDisabled()

    await user.type(within(dialog).getByLabelText('Begründung (Pflichtfeld)'), '   ')
    expect(ok).toBeDisabled() // nur Leerzeichen zählt nicht

    await user.type(within(dialog).getByLabelText('Begründung (Pflichtfeld)'), 'Falsche Periode')
    expect(ok).toBeEnabled()
    await user.click(ok)
    expect(api.laufStornieren).toHaveBeenCalledWith('l1', 'Falsche Periode')
    await vi.waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })

  it('Storno-Fehler vom Backend bleibt mehrzeilig im Dialog sichtbar', async () => {
    api.laufStornieren.mockRejectedValue(axiosFehler('Storno nicht möglich:\n- Zahlung vorhanden'))
    const user = userEvent.setup()
    rendere()
    await user.click(await screen.findByRole('button', { name: 'Lauf stornieren' }))
    const dialog = screen.getByRole('dialog')
    await user.type(within(dialog).getByLabelText('Begründung (Pflichtfeld)'), 'Test')
    await user.click(within(dialog).getByRole('button', { name: 'Stornieren' }))
    const text = await within(dialog).findByText(/Storno nicht möglich/)
    expect(text).toHaveClass('whitespace-pre-line')
    expect(text.textContent).toBe('Storno nicht möglich:\n- Zahlung vorhanden')
  })

  it('Lauf aufklappen zeigt Sollstellungen; Einzel-Storno mit Begründung', async () => {
    api.sollstellungStornieren.mockResolvedValue({ ...SS, status: 'storniert' })
    const user = userEvent.setup()
    rendere()
    await user.click(await screen.findByRole('button', { name: 'Sollstellungen' }))
    expect(api.sollstellungen).toHaveBeenCalledWith({ lauf: 'l1' })
    expect(await screen.findByText('OPOS-0001')).toBeInTheDocument()
    expect(screen.getByText('Max Mieter')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Sollstellung stornieren' }))
    const dialog = screen.getByRole('dialog', { name: 'Sollstellung OPOS-0001 stornieren' })
    expect(within(dialog).getByRole('button', { name: 'Stornieren' })).toBeDisabled()
    await user.type(within(dialog).getByLabelText('Begründung (Pflichtfeld)'), 'Doppelt erfasst')
    await user.click(within(dialog).getByRole('button', { name: 'Stornieren' }))
    expect(api.sollstellungStornieren).toHaveBeenCalledWith('s1', 'Doppelt erfasst')
  })

  it('stornierter Lauf hat keine Lauf-Storno-Aktion', async () => {
    api.laeufe.mockResolvedValue([{ ...LAUF, status: 'storniert', storniert_grund: 'x' }])
    rendere()
    expect(await screen.findByText('Storniert')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Lauf stornieren' })).not.toBeInTheDocument()
  })
})
