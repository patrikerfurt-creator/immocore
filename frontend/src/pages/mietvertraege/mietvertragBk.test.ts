import { describe, it, expect } from 'vitest'
import { artStatus, baueBkPayload, bkFelderAusVertrag, kostenartenFuerArt } from './mietvertragBk'
import { kostenartenListe, vertrag } from '../abrechnung-wp/bk-mieter/bkMieter.testdaten'

describe('baueBkPayload', () => {
  it('PFLICHT: unbestätigter Wohnraum-Vertrag ohne Klick sendet kein mietverhaeltnis_art', () => {
    const v = vertrag({ mietverhaeltnis_art: 'wohnraum', mietverhaeltnis_art_bestaetigt_am: null })
    const p = baueBkPayload(bkFelderAusVertrag(v), v)
    expect(p).toEqual({})
    expect('mietverhaeltnis_art' in p).toBe(false)
  })
  it('PFLICHT: auch ein leerer Vertrag mit Vorschlag sendet ohne Klick keine Art', () => {
    const v = vertrag({ mietverhaeltnis_art: '', mietverhaeltnis_art_vorschlag: 'gewerbe' })
    expect('mietverhaeltnis_art' in baueBkPayload(bkFelderAusVertrag(v), v)).toBe(false)
    expect('mietverhaeltnis_art' in baueBkPayload(bkFelderAusVertrag(null), null)).toBe(false)
  })
  it('nach einem Klick ist die Art enthalten (auch bei gleichem, aber unbestätigtem Wert)', () => {
    const v = vertrag({ mietverhaeltnis_art: 'wohnraum' })
    const w = { ...bkFelderAusVertrag(v), artGeklickt: 'wohnraum' as const }
    expect(baueBkPayload(w, v)).toEqual({ mietverhaeltnis_art: 'wohnraum' })
    expect(baueBkPayload({ ...w, artGeklickt: 'gewerbe' }, v)).toEqual({ mietverhaeltnis_art: 'gewerbe' })
  })
  it('Umlagemodell und alle BetrKV nur bei Änderung', () => {
    const v = vertrag({ bk_umlage_modell: 'abrechnung', bk_alle_betrkv: true })
    const w = bkFelderAusVertrag(v)
    expect(baueBkPayload(w, v)).toEqual({})
    expect(baueBkPayload({ ...w, umlageModell: 'pauschale', alleBetrkv: false }, v)).toEqual({ bk_umlage_modell: 'pauschale', bk_alle_betrkv: false })
  })
  it('Kostenarten als Menge: andere Reihenfolge wird nicht gesendet, geänderte schon', () => {
    const v = vertrag({ bk_kostenarten: ['ka1', 'ka2'] })
    const w = bkFelderAusVertrag(v)
    expect(baueBkPayload({ ...w, kostenarten: ['ka2', 'ka1'] }, v)).toEqual({})
    expect(baueBkPayload({ ...w, kostenarten: ['ka1'] }, v)).toEqual({ bk_kostenarten: ['ka1'] })
    expect(baueBkPayload({ ...w, kostenarten: ['ka1', 'ka2', 'ka9'] }, v)).toEqual({ bk_kostenarten: ['ka1', 'ka2', 'ka9'] })
  })
  it('Anlegen: Standard (keine Umlage) wird nicht gesendet, eine Änderung schon', () => {
    const w = bkFelderAusVertrag(null)
    expect(w).toEqual({ artGeklickt: null, umlageModell: 'keine', alleBetrkv: false, kostenarten: [] })
    expect(baueBkPayload(w, null)).toEqual({})
    expect(baueBkPayload({ ...w, umlageModell: 'abrechnung' }, null)).toEqual({ bk_umlage_modell: 'abrechnung' })
  })
})

describe('artStatus', () => {
  it('bestätigt, unbestätigt, leer', () => {
    expect(artStatus(vertrag({ mietverhaeltnis_art: 'wohnraum', mietverhaeltnis_art_bestaetigt_am: '2027-01-02T10:00:00Z' }))).toBe('bestaetigt')
    expect(artStatus(vertrag({ mietverhaeltnis_art: 'wohnraum', mietverhaeltnis_art_bestaetigt_am: null }))).toBe('unbestaetigt')
    expect(artStatus(vertrag({ mietverhaeltnis_art: '' }))).toBe('leer')
    expect(artStatus(null)).toBe('leer')
  })
})

describe('kostenartenFuerArt', () => {
  const liste = kostenartenListe()
  it('Wohnraum: Gewerbe-Zusatzart ausgeblendet', () => {
    expect(kostenartenFuerArt(liste, 'wohnraum').map(k => k.kostenart.code)).toEqual(['grundsteuer', 'wasser'])
    expect(kostenartenFuerArt(liste, '').map(k => k.kostenart.code)).toEqual(['grundsteuer', 'wasser'])
  })
  it('Wohnraum: gewählte Zusatzart bleibt sichtbar, mit Fehlermarkierung', () => {
    const r = kostenartenFuerArt(liste, 'wohnraum', ['ka9'])
    expect(r.map(k => k.kostenart.code)).toEqual(['grundsteuer', 'wasser', 'verwaltung'])
    expect(r.find(k => k.kostenart.code === 'verwaltung')?.ungueltig).toBe(true)
    expect(r.find(k => k.kostenart.code === 'wasser')?.ungueltig).toBe(false)
  })
  it('Gewerbe: alle Kostenarten', () => {
    const r = kostenartenFuerArt(liste, 'gewerbe')
    expect(r).toHaveLength(3)
    expect(r.every(k => !k.ungueltig)).toBe(true)
  })
})
