import { describe, it, expect } from 'vitest'
import {
  HINWEIS_AKTION, HINWEIS_GRUPPE, aktiveVersion, baueExterneVerteilung, bkAktionen, bkBetragEingabe, bkDatum, bkFehler, bkFehlerText,
  ergebnisText, fristAmpel, gruppiereHinweise, gruppiereListe, kette, kostenAnzeige, nurHindernisse, nurInfos, nurWarnungen, offeneVersion,
  schrittStatus, standardWirtschaftsjahr, startSchritt, stornoFreigabe, ustSatzText, verbuchenFreigabe, vzAnzeige, zeitraumAusMonaten,
  zeitraumText, wirtschaftsjahrEnde, baueAltsystemVz, baueKostenposition, betragFeld, externeVerteilungSumme, gespeicherteExterneVerteilung,
  hatAbweichung, istExternePosition, positionAbweichung, positionBruttoAnzeige, ueberlappendeAbrechnung, vermieterGruende,
  STORNO_SPERRE_TEXT, abrechnungsdatumGrenzen, abrechnungsdatumHinweis, buchungBetraege, plusTage, steuerText, stornoKettenText,
} from './bkMieter'
import { abrechnung, detail, hinweis, mieter, schalter, verbuchungsvorschau } from './bkMieter.testdaten'
import type { BKStatus } from '../../../api/mietBkAbrechnung'

const norm = (s: string) => s.replace(/ /g, ' ')

describe('fristAmpel', () => {
  const a = (frist_bis: string, status: BKStatus = 'berechnet') => ({ status, frist_bis, versendet_am: null })
  const heute = '2027-06-01'
  it('Grenzen: 61 grün, 60 gelb, 15 gelb, 14 orange, 0 „endet heute“, -1 rot', () => {
    expect(fristAmpel(a('2027-08-01'), heute).stufe).toBe('gruen')   // 61 Tage
    expect(fristAmpel(a('2027-07-31'), heute).stufe).toBe('gelb')    // 60
    expect(fristAmpel(a('2027-06-16'), heute).stufe).toBe('gelb')    // 15
    expect(fristAmpel(a('2027-06-15'), heute)).toEqual({ stufe: 'orange', text: 'Frist endet am 15.06.2027 (noch 14 Tage)' })
    expect(fristAmpel(a('2027-06-01'), heute)).toEqual({ stufe: 'orange', text: 'Frist endet heute' })
    expect(fristAmpel(a('2027-05-31'), heute)).toEqual({ stufe: 'rot', text: 'Frist abgelaufen am 31.05.2027' })
  })
  it('versendet = erledigt, storniert/ersetzt = keine', () => {
    expect(fristAmpel({ status: 'versendet', frist_bis: '2020-01-01', versendet_am: '2027-02-03T09:00:00Z' }, heute))
      .toEqual({ stufe: 'erledigt', text: 'versendet am 03.02.2027' })
    expect(fristAmpel(a('2020-01-01', 'storniert'), heute).stufe).toBe('keine')
    expect(fristAmpel(a('2020-01-01', 'ersetzt'), heute).stufe).toBe('keine')
  })
  it('rechnet über das Datum und ist über die Sommerzeit-Umstellung stabil', () => {
    expect(fristAmpel(a('2027-04-01'), '2027-03-25').text).toBe('Frist endet am 01.04.2027 (noch 7 Tage)')
    expect(fristAmpel(a('2027-11-01'), '2027-10-25').text).toBe('Frist endet am 01.11.2027 (noch 7 Tage)')
    expect(fristAmpel(a('2027-06-02'), heute).text).toBe('Frist endet am 02.06.2027 (noch 1 Tag)')
  })
})

