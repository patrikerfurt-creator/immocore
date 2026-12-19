import { describe, it, expect } from 'vitest'
import {
  AUSNAHME_MIN_ZEICHEN, AUSSCHLUSS_GRUND_PFLICHT, ausnahmeBegruendungGueltig, ausnahmeLaenge, ERLEDIGT_HINWEIS, GLOBAL_AUS_TITEL, SCHARF_NUR_SUPERUSER, autobuchungFehlertext, autoZeitpunkt, badgeText,
  bannerZaehlerText, einschaltFreigabe, entscheidAktionen, grundTexte, istSuperuser, laufMeldung, moeglicheWechsel, moduswechsel,
  planZeilen, quoteProzentText, quoteZeilen, reiterFilter, sammelMeldung, sammelPruefbar, scharfFreigabe, signalTexte, statusBanner,
  steuerSchalterText, umsatzHinweis, zaehlerWert,
} from './mietAutobuchung'
import { autoStatus, entscheid, quote, voraussetzungen } from './mietAutobuchung.testdaten'

describe('Statusbanner', () => {
  it('globaler Schalter aus: roter Hinweis „auf dieser Instanz deaktiviert“, Vorrang vor dem Modus', () => {
    const b = statusBanner({ global_aktiv: false, modus: 'scharf', moeglich: true })
    expect(b).toMatchObject({ zustand: 'global_aus', ton: 'rot', titel: GLOBAL_AUS_TITEL })
    expect(b.text).toMatch(/MIET_AUTOBUCHUNG_AKTIV/)
    expect(b.text).toMatch(/Modus „Scharf“ hat deshalb keine Wirkung/)
    expect(statusBanner({ global_aktiv: false, modus: 'aus', moeglich: true }).text).not.toMatch(/keine Wirkung/)
  })

  it('Modus aus / Probelauf / scharf bei aktivem Schalter; kein Mietobjekt', () => {
    expect(statusBanner({ global_aktiv: true, modus: 'aus', moeglich: true })).toMatchObject({ zustand: 'modus_aus', ton: 'grau' })
    expect(statusBanner({ global_aktiv: true, modus: 'probelauf', moeglich: true })).toMatchObject({ zustand: 'probelauf', ton: 'blau' })
    expect(statusBanner({ global_aktiv: true, modus: 'scharf', moeglich: true })).toMatchObject({ zustand: 'scharf', ton: 'gruen' })
    expect(statusBanner({ global_aktiv: true, modus: 'aus', moeglich: false }).zustand).toBe('kein_mietobjekt')
  })

  it('Steuer-Schalter-Text je Zustand', () => {
    expect(steuerSchalterText(false)).toMatch(/nie automatisch gebucht.*aus/)
    expect(steuerSchalterText(true)).toMatch(/werden einbezogen.*an/)
  })
})

describe('Moduswechsel-Regeln', () => {
  it('aus -> Probelauf: Bestätigung nötig (Backend), nur bei aktivem globalem Schalter', () => {
    expect(moduswechsel({ modus: 'aus', global_aktiv: true }, 'probelauf')).toMatchObject({ art: 'einschalten', erlaubt: true })
    const w = moduswechsel({ modus: 'aus', global_aktiv: false }, 'probelauf')
    expect(w.erlaubt).toBe(false)
    expect(w.grund).toMatch(/deaktiviert/)
  })

  it('Abschalten und Rückstufen ohne Bestätigung, auch bei Schalter aus', () => {
    expect(moduswechsel({ modus: 'probelauf', global_aktiv: false }, 'aus')).toMatchObject({ art: 'direkt', erlaubt: true })
    expect(moduswechsel({ modus: 'scharf', global_aktiv: true }, 'probelauf')).toMatchObject({ art: 'direkt', erlaubt: true })
    expect(moduswechsel({ modus: 'scharf', global_aktiv: true }, 'aus')).toMatchObject({ art: 'direkt', erlaubt: true })
  })

  it('scharf nur aus dem Probelauf, nur mit Dialog, nicht bei Schalter aus', () => {
    expect(moduswechsel({ modus: 'probelauf', global_aktiv: true }, 'scharf')).toMatchObject({ art: 'scharf', erlaubt: true })
    expect(moduswechsel({ modus: 'aus', global_aktiv: true }, 'scharf')).toMatchObject({ erlaubt: false })
    expect(moduswechsel({ modus: 'aus', global_aktiv: true }, 'scharf').grund).toMatch(/nur aus dem Probelauf/)
    expect(moduswechsel({ modus: 'probelauf', global_aktiv: false }, 'scharf').erlaubt).toBe(false)
  })

  it('gleicher Modus ist kein Wechselziel; die Liste enthält die zwei anderen Modi', () => {
    expect(moduswechsel({ modus: 'aus', global_aktiv: true }, 'aus').erlaubt).toBe(false)
    expect(moeglicheWechsel({ modus: 'probelauf', global_aktiv: true }).map(w => w.ziel)).toEqual(['aus', 'scharf'])
  })
})

