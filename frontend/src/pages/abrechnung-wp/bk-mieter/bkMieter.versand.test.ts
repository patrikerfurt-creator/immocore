import { describe, it, expect } from 'vitest'
import {
  HINWEIS_GRUPPE, HINWEIS_AKTION, HINWEIS_ZUSATZ, backendAmpelGilt, bkFehler, bkFehlerText, fristAmpelAnzeige, idsBereit, idsVersendbar, ohneVertragPraefix,
  pdfErzeugenFreigabe, rechnungsnummerAnzeige, vermieterLuecken, versandFreigabe, versandManuellFehler, versandManuellFreigabe, versandSperrgrund, versandZeilen,
  zugangEingabeFehler, zugangFreigabe,
} from './bkMieter'
import { detail, fristampelDaten, hinweis, mieterVerbucht, versandMieter, versandvorschau } from './bkMieter.testdaten'

const sperre = { aktiv: true, ust_aktiv: true, folgestellen_fertig: false, frei: false, grund: 'Die BK-Abrechnung ist technisch gesperrt.' }

describe('Fristampel des Backends', () => {
  it('Kurztexte je Code; knapp/naht mit Resttagen, Backend-Text bleibt erhalten', () => {
    expect(fristAmpelAnzeige(fristampelDaten({ zustand: 'rot', code: 'frist_abgelaufen', text: 'Abgelaufen.' }))).toMatchObject({ zustand: 'rot', kurz: 'Frist abgelaufen', text: 'Abgelaufen.' })
    expect(fristAmpelAnzeige(fristampelDaten({ zustand: 'rot', code: 'frist_knapp', tage_bis_frist: 9 })).kurz).toBe('Frist knapp (noch 9 Tage)')
    expect(fristAmpelAnzeige(fristampelDaten({ zustand: 'gelb', code: 'frist_naht', tage_bis_frist: 1 })).kurz).toBe('Frist naht (noch 1 Tag)')
    expect(fristAmpelAnzeige(fristampelDaten({ zustand: 'rot', code: 'zugang_nach_frist' })).kurz).toBe('Zugang nach Frist')
    expect(fristAmpelAnzeige(fristampelDaten({ zustand: 'info', code: 'keine_ausschlussfrist' })).zustand).toBe('info')
    expect(fristAmpelAnzeige(fristampelDaten({ zustand: 'keine', code: 'unbekannt', text: 'Eigener Text.' })).kurz).toBe('Eigener Text.')
  })
  it('die Backend-Ampel gilt nur ab verbucht/versendet', () => {
    const f = fristampelDaten()
    expect(backendAmpelGilt({ status: 'verbucht', fristampel: f })).toBe(true)
    expect(backendAmpelGilt({ status: 'versendet', fristampel: f })).toBe(true)
    expect(backendAmpelGilt({ status: 'geprueft', fristampel: f })).toBe(false)
    expect(backendAmpelGilt({ status: 'verbucht' })).toBe(false)
  })
})

