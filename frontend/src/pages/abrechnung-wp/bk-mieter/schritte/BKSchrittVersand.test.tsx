import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { BKSchrittVersand } from './BKSchrittVersand'
import { mietBkAbrechnungApi, type BKAbrechnungDetail, type BKVersandvorschau } from '../../../../api/mietBkAbrechnung'
import { detail, fristampelDaten, hinweis, mieterVerbucht, versandMieter, versandvorschau } from '../bkMieter.testdaten'
import { speicherePdf } from '../bkDownload'

vi.mock('../../../../api/mietBkAbrechnung', () => ({
  mietBkAbrechnungApi: {
    versandvorschau: vi.fn(), pdfErzeugen: vi.fn(), versandVorbereiten: vi.fn(), versenden: vi.fn(), sammelPdf: vi.fn(), belegliste: vi.fn(),
    mieterabrechnungPdf: vi.fn(), versandManuell: vi.fn(), zugangErfassen: vi.fn(), zugangUebernehmen: vi.fn(),
  },
}))
const nutzer = vi.hoisted(() => ({ superuser: false }))
vi.mock('../../../../api/me', () => ({ useIstSuperuser: () => nutzer.superuser }))
vi.mock('../bkDownload', () => ({ speicherePdf: vi.fn((d: { dateiname: string | null }, fallback: string) => d.dateiname ?? fallback) }))

const api = vi.mocked(mietBkAbrechnungApi)
const pdf = { id: 'd1', dateiname: 'BK_1.pdf', sha256: 'abc' }
const sperre: BKVersandvorschau['schalter'] = {
  aktiv: true, ust_aktiv: true, folgestellen_fertig: false, frei: false, grund: 'Die BK-Abrechnung ist technisch gesperrt (Freigabe ausstehend).',
}

function rendere(a: BKAbrechnungDetail = detail({ status: 'verbucht', mieterabrechnungen: [mieterVerbucht()] })) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <BKSchrittVersand abrechnung={a} objektId="o1" onWaehle={vi.fn()} onAenderung={vi.fn()} />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}
const warteAufTabelle = () => screen.findByTestId('bk-versand-tabelle')

beforeEach(() => {
  vi.clearAllMocks()
  nutzer.superuser = false
  api.versandvorschau.mockResolvedValue(versandvorschau())
  api.sammelPdf.mockResolvedValue({ blob: new Blob(['x']), art: 'entwurf', dateiname: 'ENTWURF_Sammel.pdf' })
  api.belegliste.mockResolvedValue({ blob: new Blob(['x']), art: 'belegliste', dateiname: 'Belegliste.pdf' })
  api.mieterabrechnungPdf.mockResolvedValue({ blob: new Blob(['x']), art: 'final', dateiname: 'BK_1.pdf' })
})