describe('Scharfschaltung: Freigabe', () => {
  it('alle Voraussetzungen ok + Bestätigung + Begründung = frei', () => {
    const s = autoStatus()
    expect(scharfFreigabe(s, true, 'Probelauf sauber').kannSchalten).toBe(true)
    expect(scharfFreigabe(s, false, 'x').sperrgrund).toMatch(/Bestätigung/)
    expect(scharfFreigabe(s, true, '   ').sperrgrund).toMatch(/Begründung/)
  })

  it('fehlende Voraussetzung sperrt (mit Anzahl), Nicht-Superuser hat Vorrang', () => {
    const v = voraussetzungen(true, { probelauf_dauer: false, probelauf_quote: false })
    const s = autoStatus({ scharf_voraussetzungen: v })
    const f = scharfFreigabe(s, true, 'x')
    expect(f.kannSchalten).toBe(false)
    expect(f.offen.map(o => o.code)).toEqual(['probelauf_dauer', 'probelauf_quote'])
    expect(f.sperrgrund).toMatch(/2 Voraussetzungen sind noch nicht erfüllt/)
    const ns = scharfFreigabe(autoStatus({ scharf_voraussetzungen: voraussetzungen(true, { superuser: false, probelauf_dauer: false }) }), true, 'x')
    expect(ns).toMatchObject({ nichtSuperuser: true, sperrgrund: SCHARF_NUR_SUPERUSER })
  })

  it('leere Voraussetzungsliste gilt nie als frei', () => {
    expect(scharfFreigabe(autoStatus({ scharf_voraussetzungen: [], scharf_verfuegbar: false }), true, 'x').kannSchalten).toBe(false)
  })

  it('Superuser aus der Voraussetzung `superuser`', () => {
    expect(istSuperuser(autoStatus())).toBe(true)
    expect(istSuperuser(autoStatus({ scharf_voraussetzungen: voraussetzungen(true, { superuser: false }) }))).toBe(false)
    expect(istSuperuser(autoStatus({ scharf_voraussetzungen: [] }))).toBe(false)
  })

  it('Einschalten verlangt Bestätigung und Begründung', () => {
    expect(einschaltFreigabe(false, 'x').kannSchalten).toBe(false)
    expect(einschaltFreigabe(true, ' ').kannSchalten).toBe(false)
    expect(einschaltFreigabe(true, 'Test').kannSchalten).toBe(true)
  })
})

