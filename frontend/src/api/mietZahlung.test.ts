import { describe, it, expect, vi, beforeEach } from 'vitest'
import client from './client'
import { mietZahlungApi } from './mietZahlung'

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

describe('mietZahlungApi', () => {
  it('zahlungseingang: POST /personenkonten/<pk>/zahlungseingang/ mit String-Betrag und Idempotenzschlüssel', async () => {
    const body = {
      bank_sachkonto_id: 'b1', betrag: '1428.00', buchungsdatum: '2026-12-10',
      buchungstext: 'Miete Dez', sollstellungs_ids: ['s1'], idempotenz_schluessel: 'u-1',
    }
    const r = await mietZahlungApi.zahlungseingang('pk1', body)
    expect(post).toHaveBeenCalledWith('/personenkonten/pk1/zahlungseingang/', body)
    expect(r).toBe('POST')
  })

  it('zahlungen: GET /miet-zahlungen/ mit Filtern', async () => {
    const r = await mietZahlungApi.zahlungen({ objekt: 'o1', personenkonto: 'pk1', status: 'aktiv', von: '2026-01-01', bis: '2026-12-31' })
    expect(get).toHaveBeenCalledWith('/miet-zahlungen/', {
      params: { objekt: 'o1', personenkonto: 'pk1', status: 'aktiv', von: '2026-01-01', bis: '2026-12-31' },
    })
    expect(r).toBe('GET')
  })

  it('zahlung: GET /miet-zahlungen/<id>/', async () => {
    await mietZahlungApi.zahlung('z1')
    expect(get).toHaveBeenCalledWith('/miet-zahlungen/z1/')
  })

  it('stornieren und zuordnungAufheben: POST mit Grund', async () => {
    await mietZahlungApi.stornieren('z1', 'Fehlbuchung')
    expect(post).toHaveBeenCalledWith('/miet-zahlungen/z1/stornieren/', { grund: 'Fehlbuchung' })
    await mietZahlungApi.zuordnungAufheben('z1', 'falsche Periode')
    expect(post).toHaveBeenCalledWith('/miet-zahlungen/z1/zuordnung-aufheben/', { grund: 'falsche Periode' })
  })

  it('verrechnen: POST mit optionalen Feldern, ohne Angabe leerer Body', async () => {
    await mietZahlungApi.verrechnen('z1', { verrechnungsdatum: '2026-12-10', sollstellungs_ids: ['s1', 's2'] })
    expect(post).toHaveBeenCalledWith('/miet-zahlungen/z1/verrechnen/', { verrechnungsdatum: '2026-12-10', sollstellungs_ids: ['s1', 's2'] })
    await mietZahlungApi.verrechnen('z2')
    expect(post).toHaveBeenLastCalledWith('/miet-zahlungen/z2/verrechnen/', {})
  })

  it('guthabenUebersicht: GET mit objekt + stichtag', async () => {
    await mietZahlungApi.guthabenUebersicht({ objekt: 'o1', stichtag: '2026-12-31' })
    expect(get).toHaveBeenCalledWith('/miet-zahlungen/guthaben-uebersicht/', { params: { objekt: 'o1', stichtag: '2026-12-31' } })
  })

  it('offenePosten: nur_ueberfaellig nur gesetzt, wenn aktiv', async () => {
    await mietZahlungApi.offenePosten({ objekt: 'o1', stichtag: '2026-12-10', nur_ueberfaellig: false })
    expect(get).toHaveBeenCalledWith('/miet-sollstellungen/offene-posten/', { params: { objekt: 'o1', stichtag: '2026-12-10' } })
    await mietZahlungApi.offenePosten({ objekt: 'o1', stichtag: '2026-12-10', nur_ueberfaellig: true })
    expect(get).toHaveBeenLastCalledWith('/miet-sollstellungen/offene-posten/', {
      params: { objekt: 'o1', stichtag: '2026-12-10', nur_ueberfaellig: 'true' },
    })
  })

  it('offenePostenExport: Blob-Download mit gleichen Parametern', async () => {
    const blob = new Blob(['x'])
    get.mockResolvedValue({ data: blob })
    const r = await mietZahlungApi.offenePostenExport({ objekt: 'o1', stichtag: '2026-12-10', nur_ueberfaellig: true })
    expect(get).toHaveBeenCalledWith('/miet-sollstellungen/offene-posten-export/', {
      params: { objekt: 'o1', stichtag: '2026-12-10', nur_ueberfaellig: 'true' },
      responseType: 'blob',
    })
    expect(r).toBe(blob)
  })
})