describe('BKSchrittVersand: harte Code-Sperre ohne Umgehung', () => {
  it('Schalter gesperrt: Banner mit Grund, PDF-Erzeugung/Vorbereiten/Versenden deaktiviert, keine Backend-Aufrufe; Entwurfs-Downloads bleiben', async () => {
    const user = userEvent.setup()
    api.versandvorschau.mockResolvedValue(versandvorschau({ schalter: sperre }))
    rendere()
    const banner = await screen.findByTestId('bk-versand-gesperrt')
    expect(banner).toHaveTextContent('PDF-Erzeugung und Versand sind auf diesem System gesperrt')
    expect(banner).toHaveTextContent(sperre.grund!)
    expect(banner).toHaveTextContent('Technische Sperre bis zur ausdrücklichen Freigabe')
    for (const id of ['bk-pdf-erzeugen', 'bk-versand-vorbereiten', 'bk-versenden']) {
      const knopf = screen.getByTestId(id)
      expect(knopf).toBeDisabled()
      expect(knopf).toHaveAttribute('title', sperre.grund)
      await user.click(knopf)
    }
    expect(api.pdfErzeugen).not.toHaveBeenCalled()
    expect(api.versandVorbereiten).not.toHaveBeenCalled()
    expect(api.versenden).not.toHaveBeenCalled()
    expect(screen.getByTestId('bk-pdf-sammel')).toBeEnabled()
    expect(screen.getByTestId('bk-pdf-belegliste')).toBeEnabled()
  })

  it('Schalter aus (aktiv=false): derselbe Grund steht im Tooltip der Buttons, nichts wird gesendet', async () => {
    const user = userEvent.setup()
    const grund = 'Das Verbuchen der BK-Abrechnung ist nicht freigeschaltet (Schalter MIET_BK_ABRECHNUNG_AKTIV).'
    api.versandvorschau.mockResolvedValue(versandvorschau({ schalter: { aktiv: false, ust_aktiv: false, folgestellen_fertig: true, frei: false, grund } }))
    rendere()
    expect(await screen.findByTestId('bk-versand-gesperrt')).toHaveTextContent(grund)
    expect(screen.getByTestId('bk-pdf-erzeugen')).toHaveAttribute('title', grund)
    await user.click(screen.getByTestId('bk-pdf-erzeugen'))
    await user.click(screen.getByTestId('bk-versenden'))
    expect(api.pdfErzeugen).not.toHaveBeenCalled()
    expect(api.versenden).not.toHaveBeenCalled()
  })

  it('Status „geprüft“: Hinweis, finale PDFs und Versand gesperrt, Entwurfs-PDF und Belegliste laden', async () => {
    const user = userEvent.setup()
    api.versandvorschau.mockResolvedValue(versandvorschau({ status: 'geprueft', mieter: [versandMieter({ zustand: 'blockiert' })] }))
    rendere(detail({ status: 'geprueft', mieterabrechnungen: [mieterVerbucht()] }))
    await warteAufTabelle()
    expect(screen.getByTestId('bk-versand-hinweis')).toHaveTextContent('erst für eine verbuchte Abrechnung')
    expect(screen.getByTestId('bk-pdf-erzeugen')).toBeDisabled()
    expect(screen.getByTestId('bk-versand-vorbereiten')).toBeDisabled()
    await user.click(screen.getByTestId('bk-pdf-belegliste'))
    await waitFor(() => expect(api.belegliste).toHaveBeenCalledWith('ab1'))
  })
})

