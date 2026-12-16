import { describe, it, expect, vi, beforeEach } from 'vitest'
import client from './client'
import { vorsteuerAusgleichApi } from './vorsteuerAusgleich'
import type { AusgleichVorschau, VorsteuerAusgleich, VorsteuerAusgleichListe } from './vorsteuerAusgleich'

vi.mock('./client', () => ({
  default: { get: vi.fn(), post: vi.fn() },
}))

const get = vi.mocked(client.get)
const post = vi.mocked(client.post)

const VORSCHAU: AusgleichVorschau = {
  objekt_id: 'o1', jahr: 2026, endquote: '40.00', endquote_simuliert: false, schluessel_id: 's1', schluessel_quote: '40.00',
  summe_vst_gebucht: '100.00', summe_vst_soll: '120.00', summe_differenz: '20.00', anzahl_rechnungen: 1,
  positionen: [], buendel: [{ kontonummer: '50100', ust_satz: '19.00', differenz: '20.00', richtung: 'soll_1576', betrag: '20.00', anzahl_positionen: 1 }],
  vorjahr_ausgleiche: [], algo_version: '5c-4/1', vorschau_hash: 'h1', verbuchbar: true, hindernisse: [], hinweise: [],
}
const LISTE: VorsteuerAusgleichListe = {
  id: 'a1', objekt_id: 'o1', objekt_bezeichnung: 'Haus Test', jahr: 2026, status: 'verbucht', schluessel_id: 's1',
  quote_endgueltig: '40.00', summe_vst_gebucht: '100.00', summe_vst_soll: '120.00', summe_differenz: '20.00',
  anzahl_rechnungen: 1, anzahl_positionen: 1, belegnr: 'VSTA-2026-H1', ersetzt_id: null, erstellt_von_name: 'Admin',
  erstellt_am: '2027-01-05T10:00:00Z', storniert_von_name: null, storniert_am: null, storno_grund: '',
}
const DETAIL: VorsteuerAusgleich = { ...LISTE, vorschau_hash: 'h1', ergebnis: VORSCHAU, positionen: [], buchungen: [] }

beforeEach(() => {
  vi.clearAllMocks()
  get.mockResolvedValue({ data: VORSCHAU })
  post.mockResolvedValue({ data: DETAIL })
})

describe('vorsteuerAusgleichApi — lesen', () => {
  it('vorschau: GET /vorsteuer-ausgleiche/vorschau/ mit objekt und jahr', async () => {
    const r = await vorsteuerAusgleichApi.vorschau({ objekt: 'o1', jahr: 2026 })
    expect(get).toHaveBeenCalledWith('/vorsteuer-ausgleiche/vorschau/', { params: { objekt: 'o1', jahr: 2026 } })
    expect(r).toBe(VORSCHAU)
  })

  it('liste: GET /vorsteuer-ausgleiche/ mit Filtern', async () => {
    get.mockResolvedValue({ data: [LISTE] })
    const r = await vorsteuerAusgleichApi.liste({ objekt: 'o1', jahr: 2026, status: 'verbucht' })
    expect(get).toHaveBeenCalledWith('/vorsteuer-ausgleiche/', { params: { objekt: 'o1', jahr: 2026, status: 'verbucht' } })
    expect(r).toEqual([LISTE])
  })

  it('detail: GET /vorsteuer-ausgleiche/<id>/', async () => {
    get.mockResolvedValue({ data: DETAIL })
    const r = await vorsteuerAusgleichApi.detail('a1')
    expect(get).toHaveBeenCalledWith('/vorsteuer-ausgleiche/a1/')
    expect(r.belegnr).toBe('VSTA-2026-H1')
  })

  it('Fehler (400) der Vorschau werden nicht verschluckt', async () => {
    get.mockRejectedValue(new Error('400'))
    await expect(vorsteuerAusgleichApi.vorschau({ objekt: 'o1', jahr: 1800 })).rejects.toThrow('400')
  })
})

describe('vorsteuerAusgleichApi — schreiben', () => {
  it('verbuchen: POST /vorsteuer-ausgleiche/verbuchen/ mit objekt, jahr, vorschau_hash', async () => {
    const r = await vorsteuerAusgleichApi.verbuchen({ objekt: 'o1', jahr: 2026, vorschau_hash: 'h1' })
    expect(post).toHaveBeenCalledWith('/vorsteuer-ausgleiche/verbuchen/', { objekt: 'o1', jahr: 2026, vorschau_hash: 'h1' })
    expect(r).toBe(DETAIL)
  })

  it('stornieren: POST /vorsteuer-ausgleiche/<id>/stornieren/ mit {grund}', async () => {
    await vorsteuerAusgleichApi.stornieren('a1', 'Schlüssel war falsch')
    expect(post).toHaveBeenCalledWith('/vorsteuer-ausgleiche/a1/stornieren/', { grund: 'Schlüssel war falsch' })
  })

  it('Fehler 409/400 werden mit Antwort-Body weitergereicht', async () => {
    post.mockRejectedValue({ response: { status: 409, data: { error: 'Vorschau veraltet' } } })
    await expect(vorsteuerAusgleichApi.verbuchen({ objekt: 'o1', jahr: 2026, vorschau_hash: 'alt' }))
      .rejects.toMatchObject({ response: { status: 409, data: { error: 'Vorschau veraltet' } } })
    await expect(vorsteuerAusgleichApi.stornieren('a1', 'x')).rejects.toMatchObject({ response: { status: 409 } })
  })
})
