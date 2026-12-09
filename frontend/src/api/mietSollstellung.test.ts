import { describe, it, expect, vi, beforeEach } from 'vitest'
import client from './client'
import { mietSollstellungApi } from './mietSollstellung'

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

describe('mietSollstellungApi', () => {
  it('laeufe: GET /miet-laeufe/ mit Filtern, liefert den Body', async () => {
    const r = await mietSollstellungApi.laeufe({ objekt: 'o1', periode: '2026-12', status: 'commited' })
    expect(get).toHaveBeenCalledWith('/miet-laeufe/', { params: { objekt: 'o1', periode: '2026-12', status: 'commited' } })
    expect(r).toBe('GET')
  })

  it('simulieren: POST /miet-laeufe/simulieren/ mit objekt+periode', async () => {
    const r = await mietSollstellungApi.simulieren({ objekt: 'o1', periode: '2026-12' })
    expect(post).toHaveBeenCalledWith('/miet-laeufe/simulieren/', { objekt: 'o1', periode: '2026-12' })
    expect(r).toBe('POST')
  })

  it('ausfuehren: POST /miet-laeufe/ausfuehren/', async () => {
    await mietSollstellungApi.ausfuehren({ objekt: 'o1', periode: '2026-12' })
    expect(post).toHaveBeenCalledWith('/miet-laeufe/ausfuehren/', { objekt: 'o1', periode: '2026-12' })
  })

  it('laufStornieren: POST /miet-laeufe/<id>/stornieren/ mit Grund', async () => {
    await mietSollstellungApi.laufStornieren('l1', 'Fehlbuchung')
    expect(post).toHaveBeenCalledWith('/miet-laeufe/l1/stornieren/', { grund: 'Fehlbuchung' })
  })

  it('sollstellungen: GET /miet-sollstellungen/ mit Filtern', async () => {
    await mietSollstellungApi.sollstellungen({ lauf: 'l1' })
    expect(get).toHaveBeenCalledWith('/miet-sollstellungen/', { params: { lauf: 'l1' } })
  })

  it('sollstellungStornieren: POST /miet-sollstellungen/<id>/stornieren/ mit Grund', async () => {
    await mietSollstellungApi.sollstellungStornieren('s1', 'Doppelt')
    expect(post).toHaveBeenCalledWith('/miet-sollstellungen/s1/stornieren/', { grund: 'Doppelt' })
  })
})
