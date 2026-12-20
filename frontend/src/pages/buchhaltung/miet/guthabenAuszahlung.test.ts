import { describe, it, expect } from 'vitest'
import {
  HINWEIS_TEXTE, MIN_BEGRUENDUNG, abstimmungTitel, auszahlungFehlertext, ausgangsKandidaten, ausgezahltText, baueAuszahlungEingabe,
  fehlerCode, hinweisAnzeige, istAuszahlungsZeile, istIbanTreffer, istOffenerAusgang, istOffenerEingang, istVeraltet, kannGuthabenAuszahlen,
  normalisiereIban, ruecklaufKandidaten, schalterFrei, schalterSperrtext, summeGuthaben, vorschauBuchbar, zeigeAbweichenderEmpfaenger,
  zeigeTrotzOffenePosten, type AuszahlungFormular,
} from './guthabenAuszahlung'
import {
  SCHALTER_AUS, SCHALTER_CODE_GESPERRT, SCHALTER_FREI, apiFehlerMit, auszahlung, auszahlungsZeile, hinweis, konto, umsatz, vorschau, zahlungsZeile,
} from './guthabenAuszahlung.testdaten'

const FORM: AuszahlungFormular = {
  personenkontoId: 'pk1', modus: 'kontoumsatz', kontoumsatzId: 'ku1', bankSachkontoId: '', grund: '', betrag: '', datum: '2026-12-10',
  trotzOffenePosten: false, abweichendeBegruendung: '',
}
const OHNE: AuszahlungFormular = { ...FORM, modus: 'ohne', kontoumsatzId: '', bankSachkontoId: 'b1', grund: 'Barauszahlung gegen Quittung 17', betrag: '50,00' }

describe('Hindernis-Texte', () => {
  it('kennt jeden Code, den das Backend als Hindernis, Warnung oder Fehlercode liefert', () => {
    const codes = [
      'schalter_aus', 'ust_schalter_aus', 'ku_verbucht', 'veraltet', 'bereits_storniert', 'quelle_nicht_aktiv', 'idempotenz_konflikt', 'integritaetskonflikt',
      'idempotenz_fremd', 'vorschau_hash_fehlt', 'benutzer_fehlt', 'betrag_ungueltig', 'datum_ungueltig', 'kein_mieterkonto', 'ku_nicht_offen',
      'ku_fremdes_objekt', 'ku_kein_ausgang', 'ku_betrag_abweichend', 'ku_datum_abweichend', 'betrag_fehlt', 'datum_fehlt', 'datum_zukunft', 'grund_fehlt',
      'wj_fehlt', 'wj_geschlossen', 'wj_fehlt_oder_geschlossen', 'konto_fehlt', 'bank_ungueltig', 'bank_kautionskonto', 'empfaenger_fremd',
      'offene_posten', 'zahlung_nicht_auszahlbar', 'quelle_kaution', 'datum_vor_quelle', 'lastschrift_erstattungsfrist', 'betrag_ueber_guthaben',
      'va_zeitraum_verbucht', 'ohne_kontoumsatz', 'konto_archiviert', 'vertrag_beendet', 'ruecklauf_ungueltig', 'ruecklauf_betrag_abweichend',
      'ruecklauf_datum', 'ruecklauf_bank_abweichend', 'ruecklauf_iban_abweichend',
    ]
    for (const c of codes) {
      expect(HINWEIS_TEXTE[c], c).toBeDefined()
      expect(HINWEIS_TEXTE[c].titel.length).toBeGreaterThan(3)
      expect(HINWEIS_TEXTE[c].text.length).toBeGreaterThan(10)
    }
  })

  it('bevorzugt die Meldung des Backends (nennt Beträge), ergänzt Titel und Handlungshinweis', () => {
    const a = hinweisAnzeige(hinweis('betrag_ueber_guthaben', 'Der Betrag (60,00 €) übersteigt das auszahlbare Guthaben (50,00 €) zum 10.12.2026.'))
    expect(a.text).toContain('60,00')
    expect(a.titel).toBe('Betrag über dem Guthaben')
    expect(a.hinweis).toMatch(/Betrag verringern/)
  })

  it('fällt ohne Meldung auf den zentralen Text zurück und zeigt unbekannte Codes unverändert', () => {
    expect(hinweisAnzeige({ code: 'lastschrift_erstattungsfrist', meldung: '' }).text).toMatch(/56 Tage/)
    const u = hinweisAnzeige(hinweis('neuer_code', 'Etwas Neues'))
    expect(u).toMatchObject({ titel: 'neuer_code', text: 'Etwas Neues' })
  })

  it('ust_schalter_aus: erklärt eigenen Schalter und Steuerberater-Frage SB-A', () => {
    const t = HINWEIS_TEXTE.ust_schalter_aus
    expect(t.text).toMatch(/Umsatzsteuer-Option/)
    expect(t.text).toMatch(/eigenen Schalter/)
    expect(t.text).toMatch(/SB-A/)
  })

  it('ruecklauf_bank_abweichend und bank_kautionskonto nennen, was zu tun ist', () => {
    expect(HINWEIS_TEXTE.ruecklauf_bank_abweichend.hinweis).toMatch(/demselben Bankkonto/)
    expect(HINWEIS_TEXTE.bank_kautionskonto.hinweis).toMatch(/Kautionsrückzahlung/)
  })
})

