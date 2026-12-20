import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, within, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { mietBkAbrechnungApi } from '../../../api/mietBkAbrechnung'
import {
  BKAltsystemVzDialog, BKExterneVerteilungDialog, BKKorrekturDialog, BKKostenpositionDialog, BKStornoDialog, BKZuruecksetzenDialog, type ExternerVertrag,
} from './BKDialoge'
import { detail, kostenartenListe, mieter } from './bkMieter.testdaten'
import type { BKKostenposition } from '../../../api/mietBkAbrechnung'

vi.mock('../../../api/mietBkAbrechnung', () => ({
  mietBkAbrechnungApi: {
    positionAnlegen: vi.fn(), externeVerteilung: vi.fn(), altsystemVorauszahlung: vi.fn(), zuruecksetzen: vi.fn(), korrektur: vi.fn(), stornieren: vi.fn(),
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

describe('BKKorrekturDialog', () => {
  it('nennt V{n+1}, legt erst nach Bestätigung an und meldet die neue Version (201)', async () => {
    const user = userEvent.setup()
    const onAngelegt = vi.fn()
    const onClose = vi.fn()
    api.korrektur.mockResolvedValue(detail({ id: 'ab9', version: 3 }))
    rendere(<BKKorrekturDialog abrechnung={{ id: 'ab2', version: 2 }} onClose={onClose} onAngelegt={onAngelegt} />)
    expect(screen.getByTestId('bk-korrektur-text')).toHaveTextContent('neue Version V3 als Entwurf')
    expect(screen.getByTestId('bk-korrektur-text')).toHaveTextContent('V2 ersetzt')
    expect(screen.queryByLabelText(/Grund/)).not.toBeInTheDocument()   // N75: die API nimmt keinen Grund an
    expect(api.korrektur).not.toHaveBeenCalled()
    await user.click(screen.getByTestId('bk-korrektur-anlegen'))
    await waitFor(() => expect(api.korrektur).toHaveBeenCalledWith('ab2'))
    await waitFor(() => expect(onAngelegt).toHaveBeenCalledWith('ab9'))
    expect(onClose).toHaveBeenCalled()
  })

  it('409 (z. B. Folgeversion vorhanden) zeigt den Backend-Text, der Dialog bleibt offen', async () => {
    const user = userEvent.setup()
    const onAngelegt = vi.fn()
    api.korrektur.mockRejectedValue({ response: { status: 409, data: { error: 'Es gibt bereits eine Folgeversion.' } } })
    rendere(<BKKorrekturDialog abrechnung={{ id: 'ab2', version: 2 }} onClose={vi.fn()} onAngelegt={onAngelegt} />)
    await user.click(screen.getByTestId('bk-korrektur-anlegen'))
    expect(await screen.findByTestId('bk-fehler')).toHaveTextContent('Es gibt bereits eine Folgeversion.')
    expect(onAngelegt).not.toHaveBeenCalled()
  })
})

describe('BKStornoDialog', () => {
  const abr: { id: string; version: number; ersetzt_durch: string | null } = { id: 'ab2', version: 2, ersetzt_durch: null }
  const rendereStorno = (o: Partial<typeof abr> = {}, onClose = vi.fn()) =>
    rendere(<MemoryRouter><BKStornoDialog abrechnung={{ ...abr, ...o }} onClose={onClose} /></MemoryRouter>)

  it('Grund unter 10 Zeichen: deaktiviert; ab 10 Zeichen ruft es stornieren mit dem getrimmten Grund', async () => {
    const user = userEvent.setup()
    const onClose = vi.fn()
    api.stornieren.mockResolvedValue(detail({ status: 'storniert' }))
    rendereStorno({}, onClose)
    expect(screen.getByTestId('bk-storno-text')).toHaveTextContent('ganze Versionskette (V1…V2)')
    const knopf = screen.getByTestId('bk-storno-bestaetigen')
    expect(knopf).toBeDisabled()
    await user.type(screen.getByLabelText('Grund (Pflicht)'), '  kurz')
    expect(knopf).toBeDisabled()
    await user.type(screen.getByLabelText('Grund (Pflicht)'), 'er Grund  ')
    expect(knopf).toBeEnabled()
    await user.click(knopf)
    await waitFor(() => expect(api.stornieren).toHaveBeenCalledWith('ab2', 'kurzer Grund'))
    await waitFor(() => expect(onClose).toHaveBeenCalled())
  })

  it('409 storno_blockiert zeigt je Sperrcode einen verständlichen Text samt Meldung des Backends', async () => {
    const user = userEvent.setup()
    const onClose = vi.fn()
    api.stornieren.mockRejectedValue({
      response: {
        status: 409,
        data: {
          error: 'Das Storno ist nicht möglich.', code: 'storno_blockiert',
          hindernisse: [
            { code: 'storno_bezahlt', schwere: 'hindernis', konto: null, meldung: 'Nachzahlung OP-1: bereits 100,00 € gezahlt.' },
            { code: 'storno_gemahnt', schwere: 'hindernis', konto: null, meldung: 'Nachzahlung OP-2 ist gemahnt.' },
            { code: 'storno_verrechnet', schwere: 'hindernis', konto: null, meldung: 'Gutschrift BU-3 ist verrechnet.' },
            { code: 'storno_ausgezahlt', schwere: 'hindernis', konto: null, meldung: 'Gutschrift BU-4: 50,00 € ausgezahlt.' },
          ],
        },
      },
    })
    rendereStorno({}, onClose)
    await user.type(screen.getByLabelText('Grund (Pflicht)'), 'Falsche Verteilung')
    await user.click(screen.getByTestId('bk-storno-bestaetigen'))
    const liste = await screen.findByTestId('bk-storno-sperren')
    const punkte = within(liste).getAllByRole('listitem')
    expect(punkte).toHaveLength(4)
    expect(punkte[0]).toHaveTextContent('bereits ganz oder teilweise bezahlt')
    expect(punkte[0]).toHaveTextContent('Nachzahlung OP-1: bereits 100,00 € gezahlt.')
    expect(punkte[1]).toHaveTextContent('Mahnung')
    expect(punkte[2]).toHaveTextContent('Die Gutschrift ist bereits verrechnet.')
    expect(punkte[3]).toHaveTextContent('Aus dieser Gutschrift wurde bereits ausgezahlt.')
    expect(onClose).not.toHaveBeenCalled()
  })

  it('409 offener_nachfolger zeigt den Link auf den Korrekturentwurf', async () => {
    const user = userEvent.setup()
    api.stornieren.mockRejectedValue({ response: { status: 409, data: { error: 'Es gibt einen offenen Korrekturentwurf.', code: 'offener_nachfolger' } } })
    rendereStorno({ ersetzt_durch: 'ab3' })
    await user.type(screen.getByLabelText('Grund (Pflicht)'), 'Falsche Verteilung')
    await user.click(screen.getByTestId('bk-storno-bestaetigen'))
    expect(await screen.findByTestId('bk-storno-nachfolger')).toHaveAttribute('href', '/abrechnung-wp/bk-mieter/ab3')
    expect(screen.getByTestId('bk-storno-fehler')).toHaveTextContent('Erst den Korrekturentwurf löschen.')
  })

  it('409 schalter_aus: Text mit Präfix „Gesperrt:“', async () => {
    const user = userEvent.setup()
    api.stornieren.mockRejectedValue({ response: { status: 409, data: { error: 'Stornieren ist nicht freigeschaltet.', code: 'schalter_aus' } } })
    rendereStorno()
    await user.type(screen.getByLabelText('Grund (Pflicht)'), 'Falsche Verteilung')
    await user.click(screen.getByTestId('bk-storno-bestaetigen'))
    expect(await screen.findByTestId('bk-storno-fehler')).toHaveTextContent('Gesperrt: Stornieren ist nicht freigeschaltet.')
  })
})