describe('bkAktionen', () => {
  const al = (status: BKStatus, ersetzt_durch: string | null = null) => bkAktionen({ status, ersetzt_durch })
  it('entwurf: bearbeiten, berechnen, löschen; sonst nichts', () => {
    const a = al('entwurf')
    expect(a.kostenBearbeiten.erlaubt && a.berechnen.erlaubt && a.loeschen.erlaubt).toBe(true)
    expect(a.pruefen.erlaubt || a.pruefungZuruecknehmen.erlaubt || a.zuruecksetzen.erlaubt || a.korrektur.erlaubt || a.stornieren.erlaubt).toBe(false)
  })
  it('berechnet: prüfen und zurücksetzen, nicht löschen', () => {
    const a = al('berechnet')
    expect(a.pruefen.erlaubt).toBe(true)
    expect(a.zuruecksetzen.erlaubt).toBe(true)
    expect(a.kostenBearbeiten.erlaubt).toBe(true)
    expect(a.loeschen.erlaubt).toBe(false)
  })
  it('geprüft: Bearbeiten gesperrt mit Grund, Prüfung zurücknehmen erlaubt', () => {
    const a = al('geprueft')
    expect(a.kostenBearbeiten).toEqual({ erlaubt: false, grund: 'Zuerst die Prüfung zurücknehmen.' })
    expect(a.berechnen.erlaubt).toBe(false)
    expect(a.pruefungZuruecknehmen.erlaubt).toBe(true)
    expect(a.zuruecksetzen.erlaubt).toBe(true)
  })
  it('verbucht/versendet: Korrektur und Storno; mit Folgeversion gesperrt mit Gründen', () => {
    for (const s of ['verbucht', 'versendet'] as const) {
      const a = al(s)
      expect(a.korrektur.erlaubt && a.stornieren.erlaubt).toBe(true)
      expect(a.kostenBearbeiten.grund).toBe(`Die Abrechnung ist ${s}; Änderungen nur über eine Korrekturversion.`)
    }
    const b = al('verbucht', 'ab2')
    expect(b.korrektur).toEqual({ erlaubt: false, grund: 'Es gibt bereits eine Folgeversion.' })
    expect(b.stornieren).toEqual({ erlaubt: false, grund: 'Erst den offenen Korrekturentwurf löschen.' })
  })
  it('storniert/ersetzt: nichts erlaubt, fester Grund', () => {
    for (const s of ['storniert', 'ersetzt'] as const) {
      const a = al(s)
      for (const k of Object.keys(a) as Array<keyof typeof a>) expect(a[k].erlaubt).toBe(false)
      expect(a.kostenBearbeiten.grund).toContain('Korrekturversion')
    }
  })
})

describe('verbuchenFreigabe', () => {
  const opt = { istSuperuser: false, ausnahmeText: '', bestaetigt: true }
  it('alles ok', () => {
    expect(verbuchenFreigabe(verbuchungsvorschau(), opt)).toMatchObject({ erlaubt: true, ausnahmeNoetig: false, ausnahmeMoeglich: false })
  })
  it('falscher Status und veraltet', () => {
    expect(verbuchenFreigabe(verbuchungsvorschau({ status: 'berechnet' }), opt).grund).toBe('Nur eine geprüfte Abrechnung kann verbucht werden.')
    expect(verbuchenFreigabe(verbuchungsvorschau({ veraltet: true }), opt).grund).toContain('veraltet')
  })
  it('Schalter nicht frei: Grund des Backends wird durchgereicht, auch die folgestellen_fertig-Meldung', () => {
    const g = 'Verbuchen ist technisch gesperrt (Folgestellen 6c-4).'
    const r = verbuchenFreigabe(verbuchungsvorschau({ schalter: schalter({ frei: false, folgestellen_fertig: false, grund: g }) }), opt)
    expect(r).toMatchObject({ erlaubt: false, grund: g })
    expect(verbuchenFreigabe(verbuchungsvorschau({ schalter: schalter({ frei: false, aktiv: false, grund: 'Schalter aus.' }) }), opt).grund).toBe('Schalter aus.')
  })
  it('fremdes Hindernis blockiert; Warnungen und Infos in der Liste blockieren nicht', () => {
    const r = verbuchenFreigabe(verbuchungsvorschau({ hindernisse: [hinweis('personenzahl_fehlt'), hinweis('frist_knapp', 'warnung')] }), opt)
    expect(r).toMatchObject({ erlaubt: false, grund: '1 Hindernis verhindert das Verbuchen.', ausnahmeNoetig: false })
    expect(verbuchenFreigabe(verbuchungsvorschau({ hindernisse: [hinweis('frist_knapp', 'warnung'), hinweis('x', 'info')] }), opt).erlaubt).toBe(true)
    expect(verbuchenFreigabe(verbuchungsvorschau({ hindernisse: [hinweis('a'), hinweis('b')] }), opt).grund).toBe('2 Hindernisse verhindern das Verbuchen.')
  })
  it('nur frist_abgelaufen: Nicht-Superuser gesperrt', () => {
    const vv = verbuchungsvorschau({ hindernisse: [hinweis('frist_abgelaufen')] })
    expect(verbuchenFreigabe(vv, opt)).toMatchObject({
      erlaubt: false, ausnahmeNoetig: true, ausnahmeMoeglich: false,
      grund: 'Abrechnungsfrist abgelaufen; eine Ausnahme darf nur ein Administrator erteilen.',
    })
  })
  it('nur frist_abgelaufen: Superuser mit 9 Zeichen gesperrt, mit 10 frei', () => {
    const vv = verbuchungsvorschau({ hindernisse: [hinweis('frist_abgelaufen')] })
    const su = { istSuperuser: true, bestaetigt: true }
    expect(verbuchenFreigabe(vv, { ...su, ausnahmeText: '123456789' })).toMatchObject({ erlaubt: false, ausnahmeMoeglich: true })
    expect(verbuchenFreigabe(vv, { ...su, ausnahmeText: '  123456789  ' }).grund).toContain('mindestens 10 Zeichen')
    expect(verbuchenFreigabe(vv, { ...su, ausnahmeText: '1234567890' }).erlaubt).toBe(true)
  })
  it('frist_abgelaufen zusammen mit fremdem Hindernis ist keine Ausnahme', () => {
    const vv = verbuchungsvorschau({ hindernisse: [hinweis('frist_abgelaufen'), hinweis('personenzahl_fehlt')] })
    expect(verbuchenFreigabe(vv, { istSuperuser: true, ausnahmeText: 'Begründung lang genug', bestaetigt: true }))
      .toMatchObject({ erlaubt: false, ausnahmeNoetig: false })
  })
  it('ohne Bestätigung gesperrt', () => {
    expect(verbuchenFreigabe(verbuchungsvorschau(), { ...opt, bestaetigt: false }).grund).toBe('Bitte bestätigen, dass die Buchungszeilen geprüft wurden.')
  })
})

