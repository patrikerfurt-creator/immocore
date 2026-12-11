import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, within, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { AxiosError } from 'axios'
import {
  MietRuecklastschriftBestaetigenDialog, BESTAETIGEN_BUCHEN_TEXT, BESTAETIGEN_VERKNUEPFEN_TEXT,
} from './MietRuecklastschriftBestaetigenDialog'
import { MietRuecklastschriftHinweise } from './MietRuecklastschriftHinweise'
import { mietRuecklastschriftHinweiseApi } from '../../api/mietRuecklastschriftHinweise'
import type {
  MietRlBestaetigenAntwort, MietRlBestaetigenVorschau, MietRlHinweis, MietRlHinweisErgebnis,
} from '../../api/mietRuecklastschriftHinweise'

vi.mock('../../api/mietRuecklastschriftHinweise', () => ({
  mietRuecklastschriftHinweiseApi: {
    liste: vi.fn(), detail: vi.fn(), verwerfen: vi.fn(), bestaetigenVorschau: vi.fn(), bestaetigen: vi.fn(),
  },
}))

const api = vi.mocked(mietRuecklastschriftHinweiseApi)

function hinweis(extra: Partial<MietRlHinweis> = {}): MietRlHinweis {
  return {
    id: 'h1', import_log_id: 'l1', objekt: { id: 'o1', bezeichnung: 'Haus A' }, konto_iban_maskiert: '…2051',
    e2e: '123456789012345', r_code: 'AM04', r_code_text: 'Guthaben auf dem Konto nicht ausreichend', r_zusatzinfo: '',
    betrag_original: '1428.00', betrag_buchung: '1428.00', gebuehr: '4.50', waehrung: 'EUR',
    buchungsdatum: '2027-03-03', valutadatum: '2027-03-03', ergebnis: 'eindeutig', ergebnis_anzeige: 'Eindeutig zugeordnet',
    begruendung: 'Genau eine Lastschrift-Zahlung passt.', status: 'offen', status_anzeige: 'Offen',
    miet_zahlung: {
      id: 'z1', belegnr: 'MZ-2027-000001', mieter_name: 'Erika Testmieterin', vertragsnummer: 'MV-1',
      betrag: '1428.00', status: 'aktiv',
    },
    sollstellung: { id: 's1', opos_nr: '123456789012345' },
    kandidaten: [], verworfen_am: null, verworfen_von_name: null, verworfen_grund: '', erstellt_am: '2027-03-03T10:00:00Z',
    ...extra,
  }
}

function vorschau(extra: Partial<MietRlBestaetigenVorschau> = {}): MietRlBestaetigenVorschau {
  return {
    hinweis_id: 'h1', ergebnis: 'eindeutig', status: 'offen', r_code: 'AM04',
    zahlung: {
      id: 'z1', belegnr: 'MZ-2027-000001', betrag: '1428.00', zahlungsdatum: '2027-02-28', status: 'aktiv',
      vertragsnummer: 'MV-1', mieter_name: 'Erika Testmieterin',
    },
    zahlung_auswahl_erforderlich: false, zahlung_kandidaten: [], modus_moeglich: ['buchen'], kontoumsatz_pflicht: true,
    grund_vorschlag: 'Rücklastschrift AM04 laut camt.054',
    ruecklastschrift_datum: '2027-03-03', datum_quelle: 'buchungsdatum',
    bank_sachkonto: { kontonummer: '18000', bezeichnung: 'Bank Bewirtschaftung' },
    buchungszeilen: [{
      art: 'kopf', belegnr: 'B-2027-000100', buchungsdatum: '2027-03-03', wirtschaftsjahr: 2027,
      soll: { kontonummer: null, bezeichnung: 'Personenkonto 10001', personenkonto: true },
      haben: { kontonummer: '18000', bezeichnung: 'Bank Bewirtschaftung', personenkonto: false },
      betrag: '1428.00', steuer_kz: '', ust_satz: null, buchungstext: 'Rücklastschrift: Miete 03/2027',
    }],
    sollstellungen_wieder_offen: [
      { sollstellung_id: 's1', opos_nr: '123456789012345', typ: 'miete', periode: '2027-03-01', betrag: '1428.00' },
    ],
    kontoumsatz_kandidaten: [
      { id: 'k1', buchungsdatum: '2027-03-03', betrag: '-1428.00', status: 'offen', verwendungszweck: 'RLS Miete', bankkonto: 'Hauptkonto', datum_passt: true },
    ],
    kontoumsatz_vorgewaehlt: 'k1',
    mandat: { wird_gesperrt: false, referenz: null },
    gebuehr: {
      erlaubt: true, sperrgrund: '', obergrenze: '4.50', grund_code_vorbelegt: 'keine_deckung',
      grund_codes: ['keine_deckung', 'widerspruch_unberechtigt', 'konto_erloschen', 'sonstiges_vom_mieter_zu_vertreten'],
      beleg_hinweis_vorschlag: 'camt.054 Import l1, E2E 123456789012345, Chrgs 4.50 €', beleg_hinweis_pflicht: false,
      default_aktiv: false,
    },
    sperrgruende: [], kann_bestaetigen: true,
    ...extra,
  }
}

