import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { AxiosError } from 'axios'
import { VorsteuerFreigabeDialog } from './VorsteuerFreigabeDialog'
import { rechnungenApi } from '../../api/rechnungen'
import { vorsteuerSchluesselApi } from '../../api/vorsteuerSchluessel'
import type { SchluesselVorschau } from '../../api/vorsteuerSchluessel'
import type { Rechnung, RechnungList } from '../../types'

/**
 * Stufe 5c-5a: Freigabe-Dialog mit der dritten Option „Vorsteuer anteilig abziehbar (§ 15 Abs. 4 UStG)“ —
 * Verfügbarkeit (Flag, Schlüssel, Kostenverursacher), Anzeige Jahr/Quote/Beträge, Buchungsvorschau, Senden ohne Quote,
 * lesbare Backend-Fehler.
 */

vi.mock('../../api/rechnungen', () => ({
  rechnungenApi: { get: vi.fn(), freigeben: vi.fn() },
}))
vi.mock('../../api/vorsteuerSchluessel', () => ({ vorsteuerSchluesselApi: { vorschau: vi.fn() } }))

const api = vi.mocked(rechnungenApi)
const schluesselApi = vi.mocked(vorsteuerSchluesselApi)

function vorschau(extra: Partial<SchluesselVorschau> = {}): SchluesselVorschau {
  return {
    objekt_id: 'o-zh', jahr: 2027, art: 'vorlaeufig', anteilig_freigeschaltet: true, feststellbar: true, feststellung_hindernisse: [],
    aktiver_schluessel: { id: 's1', quote: '40.00', jahr: 2027, art: 'vorlaeufig', status: 'aktiv' } as never,
    berechnung: {} as never, vorschlag: {} as never, ...extra,
  }
}

function listenZeile(extra: Record<string, unknown> = {}): RechnungList {
  return {
    id: 'r1', kreditor_name: 'Handwerker GmbH', lieferant_name: '', rechnungsnummer: 'R-1', objekt_id: 'o-zh',
    objekt_bezeichnung: 'Zinshaus Gemischt', betrag_brutto: '1190.00', rechnungsdatum: '2027-02-10',
    aufwandskonto_id: 'ka', splits: [], ust_betrag: '190.00', vorsteuer_kz: '', vorsteuer_betrag: null,
    kostenverursacher_id: null, status: 'zur_freigabe', ...extra,
  } as unknown as RechnungList
}

function detail(extra: Record<string, unknown> = {}): Rechnung {
  return {
    ...listenZeile(), betrag_netto: '1000.00', mwst_satz: '19.00', ist_gutschrift: false, kostenverursacher: null, ...extra,
  } as unknown as Rechnung
}

function axiosFehler(status: number, error: string) {
  const e = new AxiosError('x')
  e.response = { status, data: { error }, statusText: '', headers: {}, config: {} as never }
  return e
}

async function oeffne(
  opts: { zeile?: RechnungList; mitRouter?: boolean } = {},
) {
  const user = userEvent.setup()
  const onFreigegeben = vi.fn()
  const dialog = <VorsteuerFreigabeDialog rechnung={opts.zeile ?? listenZeile()} basis={{}} onClose={vi.fn()} onFreigegeben={onFreigegeben} />
  render(opts.mitRouter ? <MemoryRouter>{dialog}</MemoryRouter> : dialog)
  const dlg = await screen.findByRole('dialog')
  await within(dlg).findByRole('radio', { name: /Vorsteuer voll abziehbar/ })
  return { user, dlg, onFreigegeben }
}

beforeEach(() => {
  vi.clearAllMocks()
  api.get.mockResolvedValue(detail())
  api.freigeben.mockResolvedValue({ id: 'r1' } as never)
  schluesselApi.vorschau.mockResolvedValue(vorschau())
})

afterEach(() => { vi.restoreAllMocks() })

