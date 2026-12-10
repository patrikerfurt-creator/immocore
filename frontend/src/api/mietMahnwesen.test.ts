import { describe, it, expect, vi, beforeEach } from 'vitest'
import client from './client'
import { mietMahnwesenApi, istGateFehler } from './mietMahnwesen'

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

describe('mietMahnwesenApi', () => {
  it('simuliere: POST /mahnlaeufe/simulieren/ mit Objekt und Stichtag; ohne Stichtag nur das Objekt', async () => {
    expect(await mietMahnwesenApi.simuliere('o1', '2026-12-10')).toBe('POST')
    expect(post).toHaveBeenCalledWith('/mahnlaeufe/simulieren/', { objekt: 'o1', stichtag: '2026-12-10' })
    await mietMahnwesenApi.simuliere('o1')
    expect(post).toHaveBeenLastCalledWith('/mahnlaeufe/simulieren/', { objekt: 'o1' })
  })

  it('freigeben: POST /mahnlaeufe/<id>/freigeben/ mit Abwahllisten (Default leer)', async () => {
    await mietMahnwesenApi.freigeben('l1', { abgewaehlte_personenkonto_ids: ['pk1'], abgewaehlte_posten_ids: ['s1'] })
    expect(post).toHaveBeenCalledWith('/mahnlaeufe/l1/freigeben/', {
      abgewaehlte_personenkonto_ids: ['pk1'], abgewaehlte_posten_ids: ['s1'],
    })
    await mietMahnwesenApi.freigeben('l1')
    expect(post).toHaveBeenLastCalledWith('/mahnlaeufe/l1/freigeben/', {
      abgewaehlte_personenkonto_ids: [], abgewaehlte_posten_ids: [],
    })
  })

  it('ausfuehren: POST /mahnlaeufe/<id>/ausfuehren/', async () => {
    await mietMahnwesenApi.ausfuehren('l1')
    expect(post).toHaveBeenCalledWith('/mahnlaeufe/l1/ausfuehren/')
  })

  it('verwerfen: POST /mahnlaeufe/<id>/verwerfen/ mit optionalem Grund', async () => {
    await mietMahnwesenApi.verwerfen('l1', 'Irrtum')
    expect(post).toHaveBeenCalledWith('/mahnlaeufe/l1/verwerfen/', { grund: 'Irrtum' })
    await mietMahnwesenApi.verwerfen('l1')
    expect(post).toHaveBeenLastCalledWith('/mahnlaeufe/l1/verwerfen/', {})
  })

  it('laeufe: GET /mahnlaeufe/ mit quelle=miete und Objekt', async () => {
    await mietMahnwesenApi.laeufe('o1')
    expect(get).toHaveBeenCalledWith('/mahnlaeufe/', { params: { quelle: 'miete', objekt: 'o1' } })
  })

  it('mahnungen / mahnungStornieren', async () => {
    await mietMahnwesenApi.mahnungen('pk1')
    expect(get).toHaveBeenCalledWith('/mahnungen/', { params: { personenkonto: 'pk1' } })
    await mietMahnwesenApi.mahnungStornieren('m1', 'Irrtum')
    expect(post).toHaveBeenCalledWith('/mahnungen/m1/stornieren/', { grund: 'Irrtum' })
  })

  it('ruecklastschriftGebuehr: POST /miet-zahlungen/<id>/ruecklastschrift-gebuehr/', async () => {
    const body = { betrag: '6.50', grund_code: 'keine_deckung' as const, datum: '2026-12-10', beleg_hinweis: 'Kontoauszug 12/2026' }
    await mietMahnwesenApi.ruecklastschriftGebuehr('z1', body)
    expect(post).toHaveBeenCalledWith('/miet-zahlungen/z1/ruecklastschrift-gebuehr/', body)
  })

  it('Mahnsperre: Liste je Konto, setzen, aufheben', async () => {
    await mietMahnwesenApi.mahnsperren('pk1')
    expect(get).toHaveBeenCalledWith('/mahnsperren/', { params: { personenkonto: 'pk1' } })
    const body = { personenkonto: 'pk1', gesperrt_bis: '2027-01-31', grund: 'Ratenzahlung' }
    await mietMahnwesenApi.mahnsperreSetzen(body)
    expect(post).toHaveBeenCalledWith('/mahnsperren/', body)
    await mietMahnwesenApi.mahnsperreAufheben('ms1')
    expect(post).toHaveBeenCalledWith('/mahnsperren/ms1/aufheben/')
  })

  it('Basiszinssätze: Liste, anlegen (POST), ändern (PATCH)', async () => {
    await mietMahnwesenApi.basiszinssaetze()
    expect(get).toHaveBeenCalledWith('/basiszinssaetze/')
    const body = { gueltig_ab: '2026-07-01', satz: '-0.88', quelle: 'Deutsche Bundesbank, Bekanntmachung § 247 BGB vom 01.07.2026' }
    await mietMahnwesenApi.basiszinssatzAnlegen(body)
    expect(post).toHaveBeenCalledWith('/basiszinssaetze/', body)
    await mietMahnwesenApi.basiszinssatzAendern('b1', { quelle: 'neu' })
    expect(patch).toHaveBeenCalledWith('/basiszinssaetze/b1/', { quelle: 'neu' })
  })

  it('istGateFehler erkennt den Gate-Text des Backends', () => {
    expect(istGateFehler('Das Mahnwesen für Mietobjekte ist noch nicht freigeschaltet (MIET_MAHNWESEN_AKTIV). Es wird …')).toBe(true)
    expect(istGateFehler('Der Stichtag darf nicht in der Zukunft liegen.')).toBe(false)
    expect(istGateFehler(null)).toBe(false)
  })
})
