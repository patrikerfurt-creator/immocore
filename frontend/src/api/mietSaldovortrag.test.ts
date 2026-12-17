import { describe, it, expect, vi, beforeEach } from 'vitest'
import client from './client'
import { mietSaldovortragApi } from './mietSaldovortrag'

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

const EINGABE = { mietvertrag: 'mv1', stichtag: '2027-01-01', betrag_miete: '1428.00', betrag_nk: '0.00' }

describe('mietSaldovortragApi', () => {
  it('liste: GET /miet-saldovortraege/ mit Filtern', async () => {
    const r = await mietSaldovortragApi.liste({ objekt: 'o1', status: 'offen' })
    expect(get).toHaveBeenCalledWith('/miet-saldovortraege/', { params: { objekt: 'o1', status: 'offen' } })
    expect(r).toBe('GET')
  })

  it('vorschau: POST /miet-saldovortraege/vorschau/ mit dem Body', async () => {
    const r = await mietSaldovortragApi.vorschau(EINGABE)
    expect(post).toHaveBeenCalledWith('/miet-saldovortraege/vorschau/', EINGABE)
    expect(r).toBe('POST')
  })

  it('anlegen: POST /miet-saldovortraege/ mit Referenz und Text', async () => {
    const body = { ...EINGABE, referenz: 'Altsystem 12/2026', text: 'Vortrag' }
    const r = await mietSaldovortragApi.anlegen(body)
    expect(post).toHaveBeenCalledWith('/miet-saldovortraege/', body)
    expect(r).toBe('POST')
  })

  it('Vorschau/Anlage reichen USt-Felder und Bestätigung unverändert durch (steuerpflichtiger Vertrag)', async () => {
    const body = {
      ...EINGABE, ust_satz: '19.00', ust_miete: '380.00', bestaetigung_ust: true, bestaetigung_behandlung: 'bei_zahlung' as const,
    }
    await mietSaldovortragApi.vorschau(body)
    expect(post).toHaveBeenCalledWith('/miet-saldovortraege/vorschau/', body)
    await mietSaldovortragApi.anlegen(body)
    expect(post).toHaveBeenCalledWith('/miet-saldovortraege/', body)
  })
})