describe('Freigabe-Dialog — Option „anteilig“: Verfügbarkeit', () => {
  it('dritte Option neben „voll“ und „kein Abzug“, ohne Vorbelegung; aktiv bei Flag an und Schlüssel des Jahres', async () => {
    const { dlg } = await oeffne()
    const anteilig = within(dlg).getByRole('radio', { name: 'Vorsteuer anteilig abziehbar (§ 15 Abs. 4 UStG)' })
    await waitFor(() => expect(anteilig).toBeEnabled())
    expect(anteilig).not.toBeChecked()
    expect(within(dlg).getByRole('radio', { name: /Vorsteuer voll abziehbar/ })).not.toBeChecked()
    expect(within(dlg).getByRole('radio', { name: /Kein Vorsteuerabzug/ })).not.toBeChecked()
    expect(within(dlg).getAllByRole('radio')).toHaveLength(3)
    expect(within(dlg).getByRole('button', { name: 'Freigeben' })).toBeDisabled()          // Pflichtwahl bleibt
    expect(within(dlg).queryByTestId('vorsteuer-anteilig-hinweis')).not.toBeInTheDocument()
    // die Vorschau wird für das Jahr des Rechnungsdatums und die Art „vorlaeufig“ gelesen
    expect(schluesselApi.vorschau).toHaveBeenCalledWith({ objekt: 'o-zh', jahr: 2027, art: 'vorlaeufig' })
  })

  it('Flag aus: Option deaktiviert mit Erklärung „noch nicht freigeschaltet“', async () => {
    schluesselApi.vorschau.mockResolvedValue(vorschau({ anteilig_freigeschaltet: false, aktiver_schluessel: null }))
    const { dlg } = await oeffne()
    const hinweis = await within(dlg).findByTestId('vorsteuer-anteilig-hinweis')
    await waitFor(() => expect(hinweis).toHaveTextContent('Vorsteuer-Aufteilung noch nicht freigeschaltet'))
    expect(within(dlg).getByRole('radio', { name: /Vorsteuer anteilig/ })).toBeDisabled()
    // „voll“ und „nicht“ bleiben bedienbar
    expect(within(dlg).getByRole('radio', { name: /Vorsteuer voll abziehbar/ })).toBeEnabled()
    expect(within(dlg).getByRole('radio', { name: /Kein Vorsteuerabzug/ })).toBeEnabled()
  })

  it('kein vorläufiger Schlüssel für das Jahr des Rechnungsdatums: deaktiviert, Text nennt das Jahr, Link auf die künftige Seite', async () => {
    schluesselApi.vorschau.mockResolvedValue(vorschau({ aktiver_schluessel: null }))
    const { dlg } = await oeffne({ mitRouter: true })
    const hinweis = await within(dlg).findByTestId('vorsteuer-anteilig-hinweis')
    expect(hinweis).toHaveTextContent(/Für 2027 ist noch kein vorläufiger Vorsteuerschlüssel festgestellt — bitte unter Buchhaltung → Vorsteuer-Aufteilung feststellen/)
    expect(within(hinweis).getByRole('link', { name: 'Buchhaltung → Vorsteuer-Aufteilung' })).toHaveAttribute('href', '/buchhaltung/vorsteuer-aufteilung')
    expect(within(dlg).getByRole('radio', { name: /Vorsteuer anteilig/ })).toBeDisabled()
  })

  it('der Hinweis mit Link funktioniert auch außerhalb eines Routers (einfacher Link)', async () => {
    schluesselApi.vorschau.mockResolvedValue(vorschau({ aktiver_schluessel: null }))
    const { dlg } = await oeffne()
    const link = await within(dlg).findByRole('link', { name: 'Buchhaltung → Vorsteuer-Aufteilung' })
    expect(link).toHaveAttribute('href', '/buchhaltung/vorsteuer-aufteilung')
  })

  it('Rechnung mit Kostenverursacher: Option deaktiviert (nur Gemeinkosten), keine Schlüssel-Abfrage', async () => {
    api.get.mockResolvedValue(detail({ kostenverursacher: 'e1' }))
    const { dlg } = await oeffne({ zeile: listenZeile({ kostenverursacher_id: 'e1' }) })
    expect(within(dlg).getByRole('radio', { name: /Vorsteuer anteilig/ })).toBeDisabled()
    expect(await within(dlg).findByTestId('vorsteuer-anteilig-hinweis')).toHaveTextContent(/nur für Gemeinkosten möglich \(Rechnung ohne Kostenverursacher\)/)
    expect(schluesselApi.vorschau).not.toHaveBeenCalled()
  })

  it('Schlüssel-Abfrage schlägt fehl: Option deaktiviert mit Fehlertext, „voll“/„nicht“ weiter möglich', async () => {
    schluesselApi.vorschau.mockRejectedValue(axiosFehler(400, 'Das Jahr muss zwischen 2000 und 2100 liegen.'))
    const { dlg, user } = await oeffne()
    const hinweis = await within(dlg).findByTestId('vorsteuer-anteilig-hinweis')
    await waitFor(() => expect(hinweis).toHaveTextContent(/konnte nicht geprüft werden: Das Jahr muss zwischen 2000 und 2100 liegen/))
    expect(within(dlg).getByRole('radio', { name: /Vorsteuer anteilig/ })).toBeDisabled()
    await user.click(within(dlg).getByRole('radio', { name: /Kein Vorsteuerabzug/ }))
    expect(within(dlg).getByRole('button', { name: 'Freigeben' })).toBeEnabled()
  })

  it('ohne Rechnungsdatum gilt das laufende Jahr (wie das Backend)', async () => {
    api.get.mockResolvedValue(detail({ rechnungsdatum: null }))
    await oeffne({ zeile: listenZeile({ rechnungsdatum: null }) })
    await waitFor(() => expect(schluesselApi.vorschau).toHaveBeenCalled())
    expect(schluesselApi.vorschau.mock.calls[0][0].jahr).toBe(new Date().getFullYear())
  })
})