describe('stornoFreigabe', () => {
  const a = { status: 'verbucht' as BKStatus, ersetzt_durch: null }
  it('Schalterstand fehlt, Schalter aus, Folgestellen nicht fertig', () => {
    expect(stornoFreigabe(a, undefined)).toEqual({ erlaubt: false, grund: 'Schalterstand wird geladen…' })
    expect(stornoFreigabe(a, schalter({ aktiv: false, frei: false, grund: 'aus' })).grund).toBe('aus')
    expect(stornoFreigabe(a, schalter({ folgestellen_fertig: false, frei: false, grund: null })).grund).toBe('Stornieren ist auf diesem System gesperrt.')
  })
  it('offener Nachfolger und ok', () => {
    expect(stornoFreigabe({ ...a, ersetzt_durch: 'ab2' }, schalter()).grund).toBe('Erst den offenen Korrekturentwurf löschen.')
    expect(stornoFreigabe(a, schalter()).erlaubt).toBe(true)
  })
})

describe('Hinweise', () => {
  it('nurHindernisse filtert nach schwere, auch wenn alles in hindernisse steht', () => {
    const l = [hinweis('a', 'hindernis'), hinweis('b', 'warnung'), hinweis('c', 'info'), hinweis('d', 'hindernis')]
    expect(nurHindernisse(l).map(h => h.code)).toEqual(['a', 'd'])
    expect(nurWarnungen(l).map(h => h.code)).toEqual(['b'])
    expect(nurInfos(l).map(h => h.code)).toEqual(['c'])
    expect(nurHindernisse(null)).toEqual([])
  })
  it('gruppiereHinweise: Zuordnung je Code, unbekannte Codes nach sonstige', () => {
    const g = gruppiereHinweise([
      hinweis('konto_ohne_zuordnung'), hinweis('personenzahl_fehlt'), hinweis('kosten_veraltet'), hinweis('frist_abgelaufen'),
      hinweis('gibt_es_nicht'),
    ])
    expect(g.stammdaten.map(h => h.code)).toEqual(['konto_ohne_zuordnung'])
    expect(g.vertraege.map(h => h.code)).toEqual(['personenzahl_fehlt'])
    expect(g.kosten.map(h => h.code)).toEqual(['kosten_veraltet'])
    expect(g.verbuchung.map(h => h.code)).toEqual(['frist_abgelaufen'])
    expect(g.sonstige.map(h => h.code)).toEqual(['gibt_es_nicht'])
    expect(g.verteilung).toEqual([])
  })
  it('jeder Aktionscode hat auch eine Gruppe', () => {
    for (const code of Object.keys(HINWEIS_AKTION)) expect(HINWEIS_GRUPPE[code]).toBeDefined()
  })
})