function antwort(extra: Partial<MietRlBestaetigenAntwort> = {}): MietRlBestaetigenAntwort {
  return { ...hinweis({ status: 'uebernommen', status_anzeige: 'Übernommen' }), modus: 'buchen', mandat_gesperrt: false, mandat_referenz: null, ...extra }
}

const KANDIDATEN = [
  { zahlung_id: 'z1', belegnr: 'MZ-2027-000001', vertragsnummer: 'MV-1', betrag: '1428.00', status: 'aktiv', einzugsdatum: '2027-02-28', in_frage: true },
  { zahlung_id: 'z2', belegnr: 'MZ-2027-000002', vertragsnummer: 'MV-2', betrag: '1428.00', status: 'aktiv', einzugsdatum: '2027-02-28', in_frage: true },
  { zahlung_id: 'z3', belegnr: 'MZ-2027-000003', vertragsnummer: 'MV-3', betrag: '1428.00', status: 'aktiv', einzugsdatum: '2027-02-28', in_frage: false },
]

let qc: QueryClient
function rendereDialog(h: MietRlHinweis = hinweis(), onClose = vi.fn()) {
  qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const r = render(
    <QueryClientProvider client={qc}>
      <MietRuecklastschriftBestaetigenDialog hinweis={h} onClose={onClose} />
    </QueryClientProvider>,
  )
  return { ...r, onClose }
}

function rendereTabelle() {
  qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MietRuecklastschriftHinweise />
    </QueryClientProvider>,
  )
}

function axiosFehler(status: number, data: unknown) {
  return new AxiosError('x', 'ERR', undefined, undefined, {
    status, data, statusText: '', headers: {}, config: {} as never,
  } as never)
}

const buchenButton = () => screen.getByRole('button', { name: 'Rücklastschrift buchen' })

/** Dialog mit eindeutigem Standard-Hinweis öffnen und warten, bis die Vorschau da ist. */
async function oeffne(h = hinweis(), v = vorschau()) {
  api.bestaetigenVorschau.mockResolvedValue(v)
  const r = rendereDialog(h)
  await screen.findByTestId('rl-buchungsvorschau')
  return r
}

beforeEach(() => {
  vi.resetAllMocks()
})

describe('Button in der Hinweis-Tabelle', () => {
  it('Bestätigen nur bei offen + eindeutig/mehrdeutig, Verknüpfen bei bereits zurückgegeben, sonst nur Verwerfen', async () => {
    const f = (id: string, ergebnis: MietRlHinweisErgebnis) => hinweis({ id, ergebnis })
    api.liste.mockResolvedValue([
      f('a', 'eindeutig'), f('b', 'mehrdeutig'), f('c', 'bereits_zurueckgegeben'), f('d', 'betrag_abweichend'),
      f('e', 'storniert'), f('f', 'keine_lastschrift'), f('g', 'doppelt'),
    ])
    rendereTabelle()
    await screen.findByTestId('miet-rl-zeile-a')
    const namen = (id: string) => within(screen.getByTestId(`miet-rl-zeile-${id}`)).getAllByRole('button').map(b => b.textContent)
    expect(namen('a')).toEqual(['Bestätigen', 'Verwerfen'])
    expect(namen('b')).toEqual(['Bestätigen', 'Verwerfen'])
    expect(namen('c')).toEqual(['Verknüpfen', 'Verwerfen'])
    for (const id of ['d', 'e', 'f', 'g']) expect(namen(id)).toEqual(['Verwerfen'])
  })

  it('verworfene Hinweise haben keinen Button', async () => {
    api.liste.mockResolvedValue([hinweis({ status: 'verworfen', status_anzeige: 'Verworfen' })])
    rendereTabelle()
    const zeile = await screen.findByTestId('miet-rl-zeile-h1')
    expect(within(zeile).queryByRole('button')).not.toBeInTheDocument()
  })

  it('Klick auf Bestätigen öffnet den Dialog, bucht aber nichts', async () => {
    const user = userEvent.setup()
    api.liste.mockResolvedValue([hinweis()])
    api.bestaetigenVorschau.mockResolvedValue(vorschau())
    rendereTabelle()
    await user.click(await screen.findByRole('button', { name: 'Bestätigen' }))
    expect(await screen.findByTestId('rl-buchungsvorschau')).toBeInTheDocument()
    expect(api.bestaetigen).not.toHaveBeenCalled()
  })
})