describe('Sperre ohne Umgehung', () => {
  it('versandSperrgrund: frei = null, sonst der Grund des Backends', () => {
    expect(versandSperrgrund(undefined)).toBeNull()
    expect(versandSperrgrund({ ...sperre, frei: true, grund: null })).toBeNull()
    expect(versandSperrgrund(sperre)).toBe('Die BK-Abrechnung ist technisch gesperrt.')
    expect(versandSperrgrund({ ...sperre, grund: null })).toContain('gesperrt')
  })
  it('pdfErzeugenFreigabe: nur verbucht/versendet, Schalter frei, USt-Schalter bei Steuerpflicht, sonst nur wenn PDFs fehlen', () => {
    const ma = mieterVerbucht()
    const frei = { ...sperre, frei: true, grund: null, folgestellen_fertig: true }
    expect(pdfErzeugenFreigabe(detail({ status: 'geprueft', mieterabrechnungen: [ma] }), frei).erlaubt).toBe(false)
    expect(pdfErzeugenFreigabe(detail({ status: 'verbucht', mieterabrechnungen: [ma] }), undefined).grund).toBe('Schalterstand wird geladen…')
    expect(pdfErzeugenFreigabe(detail({ status: 'verbucht', mieterabrechnungen: [ma] }), sperre)).toEqual({ erlaubt: false, grund: sperre.grund })
    const steuer = mieterVerbucht({ umsatzsteuer_option: true })
    expect(pdfErzeugenFreigabe(detail({ status: 'verbucht', mieterabrechnungen: [steuer] }), { ...frei, ust_aktiv: false }).grund).toContain('MIET_BK_ABRECHNUNG_UST_AKTIV')
    expect(pdfErzeugenFreigabe(detail({ status: 'verbucht', mieterabrechnungen: [ma] }), { ...frei, ust_aktiv: false }).erlaubt).toBe(true)
    const fertig = mieterVerbucht({ dokument: { id: 'd1', dateiname: 'a.pdf', sha256: 'x' } })
    expect(pdfErzeugenFreigabe(detail({ status: 'versendet', mieterabrechnungen: [fertig] }), frei).grund).toBe('Alle finalen PDFs sind bereits erzeugt.')
  })
  it('versandFreigabe: Schalter, globale Hindernisse, Zustände bereit/vorbereitet', () => {
    expect(versandFreigabe(undefined, 'versenden').erlaubt).toBe(false)
    expect(versandFreigabe(versandvorschau({ schalter: sperre }), 'vorbereiten')).toEqual({ erlaubt: false, grund: sperre.grund })
    expect(versandFreigabe(versandvorschau({ status: 'berechnet' }), 'vorbereiten').erlaubt).toBe(false)
    expect(versandFreigabe(versandvorschau({ hindernisse: [hinweis('vorlage_fehlt')] }), 'vorbereiten')).toEqual({ erlaubt: false, grund: 'Meldung zu vorlage_fehlt' })
    expect(versandFreigabe(versandvorschau(), 'vorbereiten').erlaubt).toBe(true)
    expect(versandFreigabe(versandvorschau(), 'versenden').erlaubt).toBe(false)
    const vorbereitet = versandvorschau({ mieter: [versandMieter({ zustand: 'vorbereitet', schreiben: { id: 's1', nummer: 'S-1', status: 'zur_pruefung', kanal: 'brief' } })] })
    expect(versandFreigabe(vorbereitet, 'versenden').erlaubt).toBe(true)
    expect(versandFreigabe(vorbereitet, 'vorbereiten').erlaubt).toBe(false)
  })
  it('ids: bereit bzw. versendbar (nur Schreiben, die der Versand noch anstoßen kann)', () => {
    const v = versandvorschau({
      mieter: [
        versandMieter({ mieterabrechnung: 'a', zustand: 'bereit' }),
        versandMieter({ mieterabrechnung: 'b', zustand: 'vorbereitet', schreiben: { id: 's', nummer: 'S', status: 'versand_fehlgeschlagen', kanal: 'email' } }),
        versandMieter({ mieterabrechnung: 'c', zustand: 'vorbereitet', schreiben: { id: 't', nummer: 'T', status: 'entwurf', kanal: 'brief' } }),
        versandMieter({ mieterabrechnung: 'd', zustand: 'versendet' }),
        versandMieter({ mieterabrechnung: 'e', zustand: 'blockiert' }),
      ],
    })
    expect(idsBereit(v)).toEqual(['a'])
    expect(idsVersendbar(v)).toEqual(['b'])
  })
})

describe('manueller Versand und Zugang: Freigaben und Eingaben', () => {
  it('Versandvermerk nur ohne vermerkten Versand und mit finalem PDF', () => {
    const pdf = { id: 'd', dateiname: 'a.pdf', sha256: 'x' }
    expect(versandManuellFreigabe({ versendet_am: null, dokument: pdf }, 'verbucht').erlaubt).toBe(true)
    expect(versandManuellFreigabe({ versendet_am: '2027-03-01T11:00:00Z', dokument: pdf }, 'verbucht').grund).toBe('Der Versand ist bereits vermerkt.')
    expect(versandManuellFreigabe({ versendet_am: null, dokument: null }, 'verbucht').grund).toBe('Zuerst das finale PDF erzeugen.')
    expect(versandManuellFreigabe({ versendet_am: null, dokument: pdf }, 'geprueft').erlaubt).toBe(false)
  })
  it('Zugang: ein gesetzter Zugang ist nur für Superuser änderbar', () => {
    expect(zugangFreigabe({ zugang_am: null }, 'verbucht', false)).toMatchObject({ erlaubt: true, aendern: false })
    expect(zugangFreigabe({ zugang_am: '2027-03-05' }, 'verbucht', false)).toMatchObject({ erlaubt: false, aendern: true })
    expect(zugangFreigabe({ zugang_am: '2027-03-05' }, 'verbucht', true)).toMatchObject({ erlaubt: true, aendern: true })
    expect(zugangFreigabe({ zugang_am: null }, 'entwurf', true).erlaubt).toBe(false)
  })
  it('Zugangsprüfung: Erstsetzen braucht einen Nachweis, Ändern mindestens 10 Zeichen Begründung, Zukunft nie', () => {
    const o = { aendern: false, heute: '2027-06-01' }
    expect(zugangEingabeFehler({ datum: '', nachweis: 'x' }, o)).toContain('Zugangsdatum')
    expect(zugangEingabeFehler({ datum: '2027-06-02', nachweis: 'x' }, o)).toContain('Zukunft')
    expect(zugangEingabeFehler({ datum: '2027-06-01', nachweis: '  ' }, o)).toContain('Nachweis')
    expect(zugangEingabeFehler({ datum: '2027-06-01', nachweis: 'Rückschein' }, o)).toBeNull()
    expect(zugangEingabeFehler({ datum: '2027-06-01', nachweis: 'zu kurz' }, { ...o, aendern: true })).toContain('mindestens 10 Zeichen')
    expect(zugangEingabeFehler({ datum: '2027-06-01', nachweis: 'Irrtum bei der Erfassung' }, { ...o, aendern: true })).toBeNull()
  })
  it('Versandvermerk: Datum nicht in der Zukunft, Nachweis Pflicht', () => {
    expect(versandManuellFehler({ datum: '2027-06-02', nachweis: 'x' }, '2027-06-01')).toContain('Zukunft')
    expect(versandManuellFehler({ datum: '2027-06-01', nachweis: ' ' }, '2027-06-01')).toContain('Nachweis')
    expect(versandManuellFehler({ datum: '2027-06-01', nachweis: 'Beleg' }, '2027-06-01')).toBeNull()
  })
})