describe('Fehlertexte', () => {
  it('liest Fehlercode und erkennt 409 veraltet nur mit Status 409', () => {
    const e = apiFehlerMit(409, { error: 'Die Vorschau ist veraltet', fehlercode: 'veraltet' })
    expect(fehlerCode(e)).toBe('veraltet')
    expect(istVeraltet(e)).toBe(true)
    expect(istVeraltet(apiFehlerMit(400, { error: 'x', fehlercode: 'veraltet' }))).toBe(false)
    expect(istVeraltet(new Error('x'))).toBe(false)
  })

  it('Hindernisliste: jedes Hindernis mit Titel, Text und Hinweis', () => {
    const e = apiFehlerMit(400, {
      error: 'egal', fehlercode: 'offene_posten',
      hindernisse: [hinweis('offene_posten', 'Der Mieter hat fällige offene Posten über 800,00 €.'), hinweis('ku_kein_ausgang', '')],
    })
    const t = auszahlungFehlertext(e)
    expect(t).toContain('Fällige offene Posten: Der Mieter hat fällige offene Posten über 800,00 €.')
    expect(t).toContain('Kein Ausgang:')
    expect(t.split('\n')).toHaveLength(2)
  })

  it('ohne Hindernisse: Backend-Text plus Handlungshinweis des Codes; quelle_nicht_aktiv verständlich', () => {
    const e = apiFehlerMit(409, { error: 'Eine Quellzahlung der Auszahlung ist nicht mehr aktiv.', fehlercode: 'quelle_nicht_aktiv' })
    const t = auszahlungFehlertext(e)
    expect(t).toContain('Eine Quellzahlung der Auszahlung ist nicht mehr aktiv.')
    expect(t).toMatch(/Rücklastschrift/)
  })

  it('schalter_aus bekommt den Titel „Noch nicht freigegeben“; unbekannter Fehler bleibt Klartext', () => {
    expect(auszahlungFehlertext(apiFehlerMit(409, { error: 'Technisch gesperrt.', fehlercode: 'schalter_aus' }))).toBe('Noch nicht freigegeben: Technisch gesperrt.')
    expect(auszahlungFehlertext(apiFehlerMit(400, { error: 'Etwas ist schiefgelaufen' }))).toBe('Etwas ist schiefgelaufen')
    expect(auszahlungFehlertext(new Error('Netz weg'), 'Fallback')).toBe('Netz weg')
  })
})

