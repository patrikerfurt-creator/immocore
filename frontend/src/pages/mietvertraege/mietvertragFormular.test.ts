import { describe, it, expect } from 'vitest'
import {
  baueFelderPayload, baueWarnungenPayload, datumPlusJahre, dezimalZuEingabe, eingabeZuDezimal,
  fehlerTexte, leereFelderWerte, sortiereStaffeln, trenneFehler, verzichtAufMaximum,
  waehleAktivenVertrag, werteAusMietvertrag, type MietvertragFelderWerte,
} from './mietvertragFormular'
import type { Mietvertrag } from '../../api/mietvertraege'

function werte(patch: Partial<MietvertragFelderWerte> = {}): MietvertragFelderWerte {
  return { ...leereFelderWerte(), beginn: '2025-01-01', kaltmiete: '500,00', ...patch }
}

function vertrag(patch: Partial<Mietvertrag> = {}): Mietvertrag {
  return {
    id: 'mv-1', einheit: 'e-1', mieter: 'p-1', beginn: '2024-01-01', ende: null,
    kaltmiete: '500.00', nebenkosten_vorauszahlung: '80.00', umsatzsteuer_option: false,
    ust_satz: '19.00', kaution: '1500.00', status: 'aktiv', vertragsnummer: 'MV-1-0001',
    vertragsabschluss: null, kuendigungsverzicht_bis: null, staffeln: [], warnungen: [],
    personenkonto_id: null, personenkonto_nr: null, mieter_name: 'Max', einheit_nr: '1',
    objekt_id: 'o-1', objekt_bezeichnung: 'Haus', objekt_nummer: 'H1', ...patch,
  }
}

describe('datumPlusJahre / Kündigungsverzicht-Button', () => {
  it('addiert Jahre auf ISO-Datum', () => {
    expect(datumPlusJahre('2025-03-15', 4)).toBe('2029-03-15')
  })

  it('29.02. wird in Nicht-Schaltjahren zum 28.02. (wie Backend)', () => {
    expect(datumPlusJahre('2024-02-29', 1)).toBe('2025-02-28')
    expect(datumPlusJahre('2024-02-29', 4)).toBe('2028-02-29')
    expect(datumPlusJahre('2096-02-29', 4)).toBe('2100-02-28') // 2100 ist kein Schaltjahr
    expect(datumPlusJahre('2000-02-29', 4)).toBe('2004-02-29')
  })

  it('ungültige Eingabe liefert null', () => {
    expect(datumPlusJahre('', 4)).toBeNull()
    expect(datumPlusJahre('01.01.2025', 4)).toBeNull()
  })

  it('Fristbeginn = Vertragsabschluss, Fallback Beginn, sonst null', () => {
    expect(verzichtAufMaximum('2024-12-01', '2025-01-01')).toBe('2028-12-01')
    expect(verzichtAufMaximum('', '2025-01-01')).toBe('2029-01-01')
    expect(verzichtAufMaximum('', '')).toBeNull()
  })
})

describe('Dezimalwerte', () => {
  it('Eingabe -> Backend-Format (Punkt, keine Tausendertrenner)', () => {
    expect(eingabeZuDezimal('500,50')).toBe('500.50')
    expect(eingabeZuDezimal('1.234,5')).toBe('1234.5')
    expect(eingabeZuDezimal(' 500.50 ')).toBe('500.50')
    expect(eingabeZuDezimal('')).toBe('')
    expect(eingabeZuDezimal('abc')).toBe('abc') // Backend lehnt feldgenau ab
  })

  it('Backend -> Eingabetext', () => {
    expect(dezimalZuEingabe('500.00')).toBe('500,00')
    expect(dezimalZuEingabe(null)).toBe('')
  })
})

describe('sortiereStaffeln', () => {
  it('sortiert nach Datum, Zeilen ohne Datum zuletzt', () => {
    const z = [
      { gueltig_ab: '2027-01-01' }, { gueltig_ab: '' }, { gueltig_ab: '2026-01-01' },
    ]
    expect(sortiereStaffeln(z).map(s => s.gueltig_ab)).toEqual(['2026-01-01', '2027-01-01', ''])
  })
})

describe('baueFelderPayload', () => {
  it('sendet Dezimalwerte als String mit Punkt, Staffeln sortiert und ohne UI-Key', () => {
    const p = baueFelderPayload(werte({
      nebenkosten_vorauszahlung: '80,5',
      kaution: '1.500,00',
      staffeln: [
        { key: 'a', gueltig_ab: '2027-01-01', kaltmiete: '600,00' },
        { key: 'b', gueltig_ab: '2026-01-01', kaltmiete: '550,00' },
        { key: 'c', gueltig_ab: '', kaltmiete: '' }, // leere Zeile entfällt
      ],
    }))
    expect(p).toEqual({
      beginn: '2025-01-01', ende: null, vertragsabschluss: null, kuendigungsverzicht_bis: null,
      kaltmiete: '500.00', nebenkosten_vorauszahlung: '80.5', kaution: '1500.00',
      umsatzsteuer_option: false,
      staffeln: [
        { gueltig_ab: '2026-01-01', kaltmiete: '550.00' },
        { gueltig_ab: '2027-01-01', kaltmiete: '600.00' },
      ],
    })
  })

  it('leere NK/Kaution werden "0"; ust_satz nur bei Option', () => {
    const ohne = baueFelderPayload(werte({ ust_satz: '7' }))
    expect(ohne.nebenkosten_vorauszahlung).toBe('0')
    expect(ohne.kaution).toBe('0')
    expect('ust_satz' in ohne).toBe(false)

    const mit = baueFelderPayload(werte({ umsatzsteuer_option: true, ust_satz: '19,00' }))
    expect(mit.umsatzsteuer_option).toBe(true)
    expect(mit.ust_satz).toBe('19.00')
  })

  it('halb ausgefüllte Staffelzeile geht mit (Backend meldet feldgenau)', () => {
    const p = baueFelderPayload(werte({ staffeln: [{ key: 'a', gueltig_ab: '2026-01-01', kaltmiete: '' }] }))
    expect(p.staffeln).toEqual([{ gueltig_ab: '2026-01-01', kaltmiete: '' }])
  })
})

