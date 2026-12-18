import { describe, it, expect } from 'vitest'
import {
  SCHALTER_AUS_HINWEIS, UST_VERRECHNUNG_HINWEIS, ZINS_ABGESCHLOSSEN_HINWEIS, artBrauchtVertrag, baueEBankingKautionBody, betragZuEingabe,
  bewegungAktiv, bewegungStornierbar, bewegungsBetragText, ebankingArten, ebankingFehlend, hatAnlagekonto, istKautionsGeldkonto,
  istSchalterAusFehler, istUstSperreFehler, istVeralteteVorschau, kautionAktionen, kautionBetragEingabe, kautionDatum, kautionEuro,
  kautionFehlertext, neueRateZeile, ratenPayload, ratenSumme, rateAnzeigen, vorbelegtesGeldkonto,
} from './mietKaution'
import { kautionBewegung, kautionDetail } from './mietKaution.testdaten'

describe('Formatierer und Eingaben', () => {
  it('kautionDatum: ISO ohne Zeitzonen-Effekt, leer als Strich', () => {
    expect(kautionDatum('2027-03-01')).toBe('01.03.2027')
    expect(kautionDatum('2027-03-01T23:30:00Z')).toBe('01.03.2027')
    expect(kautionDatum(null)).toBe('—')
  })

  it('kautionEuro formatiert deutsch', () => {
    expect(kautionEuro('3000.00').replace(/\s/g, ' ')).toBe('3.000,00 €')
  })

  it('kautionBetragEingabe: deutsches Format, größer 0, sonst null', () => {
    expect(kautionBetragEingabe('1.428,50')).toBe('1428.50')
    expect(kautionBetragEingabe('1428.5')).toBe('1428.50')
    expect(kautionBetragEingabe('0')).toBeNull()
    expect(kautionBetragEingabe('')).toBeNull()
    expect(kautionBetragEingabe('abc')).toBeNull()
    expect(kautionBetragEingabe('-5')).toBeNull()
    expect(betragZuEingabe('1234.50')).toBe('1234,50')
  })

  it('bewegungsBetragText: Vorzeichen sichtbar', () => {
    expect(bewegungsBetragText('500.00')).toMatch(/^\+500,00/)
    expect(bewegungsBetragText('-800.00')).toMatch(/^−800,00/)
  })

  it('Geldkonten-Positivliste: 18xxx und Kasse 16000, nie 1650 oder 90000', () => {
    for (const nr of ['18000', '18100', '18911', '16000']) expect(istKautionsGeldkonto(nr)).toBe(true)
    for (const nr of ['1650', '90000', '14600', '41500', '180000', '1800']) expect(istKautionsGeldkonto(nr)).toBe(false)
  })

  it('vorbelegtesGeldkonto: Anlagekonto, sonst das einzige Konto, sonst leer', () => {
    const k = [{ id: 'a', kontonummer: '18000' }, { id: 'b', kontonummer: '18100' }]
    expect(vorbelegtesGeldkonto(k, '18100')).toBe('b')
    expect(vorbelegtesGeldkonto(k, null)).toBe('')
    expect(vorbelegtesGeldkonto([k[0]], null)).toBe('a')
    expect(vorbelegtesGeldkonto(k, '18999')).toBe('')
  })
})

describe('Fehlertexte', () => {
  const SCHALTER = 'Die Mietkaution ist noch nicht freigegeben (Schalter MIET_KAUTION_AKTIV ist ausgeschaltet; Einschalten erst nach Klärung).'
  const UST = 'Die Verrechnung ... Steuerberater-Abstimmung (SB2) ausstehend (Schalter MIET_KAUTION_VERRECHNUNG_UST_AKTIV ist ausgeschaltet).'

  it('erkennt Schalter aus, Steuerberater-Sperre und veraltete Vorschau', () => {
    expect(istSchalterAusFehler(SCHALTER)).toBe(true)
    expect(istSchalterAusFehler(UST)).toBe(false)
    expect(istUstSperreFehler(UST)).toBe(true)
    expect(istUstSperreFehler(SCHALTER)).toBe(false)
    expect(istVeralteteVorschau('Die Vorschau ist veraltet (Daten haben sich geändert)')).toBe(true)
    expect(istSchalterAusFehler(null)).toBe(false)
  })

  it('kautionFehlertext behält den Backend-Text und ergänzt nur bei 409', () => {
    expect(kautionFehlertext(SCHALTER, 409)).toContain(SCHALTER)
    expect(kautionFehlertext(SCHALTER, 409)).toMatch(/^Noch nicht freigegeben/)
    expect(kautionFehlertext(UST, 409)).toMatch(/SB2/)
    expect(kautionFehlertext('Die Vorschau ist veraltet.', 409)).toMatch(/erneut erstellen/)
    expect(kautionFehlertext('Der Betrag ist zu hoch.', 400)).toBe('Der Betrag ist zu hoch.')
    expect(kautionFehlertext(SCHALTER, 400)).toBe(SCHALTER)
  })
})