describe('Schalter', () => {
  it('Sperrtext nur bei nicht freiem Stand; unbekannter Stand zeigt kein Banner, erlaubt aber auch kein Buchen', () => {
    expect(schalterSperrtext(SCHALTER_FREI)).toBeNull()
    expect(schalterSperrtext(SCHALTER_AUS)).toMatch(/MIET_GUTHABEN_AUSZAHLUNG_AKTIV/)
    expect(schalterSperrtext(SCHALTER_CODE_GESPERRT)).toMatch(/technisch gesperrt/)
    expect(schalterSperrtext(null)).toBeNull()
    expect(schalterFrei(null)).toBe(false)
    expect(schalterFrei(SCHALTER_FREI)).toBe(true)
    expect(schalterFrei(SCHALTER_CODE_GESPERRT)).toBe(false)
  })

  it('frei ist nie true, nur weil „aktiv“ gesetzt ist (kein Umgehen der Code-Sperre)', () => {
    expect(schalterFrei({ ...SCHALTER_CODE_GESPERRT, aktiv: true })).toBe(false)
  })

  it('Vorschau buchbar nur mit ausführbar UND freiem Schalter', () => {
    expect(vorschauBuchbar(vorschau())).toBe(true)
    expect(vorschauBuchbar(vorschau({ schalter: SCHALTER_AUS }))).toBe(false)
    expect(vorschauBuchbar(vorschau({ ausfuehrbar: false, hindernisse: [hinweis('ku_kein_ausgang', 'x')] }))).toBe(false)
    expect(vorschauBuchbar(null)).toBe(false)
  })
})

describe('baueAuszahlungEingabe', () => {
  it('mit Kontoumsatz: nur Konto und Kontoumsatz (Betrag/Datum gelten wie im Umsatz)', () => {
    const r = baueAuszahlungEingabe(FORM)
    expect(r.fehlend).toEqual([])
    expect(r.eingabe).toEqual({ personenkonto: 'pk1', kontoumsatz: 'ku1' })
  })

  it('fehlt Konto oder Kontoumsatz, steht es in „fehlend“', () => {
    expect(baueAuszahlungEingabe({ ...FORM, personenkontoId: '' }).fehlend).toEqual(['Bitte ein Mieterkonto wählen.'])
    const r = baueAuszahlungEingabe({ ...FORM, kontoumsatzId: '' })
    expect(r.eingabe).toBeNull()
    expect(r.fehlend[0]).toMatch(/Kontoumsatz/)
  })

  it('ohne Kontoumsatz: Betrag, Datum, Bank und Begründung ab 10 Zeichen sind Pflicht', () => {
    const r = baueAuszahlungEingabe({ ...OHNE, betrag: '', datum: '', bankSachkontoId: '', grund: 'zu kurz' })
    expect(r.eingabe).toBeNull()
    expect(r.fehlend).toHaveLength(4)
    expect(r.fehlend.join(' ')).toContain(`mindestens ${MIN_BEGRUENDUNG} Zeichen`)
    const ok = baueAuszahlungEingabe(OHNE, { heute: '2026-12-20' })
    expect(ok.fehlend).toEqual([])
    expect(ok.eingabe).toEqual({
      personenkonto: 'pk1', betrag: '50.00', datum: '2026-12-10', bank_sachkonto: 'b1', ohne_kontoumsatz_grund: 'Barauszahlung gegen Quittung 17',
    })
  })

  it('Begründung mit genau 9 Zeichen reicht nicht, mit 10 schon (Leerzeichen zählen nicht)', () => {
    expect(baueAuszahlungEingabe({ ...OHNE, grund: '  123456789  ' }, { heute: '2026-12-20' }).eingabe).toBeNull()
    expect(baueAuszahlungEingabe({ ...OHNE, grund: ' 1234567890 ' }, { heute: '2026-12-20' }).eingabe).not.toBeNull()
  })

  it('Betrag über dem Guthaben und Datum in der Zukunft werden vor der Vorschau gemeldet', () => {
    const zuViel = baueAuszahlungEingabe({ ...OHNE, betrag: '50,01' }, { guthaben: 50, heute: '2026-12-20' })
    expect(zuViel.eingabe).toBeNull()
    expect(zuViel.fehlend[0]).toMatch(/übersteigt das Guthaben/)
    expect(baueAuszahlungEingabe({ ...OHNE, betrag: '50,00' }, { guthaben: 50, heute: '2026-12-20' }).eingabe).not.toBeNull()
    const zukunft = baueAuszahlungEingabe({ ...OHNE, datum: '2026-12-21' }, { heute: '2026-12-20' })
    expect(zukunft.fehlend[0]).toMatch(/Zukunft/)
  })

  it('Betrag in deutscher Schreibweise wird normiert; 0 und Buchstaben sind ungültig', () => {
    expect(baueAuszahlungEingabe({ ...OHNE, betrag: '1.428,5' }, { heute: '2026-12-20' }).eingabe?.betrag).toBe('1428.50')
    expect(baueAuszahlungEingabe({ ...OHNE, betrag: '0' }, { heute: '2026-12-20' }).eingabe).toBeNull()
    expect(baueAuszahlungEingabe({ ...OHNE, betrag: 'abc' }, { heute: '2026-12-20' }).eingabe).toBeNull()
  })

  it('trotz_offener_posten und abweichende Begründung gehen nur mit, wenn gesetzt', () => {
    expect(baueAuszahlungEingabe(FORM).eingabe).not.toHaveProperty('trotz_offener_posten')
    const r = baueAuszahlungEingabe({ ...FORM, trotzOffenePosten: true, abweichendeBegruendung: ' Konto der Ehefrau ' })
    expect(r.eingabe).toMatchObject({ trotz_offener_posten: true, abweichender_empfaenger_begruendung: 'Konto der Ehefrau' })
  })
})

