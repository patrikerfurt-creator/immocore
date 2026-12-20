import { describe, it, expect } from 'vitest'
import {
  VERMIETER_FELDER, VERMIETER_HINWEIS, bereinigeVermieterFelder, vermieterWerteAus, zeigeVermieterFelder,
} from './objektVermieter'

describe('Vermieterfelder am Objekt (nur ZH/SEV)', () => {
  it('die vier Felder heißen wie im Backend', () => {
    expect([...VERMIETER_FELDER]).toEqual(['vermieter_name', 'vermieter_anschrift', 'vermieter_steuernummer', 'vermieter_ust_idnr'])
    expect(VERMIETER_HINWEIS).toBe('wird für steuerpflichtige BK-Abrechnungen benötigt')
  })
  it('sichtbar nur bei ZH und SEV, nie bei WEG oder unbekanntem Typ', () => {
    expect(zeigeVermieterFelder('ZH')).toBe(true)
    expect(zeigeVermieterFelder('SEV')).toBe(true)
    expect(zeigeVermieterFelder('WEG')).toBe(false)
    expect(zeigeVermieterFelder(undefined)).toBe(false)
  })
  it('Startwerte: fehlende Angaben sind leer', () => {
    expect(vermieterWerteAus({ vermieter_name: 'Haus GmbH' })).toEqual({ vermieter_name: 'Haus GmbH', vermieter_anschrift: '', vermieter_steuernummer: '', vermieter_ust_idnr: '' })
    expect(vermieterWerteAus(null).vermieter_name).toBe('')
  })
  it('Speichern ZH/SEV: Werte werden gekürzt gesendet', () => {
    const r = bereinigeVermieterFelder({ objekt_typ: 'ZH', vermieter_name: '  Haus GmbH ', vermieter_anschrift: 'Weg 1\n60000 Stadt ', vermieter_steuernummer: ' 12/345', vermieter_ust_idnr: '' })
    expect(r).toMatchObject({ vermieter_name: 'Haus GmbH', vermieter_anschrift: 'Weg 1\n60000 Stadt', vermieter_steuernummer: '12/345', vermieter_ust_idnr: '' })
  })
  it('Speichern WEG: vorhandene Felder werden geleert (Backend lehnt nicht-leere Werte ab); ohne Felder bleibt alles unverändert', () => {
    expect(bereinigeVermieterFelder({ objekt_typ: 'WEG', vermieter_name: 'Alt', vermieter_anschrift: 'x', vermieter_steuernummer: '1', vermieter_ust_idnr: 'DE1' }))
      .toMatchObject({ vermieter_name: '', vermieter_anschrift: '', vermieter_steuernummer: '', vermieter_ust_idnr: '' })
    const ohne = bereinigeVermieterFelder({ objekt_typ: 'WEG', bezeichnung: 'WEG 1' })
    expect(ohne).toEqual({ objekt_typ: 'WEG', bezeichnung: 'WEG 1' })
    expect('vermieter_name' in ohne).toBe(false)
  })
})