describe('BKSchrittVersand: PDF', () => {
  it('Entwurf-Hinweis „ENTWURF“ steht immer da; Sammel-PDF lädt und meldet die Art (Wasserzeichen)', async () => {
    const user = userEvent.setup()
    rendere()
    await warteAufTabelle()
    expect(screen.getByTestId('bk-pdf-entwurf-hinweis')).toHaveTextContent('ENTWURF')
    await user.click(screen.getByTestId('bk-pdf-sammel'))
    await waitFor(() => expect(api.sammelPdf).toHaveBeenCalledWith('ab1'))
    expect(vi.mocked(speicherePdf)).toHaveBeenCalled()
    const ergebnis = await screen.findByTestId('bk-pdf-ergebnis')
    expect(ergebnis).toHaveAttribute('data-art', 'entwurf')
    expect(ergebnis).toHaveTextContent('ENTWURF (Wasserzeichen)')
  })

  it('PDF je Mieter: final wird als „finales PDF“ gemeldet', async () => {
    const user = userEvent.setup()
    rendere(detail({ status: 'verbucht', mieterabrechnungen: [mieterVerbucht({ dokument: pdf })] }))
    await warteAufTabelle()
    expect(screen.getByTestId('bk-versand-pdf')).toHaveTextContent('final im DMS')
    await user.click(screen.getByTestId('bk-versand-pdf-laden'))
    await waitFor(() => expect(api.mieterabrechnungPdf).toHaveBeenCalledWith('ma1'))
    expect(await screen.findByTestId('bk-pdf-ergebnis')).toHaveTextContent('finales PDF')
  })

  it('Fehler beim Download (409) wird mit dem Backend-Text angezeigt', async () => {
    const user = userEvent.setup()
    api.sammelPdf.mockRejectedValue({ response: { status: 409, data: { error: 'Die Abrechnung hat noch keine Mieterabrechnungen.', code: 'status' } } })
    rendere()
    await warteAufTabelle()
    await user.click(screen.getByTestId('bk-pdf-sammel'))
    expect(await screen.findByTestId('bk-fehler')).toHaveTextContent('noch keine Mieterabrechnungen')
  })

  it('Finale PDFs erzeugen (frei, verbucht): ruft pdfErzeugen und meldet den Erfolg', async () => {
    const user = userEvent.setup()
    api.pdfErzeugen.mockResolvedValue(detail({ status: 'verbucht', mieterabrechnungen: [mieterVerbucht({ dokument: pdf })] }))
    rendere()
    await warteAufTabelle()
    expect(screen.queryByTestId('bk-versand-gesperrt')).not.toBeInTheDocument()
    await user.click(screen.getByTestId('bk-pdf-erzeugen'))
    await waitFor(() => expect(api.pdfErzeugen).toHaveBeenCalledWith('ab1'))
    expect(await screen.findByTestId('bk-versand-meldung')).toHaveTextContent('finalen PDFs')
  })

  it('400 vermieter_steuerangaben_fehlen: Hindernisliste und Link zum Objekt', async () => {
    const user = userEvent.setup()
    api.pdfErzeugen.mockRejectedValue({ response: { status: 400, data: { error: 'Das Dokument ist nicht erzeugbar.', hindernisse: [hinweis('vermieter_steuerangaben_fehlen', 'hindernis', { meldung: 'Am Objekt fehlen Vermieterangaben.' })] } } })
    rendere()
    await warteAufTabelle()
    await user.click(screen.getByTestId('bk-pdf-erzeugen'))
    expect(await screen.findByTestId('bk-fehler-hindernisse')).toHaveTextContent('Am Objekt fehlen Vermieterangaben.')
    expect(screen.getByTestId('bk-pdf-objekt-link')).toHaveAttribute('href', '/objekte/o1')
  })

  it('wenn bereits alle PDFs erzeugt sind, ist „Finale PDFs erzeugen“ mit Grund deaktiviert', async () => {
    rendere(detail({ status: 'versendet', mieterabrechnungen: [mieterVerbucht({ dokument: pdf })] }))
    await warteAufTabelle()
    await waitFor(() => expect(screen.getByTestId('bk-pdf-erzeugen')).toHaveAttribute('title', 'Alle finalen PDFs sind bereits erzeugt.'))
    expect(screen.getByTestId('bk-pdf-erzeugen')).toBeDisabled()
  })
})

