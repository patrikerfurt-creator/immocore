import { describe, it, expect, vi, beforeEach } from 'vitest'
import { AxiosError } from 'axios'
import client from './client'
import { apiFehler } from './fehler'
import { rechnungenApi } from './rechnungen'

vi.mock('./client', () => ({
  default: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() },
}))

const get = vi.mocked(client.get)
const post = vi.mocked(client.post)

beforeEach(() => {
  vi.clearAllMocks()
  get.mockResolvedValue({ data: 'GET' })
  post.mockResolvedValue({ data: 'POST' })
})

function fehler(status: number, data: unknown) {
  const e = new AxiosError('Request failed')
  e.response = { status, data, statusText: '', headers: {}, config: {} as never }
  return e
}

describe('rechnungenApi — Vorsteuer (Stufe 5b-3)', () => {
  it('freigeben ohne Daten: POST freigeben mit leerem Body (unverändert für WEG/ZH ohne Steuer)', async () => {
    const r = await rechnungenApi.freigeben('r1')
    expect(post).toHaveBeenCalledWith('/rechnungen/r1/freigeben/', {})
    expect(r).toBe('POST')
  })

  it('freigeben reicht vorsteuer_kz und ust_betrag unverändert durch', async () => {
    await rechnungenApi.freigeben('r1', {
      vorsteuer_kz: 'voll', ust_betrag: '190.00', aufwandskonto_id: 'k1', lernen: false, buchungsdatum: '2027-01-15',
    })
    expect(post).toHaveBeenCalledWith('/rechnungen/r1/freigeben/', {
      vorsteuer_kz: 'voll', ust_betrag: '190.00', aufwandskonto_id: 'k1', lernen: false, buchungsdatum: '2027-01-15',
    })
  })

  it('freigeben mit „nicht“: nur das Kennzeichen', async () => {
    await rechnungenApi.freigeben('r1', { vorsteuer_kz: 'nicht' })
    expect(post).toHaveBeenCalledWith('/rechnungen/r1/freigeben/', { vorsteuer_kz: 'nicht' })
  })

  it('freigeben: Antwort enthält die Warnungen', async () => {
    post.mockResolvedValue({ data: { id: 'r1', warnungen: ['USt weicht ab'] } })
    const r = await rechnungenApi.freigeben('r1', { vorsteuer_kz: 'voll', ust_betrag: '19.00' })
    expect(r.warnungen).toEqual(['USt weicht ab'])
  })

  it('freigeben: 400 mit {error} bleibt über apiFehler lesbar', async () => {
    post.mockRejectedValue(fehler(400, { error: 'Bei „Vorsteuer voll abziehbar“ muss der USt-Betrag der Rechnung angegeben werden.' }))
    await expect(rechnungenApi.freigeben('r1', { vorsteuer_kz: 'voll' })).rejects.toSatisfy(
      (e: unknown) => apiFehler(e).startsWith('Bei „Vorsteuer voll abziehbar“'),
    )
  })

  it('stornierenFreigabe: POST stornieren-freigabe mit {grund}', async () => {
    post.mockResolvedValue({ data: { id: 'r1', status: 'storniert', storno_buchungen: [{ id: 'b1', soll_konto: '70001', haben_konto: '15900' }] } })
    const r = await rechnungenApi.stornierenFreigabe('r1', 'Doppelt erfasst')
    expect(post).toHaveBeenCalledWith('/rechnungen/r1/stornieren-freigabe/', { grund: 'Doppelt erfasst' })
    expect(r.storno_buchungen).toHaveLength(1)
  })

  it.each([
    [400, 'Für das Storno ist eine Begründung erforderlich.'],
    [403, 'Keine Freigabeberechtigung für diese Betragsstufe/dieses Objekt.'],
    [409, 'Die Rechnung ist bereits storniert.'],
  ])('stornierenFreigabe: Fehler %i bleibt lesbar', async (status, text) => {
    post.mockRejectedValue(fehler(status, { error: text }))
    await expect(rechnungenApi.stornierenFreigabe('r1', 'x')).rejects.toSatisfy((e: unknown) => apiFehler(e) === text)
  })

  it('erfassen sendet ust_betrag, vorsteuer_kz und Split-USt unverändert mit', async () => {
    const data = {
      modus: 'zur_freigabe' as const, id: 'r1', ust_betrag: '190.00', vorsteuer_kz: 'voll',
      splits: [{ aufwandskonto: 'k1', betrag: '595.00', ust_satz: '19.00', ust_betrag: '95.00' }],
    }
    await rechnungenApi.erfassen(data)
    expect(post).toHaveBeenCalledWith('/rechnungen/erfassen/', data)
  })

  it('get: GET /rechnungen/{id}/', async () => {
    await rechnungenApi.get('r1')
    expect(get).toHaveBeenCalledWith('/rechnungen/r1/')
  })
})