describe('Scharfschaltung: Ausnahme der Mindest-Lauf-/Mengenhürden (nur Superuser)', () => {
  const nurHuerden = () => autoStatus({ scharf_voraussetzungen: voraussetzungen(true, { probelauf_dauer: false, probelauf_vergleiche: false }) })
  const mitAusnahme = (gewaehlt: boolean, begruendung: string) => ({ gewaehlt, begruendung })

  it('Testdaten spiegeln das Backend-Flag: nur Hürden offen => Ausnahme möglich', () => {
    expect(nurHuerden().scharf_verfuegbar).toBe(false)
    expect(nurHuerden().scharf_mit_ausnahme_moeglich).toBe(true)
    expect(autoStatus().scharf_mit_ausnahme_moeglich).toBe(false)
  })

  it('ohne Ausnahme erfüllt: normale Freigabe, nie Ausnahme im Request', () => {
    const f = scharfFreigabe(autoStatus(), true, 'ok', mitAusnahme(true, 'eine lange Begründung'))
    expect(f).toMatchObject({ kannSchalten: true, ausnahmeNoetig: false, sendeAusnahme: false })
  })

  it('nur Hürden offen: ohne Ausnahme gesperrt, Hinweis auf die Ausnahme', () => {
    const f = scharfFreigabe(nurHuerden(), true, 'ok')
    expect(f).toMatchObject({ kannSchalten: false, ausnahmeNoetig: true, sendeAusnahme: false })
    expect(f.blocker).toEqual([])
    expect(f.sperrgrund).toMatch(/2 Voraussetzungen sind noch nicht erfüllt: abwarten oder die Ausnahme beantragen/)
  })

  it('Ausnahme gewählt, aber Begründung zu kurz (nach strip) => gesperrt', () => {
    const f = scharfFreigabe(nurHuerden(), true, 'ok', mitAusnahme(true, '  kurz  '))
    expect(f).toMatchObject({ kannSchalten: false, ausnahmeGueltig: false, sendeAusnahme: true })
    expect(f.sperrgrund).toMatch(new RegExp(`mind. ${AUSNAHME_MIN_ZEICHEN} Zeichen`))
  })

  it('Ausnahme gültig + normale Bestätigung und Begründung => frei, Request mit Ausnahme', () => {
    const f = scharfFreigabe(nurHuerden(), true, 'ok', mitAusnahme(true, 'Bestandsobjekt, Buchungen manuell geprüft'))
    expect(f).toMatchObject({ kannSchalten: true, ausnahmeGueltig: true, sendeAusnahme: true, sperrgrund: null })
  })

  it('Ausnahme gültig, aber normale Bestätigung oder Begründung fehlt => weiter gesperrt', () => {
    const a = mitAusnahme(true, 'Bestandsobjekt, Buchungen manuell geprüft')
    expect(scharfFreigabe(nurHuerden(), false, 'ok', a).sperrgrund).toMatch(/Bestätigung/)
    expect(scharfFreigabe(nurHuerden(), true, ' ', a).sperrgrund).toMatch(/Begründung/)
  })

  it('Ausnahme nicht gewählt, aber gültiger Text getippt => nichts wird gesendet', () => {
    const f = scharfFreigabe(nurHuerden(), true, 'ok', mitAusnahme(false, 'Bestandsobjekt, Buchungen manuell geprüft'))
    expect(f).toMatchObject({ kannSchalten: false, sendeAusnahme: false })
  })

  it('Quote nicht erfüllt: keine Ausnahme, Quote ist Blocker', () => {
    const s = autoStatus({ scharf_voraussetzungen: voraussetzungen(true, { probelauf_dauer: false, probelauf_quote: false }), probelauf_quote: quote({ gleich: 11, abweichungen: 1, bewertet: 12, quote_prozent: '91.7' }) })
    expect(s.scharf_mit_ausnahme_moeglich).toBe(false)
    const f = scharfFreigabe(s, true, 'ok', mitAusnahme(true, 'Bestandsobjekt, Buchungen manuell geprüft'))
    expect(f).toMatchObject({ kannSchalten: false, ausnahmeNoetig: false, sendeAusnahme: false })
    expect(f.blocker.map(b => b.code)).toEqual(['probelauf_quote'])
  })

  it('Backend-Flag fehlt oder ist false (älteres Backend): nie eine Ausnahme, auch wenn Hürden ausnahme_moeglich tragen', () => {
    const s = { ...nurHuerden(), scharf_mit_ausnahme_moeglich: false }
    expect(scharfFreigabe(s, true, 'ok', mitAusnahme(true, 'Bestandsobjekt, Buchungen manuell geprüft')).kannSchalten).toBe(false)
    const { scharf_mit_ausnahme_moeglich: _weg, ...ohneFlag } = nurHuerden()
    expect(scharfFreigabe(ohneFlag, true, 'ok', mitAusnahme(true, 'Bestandsobjekt, Buchungen manuell geprüft')).ausnahmeNoetig).toBe(false)
  })

  it('Nicht-Superuser: keine Ausnahme, Superuser-Regel hat Vorrang (selbst bei gesetztem Flag)', () => {
    const s = { ...autoStatus({ scharf_voraussetzungen: voraussetzungen(true, { superuser: false, probelauf_dauer: false }) }), scharf_mit_ausnahme_moeglich: true }
    const f = scharfFreigabe(s, true, 'ok', mitAusnahme(true, 'Bestandsobjekt, Buchungen manuell geprüft'))
    expect(f).toMatchObject({ kannSchalten: false, nichtSuperuser: true, ausnahmeNoetig: false, sendeAusnahme: false, sperrgrund: SCHARF_NUR_SUPERUSER })
  })

  it('Zähler und Mindestlänge zählen nach strip', () => {
    expect(ausnahmeLaenge('  abc  ')).toBe(3)
    expect(ausnahmeBegruendungGueltig('123456789')).toBe(false)
    expect(ausnahmeBegruendungGueltig(' 1234567890 ')).toBe(true)
  })
})