describe('BKSchrittVersand: Versandvorschau und Versand', () => {
  const vorbereitet = { id: 's1', nummer: 'S-2027-0001', status: 'zur_pruefung', kanal: 'brief' }

  it('Tabelle: Empfänger, Kanal-Vorschlag, Hinweise, Schreiben-Status, Versand-/Zugangsdatum und Fristampel je Mieter', async () => {
    api.versandvorschau.mockResolvedValue(versandvorschau({
      mieter: [versandMieter({
        empfaenger_name: 'Erika Betreuerin', kanal: 'email', kanal_hinweis: 'Versand als Brief: keine E-Mail-Adresse hinterlegt.', zustand: 'vorbereitet', schreiben: vorbereitet,
        hindernisse: [], warnungen: [
          hinweis('anschrift_pruefen_ehemaliger_mieter', 'warnung', { meldung: 'Vertrag MV-H1-0001: Das Mietverhältnis ist am 31.12.2026 beendet; bitte Anschrift prüfen.' }),
          hinweis('zugang_vor_frist_unsicher', 'warnung', { meldung: 'Vertrag MV-H1-0001: Bei Versand als Brief ist der Zugang nicht sicher.' }),
        ],
        fristampel: fristampelDaten({ zustand: 'rot', code: 'frist_knapp', tage_bis_frist: 9, text: 'Die Frist endet in 9 Tag(en).' }),
      })],
    }))
    const m = mieterVerbucht({ dokument: pdf, schreiben: vorbereitet, versandweg: 'brief', versendet_am: '2027-03-02T11:00:00Z', zugang_am: '2027-03-06', zugang_art: 'brief_vermutet' })
    rendere(detail({ status: 'verbucht', mieterabrechnungen: [m] }))
    const zeile = await screen.findByTestId('bk-versand-zeile')
    await waitFor(() => expect(within(zeile).getByTestId('bk-versand-empfaenger')).toHaveTextContent('Erika Betreuerin'))
    expect(within(zeile).getByTestId('bk-versand-kanal')).toHaveTextContent('E-Mail')
    expect(zeile).toHaveTextContent('keine E-Mail-Adresse hinterlegt')
    const hinweise = within(zeile).getByTestId('bk-versand-hinweise')
    expect(within(hinweise).getByText('Anschrift prüfen (ehemaliger Mieter)')).toBeInTheDocument()
    expect(hinweise).toHaveTextContent('Das Mietverhältnis ist am 31.12.2026 beendet')
    expect(hinweise).not.toHaveTextContent('Vertrag MV-H1-0001:')
    expect(hinweise.querySelector('[data-code="zugang_vor_frist_unsicher"]')).not.toBeNull()
    expect(within(zeile).getByTestId('bk-versand-schreiben')).toHaveTextContent('S-2027-0001')
    expect(within(zeile).getByTestId('bk-versand-schreiben')).toHaveTextContent('zur Prüfung')
    expect(within(zeile).getByTestId('bk-versand-versendet')).toHaveTextContent('02.03.2027')
    expect(within(zeile).getByTestId('bk-versand-versendet')).toHaveTextContent('Brief')
    expect(within(zeile).getByTestId('bk-versand-zugang')).toHaveTextContent('06.03.2027')
    expect(within(zeile).getByTestId('bk-versand-zugang')).toHaveTextContent('Brief (vermuteter Zugang)')
    const ampel = within(zeile).getByTestId('bk-versand-frist')
    expect(ampel).toHaveAttribute('data-zustand', 'rot')
    expect(ampel).toHaveAttribute('data-code', 'frist_knapp')
    expect(ampel).toHaveTextContent('Frist knapp (noch 9 Tage)')
    expect(within(zeile).getByTestId('bk-versand-frist-text')).toHaveTextContent('Die Frist endet in 9 Tag(en).')
  })

  it('Versandstand-Zähler: zuerst aus dem Detail, nach dem Laden aus der Versandvorschau', async () => {
    api.versandvorschau.mockResolvedValue(versandvorschau({ versandstand: { gesamt: 4, mit_pdf: 3, versendet: 2, zugegangen: 1 } }))
    rendere(detail({ status: 'verbucht', mieterabrechnungen: [mieterVerbucht()], versandstand: { gesamt: 3, mit_pdf: 2, versendet: 1, zugegangen: 0 } }))
    await warteAufTabelle()
    await waitFor(() => expect(screen.getByTestId('bk-versandstand')).toHaveTextContent('Finale PDFs 3 von 4, versendet 2 von 4, Zugang erfasst 1 von 4'))
  })

  it('Versand vorbereiten sendet die IDs der bereiten Mieter (nicht alle); Versenden die der vorbereiteten', async () => {
    const user = userEvent.setup()
    api.versandvorschau.mockResolvedValue(versandvorschau({
      mieter: [
        versandMieter({ mieterabrechnung: 'ma1', zustand: 'bereit' }),
        versandMieter({ mieterabrechnung: 'ma2', zustand: 'blockiert', dokument: false }),
        versandMieter({ mieterabrechnung: 'ma3', zustand: 'vorbereitet', schreiben: vorbereitet }),
      ],
    }))
    api.versandVorbereiten.mockResolvedValue(detail({ status: 'verbucht' }))
    api.versenden.mockResolvedValue(detail({ status: 'verbucht' }))
    rendere(detail({ status: 'verbucht', mieterabrechnungen: [mieterVerbucht({ id: 'ma1' }), mieterVerbucht({ id: 'ma2', mietvertrag: 'mv2' }), mieterVerbucht({ id: 'ma3', mietvertrag: 'mv3' })] }))
    await waitFor(() => expect(screen.getByTestId('bk-versand-vorbereiten')).toBeEnabled())
    await user.click(screen.getByTestId('bk-versand-vorbereiten'))
    await waitFor(() => expect(api.versandVorbereiten).toHaveBeenCalledWith('ab1', { mieterabrechnung_ids: ['ma1'] }))
    await user.click(screen.getByTestId('bk-versenden'))
    await waitFor(() => expect(api.versenden).toHaveBeenCalledWith('ab1', { mieterabrechnung_ids: ['ma3'] }))
  })

  it('„Als Brief“ erzwingt nur kanal=brief (Vorschau und Aktionen); ohne Haken wird kein kanal gesendet', async () => {
    const user = userEvent.setup()
    api.versandVorbereiten.mockResolvedValue(detail({ status: 'verbucht' }))
    rendere()
    await waitFor(() => expect(screen.getByTestId('bk-versand-vorbereiten')).toBeEnabled())
    expect(api.versandvorschau).toHaveBeenLastCalledWith('ab1', undefined)
    await user.click(screen.getByTestId('bk-versand-brief'))
    await waitFor(() => expect(api.versandvorschau).toHaveBeenLastCalledWith('ab1', 'brief'))
    await waitFor(() => expect(screen.getByTestId('bk-versand-vorbereiten')).toBeEnabled())
    await user.click(screen.getByTestId('bk-versand-vorbereiten'))
    await waitFor(() => expect(api.versandVorbereiten).toHaveBeenCalledWith('ab1', { mieterabrechnung_ids: ['ma1'], kanal: 'brief' }))
  })

  it('409 schreiben_offen beim Vorbereiten: verständlicher Text', async () => {
    const user = userEvent.setup()
    api.versandVorbereiten.mockRejectedValue({ response: { status: 409, data: { error: 'Es gibt bereits ein offenes Anschreiben.', code: 'schreiben_offen' } } })
    rendere()
    await waitFor(() => expect(screen.getByTestId('bk-versand-vorbereiten')).toBeEnabled())
    await user.click(screen.getByTestId('bk-versand-vorbereiten'))
    expect(await screen.findByTestId('bk-fehler')).toHaveTextContent('erst versenden oder in der Korrespondenz verwerfen')
  })

  it('fehlende Vorlage (globales Hindernis) sperrt Vorbereiten und Versenden mit dem Grund', async () => {
    api.versandvorschau.mockResolvedValue(versandvorschau({ hindernisse: [hinweis('vorlage_fehlt', 'hindernis', { meldung: 'Vorlage fehlt: bk_abrechnung_mieter.' })] }))
    rendere()
    await waitFor(() => expect(screen.getByTestId('bk-versand-vorbereiten')).toHaveAttribute('title', 'Vorlage fehlt: bk_abrechnung_mieter.'))
    expect(screen.getByTestId('bk-versand-vorbereiten')).toBeDisabled()
    expect(screen.getByTestId('bk-versenden')).toBeDisabled()
  })
})