describe('Vorschau und Eingaben', () => {
  it('zeigt Buchungsvorschau, wieder offene Sollstellungen, Bank-Sachkonto und festen Text', async () => {
    await oeffne()
    const zeile = screen.getByTestId('rl-buchungszeile')
    expect(zeile).toHaveTextContent('B-2027-000100')
    expect(zeile).toHaveTextContent('03.03.2027')
    expect(zeile).toHaveTextContent('2027')
    expect(zeile).toHaveTextContent('Personenkonto 10001')
    expect(zeile).toHaveTextContent('18000 Bank Bewirtschaftung')
    expect(zeile.textContent).toMatch(/1\.428,00\s*€/)
    expect(screen.getByTestId('rl-buchungsvorschau')).toHaveTextContent('Bank-Sachkonto 18000 Bank Bewirtschaftung')
    expect(screen.getByTestId('rl-wieder-offen')).toHaveTextContent('123456789012345')
    expect(screen.getByTestId('rl-festtext')).toHaveTextContent(BESTAETIGEN_BUCHEN_TEXT)
    expect(BESTAETIGEN_BUCHEN_TEXT).toBe(
      'Diese Buchung kann nicht rückgängig gemacht werden. Die Rücklastschrift wird erst mit „Rücklastschrift buchen“ gebucht.',
    )
    expect(api.bestaetigenVorschau).toHaveBeenCalledWith('h1', {})
  })

  it('Grund ist aus dem Vorschlag vorbelegt und Pflicht', async () => {
    const user = userEvent.setup()
    await oeffne()
    const grund = screen.getByLabelText('Grund *')
    expect(grund).toHaveValue('Rücklastschrift AM04 laut camt.054')
    expect(buchenButton()).toBeEnabled()
    await user.clear(grund)
    expect(buchenButton()).toBeDisabled()
    expect(screen.getByTestId('rl-fehlend')).toHaveTextContent('Bitte einen Grund angeben.')
  })

  it('Sperrgründe werden rot angezeigt und deaktivieren den Button', async () => {
    await oeffne(hinweis(), vorschau({
      sperrgruende: ['Das Wirtschaftsjahr 2027 ist abgeschlossen.'], kann_bestaetigen: false,
    }))
    expect(screen.getByTestId('rl-sperrgruende')).toHaveTextContent('Das Wirtschaftsjahr 2027 ist abgeschlossen.')
    expect(screen.getByTestId('rl-sperrgruende').className).toMatch(/red/)
    expect(buchenButton()).toBeDisabled()
  })

  it('kann_bestaetigen=false ohne Sperrgrund deaktiviert ebenfalls', async () => {
    await oeffne(hinweis(), vorschau({ kann_bestaetigen: false }))
    expect(buchenButton()).toBeDisabled()
  })

  it('Mandat-Hinweis: sichtbar mit Referenz und R-Code, ohne Abwahl', async () => {
    await oeffne(hinweis({ r_code: 'MD01' }), vorschau({
      r_code: 'MD01', mandat: { wird_gesperrt: true, referenz: 'MAND-0815' },
    }))
    const m = screen.getByTestId('rl-mandat-hinweis')
    expect(m).toHaveTextContent('Mandat MAND-0815 wird beim Bestätigen automatisch gesperrt (Rücklastschriftgrund MD01).')
    expect(within(m).queryByRole('checkbox')).not.toBeInTheDocument()
  })

  it('kein Mandat-Hinweis, wenn nichts gesperrt wird', async () => {
    await oeffne()
    expect(screen.queryByTestId('rl-mandat-hinweis')).not.toBeInTheDocument()
  })

  it('fehlendes Datum (eingabe_noetig): Datumsfeld ist Pflicht und geht in den Body', async () => {
    const user = userEvent.setup()
    api.bestaetigen.mockResolvedValue(antwort())
    await oeffne(hinweis({ buchungsdatum: null, valutadatum: null }), vorschau({
      datum_quelle: 'eingabe_noetig', ruecklastschrift_datum: null, buchungszeilen: [], bank_sachkonto: null,
      kontoumsatz_kandidaten: [], kontoumsatz_vorgewaehlt: null,
    }))
    await user.click(screen.getByLabelText('ohne Kontoumsatz buchen (Begründung erforderlich)'))
    await user.type(screen.getByLabelText('Begründung für „ohne Kontoumsatz“ *'), 'Umsatz noch nicht da')
    expect(buchenButton()).toBeDisabled()
    expect(screen.getByTestId('rl-fehlend')).toHaveTextContent('Bitte das Rücklastschriftdatum angeben.')
    await user.type(screen.getByLabelText('Rücklastschriftdatum *'), '2027-03-04')
    expect(buchenButton()).toBeEnabled()
    await user.click(buchenButton())
    await waitFor(() => expect(api.bestaetigen).toHaveBeenCalled())
    expect(api.bestaetigen.mock.calls[0][1]).toMatchObject({ datum: '2027-03-04' })
  })

  it('Datum aus dem Hinweis wird nicht mitgesendet', async () => {
    const user = userEvent.setup()
    api.bestaetigen.mockResolvedValue(antwort())
    await oeffne()
    await user.click(buchenButton())
    await waitFor(() => expect(api.bestaetigen).toHaveBeenCalled())
    expect(api.bestaetigen.mock.calls[0][1]).not.toHaveProperty('datum')
  })
})