describe('Optionale Felder nur auf Meldung des Backends', () => {
  it('Bestätigung offener Posten bei Hindernis, Warnung oder fälliger Summe', () => {
    expect(zeigeTrotzOffenePosten(null)).toBe(false)
    expect(zeigeTrotzOffenePosten(vorschau())).toBe(false)
    expect(zeigeTrotzOffenePosten(vorschau({ hindernisse: [hinweis('offene_posten', 'x')], ausfuehrbar: false }))).toBe(true)
    expect(zeigeTrotzOffenePosten(vorschau({ warnungen: [hinweis('offene_posten', 'x', 'warnung')] }))).toBe(true)
    expect(zeigeTrotzOffenePosten(vorschau({ offene_posten_faellig: '800.00' }))).toBe(true)
  })

  it('Begründung zur Empfänger-IBAN bei Hindernis oder begründeter Warnung', () => {
    expect(zeigeAbweichenderEmpfaenger(vorschau())).toBe(false)
    expect(zeigeAbweichenderEmpfaenger(vorschau({ hindernisse: [hinweis('empfaenger_fremd', 'x')], ausfuehrbar: false }))).toBe(true)
    expect(zeigeAbweichenderEmpfaenger(vorschau({ warnungen: [hinweis('empfaenger_fremd', 'x', 'warnung')] }))).toBe(true)
  })
})

