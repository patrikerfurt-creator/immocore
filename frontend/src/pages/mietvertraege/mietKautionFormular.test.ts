import { describe, it, expect } from 'vitest'
import {
  KAUTION_GESPERRT_HINWEIS, KAUTION_WIZARD_HINWEIS, baueAendernPayload, baueAnlegenPayload, leereKautionWerte, sollGeaendert, werteAusKaution,
} from './mietKautionFormular'
import { neueRateZeile } from '../buchhaltung/mietKaution'
import { kautionDetail } from '../buchhaltung/mietKaution.testdaten'

describe('Kautionsstammdaten-Formular', () => {
  it('Anlage ohne Soll-Betrag: Fehler, kein Payload', () => {
    const r = baueAnlegenPayload('mv1', leereKautionWerte())
    expect(r.payload).toBeNull()
    expect(r.fehler[0]).toMatch(/Soll-Betrag/)
  })

  it('Anlage mit 3-Raten-Vorschlag: Flag statt Raten, IBAN normalisiert', () => {
    const w = { ...leereKautionWerte(), soll: '3.000,00', wohnraum: true, iban: 'de02 1001 0010 0006 8201 01', ratenModus: 'vorschlag' as const, bankKontoId: 'kto1' }
    const { payload, fehler } = baueAnlegenPayload('mv1', w)
    expect(fehler).toEqual([])
    expect(payload).toMatchObject({
      mietvertrag: 'mv1', soll_betrag: '3000.00', wohnraum: true, raten_vorschlag: true, anlage_iban: 'DE02100100100006820101',
      anlage_bank_sachkonto: 'kto1', anlageart: 'bar_treuhand_sammel',
    })
    expect(payload).not.toHaveProperty('raten')
  })

  it('Anlage mit eigenen Raten; unvollständige Rate ergibt Fehler', () => {
    const ok = baueAnlegenPayload('mv1', {
      ...leereKautionWerte(), soll: '2000', ratenModus: 'eigene', raten: [neueRateZeile('2027-01-01', '1000'), neueRateZeile('2027-02-01', '1000')],
    })
    expect(ok.payload?.raten).toEqual([{ faellig_am: '2027-01-01', betrag: '1000.00' }, { faellig_am: '2027-02-01', betrag: '1000.00' }])
    const schlecht = baueAnlegenPayload('mv1', { ...leereKautionWerte(), soll: '2000', ratenModus: 'eigene', raten: [neueRateZeile('', '1000')] })
    expect(schlecht.payload).toBeNull()
  })

  it('Ändern: Raten immer vollständig (leer = löschen), Grund nur wenn angegeben', () => {
    const w = werteAusKaution(kautionDetail(), [{ id: 'kto-18100', kontonummer: '18100' }])
    expect(w.bankKontoId).toBe('kto-18100')
    expect(w.ratenModus).toBe('eigene')
    expect(w.soll).toBe('3000,00')
    const p = baueAendernPayload(w).payload!
    expect(p.raten).toHaveLength(3)
    expect(p).not.toHaveProperty('grund')
    expect(baueAendernPayload({ ...w, grund: ' Nachtrag ' }).payload?.grund).toBe('Nachtrag')
    expect(baueAendernPayload({ ...w, ratenModus: 'keine' }).payload?.raten).toEqual([])
  })

  it('sollGeaendert vergleicht numerisch', () => {
    const k = kautionDetail()
    expect(sollGeaendert({ ...leereKautionWerte(), soll: '3.000,00' }, k)).toBe(false)
    expect(sollGeaendert({ ...leereKautionWerte(), soll: '2500' }, k)).toBe(true)
    expect(sollGeaendert({ ...leereKautionWerte(), soll: '' }, k)).toBe(false)
  })

  it('Hinweistexte: Wizard nennt Nachpflege, gesperrtes Feld nennt Spiegel des Soll-Betrags', () => {
    expect(KAUTION_WIZARD_HINWEIS).toMatch(/nach der Anlage/)
    expect(KAUTION_GESPERRT_HINWEIS).toMatch(/Spiegel/)
  })
})