describe('Probelauf-Quote', () => {
  it('Prozent mit Komma; ohne Vergleiche ein Hinweis', () => {
    expect(quoteProzentText(quote())).toBe('100,0 %')
    expect(quoteProzentText(quote({ quote_prozent: '91.7' }))).toBe('91,7 %')
    expect(quoteProzentText(quote({ quote_prozent: null }))).toBe('noch keine Vergleiche')
  })

  it('Zeilen: Verglichen, Mindestzahl, Zeitraum; Abweichung wird markiert', () => {
    const z = quoteZeilen(quote({ gleich: 10, abweichungen: 2, bewertet: 12, quote_prozent: '83.3' }))
    expect(z.find(x => x.testid === 'autobuchung-quote-verglichen')?.wert).toBe('12 (gleich: 10, Abweichungen: 2)')
    expect(z.find(x => x.testid === 'autobuchung-quote-mindest')?.wert).toBe('10 Vergleiche')
    expect(z.find(x => x.testid === 'autobuchung-quote-zeitraum')?.wert).toBe('3 Kalendermonat(e), Spanne 70 Tage')
    expect(z[0].schlecht).toBe(true)
    expect(quoteZeilen(quote())[0].schlecht).toBe(false)
  })
})

describe('Entscheide: Anzeige', () => {
  it('Gründe: Backend-Texte vor Codes', () => {
    expect(grundTexte(entscheid({ gruende: ['guthaben'], gruende_texte: ['Es würde Guthaben entstehen'] }))).toEqual(['Es würde Guthaben entstehen'])
    expect(grundTexte(entscheid({ gruende: ['guthaben'], gruende_texte: [] }))).toEqual(['guthaben'])
    expect(grundTexte(entscheid())).toEqual([])
  })

  it('Signale lesbar, unbekannte unverändert', () => {
    expect(signalTexte(['iban', 'betrag_einzel', 'neu'])).toEqual(['IBAN', 'Betrag = eine Sollstellung', 'neu'])
    expect(signalTexte(null)).toEqual([])
  })

  it('Aktionen: gebucht+aktiv alles, geprüft ohne Prüfen, Zahlung nicht aktiv mit Sperrgrund, sonst nichts', () => {
    expect(entscheidAktionen(entscheid())).toMatchObject({ pruefen: true, rueckgaengig: true, umbuchen: true })
    expect(entscheidAktionen(entscheid({ geprueft_am: '2027-03-03T00:00:00Z' }))).toMatchObject({ pruefen: false, rueckgaengig: true })
    const n = entscheidAktionen(entscheid({ zahlung_status: 'storniert' }))
    expect(n).toMatchObject({ rueckgaengig: false, umbuchen: false })
    expect(n.sperrgrund).toMatch(/nicht mehr aktiv/)
    expect(entscheidAktionen(entscheid({ ergebnis: 'wuerde_buchen', zahlung_status: null }))).toMatchObject({ pruefen: false, rueckgaengig: false, umbuchen: false })
  })

  it('Sammelauswahl nur bei gebucht ohne Prüfvermerk', () => {
    expect(sammelPruefbar(entscheid())).toBe(true)
    expect(sammelPruefbar(entscheid({ geprueft_am: '2027-03-03T00:00:00Z' }))).toBe(false)
    expect(sammelPruefbar(entscheid({ ergebnis: 'abgelehnt' }))).toBe(false)
  })

  it('Sammelmeldung nennt geprüft, bereits geprüft und übersprungene Gründe', () => {
    expect(sammelMeldung({ geprueft: 3, bereits_geprueft: 1, uebersprungen: [{ id: 'x', grund: 'Entscheid nicht gefunden.' }], geprueft_ids: [] }))
      .toBe('3 als geprüft markiert, 1 waren bereits geprüft, 1 übersprungen (Entscheid nicht gefunden.).')
    expect(sammelMeldung({ geprueft: 2, bereits_geprueft: 0, uebersprungen: [], geprueft_ids: [] })).toBe('2 als geprüft markiert.')
  })

  it('Reiter-Filter und Objektbezug', () => {
    expect(reiterFilter('pruefen')).toEqual({ ungeprueft: true })
    expect(reiterFilter('wuerde', 'o1')).toEqual({ objekt: 'o1', ergebnis: 'wuerde_buchen' })
    expect(reiterFilter('abgelehnt')).toEqual({ ergebnis: 'abgelehnt' })
    expect(reiterFilter('alle', 'o1')).toEqual({ objekt: 'o1' })
  })

  it('Umsatz-Hinweis je Ergebnis', () => {
    expect(umsatzHinweis(null)).toBeNull()
    expect(umsatzHinweis(entscheid())?.text).toBe('Auto-gebucht – bitte prüfen')
    expect(umsatzHinweis(entscheid({ geprueft_am: '2027-03-03T00:00:00Z' }))?.text).toBe('Auto-gebucht (geprüft)')
    expect(umsatzHinweis(entscheid({ ergebnis: 'wuerde_buchen' }))?.text).toBe('Würde automatisch buchen (Probelauf)')
    expect(umsatzHinweis(entscheid({ ergebnis: 'rueckgaengig' }))?.ton).toBe('orange')
    expect(umsatzHinweis(entscheid({ ergebnis: 'fehler' }))).toBeNull()
  })
})