describe('Raten', () => {
  it('rateAnzeigen: Deckung nach Bestand, Rückstand nur für fällige Raten', () => {
    const raten = kautionDetail().raten
    const { zeilen, rueckstand } = rateAnzeigen(raten, '1000.00', '2027-02-15')
    expect(zeilen.map(z => z.status)).toEqual(['bezahlt', 'offen', 'offen'])
    // Rate 2 ist fällig und nicht gedeckt, Rate 3 liegt in der Zukunft
    expect(zeilen.map(z => z.rueckstaendig)).toEqual([false, true, false])
    expect(rueckstand).toBe(1000)
  })

  it('rateAnzeigen: Teildeckung und kein Rückstand bei vollem Bestand', () => {
    const raten = kautionDetail().raten
    expect(rateAnzeigen(raten, '1500.00', '2027-02-15').zeilen.map(z => z.status)).toEqual(['bezahlt', 'teilweise', 'offen'])
    expect(rateAnzeigen(raten, '2000.00', '2027-02-15').rueckstand).toBe(0)
    expect(rateAnzeigen([], '0', '2027-02-15')).toEqual({ zeilen: [], rueckstand: 0 })
  })

  it('ratenPayload: leere Zeilen entfallen, unvollständige ergeben einen Fehler', () => {
    const ok = ratenPayload([neueRateZeile('2027-01-01', '1.000,00'), neueRateZeile(), neueRateZeile('2027-02-01', '1000,5')])
    expect(ok.fehler).toEqual([])
    expect(ok.raten).toEqual([{ faellig_am: '2027-01-01', betrag: '1000.00' }, { faellig_am: '2027-02-01', betrag: '1000.50' }])
    const schlecht = ratenPayload([neueRateZeile('', '100'), neueRateZeile('2027-01-01', 'x')])
    expect(schlecht.raten).toEqual([])
    expect(schlecht.fehler).toHaveLength(2)
    expect(ratenSumme([neueRateZeile('2027-01-01', '100,25'), neueRateZeile('2027-02-01', '50')])).toBe(150.25)
  })
})

