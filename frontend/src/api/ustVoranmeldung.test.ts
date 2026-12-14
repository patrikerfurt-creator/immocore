import { describe, it, expect, vi, beforeEach } from 'vitest'
import { AxiosError } from 'axios'
import client from './client'
import { apiFehler } from './fehler'
import { ustFinanzamtZahlungApi, ustVoranmeldungApi } from './ustVoranmeldung'

vi.mock('./client', () => ({
  default: { get: vi.fn(), post: vi.fn() },
}))

const get = vi.mocked(client.get)
const post = vi.mocked(client.post)

beforeEach(() => {
  vi.clearAllMocks()
  get.mockResolvedValue({ data: 'GET' })
  post.mockResolvedValue({ data: 'POST' })
})

const PARAMS = { objekt: 'o1', von: '2027-01-01', bis: '2027-03-31' }

function fehler(status: number, data: unknown) {
  const e = new AxiosError('Request failed')
  e.response = { status, data, statusText: '', headers: {}, config: {} as never }
  return e
}

describe('ustVoranmeldungApi', () => {
  it('auswertung: GET /ust-voranmeldungen/auswertung/ mit objekt/von/bis', async () => {
    const r = await ustVoranmeldungApi.auswertung(PARAMS)
    expect(get).toHaveBeenCalledWith('/ust-voranmeldungen/auswertung/', { params: PARAMS })
    expect(r).toBe('GET')
  })

  it('auswertungExport: GET auswertung-export als Blob', async () => {
    get.mockResolvedValue({ data: new Blob(['x']) })
    const r = await ustVoranmeldungApi.auswertungExport(PARAMS)
    expect(get).toHaveBeenCalledWith('/ust-voranmeldungen/auswertung-export/', { params: PARAMS, responseType: 'blob' })
    expect(r).toBeInstanceOf(Blob)
  })

  it('vorschau: GET /ust-voranmeldungen/vorschau/', async () => {
    const r = await ustVoranmeldungApi.vorschau(PARAMS)
    expect(get).toHaveBeenCalledWith('/ust-voranmeldungen/vorschau/', { params: PARAMS })
    expect(r).toBe('GET')
  })

  it('liste: GET /ust-voranmeldungen/ mit Filtern', async () => {
    const r = await ustVoranmeldungApi.liste({ objekt: 'o1', status: 'verbucht' })
    expect(get).toHaveBeenCalledWith('/ust-voranmeldungen/', { params: { objekt: 'o1', status: 'verbucht' } })
    expect(r).toBe('GET')
  })

  it('detail: GET /ust-voranmeldungen/{id}/', async () => {
    await ustVoranmeldungApi.detail('va1')
    expect(get).toHaveBeenCalledWith('/ust-voranmeldungen/va1/')
  })

  it('verbuchen: POST /ust-voranmeldungen/ mit vorschau_hash', async () => {
    const body = { ...PARAMS, vorschau_hash: 'abc' }
    const r = await ustVoranmeldungApi.verbuchen(body)
    expect(post).toHaveBeenCalledWith('/ust-voranmeldungen/', body)
    expect(r).toBe('POST')
  })

  it('stornieren: POST …/stornieren/ mit {grund}', async () => {
    await ustVoranmeldungApi.stornieren('va1', 'Fehler')
    expect(post).toHaveBeenCalledWith('/ust-voranmeldungen/va1/stornieren/', { grund: 'Fehler' })
  })

  it('berichtigen: POST …/berichtigen/ mit {grund, vorschau_hash}', async () => {
    await ustVoranmeldungApi.berichtigen('va1', 'Korrektur', 'hash9')
    expect(post).toHaveBeenCalledWith('/ust-voranmeldungen/va1/berichtigen/', { grund: 'Korrektur', vorschau_hash: 'hash9' })
  })

  it('Fehlerpfad 400: Backend-Text ist lesbar (mehrzeilig bleibt erhalten)', async () => {
    post.mockRejectedValue(fehler(400, { error: 'Das Objekt ist kein Mietobjekt.\nBitte prüfen.' }))
    await expect(ustVoranmeldungApi.verbuchen({ ...PARAMS, vorschau_hash: 'x' })).rejects.toSatisfy(
      (e: unknown) => apiFehler(e) === 'Das Objekt ist kein Mietobjekt.\nBitte prüfen.',
    )
  })

  it('Fehlerpfad 409: veralteter Hash liefert Status 409 und Text', async () => {
    post.mockRejectedValue(fehler(409, { error: 'Die Vorschau ist veraltet.' }))
    const e = await ustVoranmeldungApi.verbuchen({ ...PARAMS, vorschau_hash: 'x' }).catch((x: unknown) => x)
    expect((e as AxiosError).response?.status).toBe(409)
    expect(apiFehler(e)).toBe('Die Vorschau ist veraltet.')
  })
})

describe('ustFinanzamtZahlungApi', () => {
  it('liste: GET /ust-finanzamt-zahlungen/ mit objekt, zeitraum_von, status', async () => {
    const params = { objekt: 'o1', zeitraum_von: '2027-01-01', status: 'aktiv' as const }
    const r = await ustFinanzamtZahlungApi.liste(params)
    expect(get).toHaveBeenCalledWith('/ust-finanzamt-zahlungen/', { params })
    expect(r).toBe('GET')
  })

  it('stornieren: POST …/stornieren/ mit {grund}', async () => {
    const r = await ustFinanzamtZahlungApi.stornieren('z1', 'Falscher Umsatz')
    expect(post).toHaveBeenCalledWith('/ust-finanzamt-zahlungen/z1/stornieren/', { grund: 'Falscher Umsatz' })
    expect(r).toBe('POST')
  })

  it('Fehlerpfad 409: bereits storniert', async () => {
    post.mockRejectedValue(fehler(409, { error: 'Die Zahlung ist bereits storniert.' }))
    const e = await ustFinanzamtZahlungApi.stornieren('z1', 'x').catch((x: unknown) => x)
    expect(apiFehler(e)).toBe('Die Zahlung ist bereits storniert.')
  })
})