describe('Mehrdeutig: Zahlungsauswahl', () => {
  const mehrdeutig = () => hinweis({ ergebnis: 'mehrdeutig', miet_zahlung: null, kandidaten: KANDIDATEN })
  const ohneAuswahl = () => vorschau({
    ergebnis: 'mehrdeutig', zahlung: null, zahlung_auswahl_erforderlich: true, zahlung_kandidaten: KANDIDATEN,
    modus_moeglich: [], kann_bestaetigen: false, buchungszeilen: [], sollstellungen_wieder_offen: [],
    kontoumsatz_kandidaten: [], kontoumsatz_vorgewaehlt: null, bank_sachkonto: null, ruecklastschrift_datum: null,
    datum_quelle: 'eingabe_noetig',
  })

  it('nichts vorselektiert, nicht in Frage kommende Kandidaten gesperrt, kein Buchen möglich', async () => {
    api.bestaetigenVorschau.mockResolvedValue(ohneAuswahl())
    rendereDialog(mehrdeutig())
    const auswahl = await screen.findByTestId('rl-zahlungsauswahl')
    const radios = within(auswahl).getAllByRole('radio')
    expect(radios).toHaveLength(3)
    radios.forEach(r => expect(r).not.toBeChecked())
    expect(radios[2]).toBeDisabled()
    expect(auswahl).toHaveTextContent('kommt nicht in Frage')
    expect(screen.queryByTestId('rl-buchungsvorschau')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Rücklastschrift buchen' })).toBeDisabled()
    expect(api.bestaetigenVorschau).toHaveBeenCalledTimes(1)
    expect(api.bestaetigenVorschau).toHaveBeenCalledWith('h1', {})
  })

  it('Auswahl lädt die Vorschau mit zahlung_id nach; der Body enthält die Zahlung', async () => {
    const user = userEvent.setup()
    api.bestaetigenVorschau.mockImplementation(async (_id, p) => (p?.zahlung_id === 'z2'
      ? vorschau({
        ergebnis: 'mehrdeutig', zahlung_kandidaten: KANDIDATEN,
        zahlung: { ...vorschau().zahlung!, id: 'z2', belegnr: 'MZ-2027-000002', vertragsnummer: 'MV-2' },
      })
      : ohneAuswahl()))
    api.bestaetigen.mockResolvedValue(antwort())
    rendereDialog(mehrdeutig())
    const auswahl = await screen.findByTestId('rl-zahlungsauswahl')
    await user.click(within(auswahl).getAllByRole('radio')[1])
    await waitFor(() => expect(api.bestaetigenVorschau).toHaveBeenLastCalledWith('h1', { zahlung_id: 'z2' }))
    await screen.findByTestId('rl-buchungsvorschau')
    expect(screen.getByTestId('rl-zahlung')).toHaveTextContent('MZ-2027-000002')
    // Auswahl bleibt sichtbar und gesetzt
    expect(within(screen.getByTestId('rl-zahlungsauswahl')).getAllByRole('radio')[1]).toBeChecked()
    await waitFor(() => expect(buchenButton()).toBeEnabled())
    await user.click(buchenButton())
    await waitFor(() => expect(api.bestaetigen).toHaveBeenCalled())
    expect(api.bestaetigen.mock.calls[0][1]).toMatchObject({ modus: 'buchen', zahlung_id: 'z2' })
  })
})

describe('Kontoumsatz', () => {
  const ku = (id: string, extra = {}) => ({
    id, buchungsdatum: '2027-03-03', betrag: '-1428.00', status: 'offen', verwendungszweck: `Zweck ${id}`,
    bankkonto: 'Hauptkonto', datum_passt: true, ...extra,
  })

  it('genau ein passender Kandidat ist vorgewählt, aber sichtbar', async () => {
    await oeffne()
    const radio = screen.getByRole('radio', { name: /Zweck|RLS Miete/ })
    expect(radio).toBeChecked()
    expect(screen.getByTestId('rl-kontoumsatz')).toHaveTextContent('RLS Miete')
    expect(buchenButton()).toBeEnabled()
  })

  it('mehrere Kandidaten ohne Vorwahl: nichts gewählt, Button gesperrt bis zur Wahl', async () => {
    const user = userEvent.setup()
    await oeffne(hinweis(), vorschau({
      kontoumsatz_kandidaten: [ku('k1'), ku('k2')], kontoumsatz_vorgewaehlt: null,
    }))
    const radios = within(screen.getByTestId('rl-kontoumsatz')).getAllByRole('radio')
    radios.forEach(r => expect(r).not.toBeChecked())
    expect(buchenButton()).toBeDisabled()
    expect(screen.getByTestId('rl-fehlend')).toHaveTextContent('Kontoumsatz')
    await user.click(radios[1])
    expect(buchenButton()).toBeEnabled()
    // die Wahl lädt die Vorschau mit kontoumsatz_id nach (Bank-Gegenkonto)
    await waitFor(() => expect(api.bestaetigenVorschau).toHaveBeenLastCalledWith('h1', { kontoumsatz_id: 'k2' }))
  })

  it('Kandidat mit abweichendem Datum ist markiert und nicht wählbar', async () => {
    await oeffne(hinweis(), vorschau({
      kontoumsatz_kandidaten: [ku('k1', { datum_passt: false })], kontoumsatz_vorgewaehlt: null,
    }))
    const fs = screen.getByTestId('rl-kontoumsatz')
    expect(within(fs).getAllByRole('radio')[0]).toBeDisabled()
    expect(fs).toHaveTextContent('nicht wählbar')
    expect(buchenButton()).toBeDisabled()
  })

  it('„ohne Kontoumsatz“ braucht eine Begründung; Body ohne kontoumsatz_id', async () => {
    const user = userEvent.setup()
    api.bestaetigen.mockResolvedValue(antwort())
    await oeffne(hinweis(), vorschau({ kontoumsatz_kandidaten: [], kontoumsatz_vorgewaehlt: null }))
    expect(screen.getByTestId('rl-kontoumsatz')).toHaveTextContent('Kein passender Kontoumsatz gefunden.')
    expect(buchenButton()).toBeDisabled()
    await user.click(screen.getByLabelText('ohne Kontoumsatz buchen (Begründung erforderlich)'))
    expect(buchenButton()).toBeDisabled()
    await user.type(screen.getByLabelText('Begründung für „ohne Kontoumsatz“ *'), '   ')
    expect(buchenButton()).toBeDisabled()
    await user.type(screen.getByLabelText('Begründung für „ohne Kontoumsatz“ *'), ' Bank liefert Umsatz später ')
    expect(buchenButton()).toBeEnabled()
    await user.click(buchenButton())
    await waitFor(() => expect(api.bestaetigen).toHaveBeenCalled())
    const body = api.bestaetigen.mock.calls[0][1]
    expect(body).toEqual({
      modus: 'buchen', grund: 'Rücklastschrift AM04 laut camt.054', ohne_kontoumsatz_grund: 'Bank liefert Umsatz später',
    })
    expect(body).not.toHaveProperty('kontoumsatz_id')
  })

  it('Wechsel von der Vorwahl auf „ohne“ sendet keine kontoumsatz_id', async () => {
    const user = userEvent.setup()
    api.bestaetigen.mockResolvedValue(antwort())
    await oeffne()
    await user.click(screen.getByLabelText('ohne Kontoumsatz buchen (Begründung erforderlich)'))
    await user.type(screen.getByLabelText('Begründung für „ohne Kontoumsatz“ *'), 'Grund')
    await user.click(buchenButton())
    await waitFor(() => expect(api.bestaetigen).toHaveBeenCalled())
    expect(api.bestaetigen.mock.calls[0][1]).not.toHaveProperty('kontoumsatz_id')
    expect(api.bestaetigen.mock.calls[0][1]).toHaveProperty('ohne_kontoumsatz_grund', 'Grund')
  })
})

describe('Gebühr', () => {
  it('Default aus: Haken nicht gesetzt, keine Felder, kein gebuehr im Body', async () => {
    const user = userEvent.setup()
    api.bestaetigen.mockResolvedValue(antwort())
    await oeffne()
    const haken = screen.getByLabelText('Rücklastschriftgebühr weiterbelasten')
    expect(haken).not.toBeChecked()
    expect(haken).toBeEnabled()
    expect(screen.queryByLabelText('Betrag (EUR) *')).not.toBeInTheDocument()
    await user.click(buchenButton())
    await waitFor(() => expect(api.bestaetigen).toHaveBeenCalled())
    expect(api.bestaetigen.mock.calls[0][1]).toEqual({
      modus: 'buchen', kontoumsatz_id: 'k1', grund: 'Rücklastschrift AM04 laut camt.054',
    })
  })

  it('Haken an und wieder aus: kein gebuehr im Body', async () => {
    const user = userEvent.setup()
    api.bestaetigen.mockResolvedValue(antwort())
    await oeffne()
    await user.click(screen.getByLabelText('Rücklastschriftgebühr weiterbelasten'))
    await user.click(screen.getByLabelText('Rücklastschriftgebühr weiterbelasten'))
    await user.click(buchenButton())
    await waitFor(() => expect(api.bestaetigen).toHaveBeenCalled())
    expect(api.bestaetigen.mock.calls[0][1]).not.toHaveProperty('gebuehr')
  })

  it('bei gesperrtem R-Code: Haken deaktiviert, Sperrgrund sichtbar, keine Felder', async () => {
    const user = userEvent.setup()
    await oeffne(hinweis({ r_code: 'MD01' }), vorschau({
      r_code: 'MD01',
      gebuehr: { ...vorschau().gebuehr, erlaubt: false, sperrgrund: 'Bei Rückgabegrund MD01 darf die Bankgebühr nicht weiterbelastet werden.', grund_code_vorbelegt: null },
    }))
    const haken = screen.getByLabelText('Rücklastschriftgebühr weiterbelasten')
    expect(haken).toBeDisabled()
    expect(screen.getByTestId('rl-gebuehr-sperre')).toHaveTextContent('Bei Rückgabegrund MD01 darf die Bankgebühr nicht weiterbelastet werden.')
    await user.click(haken)
    expect(haken).not.toBeChecked()
    expect(screen.queryByLabelText('Betrag (EUR) *')).not.toBeInTheDocument()
  })

  it('Betrag ist mit der Obergrenze vorbelegt; höher blockiert, niedriger erlaubt; Body mit gebuehr', async () => {
    const user = userEvent.setup()
    api.bestaetigen.mockResolvedValue(antwort())
    await oeffne()
    await user.click(screen.getByLabelText('Rücklastschriftgebühr weiterbelasten'))
    const betrag = screen.getByLabelText('Betrag (EUR) *')
    expect(betrag).toHaveValue('4.50')
    expect(screen.getByLabelText('Grund der Gebühr *')).toHaveValue('keine_deckung')
    expect(screen.getByLabelText('Beleg-Hinweis')).toHaveValue('camt.054 Import l1, E2E 123456789012345, Chrgs 4.50 €')
    expect(screen.getByTestId('rl-gebuehr')).toHaveTextContent('ohne Umsatzsteuer')
    expect(buchenButton()).toBeEnabled()

    await user.clear(betrag)
    await user.type(betrag, '5,00')
    expect(buchenButton()).toBeDisabled()
    expect(screen.getByTestId('rl-fehlend')).toHaveTextContent('nicht übersteigen')

    await user.clear(betrag)
    await user.type(betrag, '3,5')
    expect(buchenButton()).toBeEnabled()
    await user.click(buchenButton())
    await waitFor(() => expect(api.bestaetigen).toHaveBeenCalled())
    expect(api.bestaetigen.mock.calls[0][1]).toEqual({
      modus: 'buchen', kontoumsatz_id: 'k1', grund: 'Rücklastschrift AM04 laut camt.054',
      gebuehr: {
        betrag: '3.50', grund_code: 'keine_deckung', beleg_hinweis: 'camt.054 Import l1, E2E 123456789012345, Chrgs 4.50 €',
      },
    })
  })

  it('ohne Vorbelegung ist die Wahl des Grund-Codes Pflicht', async () => {
    const user = userEvent.setup()
    await oeffne(hinweis({ r_code: 'AC01' }), vorschau({
      r_code: 'AC01', gebuehr: { ...vorschau().gebuehr, grund_code_vorbelegt: null },
    }))
    await user.click(screen.getByLabelText('Rücklastschriftgebühr weiterbelasten'))
    const sel = screen.getByLabelText('Grund der Gebühr *')
    expect(sel).toHaveValue('')
    expect(buchenButton()).toBeDisabled()
    expect(screen.getByTestId('rl-fehlend')).toHaveTextContent('Bitte den Grund der Gebühr wählen.')
    await user.selectOptions(sel, 'konto_erloschen')
    expect(buchenButton()).toBeEnabled()
  })

  it('unbekannte Bankgebühr: Betrag leer, Eingabe und Beleg-Hinweis sind Pflicht', async () => {
    const user = userEvent.setup()
    await oeffne(hinweis({ gebuehr: null }), vorschau({
      gebuehr: { ...vorschau().gebuehr, obergrenze: null, beleg_hinweis_pflicht: true, beleg_hinweis_vorschlag: '' },
    }))
    await user.click(screen.getByLabelText('Rücklastschriftgebühr weiterbelasten'))
    expect(screen.getByLabelText('Betrag (EUR) *')).toHaveValue('')
    expect(buchenButton()).toBeDisabled()
    await user.type(screen.getByLabelText('Betrag (EUR) *'), '6,50')
    expect(buchenButton()).toBeDisabled()
    expect(screen.getByTestId('rl-fehlend')).toHaveTextContent('Beleg-Hinweis')
    await user.type(screen.getByLabelText('Beleg-Hinweis *'), 'Kontoauszug 3/2027')
    expect(buchenButton()).toBeEnabled()
  })
})

describe('Senden', () => {
  it('Doppelklick sendet nur einmal; Button ist während des Requests deaktiviert', async () => {
    const user = userEvent.setup()
    let fertig: (a: MietRlBestaetigenAntwort) => void = () => {}
    api.bestaetigen.mockReturnValue(new Promise(res => { fertig = res }))
    await oeffne()
    await user.dblClick(buchenButton())
    expect(api.bestaetigen).toHaveBeenCalledTimes(1)
    expect(screen.getByRole('button', { name: 'Buche…' })).toBeDisabled()
    fertig(antwort())
    await screen.findByTestId('rl-erfolg')
    expect(api.bestaetigen).toHaveBeenCalledTimes(1)
  })

  it('Erfolg: Meldung inkl. „Mandat gesperrt“, Queries werden invalidiert', async () => {
    const user = userEvent.setup()
    api.bestaetigen.mockResolvedValue(antwort({ mandat_gesperrt: true, mandat_referenz: 'MAND-0815' }))
    await oeffne(hinweis({ r_code: 'MD01' }), vorschau({ r_code: 'MD01', mandat: { wird_gesperrt: true, referenz: 'MAND-0815' } }))
    const spy = vi.spyOn(qc, 'invalidateQueries')
    await user.click(buchenButton())
    const erfolg = await screen.findByTestId('rl-erfolg')
    expect(erfolg).toHaveTextContent('Die Rücklastschrift wurde gebucht.')
    expect(erfolg).toHaveTextContent('Mandat gesperrt: MAND-0815')
    expect(screen.queryByRole('button', { name: 'Rücklastschrift buchen' })).not.toBeInTheDocument()
    const keys = spy.mock.calls.map(c => (c[0] as { queryKey: string[] }).queryKey[0])
    for (const k of ['miet-ruecklastschrift-hinweise', 'kontoauszug', 'personenkonten-saldo', 'miet-sollstellungen',
      'miet-zahlungen', 'miet-offene-posten', 'e-banking-buchungen', 'kontoumsaetze', 'mietvertraege']) {
      expect(keys).toContain(k)
    }
  })

  it('Erfolg ohne Mandatssperre: kein Mandat-Satz', async () => {
    const user = userEvent.setup()
    api.bestaetigen.mockResolvedValue(antwort())
    await oeffne()
    await user.click(buchenButton())
    expect(await screen.findByTestId('rl-erfolg')).not.toHaveTextContent('Mandat gesperrt')
  })

  it('409: Meldung im Dialog, Liste wird neu geladen, Button bleibt gesperrt', async () => {
    const user = userEvent.setup()
    api.bestaetigen.mockRejectedValue(axiosFehler(409, { error: 'Der Hinweis ist nicht mehr offen.', hinweis: hinweis({ status: 'uebernommen' }) }))
    await oeffne()
    const spy = vi.spyOn(qc, 'invalidateQueries')
    await user.click(buchenButton())
    expect(await screen.findByRole('alert')).toHaveTextContent('Der Hinweis ist nicht mehr offen.')
    expect(spy).toHaveBeenCalledWith({ queryKey: ['miet-ruecklastschrift-hinweise'] })
    expect(buchenButton()).toBeDisabled()
  })

  it('400: Fehlertext im Dialog, erneutes Senden bleibt möglich', async () => {
    const user = userEvent.setup()
    api.bestaetigen.mockRejectedValueOnce(axiosFehler(400, { error: 'Der Kontoumsatz ist bereits verknüpft.' }))
    api.bestaetigen.mockResolvedValueOnce(antwort())
    await oeffne()
    await user.click(buchenButton())
    expect(await screen.findByRole('alert')).toHaveTextContent('Der Kontoumsatz ist bereits verknüpft.')
    await waitFor(() => expect(buchenButton()).toBeEnabled())
    await user.click(buchenButton())
    await screen.findByTestId('rl-erfolg')
    expect(api.bestaetigen).toHaveBeenCalledTimes(2)
  })

  it('Fehler beim Laden der Vorschau: Meldung, nichts zu buchen', async () => {
    api.bestaetigenVorschau.mockRejectedValue(axiosFehler(404, { detail: 'Nicht gefunden.' }))
    rendereDialog()
    expect(await screen.findByRole('alert')).toHaveTextContent('Nicht gefunden.')
    expect(screen.queryByRole('button', { name: 'Rücklastschrift buchen' })).not.toBeInTheDocument()
  })
})

describe('nur_verknuepfen', () => {
  const verknuepfen = () => vorschau({
    ergebnis: 'bereits_zurueckgegeben', modus_moeglich: ['nur_verknuepfen'],
    zahlung: { ...vorschau().zahlung!, status: 'zurueckgegeben' },
    buchungszeilen: [], sollstellungen_wieder_offen: [], kontoumsatz_kandidaten: [], kontoumsatz_vorgewaehlt: null,
    bank_sachkonto: null,
  })

  it('verlangt weder Kontoumsatz noch Grund noch Gebühr; sendet nur den Modus; kein Mandat', async () => {
    const user = userEvent.setup()
    api.bestaetigenVorschau.mockResolvedValue(verknuepfen())
    api.bestaetigen.mockResolvedValue(antwort({ modus: 'nur_verknuepfen' }))
    rendereDialog(hinweis({ ergebnis: 'bereits_zurueckgegeben' }))
    const text = await screen.findByTestId('rl-verknuepfen-text')
    expect(text).toHaveTextContent(BESTAETIGEN_VERKNUEPFEN_TEXT)
    expect(text).toHaveTextContent('Es wird nichts gebucht')
    expect(screen.queryByTestId('rl-kontoumsatz')).not.toBeInTheDocument()
    expect(screen.queryByTestId('rl-gebuehr')).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Grund *')).not.toBeInTheDocument()
    expect(screen.queryByTestId('rl-mandat-hinweis')).not.toBeInTheDocument()
    expect(screen.queryByTestId('rl-festtext')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Rücklastschrift buchen' })).not.toBeInTheDocument()
    const knopf = screen.getByRole('button', { name: 'Verknüpfen' })
    expect(knopf).toBeEnabled()
    await user.click(knopf)
    await waitFor(() => expect(api.bestaetigen).toHaveBeenCalled())
    expect(api.bestaetigen.mock.calls[0][1]).toEqual({ modus: 'nur_verknuepfen' })
    const erfolg = await screen.findByTestId('rl-erfolg')
    expect(erfolg).toHaveTextContent('nichts gebucht')
  })

  it('Sperrgründe sperren auch das Verknüpfen', async () => {
    api.bestaetigenVorschau.mockResolvedValue({ ...verknuepfen(), sperrgruende: ['Zahlung hat keine Buchung.'], kann_bestaetigen: false })
    rendereDialog(hinweis({ ergebnis: 'bereits_zurueckgegeben' }))
    await screen.findByTestId('rl-sperrgruende')
    expect(screen.getByRole('button', { name: 'Verknüpfen' })).toBeDisabled()
  })
})
