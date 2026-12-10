import { describe, it, expect, vi, beforeEach } from 'vitest'
import client from './client'
import { mietLastschriftApi } from './mietLastschrift'
import { mietMandatApi } from './mietMandat'

vi.mock('./client', () => ({
  default: { get: vi.fn(), post: vi.fn(), patch: vi.fn() },
}))

const get = vi.mocked(client.get)
const post = vi.mocked(client.post)
const patch = vi.mocked(client.patch)

beforeEach(() => {
  vi.clearAllMocks()
  get.mockResolvedValue({ data: 'GET' })
  post.mockResolvedValue({ data: 'POST' })
  patch.mockResolvedValue({ data: 'PATCH' })
})

describe('mietLastschriftApi', () => {
  it('kandidaten: GET .../kandidaten/ mit objekt und einzugsdatum, ohne mietvertrag_ids', async () => {
    const r = await mietLastschriftApi.kandidaten({ objekt: 'o1', einzugsdatum: '2026-12-15' })
    expect(get).toHaveBeenCalledWith('/miet-lastschriftlaeufe/kandidaten/', {
      params: { objekt: 'o1', einzugsdatum: '2026-12-15' },
    })
    expect(r).toBe('GET')
  })

  it('kandidaten: mietvertrag_ids kommagetrennt', async () => {
    await mietLastschriftApi.kandidaten({ objekt: 'o1', einzugsdatum: '2026-12-15', mietvertrag_ids: ['a', 'b'] })
    expect(get).toHaveBeenCalledWith('/miet-lastschriftlaeufe/kandidaten/', {
      params: { objekt: 'o1', einzugsdatum: '2026-12-15', mietvertrag_ids: 'a,b' },
    })
  })

  it('laeufe und lauf: GET mit Filtern bzw. ID', async () => {
    await mietLastschriftApi.laeufe({ objekt: 'o1', von: '2026-01-01', bis: '2026-12-31' })
    expect(get).toHaveBeenCalledWith('/miet-lastschriftlaeufe/', { params: { objekt: 'o1', von: '2026-01-01', bis: '2026-12-31' } })
    await mietLastschriftApi.lauf('l1')
    expect(get).toHaveBeenCalledWith('/miet-lastschriftlaeufe/l1/')
  })

  it('erstellen: POST .../erstellen/', async () => {
    const body = { objekt: 'o1', einzugsdatum: '2026-12-15' }
    const r = await mietLastschriftApi.erstellen(body)
    expect(post).toHaveBeenCalledWith('/miet-lastschriftlaeufe/erstellen/', body)
    expect(r).toBe('POST')
  })

  it('xmlDownload: GET .../xml/ als Blob', async () => {
    const blob = new Blob(['<x/>'])
    get.mockResolvedValue({ data: blob })
    const r = await mietLastschriftApi.xmlDownload('l1')
    expect(get).toHaveBeenCalledWith('/miet-lastschriftlaeufe/l1/xml/', { responseType: 'blob' })
    expect(r).toBe(blob)
  })

  it('ruecklastschrift: POST /miet-zahlungen/<id>/ruecklastschrift/', async () => {
    const body = { grund: 'Konto aufgelöst', bank_sachkonto_id: 'b1', datum: '2026-12-20' }
    await mietLastschriftApi.ruecklastschrift('z1', body)
    expect(post).toHaveBeenCalledWith('/miet-zahlungen/z1/ruecklastschrift/', body)
  })
})

describe('mietMandatApi', () => {
  it('list: GET /sepa-mandate/?mietvertrag=<id>', async () => {
    await mietMandatApi.list('mv1')
    expect(get).toHaveBeenCalledWith('/sepa-mandate/', { params: { mietvertrag: 'mv1' } })
  })

  it('create: POST /sepa-mandate/ mit mietvertrag und person', async () => {
    const body = {
      mietvertrag: 'mv1', person: 'p1', iban: 'DE89370400440532013000', mandatsreferenz: 'M-1',
      unterzeichnet_am: '2026-12-01', sequence_type: 'RCUR' as const, aktiv: true as const,
    }
    await mietMandatApi.create(body)
    expect(post).toHaveBeenCalledWith('/sepa-mandate/', body)
  })

  it('deaktivieren: PATCH {aktiv:false}', async () => {
    await mietMandatApi.deaktivieren('m1')
    expect(patch).toHaveBeenCalledWith('/sepa-mandate/m1/', { aktiv: false })
  })
})