describe('BKSchrittVersand: manueller Versand', () => {
  const mitPdf = () => detail({ status: 'verbucht', mieterabrechnungen: [mieterVerbucht({ dokument: pdf })] })

  it('Dialog: Nachweis ist Pflicht, gesendet werden Weg, Datum und Nachweis', async () => {
    const user = userEvent.setup()
    api.versandManuell.mockResolvedValue(mitPdf())
    rendere(mitPdf())
    await warteAufTabelle()
    await user.click(screen.getByTestId('bk-versand-manuell'))
    const speichern = screen.getByTestId('bk-versand-manuell-speichern')
    expect(speichern).toBeDisabled()
    await user.selectOptions(screen.getByLabelText('Versandweg'), 'bote')
    await user.type(screen.getByLabelText('Nachweis (Pflicht)'), 'Übergabeprotokoll vom Boten')
    expect(speichern).toBeEnabled()
    await user.click(speichern)
    await waitFor(() => expect(api.versandManuell).toHaveBeenCalledTimes(1))
    expect(api.versandManuell).toHaveBeenCalledWith('ma1', expect.objectContaining({ versandweg: 'bote', nachweis: 'Übergabeprotokoll vom Boten', versendet_am: expect.stringMatching(/^\d{4}-\d{2}-\d{2}$/) }))
  })

  it('409 schreiben_offen und versand_vorhanden werden verständlich angezeigt', async () => {
    const user = userEvent.setup()
    api.versandManuell.mockRejectedValueOnce({ response: { status: 409, data: { error: 'Für die Mieterabrechnung gibt es ein offenes Anschreiben.', code: 'schreiben_offen' } } })
    rendere(mitPdf())
    await warteAufTabelle()
    await user.click(screen.getByTestId('bk-versand-manuell'))
    await user.type(screen.getByLabelText('Nachweis (Pflicht)'), 'Beleg liegt vor')
    await user.click(screen.getByTestId('bk-versand-manuell-speichern'))
    expect(await screen.findByTestId('bk-fehler')).toHaveTextContent('offene Anschreiben')
    expect(screen.getByTestId('bk-fehler')).toHaveTextContent('erst versenden oder in der Korrespondenz verwerfen')
    api.versandManuell.mockRejectedValueOnce({ response: { status: 409, data: { error: 'Der Versand ist bereits vermerkt (02.03.2027, brief).', code: 'versand_vorhanden' } } })
    await user.click(screen.getByTestId('bk-versand-manuell-speichern'))
    await waitFor(() => expect(screen.getByTestId('bk-fehler')).toHaveTextContent('bereits vermerkt'))
    expect(screen.getByTestId('bk-fehler')).toHaveTextContent('lässt sich nicht mehr ändern')
  })

  it('ohne finales PDF oder mit vermerktem Versand ist der Button gesperrt (mit Grund)', async () => {
    rendere(detail({ status: 'verbucht', mieterabrechnungen: [
      mieterVerbucht({ id: 'ma1', dokument: null }), mieterVerbucht({ id: 'ma2', mietvertrag: 'mv2', dokument: pdf, versendet_am: '2027-03-02T11:00:00Z', versandweg: 'brief' }),
    ] }))
    await warteAufTabelle()
    const knoepfe = screen.getAllByTestId('bk-versand-manuell')
    expect(knoepfe[0]).toBeDisabled()
    expect(knoepfe[0]).toHaveAttribute('title', 'Zuerst das finale PDF erzeugen.')
    expect(knoepfe[1]).toBeDisabled()
    expect(knoepfe[1]).toHaveAttribute('title', 'Der Versand ist bereits vermerkt.')
  })
})

