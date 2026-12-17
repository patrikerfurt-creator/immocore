import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, within, fireEvent } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { UStVoranmeldung } from './UStVoranmeldung'
import { ustFinanzamtZahlungApi, ustVoranmeldungApi } from '../../api/ustVoranmeldung'
import type { UStAuswertung } from '../../api/ustVoranmeldung'
import { useObjektStore } from '../../stores/objekt'

vi.mock('../../api/ustVoranmeldung', () => ({
  ustVoranmeldungApi: {
    auswertung: vi.fn(), auswertungExport: vi.fn(), vorschau: vi.fn(), liste: vi.fn(), detail: vi.fn(),
    verbuchen: vi.fn(), stornieren: vi.fn(), berichtigen: vi.fn(),
  },
  ustFinanzamtZahlungApi: { liste: vi.fn(), stornieren: vi.fn() },
}))

const api = vi.mocked(ustVoranmeldungApi)
const zApi = vi.mocked(ustFinanzamtZahlungApi)

// Zeilenart `davon` je Satz (Stufe 4f-5a, Saldovortrag steuerpflichtiger Verträge, Ist-Zahlung): Kz 81 und Kz 86.
const DAVON_81 = 'davon Saldovortrag (Altbestand, im Zahlungsmonat; offene Frage S7)'
const AUSWERTUNG: UStAuswertung = {
  objekte: [{ id: 'o1', bezeichnung: 'Haus Test', objektnummer: 'H1', objekt_typ: 'ZH', umsatzsteuer_pflichtig: true, versteuerung: 'ist' }],
  von: '2027-03-01', bis: '2027-03-31', zeitraum_art: 'monat',
  zeilen: [
    { kz: '81', bezeichnung: 'Lieferungen und sonstige Leistungen zu 19 %', art: 'kennzahl', bemessungsgrundlage: '840.00', bemessungsgrundlage_exakt: '840.34', steuer: '159.66', steuer_elster: '159.60', ust_satz: '19.00', quelle: 'Hauptbuch: Erlösbuchungen' },
    { kz: '81', bezeichnung: DAVON_81, art: 'davon', bemessungsgrundlage: '840.00', bemessungsgrundlage_exakt: '840.34', steuer: '159.66', steuer_elster: null, ust_satz: '19.00', quelle: 'Zahlungsbuchungen, die über MietZahlungZuordnung zugeordnet sind' },
    { kz: '86', bezeichnung: 'Lieferungen und sonstige Leistungen zu 7 %', art: 'kennzahl', bemessungsgrundlage: '100.00', bemessungsgrundlage_exakt: '100.00', steuer: '7.00', steuer_elster: '7.00', ust_satz: '7.00', quelle: 'Hauptbuch: Erlösbuchungen' },
    { kz: '48', bezeichnung: 'Steuerfreie Umsätze', art: 'kennzahl', bemessungsgrundlage: '5000.00', bemessungsgrundlage_exakt: '5000.00', steuer: null, steuer_elster: null, ust_satz: null, quelle: 'Hauptbuch: steuerfrei' },
    { kz: '48', bezeichnung: 'davon Saldovortrag (Altbestand)', art: 'davon', bemessungsgrundlage: '1200.00', bemessungsgrundlage_exakt: '1200.00', steuer: null, steuer_elster: null, ust_satz: null, quelle: 'Zahlungsbuchungen' },
  ],
  abstimmungen: [], nachmeldungen: [],
  j2: { stichtag: '2027-03-31', hinweis: '', ist: [], soll: [], summe_ust_ist: '0.00', summe_ust_soll: '0.00' },
  hinweise: [], warnungen: [],
  offene_fragen: ['S7: Gehört die Umsatzsteuer auf den Altbestand eines Saldovortrags steuerpflichtiger Verträge in Kz 81/86?'],
  frist: '2027-04-10', frist_dauerfristverlaengerung: '2027-05-10',
}

beforeEach(() => {
  vi.clearAllMocks()
  useObjektStore.setState({ selectedId: 'o1', selectedName: 'Haus Test', selectedNummer: 'H1', selectedTyp: 'ZH' })
  api.auswertung.mockResolvedValue(AUSWERTUNG)
  api.vorschau.mockResolvedValue({
    auswertung: AUSWERTUNG, vorschau_hash: 'h', ust_betrag: '166.66', vorsteuer_betrag: '0.00', zahllast: '166.66',
    verbuchbar: true, hindernisse: [], hinweise: [],
  })
  api.liste.mockResolvedValue([])
  zApi.liste.mockResolvedValue([])
})

describe('UStVoranmeldung — Zeile „davon Saldovortrag“ je Satz (steuerpflichtige Verträge)', () => {
  it('rendert die davon-Zeile unter Kz 81 mit Bemessungsgrundlage und Steuer; Kz-48-davon bleibt unverändert', async () => {
    const user = userEvent.setup()
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(<QueryClientProvider client={qc}><UStVoranmeldung /></QueryClientProvider>)
    await user.selectOptions(screen.getByLabelText('Zeitraumart'), 'monat')
    await user.selectOptions(screen.getByLabelText('Monat'), '3')
    fireEvent.change(screen.getByLabelText('Jahr'), { target: { value: '2027' } })
    await user.click(screen.getByRole('button', { name: 'Auswerten' }))

    const tabelle = await screen.findByRole('table', { name: 'Kennzahlen' })
    const davonZeilen = within(tabelle).getAllByTestId('ust-zeile-davon')
    expect(davonZeilen).toHaveLength(2)

    const davon81 = within(tabelle).getByText(DAVON_81).closest('tr')!
    expect(davon81).toHaveAttribute('data-kz', '81')
    expect(within(davon81).getByText('840,00 €')).toBeInTheDocument()
    expect(within(davon81).getByText('159,66 €')).toBeInTheDocument()
    expect(davon81.querySelector('td')).toHaveTextContent('')          // Kz-Spalte der davon-Zeile bleibt leer

    const davon48 = within(tabelle).getByText('davon Saldovortrag (Altbestand)').closest('tr')!
    expect(davon48).toHaveAttribute('data-kz', '48')
    expect(within(davon48).getByText('1.200,00 €')).toBeInTheDocument()
  })
})
