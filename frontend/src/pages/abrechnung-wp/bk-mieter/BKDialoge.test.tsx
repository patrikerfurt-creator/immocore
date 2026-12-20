import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, within, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { mietBkAbrechnungApi } from '../../../api/mietBkAbrechnung'
import {
  BKAltsystemVzDialog, BKExterneVerteilungDialog, BKKostenpositionDialog, BKZuruecksetzenDialog, type ExternerVertrag,
} from './BKDialoge'
import { kostenartenListe, mieter } from './bkMieter.testdaten'
import type { BKKostenposition } from '../../../api/mietBkAbrechnung'

vi.mock('../../../api/mietBkAbrechnung', () => ({
  mietBkAbrechnungApi: {
    positionAnlegen: vi.fn(), externeVerteilung: vi.fn(), altsystemVorauszahlung: vi.fn(), zuruecksetzen: vi.fn(),
  },
}))
const api = vi.mocked(mietBkAbrechnungApi)

function rendere(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>)
}

const POSITION = {
  id: 'p1', abrechnung: 'ab1', kostenart: 'ka1', kostenart_code: 'heizung', kostenart_bezeichnung: 'Heizung', kontonummer: '50300',
  bezeichnung: 'Heizkosten Techem', quelle: 'extern_heizkosten', betrag_netto: '1000.00', ust_beleg: '190.00', betrag_brutto: '1190.00',
  vorsteuer_kz_info: '', schluessel: 'extern', umlegen: true, begruendung: 'Abrechnung', herkunft: {}, erstellt_von: 1, erstellt_am: '2027-01-01T00:00:00Z',
} as BKKostenposition
const VERTRAEGE: ExternerVertrag[] = [
  { mietvertrag: 'mv1', vertragsnummer: 'MV-1', mieter_name: 'Max Mieter', einheit_nr: '1' },
  { mietvertrag: 'mv2', vertragsnummer: 'MV-2', mieter_name: 'Erika Muster', einheit_nr: '2' },
]

beforeEach(() => { vi.clearAllMocks() })

describe('BKKostenpositionDialog', () => {
  it('Speichern bleibt ohne Begründung (mind. 10 Zeichen) deaktiviert, danach sendet es die Position', async () => {
    const user = userEvent.setup()
    const onGespeichert = vi.fn()
    const onClose = vi.fn()
    api.positionAnlegen.mockResolvedValue({} as never)
    rendere(<BKKostenpositionDialog abrechnungId="ab1" kostenarten={kostenartenListe()} onClose={onClose} onGespeichert={onGespeichert} />)
    const speichern = screen.getByTestId('bk-position-speichern')
    expect(speichern).toBeDisabled()
    await user.selectOptions(screen.getByLabelText('Kostenart'), 'ka1')
    await user.type(screen.getByLabelText('Bezeichnung'), 'Hausmeister')
    await user.type(screen.getByLabelText('Netto (€)'), '1000,00')
    await user.type(screen.getByLabelText('USt laut Beleg (€)'), '190,00')
    expect(screen.getByTestId('bk-pos-brutto')).toHaveTextContent('1.190,00')
    await user.type(screen.getByLabelText('Begründung (Pflicht)'), 'kurz')
    expect(speichern).toBeDisabled()
    await user.type(screen.getByLabelText('Begründung (Pflicht)'), ' und jetzt lang genug')
    expect(speichern).toBeEnabled()
    await user.click(speichern)
    await waitFor(() => expect(api.positionAnlegen).toHaveBeenCalledTimes(1))
    expect(api.positionAnlegen).toHaveBeenCalledWith('ab1', expect.objectContaining({
      kostenart: 'ka1', bezeichnung: 'Hausmeister', betrag_netto: '1000.00', ust_beleg: '190.00', schluessel: 'flaeche', quelle: 'manuell',
    }))
    await waitFor(() => expect(onGespeichert).toHaveBeenCalled())
    expect(onClose).toHaveBeenCalled()
  })

  it('Quelle Heizkosten Messdienst setzt die Schlüsselart auf „Extern“; ungültiges Konto wird nicht gesendet', async () => {
    const user = userEvent.setup()
    rendere(<BKKostenpositionDialog abrechnungId="ab1" kostenarten={kostenartenListe()} onClose={vi.fn()} />)
    await user.selectOptions(screen.getByLabelText('Quelle'), 'extern_heizkosten')
    expect(screen.getByLabelText('Schlüsselart')).toHaveValue('extern')
    await user.selectOptions(screen.getByLabelText('Kostenart'), 'ka1')
    await user.type(screen.getByLabelText('Bezeichnung'), 'Heizung')
    await user.type(screen.getByLabelText('Netto (€)'), '10')
    await user.type(screen.getByLabelText('Kostenkonto (optional, 50000 bis 55999)'), '12345')
    await user.type(screen.getByLabelText('Begründung (Pflicht)'), 'Beleg des Messdienstes')
    await user.click(screen.getByTestId('bk-position-speichern'))
    expect(api.positionAnlegen).not.toHaveBeenCalled()
    expect(screen.getByRole('alert')).toHaveTextContent('50000 bis 55999')
  })

  it('Backend-Fehler bleibt im Dialog sichtbar', async () => {
    const user = userEvent.setup()
    api.positionAnlegen.mockRejectedValue({ response: { status: 409, data: { error: 'Die Abrechnung ist verbucht.', code: 'status' } } })
    rendere(<BKKostenpositionDialog abrechnungId="ab1" kostenarten={kostenartenListe()} onClose={vi.fn()} />)
    await user.selectOptions(screen.getByLabelText('Kostenart'), 'ka1')
    await user.type(screen.getByLabelText('Bezeichnung'), 'X')
    await user.type(screen.getByLabelText('Netto (€)'), '10')
    await user.type(screen.getByLabelText('Begründung (Pflicht)'), 'lange genug begründet')
    await user.click(screen.getByTestId('bk-position-speichern'))
    expect(await screen.findByText(/Die Abrechnung ist verbucht\./)).toBeInTheDocument()
  })
})