describe('BKSchrittVersand: Zugang und Zugangsvorschlag', () => {
  const mitZugang = () => detail({ status: 'versendet', mieterabrechnungen: [mieterVerbucht({ dokument: pdf, versendet_am: '2027-03-02T11:00:00Z', versandweg: 'brief', zugang_am: '2026-03-06', zugang_art: 'einschreiben' })] })

  it('Zugang erfassen (erstmals): Nachweis Pflicht, Art nur manuell (nie „vermutet“), sendet die Eingabe', async () => {
    const user = userEvent.setup()
    api.zugangErfassen.mockResolvedValue(detail({ status: 'verbucht' }))
    rendere(detail({ status: 'verbucht', mieterabrechnungen: [mieterVerbucht({ dokument: pdf })] }))
    await warteAufTabelle()
    await user.click(screen.getByTestId('bk-zugang-erfassen'))
    const optionen = within(screen.getByLabelText('Art des Zugangs')).getAllByRole('option').map(o => (o as HTMLOptionElement).value)
    expect(optionen).toEqual(['einschreiben', 'bote', 'persoenlich', 'sonstig'])
    expect(screen.getByTestId('bk-zugang-beweis')).toHaveTextContent('Zugang der Abrechnung beim Mieter hat der Vermieter zu beweisen')
    const speichern = screen.getByTestId('bk-zugang-speichern')
    expect(speichern).toBeDisabled()
    await user.selectOptions(screen.getByLabelText('Art des Zugangs'), 'bote')
    await user.type(screen.getByLabelText('Nachweis (Pflicht)'), 'Empfangsbestätigung')
    await user.click(speichern)
    await waitFor(() => expect(api.zugangErfassen).toHaveBeenCalledWith('ma1', expect.objectContaining({ zugang_art: 'bote', nachweis: 'Empfangsbestätigung' })))
  })

  it('gesetzter Zugang: Nicht-Superuser kann nicht ändern (Button gesperrt mit Grund), kein Aufruf', async () => {
    const user = userEvent.setup()
    rendere(mitZugang())
    await warteAufTabelle()
    const knopf = screen.getByTestId('bk-zugang-erfassen')
    expect(knopf).toHaveTextContent('Zugang ändern')
    expect(knopf).toBeDisabled()
    expect(knopf).toHaveAttribute('title', expect.stringContaining('nur ein Administrator'))
    await user.click(knopf)
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(api.zugangErfassen).not.toHaveBeenCalled()
  })

  it('gesetzter Zugang: Superuser ändert nur mit Begründung ab 10 Zeichen; 403 vom Backend wird verständlich angezeigt', async () => {
    const user = userEvent.setup()
    nutzer.superuser = true
    api.zugangErfassen.mockRejectedValue({ response: { status: 403, data: { error: 'Ein bereits erfasster Zugang darf nur ein Administrator (Superuser) ändern.' } } })
    rendere(mitZugang())
    await warteAufTabelle()
    const knopf = screen.getByTestId('bk-zugang-erfassen')
    expect(knopf).toBeEnabled()
    await user.click(knopf)
    expect(screen.getByTestId('bk-zugang-aendern-hinweis')).toHaveTextContent('Nachweis-Journal')
    const speichern = screen.getByTestId('bk-zugang-speichern')
    await user.type(screen.getByLabelText(/Begründung der Änderung/), 'kurz')
    expect(speichern).toBeDisabled()
    await user.type(screen.getByLabelText(/Begründung der Änderung/), ' und jetzt ausführlich')
    expect(speichern).toBeEnabled()
    await user.click(speichern)
    const fehler = await screen.findByTestId('bk-fehler')
    expect(fehler).toHaveTextContent('Superuser')
    expect(fehler).not.toHaveTextContent('Ausnahme')
  })

  it('Zugangsvorschlag: Hinweis „vom Vermieter zu beweisen“, Übernahme nur nach ausdrücklicher Bestätigung mit der gewählten ID', async () => {
    const user = userEvent.setup()
    api.zugangUebernehmen.mockResolvedValue(detail({ status: 'versendet' }))
    const m = mieterVerbucht({
      dokument: pdf, versendet_am: '2027-03-02T11:00:00Z', versandweg: 'brief',
      zugang_vorschlag: { zugang_am: '2027-03-06', zugang_art: 'brief_vermutet', versandtag: '2027-03-02', puffer_tage: 4, uebernehmbar: true },
    })
    rendere(detail({ status: 'verbucht', mieterabrechnungen: [m] }))
    await warteAufTabelle()
    expect(screen.getByTestId('bk-zugang-vorschlag')).toHaveTextContent('Vorschlag: 06.03.2027')
    expect(m.zugang_am).toBeNull()                                                  // nie automatisch gesetzt
    expect(api.zugangUebernehmen).not.toHaveBeenCalled()
    await user.click(screen.getByTestId('bk-zugang-uebernehmen'))
    expect(screen.getByTestId('bk-zugang-uebernehmen-hinweis')).toHaveTextContent('hat der Vermieter zu beweisen')
    expect(screen.getByTestId('bk-zugang-uebernehmen-hinweis')).toHaveTextContent('nie automatisch')
    expect(api.zugangUebernehmen).not.toHaveBeenCalled()
    await user.click(screen.getByTestId('bk-zugang-uebernehmen-bestaetigen'))
    await waitFor(() => expect(api.zugangUebernehmen).toHaveBeenCalledWith('ab1', ['ma1']))
  })

  it('Vorschlag in der Zukunft: nicht übernehmbar (Button gesperrt), keine Sammelübernahme', async () => {
    const m = mieterVerbucht({
      dokument: pdf, versendet_am: '2027-03-02T11:00:00Z', versandweg: 'brief',
      zugang_vorschlag: { zugang_am: '2099-01-06', zugang_art: 'brief_vermutet', versandtag: '2099-01-02', puffer_tage: 4, uebernehmbar: false },
    })
    rendere(detail({ status: 'verbucht', mieterabrechnungen: [m] }))
    await warteAufTabelle()
    expect(screen.getByTestId('bk-zugang-uebernehmen')).toBeDisabled()
    expect(screen.queryByTestId('bk-zugang-uebernehmen-alle')).not.toBeInTheDocument()
    expect(screen.getByTestId('bk-zugang-vorschlag')).toHaveTextContent('liegt noch in der Zukunft')
  })

  it('Sammelübernahme: alle übernehmbaren Vorschläge in einem Aufruf (alles oder nichts)', async () => {
    const user = userEvent.setup()
    api.zugangUebernehmen.mockResolvedValue(detail({ status: 'versendet' }))
    const vorschlag = { zugang_am: '2027-03-06', zugang_art: 'email_vermutet' as const, versandtag: '2027-03-06', puffer_tage: 0, uebernehmbar: true }
    rendere(detail({ status: 'verbucht', mieterabrechnungen: [
      mieterVerbucht({ id: 'ma1', zugang_vorschlag: vorschlag }), mieterVerbucht({ id: 'ma2', mietvertrag: 'mv2', zugang_vorschlag: vorschlag }), mieterVerbucht({ id: 'ma3', mietvertrag: 'mv3' }),
    ] }))
    await warteAufTabelle()
    await user.click(screen.getByTestId('bk-zugang-uebernehmen-alle'))
    await user.click(screen.getByTestId('bk-zugang-uebernehmen-bestaetigen'))
    await waitFor(() => expect(api.zugangUebernehmen).toHaveBeenCalledWith('ab1', ['ma1', 'ma2']))
  })
})

