import { describe, it, expect, vi, beforeEach } from 'vitest'
import client from './client'
import { vorsteuerSchluesselApi } from './vorsteuerSchluessel'
import type { SchluesselVorschau, VorsteuerSchluessel } from './vorsteuerSchluessel'

vi.mock('./client', () => ({
  default: { get: vi.fn(), post: vi.fn() },
}))

const get = vi.mocked(client.get)
const post = vi.mocked(client.post)

const VORSCHAU: SchluesselVorschau = {
  objekt_id: 'o1', jahr: 2027, art: 'vorlaeufig',
  berechnung: {
    jahr: 2027, modus: 'prognose', stichtag: '2027-02-10', quote: '40.00', flaeche_steuerpflichtig_tage: '1000.0000',
    flaeche_gesamt_tage: '2500.0000', berechenbar: true, flaechenschluessel: null, einheiten: [], hindernisse: [], hinweise: [],
  },
  vorschlag: { prognose_quote: '40.00', vorjahr_endquote: null, vorschlag: '40.00' },
  aktiver_schluessel: {
    id: 's1', objekt_id: 'o1', objekt_bezeichnung: 'Haus Test', jahr: 2027, art: 'vorlaeufig', herkunft: 'auto', methode: 'flaeche',
    quote: '40.00', flaeche_steuerpflichtig_tage: null, flaeche_gesamt_tage: null, grundlage: {}, begruendung: '', status: 'aktiv',
    ersetzt_id: null, storno_grund: '', festgestellt_am: '2027-01-05', erstellt_von_name: 'Admin', erstellt_am: '2027-01-05T10:00:00Z',
    storniert_von_name: null, storniert_am: null,
  },
  feststellbar: true, feststellung_hindernisse: [], anteilig_freigeschaltet: true,
}

const SCHLUESSEL: VorsteuerSchluessel = VORSCHAU.aktiver_schluessel as VorsteuerSchluessel

beforeEach(() => {
  vi.clearAllMocks()
  get.mockResolvedValue({ data: VORSCHAU })
  post.mockResolvedValue({ data: SCHLUESSEL })
})

describe('vorsteuerSchluesselApi.vorschau', () => {
  it('GET /vorsteuer-schluessel/vorschau/ mit objekt, jahr und art als Query-Parametern; liefert den Antwort-Body', async () => {
    const r = await vorsteuerSchluesselApi.vorschau({ objekt: 'o1', jahr: 2027, art: 'vorlaeufig' })
    expect(get).toHaveBeenCalledTimes(1)
    expect(get).toHaveBeenCalledWith('/vorsteuer-schluessel/vorschau/', { params: { objekt: 'o1', jahr: 2027, art: 'vorlaeufig' } })
    expect(r).toBe(VORSCHAU)
    expect(r.aktiver_schluessel?.quote).toBe('40.00')
    expect(r.anteilig_freigeschaltet).toBe(true)
  })

  it('reicht den optionalen Prognose-Stichtag durch', async () => {
    await vorsteuerSchluesselApi.vorschau({ objekt: 'o1', jahr: 2027, art: 'endgueltig', stichtag: '2027-12-31' })
    expect(get).toHaveBeenCalledWith('/vorsteuer-schluessel/vorschau/', {
      params: { objekt: 'o1', jahr: 2027, art: 'endgueltig', stichtag: '2027-12-31' },
    })
  })

  it('Fehler des Backends (400) werden nicht verschluckt', async () => {
    get.mockRejectedValue(new Error('400'))
    await expect(vorsteuerSchluesselApi.vorschau({ objekt: 'o1', jahr: 1800, art: 'vorlaeufig' })).rejects.toThrow('400')
  })
})

describe('vorsteuerSchluesselApi.liste / detail', () => {
  it('GET /vorsteuer-schluessel/ mit Filtern als Query-Parametern', async () => {
    get.mockResolvedValue({ data: [SCHLUESSEL] })
    const r = await vorsteuerSchluesselApi.liste({ objekt: 'o1', jahr: 2027 })
    expect(get).toHaveBeenCalledWith('/vorsteuer-schluessel/', { params: { objekt: 'o1', jahr: 2027 } })
    expect(r).toEqual([SCHLUESSEL])
  })

  it('GET /vorsteuer-schluessel/<id>/ liefert den Schlüssel', async () => {
    get.mockResolvedValue({ data: SCHLUESSEL })
    const r = await vorsteuerSchluesselApi.detail('s1')
    expect(get).toHaveBeenCalledWith('/vorsteuer-schluessel/s1/')
    expect(r.id).toBe('s1')
  })

  it('Fehler werden weitergereicht', async () => {
    get.mockRejectedValue(new Error('404'))
    await expect(vorsteuerSchluesselApi.detail('x')).rejects.toThrow('404')
  })
})

describe('vorsteuerSchluesselApi.feststellen', () => {
  it('POST /vorsteuer-schluessel/feststellen/ mit genau dem übergebenen Body (automatisch: ohne quote)', async () => {
    const r = await vorsteuerSchluesselApi.feststellen({ objekt: 'o1', jahr: 2027, art: 'vorlaeufig', methode: 'flaeche' })
    expect(post).toHaveBeenCalledTimes(1)
    expect(post).toHaveBeenCalledWith('/vorsteuer-schluessel/feststellen/', { objekt: 'o1', jahr: 2027, art: 'vorlaeufig', methode: 'flaeche' })
    expect(post.mock.calls[0][1]).not.toHaveProperty('quote')
    expect(r).toBe(SCHLUESSEL)
  })

  it('manuell: quote und begruendung gehen unverändert mit', async () => {
    const body = {
      objekt: 'o1', jahr: 2026, art: 'endgueltig' as const, methode: 'flaeche_manuell' as const,
      quote: '35.50', begruendung: 'Abstimmung mit dem Steuerberater vom 10.01.',
    }
    await vorsteuerSchluesselApi.feststellen(body)
    expect(post).toHaveBeenCalledWith('/vorsteuer-schluessel/feststellen/', body)
  })

  it('Fehler 400/409 werden nicht verschluckt', async () => {
    post.mockRejectedValue({ response: { status: 409, data: { error: 'Konflikt' } } })
    await expect(vorsteuerSchluesselApi.feststellen({ objekt: 'o1', jahr: 2026, art: 'endgueltig', methode: 'flaeche' }))
      .rejects.toMatchObject({ response: { status: 409 } })
  })
})

describe('vorsteuerSchluesselApi.stornieren', () => {
  it('POST /vorsteuer-schluessel/<id>/stornieren/ mit {grund}', async () => {
    await vorsteuerSchluesselApi.stornieren('s1', 'Falsch festgestellt')
    expect(post).toHaveBeenCalledWith('/vorsteuer-schluessel/s1/stornieren/', { grund: 'Falsch festgestellt' })
  })

  it('Fehler (409) werden weitergereicht', async () => {
    post.mockRejectedValue(new Error('409'))
    await expect(vorsteuerSchluesselApi.stornieren('s1', 'x')).rejects.toThrow('409')
  })
})