describe('Formatierer', () => {
  it('ergebnisText für Nachzahlung, Erstattung und ausgeglichen (Rechnung mit ergebnis_brutto)', () => {
    expect(norm(ergebnisText(mieter({ ergebnis_brutto: '238.00' })))).toBe('Nachzahlung 238,00 €')
    expect(norm(ergebnisText(mieter({ ergebnis_brutto: '-178.50' })))).toBe('Erstattung 178,50 €')
    expect(ergebnisText(mieter({ ergebnis_brutto: '0.00' }))).toBe('ausgeglichen')
  })
  it('ustSatzText, bkDatum, zeitraumText', () => {
    expect(ustSatzText('19.00')).toBe('19 %')
    expect(ustSatzText('7.00')).toBe('7 %')
    expect(bkDatum('2027-03-05T10:00:00Z')).toBe('05.03.2027')
    expect(bkDatum(null)).toBe('—')
    expect(zeitraumText('2026-01-01', '2026-12-31')).toBe('01.01.2026 – 31.12.2026')
  })
  it('bkBetragEingabe: deutsch, 0 nur mit Option, ungültig = null', () => {
    expect(bkBetragEingabe('1.234,50')).toBe('1234.50')
    expect(bkBetragEingabe('12,5')).toBe('12.50')
    expect(bkBetragEingabe('1234.5')).toBe('1234.50')
    expect(bkBetragEingabe('0')).toBeNull()
    expect(bkBetragEingabe('0', { nullErlaubt: true })).toBe('0.00')
    expect(bkBetragEingabe('0,00', { nullErlaubt: true })).toBe('0.00')
    expect(bkBetragEingabe('-5', { nullErlaubt: true })).toBeNull()
    expect(bkBetragEingabe('abc')).toBeNull()
    expect(bkBetragEingabe('')).toBeNull()
    expect(bkBetragEingabe('1,234')).toBeNull()
  })
})

describe('steuerfrei (N71)', () => {
  it('kostenAnzeige bei steuerfrei nutzt brutto und liefert keine USt', () => {
    const r = kostenAnzeige(mieter({ umsatzsteuer_option: false, kosten_netto: '1190.00', kosten_ust: '0.00', kosten_brutto: '1190.00' }))
    expect(r).toEqual({ steuerpflichtig: false, betrag: '1190.00' })
    expect(Object.keys(r)).not.toContain('ust')
  })
  it('kostenAnzeige bei steuerpflichtig liefert netto/USt/brutto', () => {
    const r = kostenAnzeige(mieter({ umsatzsteuer_option: true, kosten_netto: '1000.00', kosten_ust: '190.00', kosten_brutto: '1190.00' }))
    expect(r).toEqual({ steuerpflichtig: true, netto: '1000.00', ust: '190.00', brutto: '1190.00' })
  })
  it('vzAnzeige: steuerfrei summiert netto + USt zu einem Betrag', () => {
    expect(vzAnzeige(mieter({ umsatzsteuer_option: false, vz_soll_netto: '952.00', vz_soll_ust: '0.10' }))).toEqual({ steuerpflichtig: false, betrag: '952.10' })
    expect(vzAnzeige(mieter({ umsatzsteuer_option: true, vz_soll_netto: '800.00', vz_soll_ust: '152.00' })))
      .toEqual({ steuerpflichtig: true, netto: '800.00', ust: '152.00', brutto: '952.00' })
  })
})

describe('Zeitraum und Wirtschaftsjahr', () => {
  it('zeitraumAusMonaten: Monatsletzter inkl. Februar und Schaltjahr', () => {
    expect(zeitraumAusMonaten('2027-01', '2027-02')).toEqual({ zeitraum_von: '2027-01-01', zeitraum_bis: '2027-02-28' })
    expect(zeitraumAusMonaten('2028-02', '2028-02')).toEqual({ zeitraum_von: '2028-02-01', zeitraum_bis: '2028-02-29' })
    expect(zeitraumAusMonaten('2026-01', '2026-12')).toEqual({ zeitraum_von: '2026-01-01', zeitraum_bis: '2026-12-31' })
    expect(zeitraumAusMonaten('2026-07', '2027-06')).toEqual({ zeitraum_von: '2026-07-01', zeitraum_bis: '2027-06-30' })
  })
  it('zeitraumAusMonaten: 13 Monate und Ende vor Beginn ergeben Fehlertext', () => {
    expect(zeitraumAusMonaten('2026-01', '2027-01')).toBe('Der Abrechnungszeitraum darf höchstens 12 Monate umfassen.')
    expect(zeitraumAusMonaten('2026-05', '2026-04')).toBe('Das Ende des Zeitraums liegt vor dem Beginn.')
    expect(typeof zeitraumAusMonaten('', '2026-04')).toBe('string')
  })
  it('standardWirtschaftsjahr: neuestes mit Ende vor heute, sonst neuestes', () => {
    const wjs = [{ id: 'a', jahr: 2025, beginn_monat: 1 }, { id: 'b', jahr: 2026, beginn_monat: 1 }, { id: 'c', jahr: 2027, beginn_monat: 1 }]
    expect(standardWirtschaftsjahr(wjs, '2027-06-01')?.id).toBe('b')
    expect(standardWirtschaftsjahr(wjs, '2025-06-01')?.id).toBe('c')
    expect(standardWirtschaftsjahr([], '2027-06-01')).toBeNull()
    expect(wirtschaftsjahrEnde({ jahr: 2026, beginn_monat: 1 })).toBe('2026-12-31')
    expect(wirtschaftsjahrEnde({ jahr: 2026, beginn_monat: 7 })).toBe('2027-06-30')
  })
})