describe('Freigabe-Dialog — Wahl „anteilig“: Anzeige und Senden', () => {
  async function waehleAnteilig() {
    const r = await oeffne()
    const radio = within(r.dlg).getByRole('radio', { name: /Vorsteuer anteilig/ })
    await waitFor(() => expect(radio).toBeEnabled())
    await r.user.click(radio)
    return r
  }

  it('zeigt Jahr, Quote, abziehbaren und nicht abziehbaren Betrag; Buchungsvorschau 1.114,00 / 76,00 / OP 1.190,00', async () => {
    const { dlg } = await waehleAnteilig()
    const info = within(dlg).getByTestId('vorsteuer-anteilig-info')
    expect(within(info).getByTestId('vorsteuer-anteilig-jahr')).toHaveTextContent('2027')
    expect(within(info).getByTestId('vorsteuer-anteilig-quote')).toHaveTextContent('40,00 %')
    expect(within(info).getByTestId('vorsteuer-anteilig-abziehbar')).toHaveTextContent('76,00 €')
    expect(within(info).getByTestId('vorsteuer-anteilig-nicht-abziehbar')).toHaveTextContent('114,00 €')

    const zeilen = within(dlg).getAllByTestId('vorsteuer-buchungszeile')
    expect(zeilen).toHaveLength(2)
    expect(zeilen[0]).toHaveTextContent(/Soll 15900 Schwebende Eingangsrechnungen.*Haben Kreditor \(70xxx\).*1\.114,00.€/)
    expect(zeilen[1]).toHaveTextContent(/Soll 1576 Vorsteuer.*Haben Kreditor \(70xxx\).*76,00.€/)
    expect(within(dlg).getByTestId('vorsteuer-buchungsvorschau-op')).toHaveTextContent(/Kreditor-OP: 1\.190,00.€/)
    expect(within(dlg).getByTestId('vorsteuer-buchungsvorschau')).toHaveTextContent(/festgeschrieben/)
    expect(within(dlg).getByTestId('vorsteuer-buchungsvorschau')).toHaveTextContent(/Jahresausgleich/)
    // gleiche USt-Eingabe wie bei „voll“ (das Backend verlangt den USt-Betrag)
    expect(within(dlg).getByLabelText('USt-Betrag (laut Rechnung)')).toHaveValue('190.00')
  })

  it('sendet vorsteuer_kz „anteilig“ und den USt-Betrag — niemals eine Quote', async () => {
    const { dlg, user } = await waehleAnteilig()
    await user.click(within(dlg).getByRole('button', { name: 'Freigeben' }))
    await waitFor(() => expect(api.freigeben).toHaveBeenCalledTimes(1))
    expect(api.freigeben).toHaveBeenCalledWith('r1', { vorsteuer_kz: 'anteilig', ust_betrag: '190.00' })
    const body = api.freigeben.mock.calls[0][1] as Record<string, unknown>
    expect(Object.keys(body).some(k => /quote|schluessel|abziehbar|vorsteuer_betrag/.test(k))).toBe(false)
  })

  it('Splits 19 % / 7 %: je Split abziehbar, 1576-Beine je Satz', async () => {
    api.get.mockResolvedValue(detail({
      betrag_brutto: '129.70', betrag_netto: '109.93', ust_betrag: '19.77', mwst_satz: null,
      splits: [
        { id: 's1', aufwandskonto: 'ka', aufwandskonto_label: '50100 — Reparatur', betrag: '119.07', position: 0, ust_satz: '19.00', ust_betrag: '19.07' },
        { id: 's2', aufwandskonto: 'kb', aufwandskonto_label: '50200 — Wartung', betrag: '10.63', position: 1, ust_satz: '7.00', ust_betrag: '0.70' },
      ],
    }))
    schluesselApi.vorschau.mockResolvedValue(vorschau({ aktiver_schluessel: { id: 's1', quote: '33.33' } as never }))
    const { dlg, user } = await oeffne({ zeile: listenZeile({ betrag_brutto: '129.70' }) })
    const radio = within(dlg).getByRole('radio', { name: /Vorsteuer anteilig/ })
    await waitFor(() => expect(radio).toBeEnabled())
    await user.click(radio)
    const abz = within(dlg).getAllByTestId('vorsteuer-split-abziehbar')
    expect(abz[0]).toHaveTextContent('6,35 €')
    expect(abz[1]).toHaveTextContent('0,23 €')
    expect(within(dlg).getByTestId('vorsteuer-anteilig-abziehbar')).toHaveTextContent('6,58 €')
    const zeilen = within(dlg).getAllByTestId('vorsteuer-buchungszeile')
    expect(zeilen).toHaveLength(3)
    expect(zeilen[0]).toHaveTextContent(/123,12.€/)
  })

  it('Wechsel zurück auf „voll“ räumt die Quoten-Anzeige; „nicht“ sendet nur das Kennzeichen', async () => {
    const { dlg, user } = await waehleAnteilig()
    expect(within(dlg).getByTestId('vorsteuer-anteilig-info')).toBeInTheDocument()
    await user.click(within(dlg).getByRole('radio', { name: /Vorsteuer voll abziehbar/ }))
    expect(within(dlg).queryByTestId('vorsteuer-anteilig-info')).not.toBeInTheDocument()
    expect(within(dlg).getAllByTestId('vorsteuer-buchungszeile')[1]).toHaveTextContent(/190,00.€/)
    await user.click(within(dlg).getByRole('radio', { name: /Kein Vorsteuerabzug/ }))
    await user.click(within(dlg).getByRole('button', { name: 'Freigeben' }))
    await waitFor(() => expect(api.freigeben).toHaveBeenCalledWith('r1', { vorsteuer_kz: 'nicht' }))
  })

  it('USt-Betrag fehlt: „anteilig“ nicht sendbar (wie „voll“)', async () => {
    api.get.mockResolvedValue(detail({ ust_betrag: null }))
    const { dlg, user } = await oeffne()
    const radio = within(dlg).getByRole('radio', { name: /Vorsteuer anteilig/ })
    await waitFor(() => expect(radio).toBeEnabled())
    await user.click(radio)
    expect(within(dlg).getByRole('button', { name: 'Freigeben' })).toBeDisabled()
    expect(within(dlg).getByTestId('vorsteuer-vorpruefung')).toHaveTextContent(/USt-Betrag laut Rechnung angeben/)
    expect(within(dlg).queryByTestId('vorsteuer-buchungsvorschau')).not.toBeInTheDocument()
  })

  it('Entwurf mit gespeichertem „anteilig“ aber fehlendem Schlüssel: Option bleibt gewählt, Freigeben gesperrt, Erklärung sichtbar', async () => {
    api.get.mockResolvedValue(detail({ vorsteuer_kz: 'anteilig', vorsteuer_quote: '40.00', vorsteuer_betrag: '76.00' }))
    schluesselApi.vorschau.mockResolvedValue(vorschau({ aktiver_schluessel: null }))
    const { dlg } = await oeffne()
    await waitFor(() => expect(within(dlg).getByRole('radio', { name: /Vorsteuer anteilig/ })).toBeChecked())
    await within(dlg).findByTestId('vorsteuer-anteilig-hinweis')
    expect(within(dlg).getByRole('button', { name: 'Freigeben' })).toBeDisabled()
    expect(within(dlg).queryByTestId('vorsteuer-anteilig-info')).not.toBeInTheDocument()
  })
})