describe('BKExterneVerteilungDialog', () => {
  it('zeigt Summe und Rest (Vermieteranteil) laufend und sendet Netto/Brutto je Vertrag', async () => {
    const user = userEvent.setup()
    api.externeVerteilung.mockResolvedValue({} as never)
    rendere(<BKExterneVerteilungDialog abrechnungId="ab1" position={POSITION} vertraege={VERTRAEGE} onClose={vi.fn()} />)
    const summe = screen.getByTestId('bk-ev-summe')
    expect(summe).toHaveTextContent('Summe brutto 0,00 €')
    expect(summe).toHaveTextContent('Rest (Vermieteranteil) 1.190,00 €')
    await user.type(screen.getByLabelText('Netto MV-1'), '300,00')
    await user.type(screen.getByLabelText('Brutto MV-1'), '357,00')
    expect(summe).toHaveTextContent('Summe brutto 357,00 €')
    expect(summe).toHaveTextContent('Rest (Vermieteranteil) 833,00 €')
    expect(screen.getByTestId('bk-ev-speichern')).toBeDisabled()
    await user.type(screen.getByLabelText('Begründung (Pflicht)'), 'Abrechnung des Messdienstes')
    await user.click(screen.getByTestId('bk-ev-speichern'))
    await waitFor(() => expect(api.externeVerteilung).toHaveBeenCalledTimes(1))
    expect(api.externeVerteilung).toHaveBeenCalledWith('ab1', 'p1', {
      verteilung: { mv1: { betrag_netto: '300.00', betrag_brutto: '357.00' } }, begruendung: 'Abrechnung des Messdienstes',
    })
  })

  it('ist aus der gespeicherten Verteilung vorbelegt; „Verteilung entfernen“ sendet ein leeres Objekt', async () => {
    const user = userEvent.setup()
    api.externeVerteilung.mockResolvedValue({} as never)
    const mitVerteilung = {
      ...POSITION,
      herkunft: { externe_verteilung: { je_vertrag: { mv2: { betrag_netto: '500.00', betrag_brutto: '595.00' } }, begruendung: 'Vorjahr übernommen' } },
    } as BKKostenposition
    rendere(<BKExterneVerteilungDialog abrechnungId="ab1" position={mitVerteilung} vertraege={VERTRAEGE} onClose={vi.fn()} />)
    expect(screen.getByLabelText('Brutto MV-2')).toHaveValue('595,00')
    expect(screen.getByLabelText('Netto MV-1')).toHaveValue('')
    await user.click(screen.getByTestId('bk-ev-entfernen'))
    await waitFor(() => expect(api.externeVerteilung).toHaveBeenCalledWith('ab1', 'p1', { verteilung: {}, begruendung: '' }))
  })

  it('ohne gespeicherte Verteilung gibt es kein „Entfernen“; Summe über dem Positionsbetrag zeigt einen Hinweis; Brutto unter Netto ist ein Fehler', async () => {
    const user = userEvent.setup()
    rendere(<BKExterneVerteilungDialog abrechnungId="ab1" position={POSITION} vertraege={VERTRAEGE} onClose={vi.fn()} />)
    expect(screen.queryByTestId('bk-ev-entfernen')).not.toBeInTheDocument()
    await user.type(screen.getByLabelText('Netto MV-1'), '1800')
    await user.type(screen.getByLabelText('Brutto MV-1'), '2000')
    expect(screen.getByTestId('bk-ev-hinweis')).toHaveTextContent('übersteigt')
    await user.clear(screen.getByLabelText('Brutto MV-1'))
    await user.clear(screen.getByLabelText('Netto MV-1'))
    await user.type(screen.getByLabelText('Netto MV-1'), '100')
    await user.type(screen.getByLabelText('Brutto MV-1'), '50')
    await user.type(screen.getByLabelText('Begründung (Pflicht)'), 'Abrechnung des Messdienstes')
    await user.click(screen.getByTestId('bk-ev-speichern'))
    expect(api.externeVerteilung).not.toHaveBeenCalled()
    expect(screen.getByRole('alert')).toHaveTextContent('Bruttobetrag darf nicht unter dem Nettobetrag')
  })
})