describe('BKSchrittVersand: Steuer (N71) und Rechnungsnummer', () => {
  it('steuerfreier Vertrag: nie USt-Zahlen oder Rechnungsnummer im Schritt', async () => {
    rendere(detail({ status: 'verbucht', mieterabrechnungen: [mieterVerbucht({ umsatzsteuer_option: false, rechnungsnummer: 'BK2026-MV-1-V1', kosten_ust: '190.00', ergebnis_ust: '38.00' })] }))
    const tabelle = await warteAufTabelle()
    expect(tabelle).toHaveTextContent('Nachzahlung 238,00')
    expect(screen.queryByTestId('bk-versand-rechnungsnummer')).not.toBeInTheDocument()
    expect(screen.getByTestId('bk-schritt-versand').textContent).not.toMatch(/USt|Umsatzsteuer|(?<![\d.])38,00|190,00|BK2026/)
  })

  it('steuerpflichtiger Vertrag: Rechnungsnummer und Hinweis auf die Vermieterangaben', async () => {
    rendere(detail({ status: 'verbucht', mieterabrechnungen: [mieterVerbucht({ umsatzsteuer_option: true, rechnungsnummer: 'BK2026-MV-H1-0001-V1' })] }))
    await warteAufTabelle()
    expect(screen.getByTestId('bk-versand-rechnungsnummer')).toHaveTextContent('BK2026-MV-H1-0001-V1')
    expect(screen.getByTestId('bk-pdf-bereich')).toHaveTextContent('Vermieterangaben')
  })
})