describe('Zähler und Badge', () => {
  it('Badge: nichts bei 0, Zahl, 99+', () => {
    expect(badgeText(0)).toBeNull()
    expect(badgeText(undefined)).toBeNull()
    expect(badgeText(7)).toBe('7')
    expect(badgeText(100)).toBe('99+')
  })

  it('Zählerwert gesamt oder je Objekt; unbrauchbare Antworten = 0', () => {
    expect(zaehlerWert({ gesamt: 5, je_objekt: { o1: 3, o2: 2 } })).toBe(5)
    expect(zaehlerWert({ gesamt: 5, je_objekt: { o1: 3, o2: 2 } }, 'o1')).toBe(3)
    expect(zaehlerWert({ gesamt: 5, je_objekt: {} }, 'o9')).toBe(0)
    expect(zaehlerWert({ gruppen: [] } as never)).toBe(0)
    expect(zaehlerWert(undefined)).toBe(0)
  })

  it('Bannertext Einzahl/Mehrzahl', () => {
    expect(bannerZaehlerText(1)).toBe('1 automatisch gebuchte Zahlung wartet auf Prüfung')
    expect(bannerZaehlerText(4)).toBe('4 automatisch gebuchte Zahlungen warten auf Prüfung')
  })
})

describe('Tilgungsplan', () => {
  it('flacht Sollstellungen mit Positionen ab', () => {
    const z = planZeilen(entscheid().plan)
    expect(z).toHaveLength(1)
    expect(z[0]).toMatchObject({ opos: 'OP-0001', typ: 'miete', periode: '01.03.2027', vollstaendig: true })
    expect(z[0].vorgesehen).toContain('1.190,00')
    expect(z[0].positionen[0]).toMatch(/BA 101: .*1\.190,00.*netto .*1\.000,00.*USt .*190,00/)
    expect(planZeilen(null)).toEqual([])
  })
})

