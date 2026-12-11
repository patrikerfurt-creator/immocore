import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, within, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { AxiosError } from 'axios'
import {
  MietMahnwesen, simulationAusLauf, MIET_MAHN_RECHTSHINWEIS, MIET_MAHN_GATE_TITEL, MIET_MAHN_GATE_HINWEIS,
  MIET_MAHN_AUSFUEHREN_TEXT, MIET_MAHN_STATUS_TITEL, statusHinweise,
} from './MietMahnwesen'
import { mietMahnwesenApi } from '../../api/mietMahnwesen'
import type {
  MietMahnAusfuehrung, MietMahnlauf, MietMahnSimulation, MietMahnStatus, MietMahnVertrag,
} from '../../api/mietMahnwesen'
import { useObjektStore } from '../../stores/objekt'

vi.mock('../../api/mietMahnwesen', async importOriginal => {
  const orig = await importOriginal<typeof import('../../api/mietMahnwesen')>()
  return {
    ...orig,
    mietMahnwesenApi: {
      simuliere: vi.fn(), freigeben: vi.fn(), ausfuehren: vi.fn(), verwerfen: vi.fn(), laeufe: vi.fn(), status: vi.fn(),
    },
  }
})

const api = vi.mocked(mietMahnwesenApi)

function vertrag(extra: Partial<MietMahnVertrag> & { personenkonto_id: string; empfaenger: string }): MietMahnVertrag {
  return {
    mietvertrag_id: `mv-${extra.personenkonto_id}`, mahnstufe: 1, zahlungsfrist_tage: 7,
    hauptforderung_offen: '1190.00', nebenforderung_offen: '0.00', op_summe: '1190.00',
    gebuehr: '5.00', zinsen: '12.34', gesamtforderung: '1207.34', aufschlag: '5.00',
    hinweise: [], hinweis_texte: [], pruefsumme: 'abc', posten: [], zins_detail: [],
    ausgeschlossene_posten: [], abgewaehlt: false, ...extra,
  }
}

const MAX = vertrag({
  personenkonto_id: 'pk1', empfaenger: 'Max Mieter',
  hinweise: ['KUENDIGUNGSSCHWELLE', 'MAHNGEBUEHR_HOCH'],
  hinweis_texte: ['Kündigungsvoraussetzungen möglicherweise erfüllt – anwaltliche Prüfung', 'Mahngebühr über 5,00 € – anwaltlich prüfen'],
  nebenforderung_offen: '5.00',
  posten: [
    {
      ref_id: 's1', opos_nr: 'OPOS-1', art: 'hauptforderung', bezeichnung: 'Miete 10/2026', faellig_am: '2026-10-03',
      verzug_ab: '2026-10-08', betrag_ursprung: '1190.00', betrag_offen: '1190.00', mahnstufe: 0,
    },
    {
      ref_id: 's9', opos_nr: 'OPOS-9', art: 'kosten', bezeichnung: 'Mahngebühr 09/2026', faellig_am: '2026-09-20',
      verzug_ab: null, betrag_ursprung: '5.00', betrag_offen: '5.00', mahnstufe: 0,
    },
  ],
  zins_detail: [{
    haupt_sollstellung_id: 's1', opos_nr: 'OPOS-1', periode: '2026-10-01', verzug_ab: '2026-10-08',
    zins_kumuliert: '12.34', bereits_erhoben: '0.00', betrag: '12.34',
    segmente: [{ von: '2026-10-08', bis: '2027-01-01', rest: '1190.00', basiszins: '2.00', satz: '7.00', tage: 85, zins_exakt: '12.3400' }],
  }],
})
const ERIKA = vertrag({
  personenkonto_id: 'pk2', empfaenger: 'Erika Beispiel', gebuehr: '0.00', zinsen: '0.00', gesamtforderung: '800.00',
  hauptforderung_offen: '800.00', op_summe: '800.00',
  posten: [
    {
      ref_id: 's2', opos_nr: 'OPOS-2', art: 'hauptforderung', bezeichnung: 'Miete 11/2026', faellig_am: '2026-11-03',
      verzug_ab: '2026-11-08', betrag_ursprung: '800.00', betrag_offen: '800.00', mahnstufe: 0,
    },
    {
      ref_id: 's3', opos_nr: 'OPOS-3', art: 'hauptforderung', bezeichnung: 'Miete 12/2026', faellig_am: '2026-12-03',
      verzug_ab: '2026-12-08', betrag_ursprung: '800.00', betrag_offen: '800.00', mahnstufe: 0,
    },
  ],
})