describe('Kontoumsätze', () => {
  it('normalisiert IBANs und erkennt offene Ausgänge/Eingänge nur mit offenem Status', () => {
    expect(normalisiereIban('de02 1203 0000 0000 2020 51')).toBe('DE02120300000000202051')
    expect(istOffenerAusgang(umsatz())).toBe(true)
    expect(istOffenerAusgang(umsatz({ status: 'verbucht' }))).toBe(false)
    expect(istOffenerAusgang(umsatz({ betrag: '50.00' }))).toBe(false)
    expect(istOffenerEingang(umsatz({ betrag: '50.00', status: 'vorschlag' }))).toBe(true)
    expect(istOffenerEingang(umsatz({ betrag: '50.00', status: 'storniert' }))).toBe(false)
  })

  it('IBAN-Treffer über Mieter-IBAN oder Erkennung; Ausgänge: Treffer zuerst, dann neueste zuerst; Eingänge und Verbuchte fehlen', () => {
    const k = konto()
    expect(istIbanTreffer(umsatz(), k)).toBe(true)
    expect(istIbanTreffer(umsatz({ auftraggeber_iban: 'DE99' }), k)).toBe(false)
    expect(istIbanTreffer(umsatz({ auftraggeber_iban: 'DE99', erkannt_personenkonto: 'pk1' }), k)).toBe(true)
    const liste = [
      umsatz({ id: 'neu-fremd', auftraggeber_iban: 'DE99', buchungsdatum: '2026-12-15' }),
      umsatz({ id: 'alt-treffer', buchungsdatum: '2026-12-01' }),
      umsatz({ id: 'neu-treffer', buchungsdatum: '2026-12-10' }),
      umsatz({ id: 'eingang', betrag: '50.00' }),
      umsatz({ id: 'verbucht', status: 'verbucht' }),
    ]
    const r = ausgangsKandidaten(liste, k)
    expect(r.map(x => x.buchung.id)).toEqual(['neu-treffer', 'alt-treffer', 'neu-fremd'])
    expect(r.map(x => x.treffer)).toEqual([true, true, false])
  })

  it('Rücklauf-Kandidaten: offene Eingänge über genau den Auszahlungsbetrag, nicht vor dem Auszahlungsdatum, IBAN-Treffer zuerst', () => {
    const a = auszahlung()
    const liste = [
      umsatz({ id: 'passt-fremd', betrag: '50.00', auftraggeber_iban: 'DE99', buchungsdatum: '2026-12-12' }),
      umsatz({ id: 'passt', betrag: '50.00', buchungsdatum: '2026-12-14' }),
      umsatz({ id: 'anderer-betrag', betrag: '49.99', buchungsdatum: '2026-12-14' }),
      umsatz({ id: 'zu-frueh', betrag: '50.00', buchungsdatum: '2026-12-09' }),
      umsatz({ id: 'ausgang', betrag: '-50.00', buchungsdatum: '2026-12-14' }),
    ]
    expect(ruecklaufKandidaten(liste, a).map(x => x.buchung.id)).toEqual(['passt', 'passt-fremd'])
  })
})

describe('Mieterkonto-Anzeige', () => {
  it('Guthaben = Summe der aktiven Zahlungszeilen mit Guthaben; storniert und zurückgegeben zählen nicht', () => {
    const pos = [
      zahlungsZeile({ guthaben: 50.1 }),
      zahlungsZeile({ id: 'b2', zahlung_id: 'z2', guthaben: 20.2 }),
      zahlungsZeile({ id: 'b3', zahlung_id: 'z3', guthaben: 99, storniert: true, status: 'storniert' }),
      zahlungsZeile({ id: 'b4', zahlung_id: 'z4', guthaben: 77, status: 'zurueckgegeben' }),
      auszahlungsZeile(),
    ]
    expect(summeGuthaben(pos)).toBeCloseTo(70.3, 2)
    expect(summeGuthaben(undefined)).toBe(0)
  })

  it('Knopf „Guthaben auszahlen“ nur bei Guthaben > 0', () => {
    expect(kannGuthabenAuszahlen([zahlungsZeile({ guthaben: 0 })])).toBe(false)
    expect(kannGuthabenAuszahlen([zahlungsZeile({ guthaben: 0.01 })])).toBe(true)
    expect(kannGuthabenAuszahlen([])).toBe(false)
  })

  it('erkennt Auszahlungszeilen und formatiert „ausgezahlt“ nur bei Betrag > 0', () => {
    expect(istAuszahlungsZeile(auszahlungsZeile())).toBe(true)
    expect(istAuszahlungsZeile(zahlungsZeile())).toBe(false)
    expect(ausgezahltText({ betrag_ausgezahlt: 0 })).toBeNull()
    expect(ausgezahltText({})).toBeNull()
    expect(ausgezahltText({ betrag_ausgezahlt: 50 })).toMatch(/^ausgezahlt 50,00/)
  })

  it('Abstimmungstitel mit Differenz nur bei Abweichung', () => {
    expect(abstimmungTitel({ kennung: 'A-GA1a', titel: 'Cache', betrag: '0.00' })).toBe('A-GA1a Cache')
    expect(abstimmungTitel({ kennung: 'A-GA1b', titel: 'Hauptbuch', betrag: '-5.00' })).toMatch(/^A-GA1b Hauptbuch: Differenz .*5,00/)
  })
})
