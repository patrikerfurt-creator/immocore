import { describe, it, expect, vi, beforeEach } from 'vitest'
import client from './client'
import { entscheidParams, mietAutobuchungApi, type AutobuchungProtokollEintrag, type AutobuchungStatus, type ScharfVoraussetzung } from './mietAutobuchung'

vi.mock('./client', () => ({ default: { get: vi.fn(), post: vi.fn() } }))

const get = vi.mocked(client.get)
const post = vi.mocked(client.post)

beforeEach(() => {
  vi.clearAllMocks()
  get.mockResolvedValue({ data: 'g' })
  post.mockResolvedValue({ data: 'p' })
})

describe('mietAutobuchungApi', () => {
  it('Filter der Entscheideliste: ungeprueft als "1", leere Felder entfallen', () => {
    expect(entscheidParams({ objekt: 'o1', ergebnis: 'gebucht', ungeprueft: true, kontoumsatz: 'ku1' }))
      .toEqual({ objekt: 'o1', ergebnis: 'gebucht', kontoumsatz: 'ku1', ungeprueft: '1' })
    expect(entscheidParams({ ungeprueft: false })).toEqual({})
    expect(entscheidParams()).toEqual({})
  })

  it('Status/Modus/Lauf gehen an /objekte/<id>/miet-autobuchung/', async () => {
    await mietAutobuchungApi.status('o1')
    expect(get).toHaveBeenCalledWith('/objekte/o1/miet-autobuchung/')
    await mietAutobuchungApi.setzeModus('o1', { modus: 'scharf', bestaetigung: true, begruendung: 'x' })
    expect(post).toHaveBeenCalledWith('/objekte/o1/miet-autobuchung/', { modus: 'scharf', bestaetigung: true, begruendung: 'x' })
    await mietAutobuchungApi.lauf('o1')
    expect(post).toHaveBeenCalledWith('/objekte/o1/miet-autobuchung/lauf/', {})
  })

  it('Scharfschaltung mit Ausnahme sendet ausnahme_begruendung unverändert; Typen für Flags und Protokoll', async () => {
    await mietAutobuchungApi.setzeModus('o1', { modus: 'scharf', bestaetigung: true, begruendung: 'x', ausnahme_begruendung: 'Bestandsobjekt geprüft' })
    expect(post).toHaveBeenCalledWith('/objekte/o1/miet-autobuchung/', { modus: 'scharf', bestaetigung: true, begruendung: 'x', ausnahme_begruendung: 'Bestandsobjekt geprüft' })
    const v: ScharfVoraussetzung = { code: 'probelauf_dauer', ok: false, text: 't', ausnahme_moeglich: true }
    const p: AutobuchungProtokollEintrag = { modus_alt: 'probelauf', modus_neu: 'scharf', geaendert_am: '2027-01-01T00:00:00Z', geaendert_von: 'a', begruendung: 'b', ausnahme: true }
    const s: Pick<AutobuchungStatus, 'scharf_mit_ausnahme_moeglich'> = { scharf_mit_ausnahme_moeglich: true }
    expect([v.ausnahme_moeglich, p.ausnahme, s.scharf_mit_ausnahme_moeglich]).toEqual([true, true, true])
  })

  it('Entscheide, Zähler, Aktionen und Läufe treffen die Backend-Pfade', async () => {
    await mietAutobuchungApi.entscheide({ objekt: 'o1', ungeprueft: true })
    expect(get).toHaveBeenCalledWith('/miet-autobuchung/entscheide/', { params: { objekt: 'o1', ungeprueft: '1' } })
    await mietAutobuchungApi.zaehler()
    expect(get).toHaveBeenCalledWith('/miet-autobuchung/entscheide/zaehler/', { params: {} })
    await mietAutobuchungApi.zaehler('o1')
    expect(get).toHaveBeenCalledWith('/miet-autobuchung/entscheide/zaehler/', { params: { objekt: 'o1' } })
    await mietAutobuchungApi.geprueft('e1')
    expect(post).toHaveBeenCalledWith('/miet-autobuchung/entscheide/e1/geprueft/', {})
    await mietAutobuchungApi.geprueftSammel(['e1', 'e2'])
    expect(post).toHaveBeenCalledWith('/miet-autobuchung/entscheide/geprueft-sammel/', { ids: ['e1', 'e2'] })
    await mietAutobuchungApi.rueckgaengig('e1', 'falsch')
    expect(post).toHaveBeenCalledWith('/miet-autobuchung/entscheide/e1/rueckgaengig/', { grund: 'falsch' })
    await mietAutobuchungApi.umbuchen('e1', { grund: 'g', personenkonto_id: 'pk2' })
    expect(post).toHaveBeenCalledWith('/miet-autobuchung/entscheide/e1/umbuchen/', { grund: 'g', personenkonto_id: 'pk2' })
    await mietAutobuchungApi.laeufe({ objekt: 'o1' })
    expect(get).toHaveBeenCalledWith('/miet-autobuchung/laeufe/', { params: { objekt: 'o1' } })
  })
})