const SIM: MietMahnSimulation = {
  lauf_id: 'l1', quelle: 'miete', status: 'simulation', stichtag: '2026-12-10', anzahl: 2,
  gesamt_gebuehren: 5, gesamt_zinsen: 12.34, vertraege: [MAX, ERIKA],
  ohne_lauf: [{
    personenkonto_id: 'pk3', mietvertrag_id: 'mv3', empfaenger: 'Otto Obergrenze', grund: 'MAX_STUFE',
    hinweise: ['MAX_STUFE'], hinweis_texte: ['Höchste Mahnstufe erreicht – kein weiterer automatischer Mahnlauf'],
    hauptforderung_offen: '2000.00',
  }],
  fehler: [
    { personenkonto_id: 'pk4', mietvertrag_id: 'mv4', empfaenger: 'Fritz Fehler', fehler: 'Am Objekt ist kein Bundesland hinterlegt - bitte das Bundesland im Objekt pflegen.' },
    { personenkonto_id: 'pk5', mietvertrag_id: 'mv5', empfaenger: 'Gina Gap', fehler: 'Für das Halbjahr ab 01.07.2026 ist kein Basiszinssatz gepflegt.' },
  ],
}

const PROTOKOLL: MietMahnAusfuehrung = {
  ok: 1, uebersprungen: 1, fehler: 0, abgewaehlt: 1,
  protokoll: [
    { status: 'gemahnt', personenkonto_id: 'pk1', empfaenger: 'Max Mieter', text: '1. Mahnung angelegt.', gebuehr: '5.00', zinsen: '12.34' },
    { status: 'uebersprungen', personenkonto_id: 'pk2', empfaenger: 'Erika Beispiel', text: 'Geändert seit Freigabe, neu simulieren.' },
    { status: 'abgewaehlt', personenkonto_id: 'pk6', empfaenger: 'Anton Abgewählt', text: 'Mieterkonto bei der Freigabe abgewählt.' },
  ],
}

function axiosFehler(error: string) {
  const e = new AxiosError('Request failed with status code 400')
  e.response = { status: 400, data: { error }, statusText: '', headers: {}, config: {} as never }
  return e
}

function heuteLokal() {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

function rendere() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter><MietMahnwesen /></MemoryRouter>
    </QueryClientProvider>,
  )
}

const STATUS_OK: MietMahnStatus = {
  gate_aktiv: true,
  basiszins: { halbjahre_fehlend: [], letzte_quelle: 'Bundesbank' },
  objekte_ohne_bundesland: [],
  mahn_einstellung_vorhanden: true,
  objekte_ohne_mahn_einstellung: [],
  vorlagen: { mahnung_1_freigegeben: true, mahnung_2_freigegeben: true },
}

beforeEach(() => {
  vi.clearAllMocks()
  api.status.mockResolvedValue(STATUS_OK)
  useObjektStore.setState({ selectedId: 'o1', selectedName: 'Haus', selectedNummer: 'H1', selectedTyp: 'ZH' })
  api.laeufe.mockResolvedValue([])
  api.simuliere.mockResolvedValue(SIM)
})

async function vorschlagErstellen() {
  const user = userEvent.setup()
  rendere()
  await user.click(screen.getByRole('button', { name: 'Mahnvorschlag erstellen' }))
  await screen.findByRole('table', { name: 'Mahnvorschlag je Vertrag' })
  return user
}