describe('Kette und Liste', () => {
  const v1 = abrechnung({ id: 'v1', version: 1, status: 'ersetzt', ersetzt_durch: 'v2' })
  const v2 = abrechnung({ id: 'v2', version: 2, status: 'verbucht', ersetzt: 'v1' })
  const anderes = abrechnung({ id: 'x1', zeitraum_von: '2025-01-01', zeitraum_bis: '2025-12-31', status: 'versendet' })
  const fremd = abrechnung({ id: 'f1', objekt: 'o2' })
  it('kette: gleiches Objekt und gleicher Beginn, nach Version aufsteigend', () => {
    expect(kette([v2, anderes, fremd, v1], 'v2').map(a => a.id)).toEqual(['v1', 'v2'])
    expect(kette([v1], 'gibtsnicht')).toEqual([])
  })
  it('aktiveVersion und offeneVersion', () => {
    const k = kette([v1, v2], 'v1')
    expect(aktiveVersion(k)?.id).toBe('v2')
    expect(offeneVersion(k)).toBeNull()
    const v3 = abrechnung({ id: 'v3', version: 3, status: 'entwurf', ersetzt: 'v2' })
    expect(offeneVersion([v1, v2, v3])?.id).toBe('v3')
  })
  it('gruppiereListe: absteigend, maßgeblich = offene, sonst aktive, sonst neueste', () => {
    const g = gruppiereListe([v1, anderes, v2])
    expect(g.map(x => x.zeitraum_von)).toEqual(['2026-01-01', '2025-01-01'])
    expect(g[0].massgeblich.id).toBe('v2')
    expect(g[0].vorversionen.map(a => a.id)).toEqual(['v1'])
    const offen = abrechnung({ id: 'v3', version: 3, status: 'entwurf' })
    expect(gruppiereListe([v1, v2, offen])[0].massgeblich.id).toBe('v3')
    const nurAlt = gruppiereListe([v1, abrechnung({ id: 'v9', version: 2, status: 'storniert' })])
    expect(nurAlt[0].massgeblich.id).toBe('v9')
  })
})

describe('baueExterneVerteilung', () => {
  it('leere Zeilen entfallen; Beträge deutsch; 0 erlaubt', () => {
    const r = baueExterneVerteilung([
      { mietvertrag: 'a', netto: '100,00', brutto: '119,00' },
      { mietvertrag: 'b', netto: '', brutto: '' },
      { mietvertrag: 'c', netto: '0', brutto: '0' },
    ])
    expect(r.verteilung).toEqual({ a: { betrag_netto: '100.00', betrag_brutto: '119.00' }, c: { betrag_netto: '0.00', betrag_brutto: '0.00' } })
    expect(r.fehler).toEqual([])
    expect(r.hinweis).toBeNull()
  })
  it('Brutto unter Netto und ungültige Beträge sind Fehler', () => {
    const r = baueExterneVerteilung([
      { mietvertrag: 'a', netto: '100', brutto: '90' }, { mietvertrag: 'b', netto: 'x', brutto: '1' },
    ])
    expect(r.fehler).toHaveLength(2)
    expect(r.verteilung).toEqual({})
  })
  it('Summe über Positionsbetrag gibt nur einen Hinweis', () => {
    const r = baueExterneVerteilung([{ mietvertrag: 'a', netto: '100', brutto: '119' }], '100.00')
    expect(r.hinweis).toContain('übersteigt')
    expect(r.fehler).toEqual([])
  })
})