describe('Fehlertexte 409/403 des Versands', () => {
  const axiosFehler = (status: number, data: unknown) => ({ response: { status, data } })
  it('schreiben_offen, versand_vorhanden, schreiben_fehlt bekommen einen verständlichen Zusatz', () => {
    expect(bkFehlerText(bkFehler(axiosFehler(409, { error: 'Es gibt ein offenes Anschreiben.', code: 'schreiben_offen' })))).toContain('erst versenden oder in der Korrespondenz verwerfen')
    expect(bkFehlerText(bkFehler(axiosFehler(409, { error: 'Versand bereits vermerkt.', code: 'versand_vorhanden' })))).toContain('lässt sich nicht mehr ändern')
    expect(bkFehlerText(bkFehler(axiosFehler(409, { error: 'Kein Anschreiben.', code: 'schreiben_fehlt' })))).toContain('zuerst den Versand vorbereiten')
  })
  it('403 im Kontext Zugang nennt die Superuser-Regel statt der Fristausnahme', () => {
    const f = bkFehler(axiosFehler(403, { error: 'Ein bereits erfasster Zugang darf nur ein Administrator (Superuser) ändern.' }))
    const text = bkFehlerText(f, 'zugang')
    expect(text).toContain('Superuser')
    expect(text).not.toContain('Ausnahme')
    expect(bkFehlerText(f)).toContain('Nur ein Administrator darf diese Ausnahme erteilen.')
  })
  it('Codes werden gesammelt: die Hindernisliste (kein_zugang_vorschlag) bleibt am Fehler', () => {
    const f = bkFehler(axiosFehler(400, { error: 'Nicht möglich.', hindernisse: [hinweis('kein_zugang_vorschlag')] }))
    expect(f.hindernisse.map(h => h.code)).toEqual(['kein_zugang_vorschlag'])
  })
})

describe('Anzeige-Helfer', () => {
  it('Rechnungsnummer nur bei steuerpflichtig', () => {
    expect(rechnungsnummerAnzeige({ umsatzsteuer_option: true, rechnungsnummer: 'BK2026-MV-1-V1' })).toBe('BK2026-MV-1-V1')
    expect(rechnungsnummerAnzeige({ umsatzsteuer_option: false, rechnungsnummer: 'BK2026-MV-1-V1' })).toBeNull()
    expect(rechnungsnummerAnzeige({ umsatzsteuer_option: true, rechnungsnummer: null })).toBeNull()
  })
  it('Vertrags-Präfix der Backend-Meldung entfällt', () => {
    expect(ohneVertragPraefix('Vertrag MV-H1-0001: Das Mietverhältnis ist beendet.')).toBe('Das Mietverhältnis ist beendet.')
    expect(ohneVertragPraefix('Ohne Präfix.')).toBe('Ohne Präfix.')
  })
  it('versandZeilen verbindet Detail und Versandvorschau über die Mieterabrechnungs-ID', () => {
    const a = detail({ mieterabrechnungen: [mieterVerbucht({ id: 'ma1' }), mieterVerbucht({ id: 'ma2' })] })
    const z = versandZeilen(a, versandvorschau({ mieter: [versandMieter({ mieterabrechnung: 'ma2', kanal: 'email' })] }))
    expect(z[0].v).toBeNull()
    expect(z[1].v?.kanal).toBe('email')
    expect(versandZeilen(a, undefined).every(x => x.v === null)).toBe(true)
  })
  it('Vermieter-Lücken: Name, Anschrift, Steuernummer ODER USt-IdNr.', () => {
    expect(vermieterLuecken({})).toEqual(['name', 'anschrift', 'steuernummer'])
    expect(vermieterLuecken({ vermieter_name: 'X GmbH', vermieter_anschrift: ' ', vermieter_ust_idnr: 'DE123' })).toEqual(['anschrift'])
    expect(vermieterLuecken({ vermieter_name: 'X', vermieter_anschrift: 'Weg 1', vermieter_steuernummer: '12/345' })).toEqual([])
  })
  it('vermieter_steuerangaben_fehlen: Gruppe Verbuchung, Aktion Objekt, Zusatztext', () => {
    expect(HINWEIS_GRUPPE.vermieter_steuerangaben_fehlen).toBe('verbuchung')
    expect(HINWEIS_AKTION.vermieter_steuerangaben_fehlen).toBe('objekt')
    expect(HINWEIS_ZUSATZ.vermieter_steuerangaben_fehlen).toContain('steuerpflichtige BK-Abrechnungen benötigt')
  })
})