describe('Fehlertexte', () => {
  it('403 und 409 werden erklärt', () => {
    expect(autobuchungFehlertext('Nur Superuser.', 403)).toEqual({ text: 'Keine Berechtigung: Nur Superuser.', erledigt: false })
    expect(autobuchungFehlertext('Schalter aus.', 409)).toEqual({ text: 'Nicht möglich: Schalter aus.', erledigt: false })
  })

  it('400 bei Aktionen „schon bearbeitet“ = bereits erledigt (freundlich), andere 400 bleiben', () => {
    const e = autobuchungFehlertext('Nur automatisch gebuchte Umsätze (Ergebnis „gebucht“) können bearbeitet werden.', 400, true)
    expect(e).toEqual({ text: ERLEDIGT_HINWEIS, erledigt: true })
    expect(autobuchungFehlertext('Die automatisch erzeugte Mietzahlung ist nicht mehr aktiv.', 400, true).erledigt).toBe(true)
    expect(autobuchungFehlertext('Ein Grund ist erforderlich.', 400, true)).toEqual({ text: 'Ein Grund ist erforderlich.', erledigt: false })
    expect(autobuchungFehlertext('Nur automatisch gebuchte Umsätze', 400, false).erledigt).toBe(false)
  })
})

describe('„Lauf jetzt“-Meldung', () => {
  const o = { objekt_id: 'o1', status: 'gelaufen', kandidaten: 5, geprueft: 5, wuerde_buchen: 3, gebucht: 0, abgelehnt: 2, fehler: 0, lauf_id: 'l1' }

  it('Zusammenfassung, keine Kandidaten, Schalter aus', () => {
    expect(laufMeldung({ aktiv: true, objekte: [o] }, 'o1').text).toBe('Lauf beendet: 5 von 5 Umsätzen geprüft – 3 würden gebucht, 0 gebucht, 2 abgelehnt, 0 Fehler.')
    expect(laufMeldung({ aktiv: true, objekte: [{ ...o, kandidaten: 0, geprueft: 0 }] }, 'o1')).toEqual({ text: 'Keine neuen Umsätze zu prüfen.', fehler: false })
    expect(laufMeldung({ aktiv: false, objekte: [] }, 'o1')).toMatchObject({ fehler: true })
    expect(laufMeldung({ aktiv: false, objekte: [] }, 'o1').text).toContain(GLOBAL_AUS_TITEL)
  })

  it('Schutzschalter, gesperrtes Objekt und fehlgeschlagener Lauf werden gemeldet', () => {
    expect(laufMeldung({ aktiv: true, objekte: [{ ...o, status: 'abgebrochen', fehler: 4 }] }, 'o1')).toMatchObject({ fehler: true })
    expect(laufMeldung({ aktiv: true, objekte: [{ ...o, status: 'objekt_gesperrt' }] }, 'o1').text).toMatch(/anderen Lauf/)
    expect(laufMeldung({ aktiv: true, objekte: [{ ...o, status: 'fehler' }] }, 'o1').fehler).toBe(true)
    expect(laufMeldung({ aktiv: true, objekte: [] }, 'o1').fehler).toBe(true)
  })
})

describe('Formatierer und Texte', () => {
  it('Zeitpunkt TT.MM.JJJJ HH:MM, leer = Strich', () => {
    expect(autoZeitpunkt(null)).toBe('—')
    expect(autoZeitpunkt('2027-03-02T07:05:00Z')).toMatch(/^0[23]\.03\.2027 \d{2}:05$/)
  })

  it('Pflicht-Grund-Text für den Vertragsausschluss', () => {
    expect(AUSSCHLUSS_GRUND_PFLICHT).toMatch(/Grund/)
  })
})
