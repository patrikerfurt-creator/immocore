import { describe, it, expect } from 'vitest'
import {
  STEUER_AUSWAHL_FEHLT, baueObjekttypPayload, bereinigeObjektSteuerfelder, istSteuerfaehigerTyp,
  leseSteuerAuswahl, steuerAuswahlFehlt, versteuerungLabel,
} from './objektSteuer'

describe('objektSteuer', () => {
  it('nur ZH und SEV sind steuerfähig', () => {
    expect(istSteuerfaehigerTyp('ZH')).toBe(true)
    expect(istSteuerfaehigerTyp('SEV')).toBe(true)
    expect(istSteuerfaehigerTyp('WEG')).toBe(false)
    expect(istSteuerfaehigerTyp(undefined)).toBe(false)
  })

  it('Steuerauswahl fehlt nur bei ZH/SEV ohne aktive Wahl', () => {
    expect(steuerAuswahlFehlt('ZH', null)).toBe(true)
    expect(steuerAuswahlFehlt('SEV', null)).toBe(true)
    expect(steuerAuswahlFehlt('ZH', false)).toBe(false)
    expect(steuerAuswahlFehlt('ZH', true)).toBe(false)
    expect(steuerAuswahlFehlt('WEG', null)).toBe(false)
    expect(STEUER_AUSWAHL_FEHLT).toMatch(/mit Steuer oder ohne Steuer/)
  })

  it('Wizard-Payload: WEG sendet nichts Steuerliches', () => {
    expect(baueObjekttypPayload('WEG', null, 'ist')).toEqual({ objekt_typ: 'WEG' })
    // Reste aus einem früheren ZH-Entwurf werden nicht mitgeschickt
    expect(baueObjekttypPayload('WEG', true, 'soll')).toEqual({ objekt_typ: 'WEG' })
  })

  it('Wizard-Payload: ZH/SEV mit Steuer sendet Versteuerungsart, ohne Steuer nicht', () => {
    expect(baueObjekttypPayload('ZH', true, 'soll')).toEqual({
      objekt_typ: 'ZH', umsatzsteuer_pflichtig: true, versteuerung: 'soll',
    })
    expect(baueObjekttypPayload('SEV', true, 'ist')).toEqual({
      objekt_typ: 'SEV', umsatzsteuer_pflichtig: true, versteuerung: 'ist',
    })
    expect(baueObjekttypPayload('SEV', false, 'soll')).toEqual({
      objekt_typ: 'SEV', umsatzsteuer_pflichtig: false,
    })
  })

  it('liest die Vorbelegung aus Entwurfsdaten; alte Entwürfe bleiben ohne Auswahl', () => {
    expect(leseSteuerAuswahl({ objekt_typ: 'ZH' })).toEqual({ steuer: null, versteuerung: 'ist' })
    expect(leseSteuerAuswahl({ umsatzsteuer_pflichtig: 'ja' })).toEqual({ steuer: null, versteuerung: 'ist' })
    expect(leseSteuerAuswahl({ umsatzsteuer_pflichtig: false })).toEqual({ steuer: false, versteuerung: 'ist' })
    expect(leseSteuerAuswahl({ umsatzsteuer_pflichtig: true, versteuerung: 'soll' }))
      .toEqual({ steuer: true, versteuerung: 'soll' })
    expect(leseSteuerAuswahl({ umsatzsteuer_pflichtig: true, versteuerung: 'xx' }))
      .toEqual({ steuer: true, versteuerung: 'ist' })
  })

  it('Detailseite: WEG sendet nie pflichtig=true', () => {
    expect(bereinigeObjektSteuerfelder({ objekt_typ: 'WEG', umsatzsteuer_pflichtig: true, versteuerung: 'soll' }))
      .toMatchObject({ umsatzsteuer_pflichtig: false, versteuerung: 'ist' })
  })

  it('Detailseite: ZH mit Steuer behält Versteuerungsart, ohne Steuer wird sie auf ist gesetzt', () => {
    expect(bereinigeObjektSteuerfelder({ objekt_typ: 'ZH', umsatzsteuer_pflichtig: true, versteuerung: 'soll' }))
      .toMatchObject({ umsatzsteuer_pflichtig: true, versteuerung: 'soll' })
    expect(bereinigeObjektSteuerfelder({ objekt_typ: 'SEV', umsatzsteuer_pflichtig: false, versteuerung: 'soll' }))
      .toMatchObject({ umsatzsteuer_pflichtig: false, versteuerung: 'ist' })
  })

  it('Label der Versteuerungsart', () => {
    expect(versteuerungLabel('soll')).toBe('Soll-Versteuerung')
    expect(versteuerungLabel('ist')).toBe('Ist-Versteuerung')
    expect(versteuerungLabel(undefined)).toBe('Ist-Versteuerung')
  })
})