describe('Aktionen nach Phase und Bestand', () => {
  it('laufend, teilweise gezahlt: Eingang, Altbestand, Zinsen und Rückzahlung möglich, Verrechnung nicht', () => {
    const a = kautionAktionen(kautionDetail())
    expect(a.eingang.erlaubt).toBe(true)
    expect(a.eroeffnung.erlaubt).toBe(true)
    expect(a.zins.erlaubt).toBe(true)
    expect(a.rueckzahlung.erlaubt).toBe(true)
    expect(a.verrechnung.erlaubt).toBe(false)
    expect(a.verrechnung.grund).toMatch(/Abrechnungsphase/)
    expect(a.zurAbrechnung.erlaubt).toBe(true)
    expect(a.abschliessen.erlaubt).toBe(false)
  })

  it('Eröffnungsbestand nur einmal: aktiver Eröffnungsbestand sperrt die Aktion, ein stornierter nicht', () => {
    const aktiv = kautionDetail({ bewegungen: [kautionBewegung({ typ: 'eroeffnung' })] })
    expect(kautionAktionen(aktiv).eroeffnung.erlaubt).toBe(false)
    const storniert = kautionDetail({ bewegungen: [kautionBewegung({ typ: 'eroeffnung', storniert_am: '2027-02-01T10:00:00Z' })] })
    expect(kautionAktionen(storniert).eroeffnung.erlaubt).toBe(true)
  })

  it('vollständig gezahlt: kein Eingang/Altbestand mehr, Rückzahlung möglich', () => {
    const a = kautionAktionen(kautionDetail({ bestand: '3000.00', offen: '0.00', zahlstatus: 'vollstaendig' }))
    expect(a.eingang.erlaubt).toBe(false)
    expect(a.eroeffnung.erlaubt).toBe(false)
    expect(a.rueckzahlung.erlaubt).toBe(true)
  })

  it('Abrechnungsphase: Verrechnung möglich, kein Eingang, Abschluss nur bei Bestand 0', () => {
    const a = kautionAktionen(kautionDetail({ phase: 'abrechnung' }))
    expect(a.verrechnung.erlaubt).toBe(true)
    expect(a.eingang.erlaubt).toBe(false)
    expect(a.zurAbrechnung.erlaubt).toBe(false)
    expect(a.abschliessen.erlaubt).toBe(false)
    expect(a.abschliessen.grund).toMatch(/Bestand 0/)
    expect(a.zurueckLaufend.erlaubt).toBe(true)
    const leer = kautionAktionen(kautionDetail({ phase: 'abrechnung', bestand: '0.00', offen: '3000.00', zahlstatus: 'keine' }))
    expect(leer.abschliessen.erlaubt).toBe(true)
    expect(leer.verrechnung.erlaubt).toBe(false)
  })

  it('Rückkehr ins laufende Mietverhältnis nicht mit aktiver Verrechnung/Rückzahlung', () => {
    const k = kautionDetail({ phase: 'abrechnung', bewegungen: [kautionBewegung({ typ: 'verrechnung', betrag: '-100.00' })] })
    expect(kautionAktionen(k).zurueckLaufend.erlaubt).toBe(false)
  })

  it('abgeschlossen: keine Zinsen (eigener Hinweis), keine Rückzahlung, keine Phasenwechsel', () => {
    const a = kautionAktionen(kautionDetail({ phase: 'abgeschlossen', bestand: '0.00' }))
    expect(a.zins.erlaubt).toBe(false)
    expect(a.zins.grund).toBe(ZINS_ABGESCHLOSSEN_HINWEIS)
    expect(a.rueckzahlung.erlaubt).toBe(false)
    expect(a.zurAbrechnung.erlaubt).toBe(false)
    expect(a.abschliessen.erlaubt).toBe(false)
    expect(a.zurueckLaufend.erlaubt).toBe(false)
  })

  it('Zinsen nur bei Barkaution mit Anlagekonto', () => {
    expect(hatAnlagekonto({ anlage_bank_sachkonto_id: null, anlage_iban: ' ' })).toBe(false)
    expect(hatAnlagekonto({ anlage_bank_sachkonto_id: 'x', anlage_iban: '' })).toBe(true)
    const ohneKonto = kautionDetail({ anlage_bank_sachkonto_id: null, anlage_bank_sachkonto_nr: null, anlage_iban: '' })
    expect(kautionAktionen(ohneKonto).zins.erlaubt).toBe(false)
    expect(kautionAktionen(kautionDetail({ anlageart: 'buergschaft' })).zins.erlaubt).toBe(false)
  })

  it('Verrechnung bei steuerpflichtigem Vertrag: gesperrt mit SB2-Hinweis, solange der Schalter aus ist', () => {
    const k = kautionDetail({ phase: 'abrechnung' })
    const gesperrt = kautionAktionen(k, true)
    expect(gesperrt.verrechnung.erlaubt).toBe(false)
    expect(gesperrt.verrechnung.grund).toBe(UST_VERRECHNUNG_HINWEIS)
    expect(UST_VERRECHNUNG_HINWEIS).toMatch(/SB2/)
    expect(kautionAktionen({ ...k, verrechnung_ust_aktiv: true }, true).verrechnung.erlaubt).toBe(true)
    expect(kautionAktionen(k, false).verrechnung.erlaubt).toBe(true)
  })

  it('Stornierbarkeit: nicht der Storno-Eintrag, nicht Stornierte', () => {
    expect(bewegungStornierbar(kautionBewegung())).toBe(true)
    expect(bewegungStornierbar(kautionBewegung({ storniert_am: '2027-02-01T10:00:00Z' }))).toBe(false)
    expect(bewegungStornierbar(kautionBewegung({ typ: 'storno' }))).toBe(false)
    expect(bewegungAktiv(kautionBewegung({ typ: 'zins' }))).toBe(true)
  })

  it('Schalter-Hinweis nennt „noch nicht freigegeben“ und erlaubt Vorschau', () => {
    expect(SCHALTER_AUS_HINWEIS).toMatch(/noch nicht freigegeben/)
    expect(SCHALTER_AUS_HINWEIS).toMatch(/Vorschau/)
  })
})