describe('bkFehler und bkFehlerText', () => {
  const axiosFehler = (status: number, data: unknown) => ({ response: { status, data } })
  it('liest error, code und hindernisse', () => {
    const f = bkFehler(axiosFehler(409, { error: 'Die Kosten sind veraltet.', code: 'kosten_veraltet', hindernisse: [hinweis('x')] }))
    expect(f).toMatchObject({ text: 'Die Kosten sind veraltet.', status: 409, code: 'kosten_veraltet' })
    expect(f.hindernisse).toHaveLength(1)
    expect(bkFehlerText(f)).toBe('Die Kosten sind veraltet.\nBitte zuerst die Kosten neu ermitteln.')
  })
  it('DRF-Feld-Dict: apiFehler greift, kein code', () => {
    const f = bkFehler(axiosFehler(400, { wirtschaftsjahr: ['Pflichtfeld.'] }))
    expect(f.text).toBe('wirtschaftsjahr: Pflichtfeld.')
    expect(f.code).toBeUndefined()
    expect(f.hindernisse).toEqual([])
  })
  it('Codes: veraltet, schalter_aus, status, offener_nachfolger, 403', () => {
    expect(bkFehlerText(bkFehler(axiosFehler(409, { error: 'Alt.', code: 'veraltet' })))).toContain('Bitte neu berechnen.')
    expect(bkFehlerText(bkFehler(axiosFehler(409, { error: 'Aus.', code: 'schalter_aus' })))).toBe('Gesperrt: Aus.')
    expect(bkFehlerText(bkFehler(axiosFehler(409, { error: 'Aus.', code: 'ust_schalter_aus' })))).toBe('Gesperrt: Aus.')
    expect(bkFehlerText(bkFehler(axiosFehler(409, { error: 'X.', code: 'status' })))).toContain('die Seite wurde neu geladen')
    expect(bkFehlerText(bkFehler(axiosFehler(409, { error: 'X.', code: 'offener_nachfolger' })))).toContain('Erst den Korrekturentwurf löschen.')
    expect(bkFehlerText(bkFehler(axiosFehler(403, { detail: 'Verboten.' })))).toBe('Verboten.\nNur ein Administrator darf diese Ausnahme erteilen.')
  })
  it('Netzwerkfehler ohne Antwort', () => {
    expect(bkFehler(new Error('Network Error'))).toMatchObject({ text: 'Network Error', hindernisse: [] })
  })
})

describe('startSchritt und schrittStatus', () => {
  const pos = { id: 'p1' } as never
  it('Start-Schritt je Status', () => {
    expect(startSchritt(detail({ status: 'entwurf' }))).toBe('kosten')
    expect(startSchritt(detail({ status: 'entwurf', kostenpositionen: [pos] }))).toBe('vorschau')
    expect(startSchritt(detail({ status: 'berechnet' }))).toBe('pruefen')
    expect(startSchritt(detail({ status: 'geprueft' }))).toBe('verbuchen')
    expect(startSchritt(detail({ status: 'verbucht' }))).toBe('versand')
    expect(startSchritt(detail({ status: 'versendet' }))).toBe('versand')
    expect(startSchritt(detail({ status: 'storniert' }))).toBe('vorschau')
    expect(startSchritt(detail({ status: 'ersetzt' }))).toBe('vorschau')
  })
  it('schrittStatus: Hindernisse, extern offen, gesperrt bei festem Status', () => {
    const z = schrittStatus(detail({
      kostenpositionen: [{ id: 'p1', schluessel: 'extern', herkunft: {} } as never],
      hindernisse: [hinweis('kosten_veraltet'), hinweis('personenzahl_fehlt'), hinweis('frist_knapp', 'warnung')],
      berechenbar: false,
    }))
    expect(z).toMatchObject({ kosten: 'hindernis', extern: 'offen', nutzer: 'hindernis', vorschau: 'offen', pruefen: 'offen' })
    const ok = schrittStatus(detail({
      kostenpositionen: [{ id: 'p1', schluessel: 'extern', herkunft: { externe_verteilung: {} } } as never], berechenbar: true, status: 'berechnet',
    }))
    expect(ok).toMatchObject({ kosten: 'ok', extern: 'ok', vorschau: 'ok' })
    expect(schrittStatus(detail({ status: 'verbucht' }))).toMatchObject({ kosten: 'gesperrt', pruefen: 'gesperrt', verbuchen: 'ok', versand: 'offen' })
  })
})


