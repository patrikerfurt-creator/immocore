import { describe, it, expect, vi, beforeEach } from 'vitest'
import client from './client'
import { mietGuthabenAuszahlungApi } from './mietGuthabenAuszahlung'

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

describe('mietGuthabenAuszahlungApi', () => {
  it('vorschau: POST /miet-guthaben-auszahlungen/vorschau/ mit dem Eingabe-Body', async () => {
    const body = { personenkonto: 'pk1', kontoumsatz: 'ku1', trotz_offener_posten: true, abweichender_empfaenger_begruendung: 'Konto der Ehefrau' }
    const r = await mietGuthabenAuszahlungApi.vorschau(body)
    expect(post).toHaveBeenCalledWith('/miet-guthaben-auszahlungen/vorschau/', body)
    expect(r).toBe('POST')
  })

  it('vorschau ohne Kontoumsatz: Bank-Sachkonto, Grund, Betrag und Datum gehen mit', async () => {
    const body = { personenkonto: 'pk1', betrag: '50.00', datum: '2026-12-10', bank_sachkonto: 'b1', ohne_kontoumsatz_grund: 'Barauszahlung Beleg 17' }
    await mietGuthabenAuszahlungApi.vorschau(body)
    expect(post).toHaveBeenCalledWith('/miet-guthaben-auszahlungen/vorschau/', body)
  })

  it('anlegen: POST /miet-guthaben-auszahlungen/ mit vorschau_hash und Idempotenzschlüssel', async () => {
    const body = { personenkonto: 'pk1', kontoumsatz: 'ku1', vorschau_hash: 'abc', idempotenz_schluessel: 'u-1' }
    const r = await mietGuthabenAuszahlungApi.anlegen(body)
    expect(post).toHaveBeenCalledWith('/miet-guthaben-auszahlungen/', body)
    expect(r).toBe('POST')
  })

  it('liste: GET mit Filtern personenkonto/objekt', async () => {
    await mietGuthabenAuszahlungApi.liste({ personenkonto: 'pk1' })
    expect(get).toHaveBeenCalledWith('/miet-guthaben-auszahlungen/', { params: { personenkonto: 'pk1' } })
    await mietGuthabenAuszahlungApi.liste({ objekt: 'o1' })
    expect(get).toHaveBeenLastCalledWith('/miet-guthaben-auszahlungen/', { params: { objekt: 'o1' } })
  })

  it('detail: GET /miet-guthaben-auszahlungen/<id>/', async () => {
    await mietGuthabenAuszahlungApi.detail('a1')
    expect(get).toHaveBeenCalledWith('/miet-guthaben-auszahlungen/a1/')
  })

  it('stornieren: POST /<id>/stornieren/ mit Grund und optionalem Rücklauf', async () => {
    await mietGuthabenAuszahlungApi.stornieren('a1', { grund: 'Fehlbuchung erkannt', ruecklauf_kontoumsatz: 'ku9' })
    expect(post).toHaveBeenCalledWith('/miet-guthaben-auszahlungen/a1/stornieren/', { grund: 'Fehlbuchung erkannt', ruecklauf_kontoumsatz: 'ku9' })
  })

  it('kandidaten: GET kandidaten/?kontoumsatz=', async () => {
    await mietGuthabenAuszahlungApi.kandidaten('ku1')
    expect(get).toHaveBeenCalledWith('/miet-guthaben-auszahlungen/kandidaten/', { params: { kontoumsatz: 'ku1' } })
  })

  it('abstimmung: GET abstimmung/?objekt=', async () => {
    await mietGuthabenAuszahlungApi.abstimmung('o1')
    expect(get).toHaveBeenCalledWith('/miet-guthaben-auszahlungen/abstimmung/', { params: { objekt: 'o1' } })
  })
})