describe('Freigabe-Dialog — Backend lehnt ab: Text bleibt lesbar im Dialog', () => {
  async function sende(fehlertext: string) {
    api.freigeben.mockRejectedValue(axiosFehler(400, fehlertext))
    const r = await oeffne()
    const radio = within(r.dlg).getByRole('radio', { name: /Vorsteuer anteilig/ })
    await waitFor(() => expect(radio).toBeEnabled())
    await r.user.click(radio)
    await r.user.click(within(r.dlg).getByRole('button', { name: 'Freigeben' }))
    return r
  }

  it.each([
    ['nicht gemischt genutzt', '„Vorsteuer anteilig“ ist nur in gemischt genutzten Objekten möglich (steuerpflichtig und steuerfrei bzw. leer vermietete Einheiten); sonst bitte „Vorsteuer voll abziehbar“ oder „Kein Vorsteuerabzug“ wählen.'],
    ['Kostenverursacher', '„Vorsteuer anteilig“ ist nur für Gemeinkosten möglich (Rechnung ohne Kostenverursacher). Bei einem Kostenverursacher bitte „Vorsteuer voll abziehbar“ (steuerpflichtige Einheit) oder „Kein Vorsteuerabzug“ wählen.'],
    ['Ausgleich bereits verbucht', 'Die Freigabe einer Rechnung mit „Vorsteuer anteilig“ ist nicht möglich: Für 2027 ist ein Vorsteuer-Jahresausgleich verbucht und das Buchungsdatum 10.02.2027 liegt in diesem Jahr. Weg: Ausgleich 2027 stornieren → Vorgang durchführen → Ausgleich 2027 neu verbuchen.'],
  ])('%s', async (_name, text) => {
    const { dlg } = await sende(text)
    const alert = await within(dlg).findByRole('alert')
    expect(alert).toHaveTextContent(text)
    expect(alert.className).toContain('whitespace-pre-line')
    expect(screen.getByRole('dialog')).toBeInTheDocument()       // nichts schließt
  })
})