describe('Stufe 6e-2: Liste und Dialoge (rein)', () => {
  it('ueberlappendeAbrechnung: überlappender Zeitraum, storniert/ersetzt zählen nicht', () => {
    const l = [
      abrechnung({ id: 'a1', status: 'storniert' }),
      abrechnung({ id: 'a2', status: 'ersetzt', version: 1 }),
      abrechnung({ id: 'a3', status: 'berechnet', version: 2 }),
      abrechnung({ id: 'a4', zeitraum_von: '2025-01-01', zeitraum_bis: '2025-12-31' }),
    ]
    expect(ueberlappendeAbrechnung(l, '2026-06-01', '2026-06-30')?.id).toBe('a3')
    expect(ueberlappendeAbrechnung(l, '2025-12-31', '2026-01-01')?.id).toBe('a3')
    expect(ueberlappendeAbrechnung(l, '2027-01-01', '2027-12-31')).toBeNull()
  })

  it('vermieterGruende: Text, Objekt (Grund -> Beträge), Liste und unbekannte Schlüssel', () => {
    expect(vermieterGruende('leerstand')).toEqual(['Leerstand'])
    expect(norm(vermieterGruende({ leerstand: { netto: '10.00', brutto: '11.90' } })[0])).toBe('Leerstand: 11,90 €')
    expect(vermieterGruende({ etwas_neues: {} })).toEqual(['etwas_neues'])
    expect(vermieterGruende(['leerstand', 'extern_rest'])).toEqual(['Leerstand', 'Rest der Messdienst-Verteilung'])
    expect(vermieterGruende(null)).toEqual([])
  })

  it('positionAbweichung: nur bei Quelle „buchungen“; hatAbweichung ignoriert 0,00', () => {
    const p = { quelle: 'buchungen', herkunft: { summe_gebucht: '90.00', abweichung: { betrag: '10.00', gruende: ['vorsteuer_voll'] } } } as never
    expect(positionAbweichung(p)).toEqual({ gebucht: '90.00', abweichung: '10.00' })
    expect(positionAbweichung({ quelle: 'manuell', herkunft: { summe_gebucht: '1.00' } } as never)).toEqual({ gebucht: null, abweichung: null })
    expect(hatAbweichung('10.00')).toBe(true)
    expect(hatAbweichung('0.00')).toBe(false)
    expect(hatAbweichung(null)).toBe(false)
  })

  it('externe Verteilung: Lesen, Summe und Rest, Position mit Messdienst-Schlüssel', () => {
    const p = { herkunft: { externe_verteilung: { je_vertrag: { mv1: { betrag_netto: '10.00', betrag_brutto: '11.90' } }, begruendung: 'Abrechnung Techem' } } } as never
    expect(gespeicherteExterneVerteilung(p)).toEqual({ jeVertrag: { mv1: { betrag_netto: '10.00', betrag_brutto: '11.90' } }, begruendung: 'Abrechnung Techem' })
    expect(gespeicherteExterneVerteilung({ herkunft: {} } as never)).toBeNull()
    expect(gespeicherteExterneVerteilung({ herkunft: null } as never)).toBeNull()
    expect(externeVerteilungSumme([{ mietvertrag: 'a', netto: '', brutto: '40,00' }, { mietvertrag: 'b', netto: '', brutto: 'x' }], '100.00'))
      .toEqual({ summe: 40, rest: 60 })
    expect(istExternePosition({ schluessel: 'verbrauch' })).toBe(true)
    expect(istExternePosition({ schluessel: 'flaeche' })).toBe(false)
  })

  it('baueKostenposition: Pflichtangaben, Konto 50000 bis 55999, Begründung ab 10 Zeichen', () => {
    const ok = { kostenart: 'ka1', quelle: 'manuell', konto: '', bezeichnung: ' Hausmeister ', netto: '1.000,50', ust: '', schluessel: 'flaeche', begruendung: 'Rechnung liegt vor.' } as const
    expect(baueKostenposition(ok)).toEqual({
      payload: {
        kostenart: 'ka1', kontonummer: undefined, bezeichnung: 'Hausmeister', betrag_netto: '1000.50', ust_beleg: '0.00', schluessel: 'flaeche',
        begruendung: 'Rechnung liegt vor.', quelle: 'manuell',
      },
    })
    const f = baueKostenposition({ ...ok, kostenart: '', konto: '49999', netto: '0', ust: 'x', begruendung: 'kurz' })
    expect('fehler' in f && Object.keys(f.fehler).sort()).toEqual(['begruendung', 'betrag_netto', 'kontonummer', 'kostenart', 'ust_beleg'])
    expect('payload' in baueKostenposition({ ...ok, konto: '50100', ust: '190,00' })).toBe(true)
    expect(positionBruttoAnzeige('1000,00', '190,00')).toBe('1190.00')
    expect(positionBruttoAnzeige('', '')).toBeNull()
  })

  it('baueAltsystemVz: steuerfrei ohne USt, 0/0 ohne Begründung erlaubt, sonst Begründung ab 10 Zeichen', () => {
    expect(baueAltsystemVz({ netto: '120,00', ust: '22,80', begruendung: 'Altsystem Januar bis März', steuerpflichtig: true }))
      .toEqual({ netto: '120.00', ust: '22.80', begruendung: 'Altsystem Januar bis März' })
    expect(baueAltsystemVz({ netto: '120,00', ust: '22,80', begruendung: 'Altsystem Januar bis März', steuerpflichtig: false }))
      .toEqual({ netto: '120.00', ust: '0.00', begruendung: 'Altsystem Januar bis März' })
    expect(baueAltsystemVz({ netto: '', ust: '', begruendung: '', steuerpflichtig: true })).toEqual({ netto: '0.00', ust: '0.00', begruendung: '' })
    expect(baueAltsystemVz({ netto: '5', ust: '', begruendung: 'zu kurz', steuerpflichtig: true })).toHaveProperty('fehler')
    expect(baueAltsystemVz({ netto: 'abc', ust: '', begruendung: '', steuerpflichtig: true })).toHaveProperty('fehler')
  })

  it('betragFeld: 0 -> leer, sonst deutsches Format ohne Tausenderpunkt', () => {
    expect(betragFeld('0.00')).toBe('')
    expect(betragFeld('1234.5')).toBe('1234,50')
    expect(betragFeld(null)).toBe('')
  })
})