describe('E-Banking: Art, Pflichtangaben, Body', () => {
  it('Arten nach Richtung des Umsatzes', () => {
    expect(ebankingArten('-2212.34')).toEqual(['rueckzahlung'])
    expect(ebankingArten('1000')).toEqual(['eingang', 'split', 'zins', 'zins_verteilung'])
    expect(artBrauchtVertrag('zins_verteilung')).toBe(false)
    expect(artBrauchtVertrag('split')).toBe(true)
  })

  it('ebankingFehlend: Vertrag Pflicht, Split-Anteil, Zinszeitraum', () => {
    const basis = { art: 'eingang' as const, mietvertragId: '', kautionBetrag: '', zinsVon: '', zinsBis: '' }
    expect(ebankingFehlend(basis)).toHaveLength(1)
    expect(ebankingFehlend({ ...basis, mietvertragId: 'mv1' })).toEqual([])
    expect(ebankingFehlend({ ...basis, art: 'split', mietvertragId: 'mv1' })).toHaveLength(1)
    expect(ebankingFehlend({ ...basis, art: 'split', mietvertragId: 'mv1', kautionBetrag: '500' })).toEqual([])
    expect(ebankingFehlend({ ...basis, art: 'zins_verteilung' })).toHaveLength(1)
    expect(ebankingFehlend({ ...basis, art: 'zins_verteilung', zinsVon: '2027-12-31', zinsBis: '2027-01-01' })[0]).toMatch(/ungültig/)
    expect(ebankingFehlend({ ...basis, art: 'zins_verteilung', zinsVon: '2027-01-01', zinsBis: '2027-12-31' })).toEqual([])
  })

  const eingabe = {
    mietvertragId: 'mv1', kautionBetrag: '500,00', kapestInfo: ' KapESt einbehalten ', zinsVon: '2027-01-01', zinsBis: '2027-12-31',
    kautionIds: ['k2', 'k1'], vorschauHash: 'h', bestaetigt: false,
  }

  it('Body je Art: nur die Felder der Art, Hash immer dabei', () => {
    expect(baueEBankingKautionBody({ ...eingabe, art: 'eingang' })).toEqual({
      buchungs_typ: 'mietkaution', art: 'eingang', mietvertrag_id: 'mv1', vorschau_hash: 'h',
    })
    expect(baueEBankingKautionBody({ ...eingabe, art: 'rueckzahlung' })).toEqual({
      buchungs_typ: 'mietkaution', art: 'rueckzahlung', mietvertrag_id: 'mv1', vorschau_hash: 'h',
    })
    expect(baueEBankingKautionBody({ ...eingabe, art: 'split' })).toMatchObject({ art: 'split', kaution_betrag: '500.00', mietvertrag_id: 'mv1' })
    expect(baueEBankingKautionBody({ ...eingabe, art: 'zins' })).toMatchObject({ art: 'zins', kapest_info: 'KapESt einbehalten' })
  })

  it('Sammelzins-Verteilung: kein Vertrag, Zeitraum, sortierte Kautionen, Bestätigung', () => {
    const b = baueEBankingKautionBody({ ...eingabe, art: 'zins_verteilung', bestaetigt: true })
    expect(b).toEqual({
      buchungs_typ: 'mietkaution', art: 'zins_verteilung', vorschau_hash: 'h', kapest_info: 'KapESt einbehalten',
      zinszeitraum_von: '2027-01-01', zinszeitraum_bis: '2027-12-31', kaution_ids: ['k1', 'k2'], bestaetigt: true,
    })
    expect(baueEBankingKautionBody({ ...eingabe, art: 'zins_verteilung', kautionIds: [] })).not.toHaveProperty('kaution_ids')
  })
})