describe('BKAltsystemVzDialog', () => {
  it('steuerpflichtig: Netto und USt, Begründung Pflicht', async () => {
    const user = userEvent.setup()
    api.altsystemVorauszahlung.mockResolvedValue({} as never)
    rendere(<BKAltsystemVzDialog abrechnungId="ab1" mieter={mieter({ umsatzsteuer_option: true, ust_satz: '19.00' })} onClose={vi.fn()} />)
    expect(screen.getByLabelText('USt (€)')).toBeEnabled()
    await user.type(screen.getByLabelText('Netto (€)'), '100')
    await user.type(screen.getByLabelText('USt (€)'), '19')
    expect(screen.getByTestId('bk-altsystem-speichern')).toBeDisabled()
    await user.type(screen.getByLabelText('Begründung (Pflicht)'), 'Zahlungen vor der Umstellung')
    await user.click(screen.getByTestId('bk-altsystem-speichern'))
    await waitFor(() => expect(api.altsystemVorauszahlung).toHaveBeenCalledWith('ab1', {
      mietvertrag: 'mv1', netto: '100.00', ust: '19.00', begruendung: 'Zahlungen vor der Umstellung',
    }))
  })

  it('steuerfrei: USt gesperrt mit Hinweis § 14c, kein 0,00 im Feld; 0/0 ohne Begründung ist erlaubt', async () => {
    const user = userEvent.setup()
    api.altsystemVorauszahlung.mockResolvedValue({} as never)
    rendere(<BKAltsystemVzDialog abrechnungId="ab1" mieter={mieter({ umsatzsteuer_option: false })} onClose={vi.fn()} />)
    const ust = screen.getByLabelText('USt (€)')
    expect(ust).toBeDisabled()
    expect(ust).toHaveValue('')
    expect(screen.getByTestId('bk-altsystem-steuerfrei')).toHaveTextContent('§ 14c UStG')
    expect(screen.getByLabelText('Betrag (€)')).toBeInTheDocument()
    // Beide Beträge 0/leer: Begründung nicht nötig.
    expect(screen.getByTestId('bk-altsystem-speichern')).toBeEnabled()
    await user.click(screen.getByTestId('bk-altsystem-speichern'))
    await waitFor(() => expect(api.altsystemVorauszahlung).toHaveBeenCalledWith('ab1', { mietvertrag: 'mv1', netto: '0.00', ust: '0.00', begruendung: '' }))
  })

  it('„Eintrag entfernen“ sendet 0/0 ohne Begründung und ist nur bei vorhandenem Eintrag sichtbar', async () => {
    const user = userEvent.setup()
    api.altsystemVorauszahlung.mockResolvedValue({} as never)
    const { unmount } = rendere(<BKAltsystemVzDialog abrechnungId="ab1" mieter={mieter()} onClose={vi.fn()} />)
    expect(screen.queryByTestId('bk-altsystem-entfernen')).not.toBeInTheDocument()
    unmount()
    rendere(<BKAltsystemVzDialog abrechnungId="ab1" mieter={mieter({ vz_altsystem_netto: '50.00', vz_altsystem_begruendung: 'alt' })} onClose={vi.fn()} />)
    expect(screen.getByLabelText('Betrag (€)')).toHaveValue('50,00')
    await user.click(screen.getByTestId('bk-altsystem-entfernen'))
    await waitFor(() => expect(api.altsystemVorauszahlung).toHaveBeenCalledWith('ab1', { mietvertrag: 'mv1', netto: '0.00', ust: '0.00', begruendung: '' }))
  })
})

describe('BKZuruecksetzenDialog', () => {
  it('erklärt die Folgen und setzt nach der Bestätigung zurück', async () => {
    const user = userEvent.setup()
    const onZurueckgesetzt = vi.fn()
    api.zuruecksetzen.mockResolvedValue({} as never)
    rendere(<BKZuruecksetzenDialog abrechnungId="ab1" onClose={vi.fn()} onZurueckgesetzt={onZurueckgesetzt} />)
    const dialog = screen.getByRole('dialog')
    expect(within(dialog).getByText(/Die Mieterabrechnungen werden verworfen; Kosten, Positionen und Altsystem-Vorauszahlungen bleiben/)).toBeInTheDocument()
    expect(api.zuruecksetzen).not.toHaveBeenCalled()
    await user.click(within(dialog).getByTestId('bk-bestaetigen'))
    await waitFor(() => expect(api.zuruecksetzen).toHaveBeenCalledWith('ab1'))
    await waitFor(() => expect(onZurueckgesetzt).toHaveBeenCalled())
  })

  it('Fehler des Backends (409) bleibt im Dialog', async () => {
    const user = userEvent.setup()
    api.zuruecksetzen.mockRejectedValue({ response: { status: 409, data: { error: 'Nur berechnet oder geprüft.', code: 'status' } } })
    rendere(<BKZuruecksetzenDialog abrechnungId="ab1" onClose={vi.fn()} />)
    await user.click(screen.getByTestId('bk-bestaetigen'))
    expect(await screen.findByRole('alert')).toHaveTextContent('Nur berechnet oder geprüft.')
  })
})