describe('Stufe 6e-3: Abrechnungsdatum, Steuertexte, Storno', () => {
  it('plusTage rechnet rein über das Datum (Monats-/Jahreswechsel, Schaltjahr)', () => {
    expect(plusTage('2026-12-31', 1)).toBe('2027-01-01')
    expect(plusTage('2028-02-28', 1)).toBe('2028-02-29')
    expect(plusTage('2027-02-28', 1)).toBe('2027-03-01')
    expect(plusTage('2027-03-01', -1)).toBe('2027-02-28')
  })

  it('abrechnungsdatumGrenzen: frühestens Zeitraumende + 1, spätestens heute; Hinweis außerhalb', () => {
    const g = abrechnungsdatumGrenzen('2026-12-31', '2027-03-15')
    expect(g).toEqual({ min: '2027-01-01', max: '2027-03-15' })
    expect(abrechnungsdatumHinweis('2027-03-15', g)).toBeNull()
    expect(abrechnungsdatumHinweis('2027-01-01', g)).toBeNull()
    expect(abrechnungsdatumHinweis('2026-12-31', g)).toContain('nach dem Zeitraumende')
    expect(abrechnungsdatumHinweis('2027-03-16', g)).toContain('nicht in der Zukunft')
    expect(abrechnungsdatumHinweis('', g)).toContain('Bitte ein Abrechnungsdatum')
  })

  it('abrechnungsdatumHinweis: Zeitraum noch nicht abgeschlossen (min > max)', () => {
    const g = abrechnungsdatumGrenzen('2027-12-31', '2027-03-15')
    expect(abrechnungsdatumHinweis('2027-03-15', g)).toContain('noch nicht abgeschlossen')
  })

  it('steuerText und buchungBetraege: steuerfrei nie mit USt-Angabe', () => {
    expect(steuerText(false, null, true)).toBe('steuerfrei')
    expect(steuerText(true, '19.00', true)).toBe('19 %')
    expect(steuerText(true, '19.00', false)).toBe('—')
    expect(buchungBetraege({ umsatzsteuer_option: false, netto: '238.00', ust: '0.00', brutto: '238.00' })).toEqual({ steuerpflichtig: false, betrag: '238.00' })
    expect(buchungBetraege({ umsatzsteuer_option: true, netto: '200.00', ust: '38.00', brutto: '238.00' }))
      .toEqual({ steuerpflichtig: true, netto: '200.00', ust: '38.00', brutto: '238.00' })
  })

  it('Sperrcodes des Stornos haben Klartext, auch storno_ausgezahlt', () => {
    for (const c of ['storno_bezahlt', 'storno_gemahnt', 'storno_verrechnet', 'storno_ausgezahlt']) expect(STORNO_SPERRE_TEXT[c]).toBeTruthy()
    expect(STORNO_SPERRE_TEXT.storno_ausgezahlt).toBe('Aus dieser Gutschrift wurde bereits ausgezahlt.')
    expect(stornoKettenText(3)).toContain('V1…V3')
  })

  it('stornoFreigabe: verbucht ohne Folgeversion und frei = erlaubt; USt-Schalter prüft nur das Backend', () => {
    expect(stornoFreigabe({ status: 'verbucht', ersetzt_durch: null }, schalter({ ust_aktiv: false })).erlaubt).toBe(true)
    expect(stornoFreigabe({ status: 'versendet', ersetzt_durch: 'x' }, schalter()).grund).toBe('Erst den offenen Korrekturentwurf löschen.')
  })
})
