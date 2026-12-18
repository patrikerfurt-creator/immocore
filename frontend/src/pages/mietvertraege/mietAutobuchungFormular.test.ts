import { describe, it, expect } from 'vitest'
import { AUSSCHLUSS_GRUND_PFLICHT } from '../buchhaltung/mietAutobuchung'
import { ausschlussAusVertrag, baueAusschlussPayload, leererAusschluss, pruefeAusschluss } from './mietAutobuchungFormular'

describe('Vertragsausschluss von der Auto-Buchung: Formularlogik', () => {
  it('Vorbelegung aus dem Vertrag; ältere Antworten ohne Felder = nicht ausgeschlossen', () => {
    expect(ausschlussAusVertrag(null)).toEqual({ ausgeschlossen: false, grund: '' })
    expect(ausschlussAusVertrag({})).toEqual({ ausgeschlossen: false, grund: '' })
    expect(ausschlussAusVertrag({ autobuchung_ausgeschlossen: true, autobuchung_ausgeschlossen_grund: 'Sonderabrede' }))
      .toEqual({ ausgeschlossen: true, grund: 'Sonderabrede' })
  })

  it('Grund ist bei Ausschluss Pflicht (auch nur Leerzeichen zählen nicht), sonst nicht', () => {
    expect(pruefeAusschluss({ ausgeschlossen: true, grund: '' })).toBe(AUSSCHLUSS_GRUND_PFLICHT)
    expect(pruefeAusschluss({ ausgeschlossen: true, grund: '   ' })).toBe(AUSSCHLUSS_GRUND_PFLICHT)
    expect(pruefeAusschluss({ ausgeschlossen: true, grund: 'Barzahler' })).toBeNull()
    expect(pruefeAusschluss(leererAusschluss())).toBeNull()
    expect(pruefeAusschluss({ ausgeschlossen: false, grund: '' })).toBeNull()
  })

  it('Anlegen: nur bei Ausschluss im Payload (getrimmter Grund)', () => {
    expect(baueAusschlussPayload(leererAusschluss(), null)).toEqual({})
    expect(baueAusschlussPayload({ ausgeschlossen: true, grund: ' Barzahler ' }, null))
      .toEqual({ autobuchung_ausgeschlossen: true, autobuchung_ausgeschlossen_grund: 'Barzahler' })
  })

  it('Bearbeiten: nur bei Änderung; Aufheben leert den Grund', () => {
    const aus = { autobuchung_ausgeschlossen: true, autobuchung_ausgeschlossen_grund: 'Barzahler' }
    expect(baueAusschlussPayload({ ausgeschlossen: true, grund: 'Barzahler' }, aus)).toEqual({})
    expect(baueAusschlussPayload({ ausgeschlossen: true, grund: 'Anderer Grund' }, aus))
      .toEqual({ autobuchung_ausgeschlossen: true, autobuchung_ausgeschlossen_grund: 'Anderer Grund' })
    expect(baueAusschlussPayload({ ausgeschlossen: false, grund: 'Barzahler' }, aus))
      .toEqual({ autobuchung_ausgeschlossen: false, autobuchung_ausgeschlossen_grund: '' })
    expect(baueAusschlussPayload(leererAusschluss(), {})).toEqual({})
    expect(baueAusschlussPayload({ ausgeschlossen: true, grund: 'Neu' }, {}))
      .toEqual({ autobuchung_ausgeschlossen: true, autobuchung_ausgeschlossen_grund: 'Neu' })
  })
})
