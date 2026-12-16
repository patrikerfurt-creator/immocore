import { describe, it, expect, vi, beforeEach } from 'vitest'
import client from './client'
import { vorsteuerSchluesselApi } from './vorsteuerSchluessel'
import type { SchluesselVorschau } from './vorsteuerSchluessel'

vi.mock('./client', () => ({
  default: { get: vi.fn() },
}))

const get = vi.mocked(client.get)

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

beforeEach(() => {
  vi.clearAllMocks()
  get.mockResolvedValue({ data: VORSCHAU })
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