describe('MietMahnwesen — Objekttyp und Rahmen', () => {
  it('zeigt bei einem WEG-Objekt nur den Hinweis (kein Vorschlag-Button)', () => {
    useObjektStore.setState({ selectedTyp: 'WEG' })
    rendere()
    expect(screen.getByText(/nur für Zinshaus- \(ZH\) und SEV-Objekte verfügbar/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Mahnvorschlag erstellen' })).not.toBeInTheDocument()
    expect(api.laeufe).not.toHaveBeenCalled()
  })

  it('verlangt ein ausgewähltes Objekt', () => {
    useObjektStore.setState({ selectedId: null })
    rendere()
    expect(screen.getByText(/zuerst ein Objekt/)).toBeInTheDocument()
  })

  it('zeigt den Rechtshinweis und den Stichtag mit Default heute', () => {
    rendere()
    expect(screen.getByText(MIET_MAHN_RECHTSHINWEIS)).toBeInTheDocument()
    expect(MIET_MAHN_RECHTSHINWEIS).toContain('keine Kündigungsandrohung')
    expect(screen.getByLabelText('Stichtag')).toHaveValue(heuteLokal())
  })
})

describe('MietMahnwesen — Vorschlag', () => {
  it('ruft simuliere mit Objekt und Stichtag und zeigt die Tabelle je Vertrag', async () => {
    await vorschlagErstellen()
    expect(api.simuliere).toHaveBeenCalledWith('o1', heuteLokal())
    const zeile = screen.getByTestId('vertrag-pk1')
    expect(within(zeile).getByText('Max Mieter')).toBeInTheDocument()
    expect(within(zeile).getByText('1. Mahnung')).toBeInTheDocument()
    expect(within(zeile).getByText(/1\.190,00/)).toBeInTheDocument()
    expect(within(zeile).getByText(/12,34/)).toBeInTheDocument()
    expect(within(zeile).getByText(/1\.207,34/)).toBeInTheDocument()
    // Klartext der Hinweise
    expect(within(zeile).getByText('Kündigungsvoraussetzungen möglicherweise erfüllt – anwaltliche Prüfung')).toBeInTheDocument()
    expect(within(zeile).getByText(/Mahngebühr über 5,00 €/)).toBeInTheDocument()
    expect(within(zeile).getByText(/alte Nebenforderungen/)).toBeInTheDocument()
  })

  it('klappt Posten und Zinsdetail (Segmente von/bis/Rest/Satz/Tage) auf', async () => {
    const user = await vorschlagErstellen()
    const zeile = screen.getByTestId('vertrag-pk1')
    expect(screen.queryByRole('table', { name: 'Posten Max Mieter' })).not.toBeInTheDocument()
    await user.click(within(zeile).getByRole('button', { name: /2 Posten/ }))
    const posten = screen.getByRole('table', { name: 'Posten Max Mieter' })
    expect(within(posten).getByText('OPOS-1')).toBeInTheDocument()
    expect(within(posten).getByText('OPOS-9')).toBeInTheDocument()
    expect(within(posten).getByText('(Gebühr)')).toBeInTheDocument()

    await user.click(within(zeile).getByRole('button', { name: /Zinsdetail/ }))
    const seg = screen.getByRole('table', { name: 'Zinssegmente OPOS-1' })
    expect(within(seg).getByText('08.10.2026')).toBeInTheDocument()
    expect(within(seg).getByText('01.01.2027')).toBeInTheDocument()
    expect(within(seg).getByText(/7,00 %/)).toBeInTheDocument()
    expect(within(seg).getByText('85')).toBeInTheDocument()
  })

  it('zeigt die Abschnitte „Ohne Mahnlauf“ und „Fehler“ mit Hilfe-Links', async () => {
    await vorschlagErstellen()
    const ohne = screen.getByRole('table', { name: 'Ohne Mahnlauf' })
    expect(within(ohne).getByText('Otto Obergrenze')).toBeInTheDocument()
    expect(within(ohne).getByText(/Höchste Mahnstufe erreicht/)).toBeInTheDocument()

    const fehler = screen.getByRole('region', { name: 'Fehler' })
    expect(within(fehler).getByText(/kein Bundesland hinterlegt/)).toBeInTheDocument()
    expect(within(fehler).getByRole('link', { name: /Bundesland in der Objektpflege/ })).toHaveAttribute('href', '/objekte/o1')
    expect(within(fehler).getByText(/kein Basiszinssatz gepflegt/)).toBeInTheDocument()
    expect(within(fehler).getByRole('link', { name: 'Basiszinssätze pflegen' })).toHaveAttribute('href', '/buchhaltung/basiszinssaetze')
  })
})

describe('MietMahnwesen — Abwahl, Freigabe, Ausführung', () => {
  it('Abwahl je Vertrag und je Hauptforderung geht in die Freigabe; danach erscheint „Ausführen“', async () => {
    const user = await vorschlagErstellen()
    api.freigeben.mockResolvedValue({
      ...SIM, status: 'freigegeben', anzahl: 1,
      vertraege: [{ ...MAX, abgewaehlt: true, abwahl_grund: 'Mieterkonto bei der Freigabe abgewählt.' },
        { ...ERIKA, ausgeschlossene_posten: ['s3'] }],
    })
    expect(screen.queryByRole('button', { name: 'Ausführen' })).not.toBeInTheDocument()

    await user.click(screen.getByRole('checkbox', { name: 'Max Mieter mahnen' }))
    await user.click(within(screen.getByTestId('vertrag-pk2')).getByRole('button', { name: /2 Posten/ }))
    await user.click(screen.getByRole('checkbox', { name: 'Posten OPOS-3 mahnen' }))
    // Nebenforderungen sind nicht abwählbar
    expect(screen.queryByRole('checkbox', { name: /OPOS-9/ })).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Freigeben' }))
    await waitFor(() => expect(api.freigeben).toHaveBeenCalledWith('l1', {
      abgewaehlte_personenkonto_ids: ['pk1'], abgewaehlte_posten_ids: ['s3'],
    }))
    expect(await screen.findByRole('button', { name: 'Ausführen' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Freigeben' })).not.toBeInTheDocument()
    expect(screen.getByText(/abgewählt: Mieterkonto bei der Freigabe abgewählt\./)).toBeInTheDocument()
    expect(screen.getByText('Freigegeben', { selector: 'span.inline-flex' })).toBeInTheDocument()
  })

  it('Posten abgewählter Mieterkonten werden nicht mitgeschickt', async () => {
    const user = await vorschlagErstellen()
    api.freigeben.mockResolvedValue({ ...SIM, status: 'freigegeben' })
    await user.click(within(screen.getByTestId('vertrag-pk2')).getByRole('button', { name: /2 Posten/ }))
    await user.click(screen.getByRole('checkbox', { name: 'Posten OPOS-3 mahnen' }))
    await user.click(screen.getByRole('checkbox', { name: 'Erika Beispiel mahnen' }))
    await user.click(screen.getByRole('button', { name: 'Freigeben' }))
    await waitFor(() => expect(api.freigeben).toHaveBeenCalledWith('l1', {
      abgewaehlte_personenkonto_ids: ['pk2'], abgewaehlte_posten_ids: [],
    }))
  })

  async function freigegeben() {
    const user = await vorschlagErstellen()
    api.freigeben.mockResolvedValue({ ...SIM, status: 'freigegeben' })
    await user.click(screen.getByRole('button', { name: 'Freigeben' }))
    await user.click(await screen.findByRole('button', { name: 'Ausführen' }))
    return user
  }

  it('Ausführen verlangt eine Bestätigung; Abbrechen führt nichts aus', async () => {
    const user = await freigegeben()
    const dialog = screen.getByRole('dialog', { name: 'Mahnlauf ausführen' })
    expect(within(dialog).getByText(MIET_MAHN_AUSFUEHREN_TEXT)).toBeInTheDocument()
    expect(MIET_MAHN_AUSFUEHREN_TEXT).toContain('Mahngebühr und Verzugszinsen als Forderung auf dem Mieterkonto gebucht')
    expect(MIET_MAHN_AUSFUEHREN_TEXT).toContain('Versand erst nach Freigabe des Schreibens')
    expect(api.ausfuehren).not.toHaveBeenCalled()

    await user.click(within(dialog).getByRole('button', { name: 'Abbrechen' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(api.ausfuehren).not.toHaveBeenCalled()
  })

  it('nach der Bestätigung: Protokoll mit Status je Mieter, „geändert seit Freigabe“ hervorgehoben', async () => {
    api.ausfuehren.mockResolvedValue(PROTOKOLL)
    const user = await freigegeben()
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Jetzt ausführen' }))
    await waitFor(() => expect(api.ausfuehren).toHaveBeenCalledWith('l1'))

    const tabelle = await screen.findByRole('table', { name: 'Protokoll' })
    expect(within(tabelle).getByText('Gemahnt')).toBeInTheDocument()
    expect(within(tabelle).getByText('Übersprungen')).toBeInTheDocument()
    expect(within(tabelle).getByText('Abgewählt')).toBeInTheDocument()
    expect(within(tabelle).getByText('1. Mahnung angelegt.')).toBeInTheDocument()
    const geaendert = within(tabelle).getByText('Geändert seit Freigabe, neu simulieren.').closest('tr') as HTMLElement
    expect(geaendert.className).toContain('bg-amber-50')
    expect(within(geaendert).getByText(/Geändert seit Freigabe/).className).toContain('font-semibold')
    expect(screen.getByText(/gemahnt: 1/)).toBeInTheDocument()
    expect(screen.getByText(/übersprungen: 1/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Postausgang' })).toHaveAttribute('href', '/korrespondenz/postausgang')
    // Vorschlag ist weg, Ausführen nicht mehr möglich
    expect(screen.queryByRole('table', { name: 'Mahnvorschlag je Vertrag' })).not.toBeInTheDocument()
  })

  it('Verwerfen ruft verwerfen und schließt den Vorschlag', async () => {
    const user = await vorschlagErstellen()
    api.verwerfen.mockResolvedValue({} as never)
    await user.click(screen.getByRole('button', { name: 'Verwerfen' }))
    await waitFor(() => expect(api.verwerfen).toHaveBeenCalledWith('l1'))
    await waitFor(() => expect(screen.queryByRole('table', { name: 'Mahnvorschlag je Vertrag' })).not.toBeInTheDocument())
  })
})

describe('MietMahnwesen — Gate und Fehler', () => {
  const GATE_TEXT =
    'Das Mahnwesen für Mietobjekte ist noch nicht freigeschaltet (MIET_MAHNWESEN_AKTIV).\nEs wird erst nach Freigabe durch Steuerberater und Rechtsanwalt aktiviert.'

  it('Gate-400: mehrzeiliger Text plus Banner „noch nicht freigeschaltet“ und Hinweis auf den Schalter', async () => {
    api.simuliere.mockRejectedValue(axiosFehler(GATE_TEXT))
    const user = userEvent.setup()
    rendere()
    await user.click(screen.getByRole('button', { name: 'Mahnvorschlag erstellen' }))
    const alert = await screen.findByRole('alert')
    expect(within(alert).getByText(MIET_MAHN_GATE_TITEL)).toBeInTheDocument()
    expect(within(alert).getByText(MIET_MAHN_GATE_HINWEIS)).toBeInTheDocument()
    const text = within(alert).getByText(/Es wird erst nach Freigabe/)
    expect(text.className).toContain('whitespace-pre-line')
    expect(text.textContent).toBe(GATE_TEXT)
    expect(screen.queryByRole('table', { name: 'Mahnvorschlag je Vertrag' })).not.toBeInTheDocument()
  })

  it('andere 400-Texte erscheinen ohne Gate-Banner', async () => {
    api.simuliere.mockRejectedValue(axiosFehler('Der Stichtag eines Mahnlaufs darf nicht in der Zukunft liegen.'))
    const user = userEvent.setup()
    rendere()
    await user.click(screen.getByRole('button', { name: 'Mahnvorschlag erstellen' }))
    const alert = await screen.findByRole('alert')
    expect(within(alert).getByText(/Zukunft/)).toBeInTheDocument()
    expect(within(alert).queryByText(MIET_MAHN_GATE_TITEL)).not.toBeInTheDocument()
  })

  it('Ausführen-400 (Gate) schließt den Dialog und zeigt das Banner', async () => {
    const user = await vorschlagErstellen()
    api.freigeben.mockResolvedValue({ ...SIM, status: 'freigegeben' })
    api.ausfuehren.mockRejectedValue(axiosFehler(GATE_TEXT))
    await user.click(screen.getByRole('button', { name: 'Freigeben' }))
    await user.click(await screen.findByRole('button', { name: 'Ausführen' }))
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Jetzt ausführen' }))
    const alert = await screen.findByRole('alert')
    expect(within(alert).getByText(MIET_MAHN_GATE_TITEL)).toBeInTheDocument()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })
})

describe('MietMahnwesen — bisherige Läufe', () => {
  const LAEUFE: MietMahnlauf[] = [
    {
      id: 'l9', objekt: 'o1', trigger: 'manuell', status: 'ausgefuehrt', erstellt_am: '2026-11-05T10:00:00Z',
      anzahl_mahnungen: 3, gesamt_gebuehren: '15.00', gesamt_zinsen: '40.10', quelle: 'miete', stichtag: '2026-11-05',
    },
    {
      id: 'l1', objekt: 'o1', trigger: 'manuell', status: 'simulation', erstellt_am: '2026-12-10T10:00:00Z',
      anzahl_mahnungen: 0, gesamt_gebuehren: '0.00', gesamt_zinsen: '0.00', quelle: 'miete', stichtag: '2026-12-10',
      vorschlag: { stichtag: '2026-12-10', vertraege: [MAX], ohne_lauf: [], fehler: [] },
    },
  ]

  it('listet Läufe (quelle=miete) mit Status; offene Läufe lassen sich fortsetzen', async () => {
    api.laeufe.mockResolvedValue(LAEUFE)
    const user = userEvent.setup()
    rendere()
    const tabelle = await screen.findByRole('table', { name: 'Mahnläufe' })
    await waitFor(() => expect(api.laeufe).toHaveBeenCalledWith('o1'))
    expect(within(tabelle).getByText('Ausgeführt')).toBeInTheDocument()
    expect(within(tabelle).getByText('Simulation')).toBeInTheDocument()
    expect(within(tabelle).getAllByRole('button', { name: 'Fortsetzen' })).toHaveLength(1)

    await user.click(within(tabelle).getByRole('button', { name: 'Fortsetzen' }))
    expect(await screen.findByRole('table', { name: 'Mahnvorschlag je Vertrag' })).toBeInTheDocument()
    expect(screen.getByTestId('vertrag-pk1')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Freigeben' })).toBeInTheDocument()
  })

  it('simulationAusLauf überführt den Vorschlag des Laufs (abgewählte Verträge zählen nicht)', () => {
    const sim = simulationAusLauf({
      ...LAEUFE[1], status: 'freigegeben',
      vorschlag: { stichtag: '2026-12-10', vertraege: [MAX, { ...ERIKA, abgewaehlt: true }], ohne_lauf: [], fehler: [] },
    })
    expect(sim).toMatchObject({ lauf_id: 'l1', status: 'freigegeben', stichtag: '2026-12-10', anzahl: 1, gesamt_gebuehren: 5 })
    expect(sim.vertraege).toHaveLength(2)
  })
})

describe('MietMahnwesen — proaktiver Bereitschaftsstatus', () => {
  it('kein Banner, wenn alles in Ordnung ist', async () => {
    rendere()
    await waitFor(() => expect(api.status).toHaveBeenCalledTimes(1))
    expect(screen.queryByText(MIET_MAHN_STATUS_TITEL)).not.toBeInTheDocument()
    expect(screen.queryByRole('status', { name: 'Bereitschaft Mahnwesen Mieter' })).not.toBeInTheDocument()
  })

  it('Banner bei ausgeschaltetem Gate (ohne dass eine Aktion nötig ist)', async () => {
    api.status.mockResolvedValue({ ...STATUS_OK, gate_aktiv: false })
    rendere()
    const banner = await screen.findByRole('status', { name: 'Bereitschaft Mahnwesen Mieter' })
    expect(within(banner).getByText(MIET_MAHN_STATUS_TITEL)).toBeInTheDocument()
    expect(within(banner).getByText(/noch nicht freigeschaltet.*MIET_MAHNWESEN_AKTIV/)).toBeInTheDocument()
    expect(api.simuliere).not.toHaveBeenCalled()
  })

  it('Banner bei fehlendem Basiszins nennt das Halbjahr und verlinkt die Pflege', async () => {
    api.status.mockResolvedValue({ ...STATUS_OK, basiszins: { halbjahre_fehlend: ['2026-07'], letzte_quelle: null } })
    rendere()
    const banner = await screen.findByRole('status', { name: 'Bereitschaft Mahnwesen Mieter' })
    expect(within(banner).getByText(/Basiszinssatz fehlt für das Halbjahr ab 01\.07\.2026/)).toBeInTheDocument()
    expect(within(banner).getByRole('link', { name: 'Öffnen' })).toHaveAttribute('href', '/buchhaltung/basiszinssaetze')
  })

  it('Banner bei Objekten ohne Bundesland, ohne Mahn-Einstellung und nicht freigegebener Vorlage', async () => {
    api.status.mockResolvedValue({
      ...STATUS_OK,
      objekte_ohne_bundesland: [{ id: 'o1', bezeichnung: 'Haus Eins' }],
      mahn_einstellung_vorhanden: false,
      objekte_ohne_mahn_einstellung: [{ id: 'o2', bezeichnung: 'Haus Zwei' }],
      vorlagen: { mahnung_1_freigegeben: true, mahnung_2_freigegeben: false },
    })
    rendere()
    const banner = await screen.findByRole('status', { name: 'Bereitschaft Mahnwesen Mieter' })
    expect(within(banner).getByText(/Bundesland fehlt oder ist ungültig bei: Haus Eins/)).toBeInTheDocument()
    expect(within(banner).getByText(/Mahn-Einstellung.*fehlt bei: Haus Zwei/)).toBeInTheDocument()
    expect(within(banner).getByText(/Mahnvorlage nicht freigegeben: 2\. Mahnung/)).toBeInTheDocument()
  })

  it('null-Felder (Teilcheck nicht ermittelbar) erzeugen keinen Hinweis', () => {
    expect(statusHinweise({
      gate_aktiv: null, basiszins: null, objekte_ohne_bundesland: null, mahn_einstellung_vorhanden: null,
      vorlagen: null,
    })).toEqual([])
    expect(statusHinweise(undefined)).toEqual([])
  })

  it('Statusfehler: kein Banner, Seite bleibt bedienbar', async () => {
    api.status.mockRejectedValue(new Error('500'))
    rendere()
    await waitFor(() => expect(api.status).toHaveBeenCalled())
    expect(screen.getByRole('button', { name: 'Mahnvorschlag erstellen' })).toBeInTheDocument()
    expect(screen.queryByText(MIET_MAHN_STATUS_TITEL)).not.toBeInTheDocument()
  })

  it('reaktive Gate-Fehlermeldung bleibt zusätzlich bestehen', async () => {
    api.status.mockResolvedValue({ ...STATUS_OK, gate_aktiv: false })
    const e = new AxiosError('x')
    e.response = {
      status: 400, data: { error: 'Das Mahnwesen für Mietobjekte ist noch nicht freigeschaltet (MIET_MAHNWESEN_AKTIV).' },
      statusText: '', headers: {}, config: {} as never,
    }
    api.simuliere.mockRejectedValue(e)
    const user = userEvent.setup()
    rendere()
    await screen.findByRole('status', { name: 'Bereitschaft Mahnwesen Mieter' })
    await user.click(screen.getByRole('button', { name: 'Mahnvorschlag erstellen' }))
    expect(await screen.findByText(MIET_MAHN_GATE_TITEL)).toBeInTheDocument()
  })

  it('bei WEG-Objekt kein Statusabruf', () => {
    useObjektStore.setState({ selectedTyp: 'WEG' })
    rendere()
    expect(api.status).not.toHaveBeenCalled()
  })
})