describe('baueWarnungenPayload', () => {
  it('null ohne Beginn oder ohne Verzicht/Staffel', () => {
    expect(baueWarnungenPayload(werte({ beginn: '', kuendigungsverzicht_bis: '2030-01-01' }))).toBeNull()
    expect(baueWarnungenPayload(werte())).toBeNull()
  })

  it('Verzicht allein genügt; Staffeln nur vollständig und sortiert', () => {
    const p = baueWarnungenPayload(werte({
      kuendigungsverzicht_bis: '2030-01-01',
      staffeln: [
        { key: 'a', gueltig_ab: '2027-01-01', kaltmiete: '600,00' },
        { key: 'b', gueltig_ab: '2026-01-01', kaltmiete: '' },   // unvollständig -> ausgelassen
        { key: 'c', gueltig_ab: '2026-06-01', kaltmiete: 'x' },  // ungültig -> ausgelassen
      ],
    }))
    expect(p).toEqual({
      beginn: '2025-01-01', ende: null, vertragsabschluss: null,
      kuendigungsverzicht_bis: '2030-01-01', kaltmiete: '500.00',
      staffeln: [{ gueltig_ab: '2027-01-01', kaltmiete: '600.00' }],
    })
  })

  it('ohne gültige Kaltmiete entfällt das Feld', () => {
    const p = baueWarnungenPayload(werte({ kaltmiete: '', kuendigungsverzicht_bis: '2030-01-01' }))
    expect(p).not.toBeNull()
    expect('kaltmiete' in p!).toBe(false)
  })
})

describe('werteAusMietvertrag', () => {
  it('übernimmt Vertrag in Eingabeform, Staffeln sortiert', () => {
    const w = werteAusMietvertrag(vertrag({
      staffeln: [
        { id: 's2', gueltig_ab: '2026-01-01', kaltmiete: '600.00' },
        { id: 's1', gueltig_ab: '2025-01-01', kaltmiete: '550.00' },
      ],
      kuendigungsverzicht_bis: '2027-01-01',
    }))
    expect(w.kaltmiete).toBe('500,00')
    expect(w.staffeln.map(s => s.gueltig_ab)).toEqual(['2025-01-01', '2026-01-01'])
    expect(w.staffeln[0].kaltmiete).toBe('550,00')
    expect(w.kuendigungsverzicht_bis).toBe('2027-01-01')
    expect(w.ende).toBe('')
  })
})

describe('Fehlerdarstellung', () => {
  it('fehlerTexte flacht Strings, Listen und verschachtelte Strukturen ab', () => {
    expect(fehlerTexte(['a', 'b'])).toEqual(['a', 'b'])
    expect(fehlerTexte([{}, { gueltig_ab: ['Ungültig.'] }])).toEqual(['Ungültig.'])
    expect(fehlerTexte(undefined)).toEqual([])
  })

  it('trenneFehler trennt Feldfehler der Maske von übrigen Meldungen', () => {
    const { felder, uebrige } = trenneFehler({
      staffeln: ['Staffel ab 2025-01-01: Die Stufe muss nach dem Vertragsbeginn liegen.'],
      kuendigungsverzicht_bis: ['x'],
      einheit: ['Für diese Einheit existiert bereits ein aktiver Mietvertrag.'],
      non_field_errors: ['Allgemein.'],
      error: 'Kaputt.',
    })
    expect(Object.keys(felder).sort()).toEqual(['kuendigungsverzicht_bis', 'staffeln'])
    expect(uebrige).toEqual([
      'einheit: Für diese Einheit existiert bereits ein aktiver Mietvertrag.',
      'Allgemein.',
      'Kaputt.',
    ])
  })
})

describe('waehleAktivenVertrag', () => {
  it('nimmt nur Status aktiv, unbefristet vor befristet', () => {
    const beendet = vertrag({ id: 'a', status: 'beendet', ende: '2024-12-31' })
    const befristet = vertrag({ id: 'b', ende: '2030-12-31', beginn: '2026-01-01' })
    const unbefristet = vertrag({ id: 'c', beginn: '2025-01-01' })
    expect(waehleAktivenVertrag([beendet, befristet, unbefristet])?.id).toBe('c')
    expect(waehleAktivenVertrag([beendet])).toBeNull()
    expect(waehleAktivenVertrag([])).toBeNull()
  })
})