describe('Freigabe-Dialog — optionales Buchungsdatum (Stufe 5c-6b)', () => {
  const letztesJahr = () => schluesselApi.vorschau.mock.calls[schluesselApi.vorschau.mock.calls.length - 1][0].jahr

  function setzeDatum(dlg: HTMLElement, wert: string) {
    fireEvent.change(within(dlg).getByLabelText('Buchungsdatum (optional)'), { target: { value: wert } })
  }

  it('Feld ist leer, mit Erklärung; ohne Eingabe enthält der Request kein buchungsdatum (voll, nicht, anteilig)', async () => {
    for (const [name, erwartet] of [
      [/Vorsteuer voll abziehbar/, { vorsteuer_kz: 'voll', ust_betrag: '190.00' }],
      [/Kein Vorsteuerabzug/, { vorsteuer_kz: 'nicht' }],
      [/Vorsteuer anteilig/, { vorsteuer_kz: 'anteilig', ust_betrag: '190.00' }],
    ] as const) {
      vi.clearAllMocks()
      api.get.mockResolvedValue(detail())
      api.freigeben.mockResolvedValue({ id: 'r1' } as never)
      schluesselApi.vorschau.mockResolvedValue(vorschau())
      const { dlg, user } = await oeffne()
      expect(within(dlg).getByLabelText('Buchungsdatum (optional)')).toHaveValue('')
      expect(within(dlg).getByTestId('vorsteuer-buchungsdatum-hinweis')).toHaveTextContent(
        'Standard: Rechnungsdatum. Liegt für dessen Jahr bereits ein verbuchter Jahresausgleich vor (Vorsteuer-Aufteilung), ein Datum ab 1.1. des Folgejahres wählen.')
      const radio = within(dlg).getByRole('radio', { name })
      await waitFor(() => expect(radio).toBeEnabled())
      await user.click(radio)
      await user.click(within(dlg).getByRole('button', { name: 'Freigeben' }))
      await waitFor(() => expect(api.freigeben).toHaveBeenCalledTimes(1))
      expect(api.freigeben).toHaveBeenCalledWith('r1', erwartet)
      expect('buchungsdatum' in (api.freigeben.mock.calls[0][1] as object)).toBe(false)
      document.body.innerHTML = ''
    }
  })

  it.each([
    ['voll', /Vorsteuer voll abziehbar/, { vorsteuer_kz: 'voll', ust_betrag: '190.00', buchungsdatum: '2028-01-01' }],
    ['nicht', /Kein Vorsteuerabzug/, { vorsteuer_kz: 'nicht', buchungsdatum: '2028-01-01' }],
    ['anteilig', /Vorsteuer anteilig/, { vorsteuer_kz: 'anteilig', ust_betrag: '190.00', buchungsdatum: '2028-01-01' }],
  ])('mit Datum wird buchungsdatum (YYYY-MM-DD) gesendet: %s', async (_n, name, erwartet) => {
    schluesselApi.vorschau.mockImplementation(async p => vorschau({ jahr: p.jahr }))
    const { dlg, user } = await oeffne()
    setzeDatum(dlg, '2028-01-01')
    const radio = within(dlg).getByRole('radio', { name })
    await waitFor(() => expect(radio).toBeEnabled())
    await user.click(radio)
    await user.click(within(dlg).getByRole('button', { name: 'Freigeben' }))
    await waitFor(() => expect(api.freigeben).toHaveBeenCalledWith('r1', erwartet))
  })

  it('Jahr des Schlüsselstatus folgt dem Datum: Buchungsdatum, sonst Rechnungsdatum, sonst laufendes Jahr', async () => {
    const { dlg } = await oeffne()                                     // Rechnungsdatum 2027-02-10
    await waitFor(() => expect(schluesselApi.vorschau).toHaveBeenLastCalledWith({ objekt: 'o-zh', jahr: 2027, art: 'vorlaeufig' }))
    setzeDatum(dlg, '2028-01-01')
    await waitFor(() => expect(schluesselApi.vorschau).toHaveBeenLastCalledWith({ objekt: 'o-zh', jahr: 2028, art: 'vorlaeufig' }))
    setzeDatum(dlg, '')                                                // zurück auf das Rechnungsdatum
    await waitFor(() => expect(schluesselApi.vorschau).toHaveBeenLastCalledWith({ objekt: 'o-zh', jahr: 2027, art: 'vorlaeufig' }))
  })

  it('ohne Rechnungsdatum gilt das gewählte Buchungsdatum, sonst das laufende Jahr', async () => {
    api.get.mockResolvedValue(detail({ rechnungsdatum: null }))
    const { dlg } = await oeffne({ zeile: listenZeile({ rechnungsdatum: null }) })
    await waitFor(() => expect(schluesselApi.vorschau).toHaveBeenCalled())
    expect(letztesJahr()).toBe(new Date().getFullYear())
    setzeDatum(dlg, '2030-05-04')
    await waitFor(() => expect(letztesJahr()).toBe(2030))
  })

  it('Schlüssel des Buchungsjahres fehlt: der Hinweis nennt das Buchungsjahr', async () => {
    schluesselApi.vorschau.mockImplementation(async p => vorschau(p.jahr === 2028 ? { aktiver_schluessel: null } : {}))
    const { dlg } = await oeffne()
    setzeDatum(dlg, '2028-01-01')
    expect(await within(dlg).findByTestId('vorsteuer-anteilig-hinweis')).toHaveTextContent(/Für 2028 ist noch kein vorläufiger Vorsteuerschlüssel/)
  })

  it('Backend-Fehler „Jahresausgleich verbucht“: Fehlertext unverändert, dazu Hinweis auf das Feld', async () => {
    const text = 'Die Freigabe einer Rechnung mit „Vorsteuer anteilig“ ist nicht möglich: Für 2027 ist ein Vorsteuer-Jahresausgleich verbucht und das Buchungsdatum 10.02.2027 liegt in diesem Jahr.'
    api.freigeben.mockRejectedValue(axiosFehler(400, text))
    const { dlg, user } = await oeffne()
    const radio = within(dlg).getByRole('radio', { name: /Vorsteuer anteilig/ })
    await waitFor(() => expect(radio).toBeEnabled())
    await user.click(radio)
    await user.click(within(dlg).getByRole('button', { name: 'Freigeben' }))
    expect(await within(dlg).findByRole('alert')).toHaveTextContent(text)
    expect(within(dlg).getByTestId('vorsteuer-ausgleich-hinweis')).toHaveTextContent(/Buchungsdatum.*ab 1\.1\. des Folgejahres/)
  })

  it('andere Backend-Fehler zeigen den Zusatzhinweis nicht', async () => {
    api.freigeben.mockRejectedValue(axiosFehler(400, 'Ein anderer Fehler.'))
    const { dlg, user } = await oeffne()
    await user.click(within(dlg).getByRole('radio', { name: /Kein Vorsteuerabzug/ }))
    await user.click(within(dlg).getByRole('button', { name: 'Freigeben' }))
    expect(await within(dlg).findByRole('alert')).toHaveTextContent('Ein anderer Fehler.')
    expect(within(dlg).queryByTestId('vorsteuer-ausgleich-hinweis')).not.toBeInTheDocument()
  })

  it('Gutschrift: gleiche abziehbare Beträge wie die gleich hohe Rechnung (abgerundet), 7 Cent USt bei 50 % -> 0,03', async () => {
    api.get.mockResolvedValue(detail({ ist_gutschrift: true, betrag_brutto: '1.00', betrag_netto: '0.93', ust_betrag: '0.07' }))
    schluesselApi.vorschau.mockResolvedValue(vorschau({ aktiver_schluessel: { id: 's1', quote: '50.00' } as never }))
    const { dlg, user } = await oeffne({ zeile: listenZeile({ betrag_brutto: '1.00' }) })
    const radio = within(dlg).getByRole('radio', { name: /Vorsteuer anteilig/ })
    await waitFor(() => expect(radio).toBeEnabled())
    await user.click(radio)
    expect(within(dlg).getByTestId('vorsteuer-anteilig-abziehbar')).toHaveTextContent('0,03 €')
    expect(within(dlg).getByTestId('vorsteuer-anteilig-nicht-abziehbar')).toHaveTextContent('0,04 €')
    expect(within(dlg).getByTestId('vorsteuer-anteilig-info')).toHaveTextContent(/abgerundet \(auch bei Gutschrift\)/)
  })
})
