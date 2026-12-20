import { describe, it, expect, vi, beforeEach } from 'vitest'
import client from './client'
import { mietBkAbrechnungApi } from './mietBkAbrechnung'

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

describe('mietBkAbrechnungApi: Ausgabe, Versand, Zugang (6d)', () => {
  it('Versandvorschau: GET, kanal nur auf Wunsch', async () => {
    await mietBkAbrechnungApi.versandvorschau('ab1')
    expect(get).toHaveBeenLastCalledWith('/bk/abrechnungen/ab1/versandvorschau/', { params: {} })
    await mietBkAbrechnungApi.versandvorschau('ab1', 'brief')
    expect(get).toHaveBeenLastCalledWith('/bk/abrechnungen/ab1/versandvorschau/', { params: { kanal: 'brief' } })
  })

  it('PDF erzeugen, Versand vorbereiten, Versenden: POST mit mieterabrechnung_ids (nicht „ids“) und optional kanal', async () => {
    await mietBkAbrechnungApi.pdfErzeugen('ab1')
    expect(post).toHaveBeenLastCalledWith('/bk/abrechnungen/ab1/pdf-erzeugen/', {})
    await mietBkAbrechnungApi.pdfErzeugen('ab1', { mieterabrechnung_ids: ['ma1'] })
    expect(post).toHaveBeenLastCalledWith('/bk/abrechnungen/ab1/pdf-erzeugen/', { mieterabrechnung_ids: ['ma1'] })
    await mietBkAbrechnungApi.versandVorbereiten('ab1', { mieterabrechnung_ids: ['ma1'], kanal: 'brief' })
    expect(post).toHaveBeenLastCalledWith('/bk/abrechnungen/ab1/versand-vorbereiten/', { mieterabrechnung_ids: ['ma1'], kanal: 'brief' })
    await mietBkAbrechnungApi.versenden('ab1', { mieterabrechnung_ids: ['ma1'] })
    expect(post).toHaveBeenLastCalledWith('/bk/abrechnungen/ab1/versenden/', { mieterabrechnung_ids: ['ma1'] })
  })

  it('Versand manuell und Zugang erfassen liegen unter /bk/mieterabrechnungen/<id>/', async () => {
    await mietBkAbrechnungApi.versandManuell('ma1', { versandweg: 'bote', versendet_am: '2027-03-02', nachweis: 'Übergabeprotokoll' })
    expect(post).toHaveBeenLastCalledWith('/bk/mieterabrechnungen/ma1/versand-manuell/', { versandweg: 'bote', versendet_am: '2027-03-02', nachweis: 'Übergabeprotokoll' })
    await mietBkAbrechnungApi.zugangErfassen('ma1', { zugang_am: '2027-03-05', zugang_art: 'einschreiben', nachweis: 'Rückschein' })
    expect(post).toHaveBeenLastCalledWith('/bk/mieterabrechnungen/ma1/zugang/', { zugang_am: '2027-03-05', zugang_art: 'einschreiben', nachweis: 'Rückschein' })
  })

  it('Zugangsvorschlag übernehmen sendet die ausdrückliche Auswahl als mieterabrechnung_ids', async () => {
    await mietBkAbrechnungApi.zugangUebernehmen('ab1', ['ma1', 'ma2'])
    expect(post).toHaveBeenLastCalledWith('/bk/abrechnungen/ab1/zugang-uebernehmen/', { mieterabrechnung_ids: ['ma1', 'ma2'] })
  })

  it('PDF-Downloads: Blob, Header X-BK-PDF-Art und Dateiname aus Content-Disposition', async () => {
    const blob = new Blob(['%PDF'], { type: 'application/pdf' })
    get.mockResolvedValue({ data: blob, headers: { 'x-bk-pdf-art': 'entwurf', 'content-disposition': 'inline; filename="ENTWURF_BK_1.pdf"' } })
    const d = await mietBkAbrechnungApi.mieterabrechnungPdf('ma1')
    expect(get).toHaveBeenLastCalledWith('/bk/mieterabrechnungen/ma1/pdf/', { responseType: 'blob' })
    expect(d).toEqual({ blob, art: 'entwurf', dateiname: 'ENTWURF_BK_1.pdf' })
    await mietBkAbrechnungApi.sammelPdf('ab1')
    expect(get).toHaveBeenLastCalledWith('/bk/abrechnungen/ab1/pdf/', { responseType: 'blob' })
    await mietBkAbrechnungApi.belegliste('ab1')
    expect(get).toHaveBeenLastCalledWith('/bk/abrechnungen/ab1/belegliste/', { responseType: 'blob' })
  })

  it('PDF ohne Header: art und dateiname sind null', async () => {
    get.mockResolvedValue({ data: new Blob(['x']), headers: {} })
    expect(await mietBkAbrechnungApi.belegliste('ab1')).toMatchObject({ art: null, dateiname: null })
  })

  it('Fehler beim PDF-Download: der Blob-Body wird zum JSON zurückverwandelt (Backend-Text bleibt lesbar)', async () => {
    const fehler = { response: { status: 409, data: new Blob([JSON.stringify({ error: 'Die Abrechnung hat noch keine Mieterabrechnungen.', code: 'status' })]) } }
    get.mockRejectedValue(fehler)
    await expect(mietBkAbrechnungApi.sammelPdf('ab1')).rejects.toBe(fehler)
    expect(fehler.response.data).toEqual({ error: 'Die Abrechnung hat noch keine Mieterabrechnungen.', code: 'status' })
  })
})
