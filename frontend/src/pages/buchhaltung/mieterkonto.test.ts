import { describe, it, expect } from 'vitest'
import {
  BK_STORNO_NUR_UEBER_ABRECHNUNG, MIETERKONTO_HINWEIS, SAVO_MIETER_HINWEIS, filtereDebitoren, istMieterkonto, zahlungQuelleLabel, zahlungStornoSperre,
} from './mieterkonto'
import type { PersonenkontoSaldo } from '../../types'

function zeile(id: string, extra: Partial<PersonenkontoSaldo> = {}): PersonenkontoSaldo {
  return {
    id, vertrag_id: `ev-${id}`, debitor_typ: 'eigentuemer', mietvertrag_id: null, umsatzsteuer_option: null,
    kontonummer: id, eigentuemer_id: `p-${id}`, eigentuemer_name: `Name ${id}`, eigentuemer_ibans: [],
    einheit_nr: '1', status: 'aktiv', saldo_offen: 0, sepa_mandat: null, ...extra,
  }
}

const EIG = zeile('0001')
const M_FREI = zeile('5000', { debitor_typ: 'mieter', vertrag_id: null, mietvertrag_id: 'mv1', umsatzsteuer_option: false })
const M_UST = zeile('5001', { debitor_typ: 'mieter', vertrag_id: null, mietvertrag_id: 'mv2', umsatzsteuer_option: true })
const ALLE = [EIG, M_FREI, M_UST]

describe('istMieterkonto', () => {
  it('erkennt Mieterkonten über debitor_typ', () => {
    expect(istMieterkonto(M_FREI)).toBe(true)
    expect(istMieterkonto(EIG)).toBe(false)
  })

  it('behandelt fehlende Angaben als Eigentümerkonto', () => {
    expect(istMieterkonto(null)).toBe(false)
    expect(istMieterkonto(undefined)).toBe(false)
    expect(istMieterkonto({})).toBe(false)
  })

  it('Hinweistext nennt die weiterhin gesperrten Aktionen (Zahlungseingang und Saldovortrag sind möglich)', () => {
    expect(MIETERKONTO_HINWEIS).toBe(
      'Abgang und manuelle Buchungen sind für Mieterkonten nicht möglich. Den Saldovortrag (Altbestand) übernehmen Sie bei steuerfreien Verträgen am Mieterkonto über „Saldovortrag“. SEPA-Lastschrift ist unter „Mieter-Lastschrift“, das Mahnwesen unter „Mahnwesen Mieter“ möglich.',
    )
    expect(MIETERKONTO_HINWEIS).not.toMatch(/Stufe 4/)
    // Veraltete Aussagen sind weg: Saldovortrag ist nicht mehr gesperrt, das Mahnwesen folgt nicht mehr.
    expect(MIETERKONTO_HINWEIS).not.toContain('Abgang, Saldovortrag')
    expect(MIETERKONTO_HINWEIS).not.toContain('folgt')
  })

  it('WEG-Saldovortrag-Hinweis verweist auf den Ort des Mieter-Saldovortrags', () => {
    expect(SAVO_MIETER_HINWEIS).toContain('Eigentümerkonten')
    expect(SAVO_MIETER_HINWEIS).toContain('am Mieterkonto')
    expect(SAVO_MIETER_HINWEIS).toContain('„Saldovortrag“')
  })
})

describe('filtereDebitoren', () => {
  it('"alle" lässt die Liste unverändert (WEG-Ansicht wie bisher)', () => {
    expect(filtereDebitoren(ALLE, 'alle')).toBe(ALLE)
    expect(filtereDebitoren([EIG], 'alle', 'steuerpflichtig')).toEqual([EIG])
  })

  it('Eigentümer / Mieter', () => {
    expect(filtereDebitoren(ALLE, 'eigentuemer')).toEqual([EIG])
    expect(filtereDebitoren(ALLE, 'mieter')).toEqual([M_FREI, M_UST])
  })

  it('Mieter steuerfrei / steuerpflichtig', () => {
    expect(filtereDebitoren(ALLE, 'mieter', 'steuerfrei')).toEqual([M_FREI])
    expect(filtereDebitoren(ALLE, 'mieter', 'steuerpflichtig')).toEqual([M_UST])
    expect(filtereDebitoren(ALLE, 'mieter', 'alle')).toEqual([M_FREI, M_UST])
  })

  it('USt-Filter wirkt nicht auf Eigentümer', () => {
    expect(filtereDebitoren(ALLE, 'eigentuemer', 'steuerpflichtig')).toEqual([EIG])
  })
})

describe('zahlungQuelleLabel / zahlungStornoSperre (BK-Abrechnung, N70)', () => {
  it('bk_erstattung heißt „BK-Erstattung (Gutschrift)“; andere Quellen haben Klartext, unbekannte bleiben stehen', () => {
    expect(zahlungQuelleLabel('bk_erstattung')).toBe('BK-Erstattung (Gutschrift)')
    expect(zahlungQuelleLabel('manuell')).toBe('Manuell')
    expect(zahlungQuelleLabel('lastschrift')).toBe('Lastschrift')
    expect(zahlungQuelleLabel('neu')).toBe('neu')
    expect(zahlungQuelleLabel(undefined)).toBe('')
  })

  it('nur die BK-Gutschrift hat eine Storno-Sperre', () => {
    expect(zahlungStornoSperre('bk_erstattung')).toBe(BK_STORNO_NUR_UEBER_ABRECHNUNG)
    expect(BK_STORNO_NUR_UEBER_ABRECHNUNG).toContain('ganze Abrechnung stornieren')
    expect(zahlungStornoSperre('manuell')).toBeNull()
    expect(zahlungStornoSperre(undefined)).toBeNull()
  })
})
