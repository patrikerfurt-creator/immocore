import type {
  AuszahlungEingabe, AuszahlungHinweis, AuszahlungSchalter, AuszahlungVorschau, MietGuthabenAuszahlung,
} from '../../../api/mietGuthabenAuszahlung'
import { apiFehler } from '../../../api/fehler'
import type { BankBuchung, BankBuchungStatus, KontoauszugPosition, PersonenkontoSaldo } from '../../../types'
import { fehlerStatus, heuteIso, kautionBetragEingabe, kautionEuro } from '../mietKaution'

/**
 * Helfer der Guthaben-Auszahlung an Mieter (GA-4): zentrale Texte zu Hindernis-/Warn-/Fehlercodes des Backends, Eingabeprüfung,
 * Schalterbanner, Kontoumsatz-Auswahl und Anzeige-Helfer am Mieterkonto. Keine Fachlogik: Entscheidungen trifft das Backend,
 * hier steht nur, wie sie verständlich angezeigt werden.
 */

export const MIN_BEGRUENDUNG = 10

// ---------------------------------------------------------------------------
// Texte
// ---------------------------------------------------------------------------

export interface HinweisText {
  titel: string
  /** Erklärung (wird verwendet, wenn das Backend keine eigene Meldung mitliefert). */
  text: string
  /** Was der Benutzer tun kann. */
  hinweis?: string
}

/** Texte je Code (Hindernisse, Warnungen und Fehlercodes der Guthaben-Auszahlung); die Meldung des Backends nennt die Zahlen, dieser Text das Warum und Was-tun. */
export const HINWEIS_TEXTE: Record<string, HinweisText> = {
  // --- Schalter / Freigabe
  schalter_aus: {
    titel: 'Noch nicht freigegeben',
    text: 'Die Guthaben-Auszahlung ist auf diesem System nicht freigegeben. Vorschau und Liste sind möglich, Buchen und Stornieren nicht.',
  },
  ust_schalter_aus: {
    titel: 'Steuerpflichtiger Vertrag: noch nicht freigegeben',
    text: 'Guthaben aus Überzahlungen auf einem Vertrag mit Umsatzsteuer-Option darf auf diesem System noch nicht ausgezahlt werden. '
      + 'Dafür gibt es einen eigenen Schalter; die steuerliche Behandlung (Anzahlung bzw. Berichtigung der Umsatzsteuer, Steuerberater-Frage SB-A) ist noch offen.',
    hinweis: 'Gutschriften aus der BK-Abrechnung sind davon ausgenommen. Überzahlungen bitte stattdessen auf offene Posten verrechnen.',
  },
  // --- Konflikte (409)
  veraltet: {
    titel: 'Vorschau veraltet',
    text: 'Die Daten haben sich seit der Vorschau geändert.',
    hinweis: 'Bitte die Vorschau prüfen und erneut bestätigen.',
  },
  ku_verbucht: {
    titel: 'Kontoumsatz bereits verbucht',
    text: 'Dieser Kontoumsatz ist bereits anderweitig verbucht.',
    hinweis: 'Bitte einen anderen offenen Ausgang wählen.',
  },
  bereits_storniert: {
    titel: 'Bereits storniert',
    text: 'Die Guthaben-Auszahlung ist bereits storniert.',
  },
  quelle_nicht_aktiv: {
    titel: 'Quellzahlung nicht mehr aktiv',
    text: 'Eine Zahlung, aus der ausgezahlt wurde, ist nicht mehr aktiv (storniert oder zurückgegeben, z. B. durch eine Rücklastschrift). '
      + 'Die Auszahlung kann deshalb nicht mehr storniert werden.',
    hinweis: 'Die Folgen einer Rücklastschrift nach Auszahlung zeigt der Saldo des Mieterkontos (Forderung); bitte mit dem Mieter klären.',
  },
  idempotenz_konflikt: {
    titel: 'Doppelt gesendet',
    text: 'Dieselbe Buchung wurde gleichzeitig ein zweites Mal gesendet.',
    hinweis: 'Bitte die Liste der Auszahlungen prüfen, bevor erneut gebucht wird.',
  },
  idempotenz_fremd: {
    titel: 'Idempotenzschlüssel gehört zu einem anderen Konto',
    text: 'Der Schlüssel dieses Vorgangs wurde bereits für ein anderes Mieterkonto verwendet.',
    hinweis: 'Bitte den Dialog schließen und neu öffnen.',
  },
  integritaetskonflikt: {
    titel: 'Datenbankregel verletzt',
    text: 'Die Auszahlung verletzt eine Datenbankregel und wurde nicht gebucht (z. B. gleichzeitige Änderung des Guthabens).',
    hinweis: 'Bitte die Vorschau neu laden und erneut prüfen.',
  },
  // --- Eingabe / Vorschau-Hindernisse
  vorschau_hash_fehlt: { titel: 'Vorschau fehlt', text: 'Gebucht wird nur nach einer aktuellen Vorschau.', hinweis: 'Bitte zuerst die Vorschau erstellen.' },
  benutzer_fehlt: { titel: 'Benutzer fehlt', text: 'Für die Buchung ist ein angemeldeter Benutzer erforderlich.' },
  betrag_ungueltig: { titel: 'Betrag ungültig', text: 'Der Betrag muss größer als 0 sein und höchstens zwei Nachkommastellen haben.' },
  datum_ungueltig: { titel: 'Datum ungültig', text: 'Das Datum ist nicht lesbar.' },
  betrag_fehlt: { titel: 'Betrag fehlt', text: 'Bitte den Auszahlungsbetrag angeben.' },
  datum_fehlt: { titel: 'Datum fehlt', text: 'Bitte das Auszahlungsdatum angeben.' },
  kein_mieterkonto: {
    titel: 'Kein Mieterkonto',
    text: 'Guthaben-Auszahlungen gibt es nur für Mieterkonten mit Mietvertrag (Zinshaus/Sondereigentum).',
  },
  datum_zukunft: {
    titel: 'Datum in der Zukunft',
    text: 'Die Überweisung muss bereits ausgeführt sein: das Datum darf nicht in der Zukunft liegen.',
  },
  grund_fehlt: {
    titel: 'Begründung fehlt',
    text: `Hier ist eine Begründung mit mindestens ${MIN_BEGRUENDUNG} Zeichen erforderlich.`,
  },
  ku_nicht_offen: {
    titel: 'Kontoumsatz nicht offen',
    text: 'Der Kontoumsatz hat einen Status, in dem er nicht mehr gebucht werden kann.',
  },
  ku_fremdes_objekt: { titel: 'Kontoumsatz eines anderen Objekts', text: 'Der Kontoumsatz gehört nicht zum Objekt dieses Mieterkontos.' },
  ku_kein_ausgang: {
    titel: 'Kein Ausgang',
    text: 'Eine Guthaben-Auszahlung braucht eine Überweisung an den Mieter (negativer Betrag).',
    hinweis: 'Eingänge bitte als Zahlung buchen.',
  },
  ku_betrag_abweichend: {
    titel: 'Betrag weicht vom Kontoumsatz ab',
    text: 'Mit Kontoumsatz gilt der Betrag der Überweisung; eine Aufteilung ist hier nicht möglich.',
  },
  ku_datum_abweichend: { titel: 'Datum weicht vom Kontoumsatz ab', text: 'Bei einem Kontoumsatz gilt das Datum des Umsatzes.' },
  wj_fehlt: { titel: 'Wirtschaftsjahr fehlt', text: 'Für das Datum der Auszahlung gibt es kein Wirtschaftsjahr.' },
  wj_geschlossen: {
    titel: 'Wirtschaftsjahr abgeschlossen',
    text: 'Das Wirtschaftsjahr der Auszahlung ist abgeschlossen; es kann nicht mehr gebucht werden.',
  },
  wj_fehlt_oder_geschlossen: {
    titel: 'Wirtschaftsjahr nicht offen',
    text: 'Für das Datum der Gegenbuchung fehlt ein offenes Wirtschaftsjahr.',
  },
  konto_fehlt: {
    titel: 'Bankkonto fehlt',
    text: 'Im Wirtschaftsjahr der Auszahlung wurde kein passendes Bank-Sachkonto gefunden.',
  },
  bank_ungueltig: {
    titel: 'Bankkonto ungültig',
    text: 'Als Bankkonto sind nur Bank-Sachkonten (18xxx) und die Kasse erlaubt, nie Verrechnungs- oder Steuerkonten.',
  },
  bank_kautionskonto: {
    titel: 'Kautionskonto nicht erlaubt',
    text: 'Das Bankkonto gehört zu einer Mietkaution (Treuhand-Kautionskonto). Mieterguthaben darf nicht vom Kautionskonto ausgezahlt werden.',
    hinweis: 'Bitte vom Bewirtschaftungskonto buchen bzw. die Kaution über die Kautionsrückzahlung abwickeln.',
  },
  empfaenger_fremd: {
    titel: 'Empfänger-IBAN gehört nicht zum Mieter',
    text: 'Die Gegen-IBAN des Kontoumsatzes ist keinem Konto dieses Mieters zugeordnet.',
    hinweis: `Nur mit einer Begründung (mindestens ${MIN_BEGRUENDUNG} Zeichen) zulässig, z. B. Konto des Ehepartners oder neues Konto des Mieters.`,
  },
  offene_posten: {
    titel: 'Fällige offene Posten',
    text: 'Der Mieter hat fällige offene Posten. Das Guthaben sollte zuerst verrechnet werden.',
    hinweis: 'Eine Auszahlung trotzdem nur mit ausdrücklicher Bestätigung (Aufrechnung geprüft).',
  },
  zahlung_nicht_auszahlbar: {
    titel: 'Zahlung nicht auszahlbar',
    text: 'Die gewählte Zahlung gehört nicht zu diesem Mieterkonto, ist nicht aktiv oder hat kein Guthaben.',
  },
  quelle_kaution: {
    titel: 'Kaution nicht auszahlbar',
    text: 'Ein Teil des Guthabens gehört zu einer Mietkaution (Verrechnung/Einbehalt bzw. Mietanteil einer aufgeteilten Überweisung) und ist hier nicht auszahlbar.',
    hinweis: 'Kautionen zahlen Sie über die Kautionsrückzahlung zurück.',
  },
  datum_vor_quelle: {
    titel: 'Zahlung liegt nach dem Auszahlungsdatum',
    text: 'Guthaben aus Zahlungen nach dem Auszahlungsdatum kann nicht zu diesem Datum ausgezahlt werden.',
  },
  lastschrift_erstattungsfrist: {
    titel: 'Lastschrift: Erstattungsfrist läuft',
    text: 'Guthaben aus einer Lastschrift ist erst 56 Tage nach dem Einzug auszahlbar (Erstattungsfrist der SEPA-Lastschrift).',
    hinweis: 'Bitte nach Ablauf der Frist erneut versuchen.',
  },
  betrag_ueber_guthaben: {
    titel: 'Betrag über dem Guthaben',
    text: 'Der Betrag übersteigt das zum Datum auszahlbare Guthaben.',
    hinweis: 'Betrag verringern oder ein späteres Datum wählen.',
  },
  va_zeitraum_verbucht: {
    titel: 'Voranmeldung abgeschlossen',
    text: 'Der Zeitraum ist per Umsatzsteuer-Voranmeldung abgeschlossen; das Guthaben dieses steuerpflichtigen Vertrags kann dort nicht ausgezahlt werden.',
    hinweis: 'Zuerst die Voranmeldung stornieren.',
  },
  // --- Warnungen
  ohne_kontoumsatz: {
    titel: 'Ohne Kontoumsatz',
    text: 'Ohne Kontoumsatz gebucht: den Kontoumsatz dieser Überweisung später NICHT zusätzlich buchen (sonst wäre die Auszahlung doppelt erfasst).',
  },
  konto_archiviert: { titel: 'Konto archiviert', text: 'Das Mieterkonto ist archiviert.' },
  vertrag_beendet: { titel: 'Vertrag beendet', text: 'Der Mietvertrag ist beendet (Auszahlung an den ehemaligen Mieter).' },
  // --- Storno mit Rücklauf
  ruecklauf_ungueltig: { titel: 'Rücklauf ungültig', text: 'Der Rücklauf-Kontoumsatz darf nicht der Ausgang der Auszahlung selbst sein.' },
  ruecklauf_betrag_abweichend: {
    titel: 'Rücklauf-Betrag weicht ab',
    text: 'Der Rücklauf muss ein Eingang über genau den Auszahlungsbetrag sein.',
  },
  ruecklauf_datum: { titel: 'Rücklauf vor der Auszahlung', text: 'Der Rücklauf darf nicht vor dem Auszahlungsdatum liegen.' },
  ruecklauf_bank_abweichend: {
    titel: 'Rücklauf auf anderem Bankkonto',
    text: 'Der Rücklauf-Eingang liegt auf einem anderen Bankkonto als die Auszahlung; die Gegenbuchung würde auf das falsche Konto gehen.',
    hinweis: 'Bitte einen Eingang auf demselben Bankkonto wählen oder ohne Rücklauf stornieren (der Ausgang wird dann wieder offen).',
  },
  ruecklauf_iban_abweichend: {
    titel: 'Rücklauf-IBAN weicht ab',
    text: 'Die IBAN des Rücklaufs passt nicht zur Empfänger-IBAN der Auszahlung.',
    hinweis: 'Bitte prüfen, ob es wirklich der Rücklauf dieser Überweisung ist.',
  },
}

/** Anzeigefertige Fassung eines Hindernisses/einer Warnung: Backend-Meldung bevorzugt (nennt Beträge/Daten), sonst der zentrale Text. */
export interface HinweisAnzeige {
  code: string
  titel: string
  text: string
  hinweis?: string
}

export function hinweisAnzeige(h: Pick<AuszahlungHinweis, 'code' | 'meldung'>): HinweisAnzeige {
  const z = HINWEIS_TEXTE[h.code]
  return {
    code: h.code,
    titel: z?.titel ?? h.code,
    text: (h.meldung && h.meldung.trim()) || z?.text || h.code,
    hinweis: z?.hinweis,
  }
}

export const hindernisse = (v: Pick<AuszahlungVorschau, 'hindernisse'> | null | undefined): HinweisAnzeige[] =>
  (v?.hindernisse ?? []).map(hinweisAnzeige)
export const warnungen = (v: Pick<AuszahlungVorschau, 'warnungen'> | null | undefined): HinweisAnzeige[] =>
  (v?.warnungen ?? []).map(hinweisAnzeige)

/** Hinweis am Dialog bei steuerpflichtigem Vertrag (gilt schon vor der Vorschau). */
export const UST_VERTRAG_HINWEIS =
  'Dieser Vertrag hat die Umsatzsteuer-Option. Gutschriften aus der BK-Abrechnung können ausgezahlt werden; Guthaben aus Überzahlungen '
  + '(Miete, Lastschrift, Einzahlung) nur, wenn der eigene Schalter für steuerpflichtige Verträge freigegeben ist. '
  + 'Die steuerliche Behandlung (Anzahlung bzw. Berichtigung der Umsatzsteuer, Steuerberater-Frage SB-A) ist noch offen.'

export const UST_NOETIG_HINWEIS =
  'Das Guthaben stammt (auch) aus Zahlungen auf einem Vertrag mit Umsatzsteuer-Option. Es wird keine Umsatzsteuer gebucht; '
  + 'die Behandlung ist mit dem Steuerberater abzustimmen (Frage SB-A).'

export const OHNE_KONTOUMSATZ_HINWEIS =
  'Ohne Kontoumsatz buchen Sie eine bereits ausgeführte Überweisung nur mit Begründung. Den Kontoumsatz dieser Überweisung später NICHT zusätzlich buchen.'

export const DOKUMENTATION_HINWEIS =
  'Die Auszahlung dokumentiert eine bereits ausgeführte Überweisung an den Mieter; es wird keine Überweisung ausgelöst.'

export const STORNO_HINWEIS =
  'Das Storno korrigiert eine Fehlbuchung (der Kontoumsatz wird wieder zur Buchung freigegeben) oder bucht den Rücklauf einer Überweisung gegen '
  + '(der Rücklauf-Eingang wird mit der Gegenbuchung verbucht, der Ausgang bleibt verbucht). Möglich nur, solange alle Quellzahlungen aktiv sind.'

export function bestaetigungText(ohneKontoumsatz: boolean): string {
  return ohneKontoumsatz
    ? 'Ich bestätige, dass die Überweisung bereits ausgeführt wurde, die Angaben geprüft sind und der Kontoumsatz später nicht zusätzlich gebucht wird.'
    : 'Ich bestätige, dass die Überweisung bereits ausgeführt wurde und die Angaben geprüft sind.'
}

// ---------------------------------------------------------------------------
// Schalter
// ---------------------------------------------------------------------------

/** Text des Sperrbanners; null, wenn frei oder der Stand noch unbekannt ist. Es gibt keine Umgehung: bei `frei` false bleibt Buchen/Stornieren aus. */
export function schalterSperrtext(schalter: AuszahlungSchalter | null | undefined): string | null {
  if (!schalter || schalter.frei) return null
  return schalter.grund || HINWEIS_TEXTE.schalter_aus.text
}

/** Buchen/Stornieren ist nur bei bekanntem, freiem Schalterstand erlaubt (unbekannt = gesperrt). */
export const schalterFrei = (schalter: AuszahlungSchalter | null | undefined): boolean => !!schalter && schalter.frei

// ---------------------------------------------------------------------------
// Fehler
// ---------------------------------------------------------------------------

interface FehlerBody {
  error?: string
  fehlercode?: string
  hindernisse?: AuszahlungHinweis[]
}

const fehlerBody = (e: unknown): FehlerBody => {
  const d = (e as { response?: { data?: unknown } })?.response?.data
  return d && typeof d === 'object' ? (d as FehlerBody) : {}
}

/** Maschinenlesbarer Fehlercode des Backends ('' wenn keiner). */
export const fehlerCode = (e: unknown): string => fehlerBody(e).fehlercode ?? ''

/** 409 `veraltet`: die Vorschau muss neu geladen werden. */
export const istVeraltet = (e: unknown): boolean => fehlerStatus(e) === 409 && fehlerCode(e) === 'veraltet'

/**
 * Lesbarer Text zu einem Fehler der Auszahlungs-API: Hindernisse einzeln mit Titel und Erklärung, sonst die Meldung des Backends
 * mit dem Handlungshinweis zum Fehlercode.
 */
export function auszahlungFehlertext(e: unknown, fallback = 'Die Anfrage ist fehlgeschlagen.'): string {
  const body = fehlerBody(e)
  const liste = (body.hindernisse ?? []).map(hinweisAnzeige)
  if (liste.length > 0) {
    return liste.map(h => `${h.titel}: ${h.text}${h.hinweis ? ` ${h.hinweis}` : ''}`).join('\n')
  }
  const text = apiFehler(e, fallback)
  const code = body.fehlercode ?? ''
  const z = HINWEIS_TEXTE[code]
  if (!z) return text
  if (code === 'schalter_aus') return `${z.titel}: ${text}`
  return z.hinweis ? `${text}\n${z.hinweis}` : text
}

// ---------------------------------------------------------------------------
// Eingabe
// ---------------------------------------------------------------------------

export type AuszahlungModus = 'kontoumsatz' | 'ohne'

export interface AuszahlungFormular {
  personenkontoId: string
  modus: AuszahlungModus
  kontoumsatzId: string
  bankSachkontoId: string
  /** Pflichtbegründung ohne Kontoumsatz. */
  grund: string
  /** Nur ohne Kontoumsatz (sonst gilt der Betrag des Umsatzes). */
  betrag: string
  /** Nur ohne Kontoumsatz (sonst gilt das Datum des Umsatzes). */
  datum: string
  trotzOffenePosten: boolean
  abweichendeBegruendung: string
}

/** Zahl mit zwei Nachkommastellen ohne Gleitkomma-Fehler (Cent). */
const cent = (v: number | string): number => Math.round(Number(v) * 100)

export interface AuszahlungEingabeErgebnis {
  eingabe: AuszahlungEingabe | null
  /** Was noch fehlt (leer = Vorschau möglich). */
  fehlend: string[]
}

/** Baut den Body von Vorschau/Buchen aus dem Formular; `fehlend` benennt, was fehlt. `guthaben` (optional) begrenzt den Betrag ohne Kontoumsatz. */
export function baueAuszahlungEingabe(
  f: AuszahlungFormular, optionen: { guthaben?: number | null; heute?: string } = {},
): AuszahlungEingabeErgebnis {
  const fehlend: string[] = []
  if (!f.personenkontoId) fehlend.push('Bitte ein Mieterkonto wählen.')
  if (f.modus === 'kontoumsatz') {
    if (!f.kontoumsatzId) fehlend.push('Bitte einen ausgehenden Kontoumsatz wählen oder „ohne Kontoumsatz“ buchen.')
  } else {
    const betrag = kautionBetragEingabe(f.betrag)
    if (betrag === null) fehlend.push('Bitte einen gültigen Betrag größer 0 eingeben.')
    else if (optionen.guthaben != null && cent(betrag) > cent(optionen.guthaben)) {
      fehlend.push(`Der Betrag übersteigt das Guthaben (${kautionEuro(optionen.guthaben)}).`)
    }
    if (!f.datum) fehlend.push('Bitte das Datum der Überweisung angeben.')
    else if (f.datum > (optionen.heute ?? heuteIso())) fehlend.push('Das Datum darf nicht in der Zukunft liegen (die Überweisung muss ausgeführt sein).')
    if (!f.bankSachkontoId) fehlend.push('Bitte das Bank-Sachkonto wählen, von dem überwiesen wurde.')
    if (f.grund.trim().length < MIN_BEGRUENDUNG) {
      fehlend.push(`Ohne Kontoumsatz ist eine Begründung mit mindestens ${MIN_BEGRUENDUNG} Zeichen Pflicht.`)
    }
  }
  if (fehlend.length > 0) return { eingabe: null, fehlend }
  const eingabe: AuszahlungEingabe = { personenkonto: f.personenkontoId }
  if (f.modus === 'kontoumsatz') {
    eingabe.kontoumsatz = f.kontoumsatzId
  } else {
    eingabe.betrag = kautionBetragEingabe(f.betrag)
    eingabe.datum = f.datum
    eingabe.bank_sachkonto = f.bankSachkontoId
    eingabe.ohne_kontoumsatz_grund = f.grund.trim()
  }
  if (f.trotzOffenePosten) eingabe.trotz_offener_posten = true
  if (f.abweichendeBegruendung.trim()) eingabe.abweichender_empfaenger_begruendung = f.abweichendeBegruendung.trim()
  return { eingabe, fehlend }
}

/** Das Backend meldet fällige offene Posten (Hindernis oder bestätigte Warnung): Bestätigungsfeld anbieten. */
export function zeigeTrotzOffenePosten(v: AuszahlungVorschau | null | undefined): boolean {
  if (!v) return false
  return [...v.hindernisse, ...v.warnungen].some(h => h.code === 'offene_posten') || Number(v.offene_posten_faellig) > 0
}

/** Das Backend meldet eine fremde Empfänger-IBAN (Hindernis oder begründete Warnung): Begründungsfeld anbieten. */
export function zeigeAbweichenderEmpfaenger(v: AuszahlungVorschau | null | undefined): boolean {
  return !!v && [...v.hindernisse, ...v.warnungen].some(h => h.code === 'empfaenger_fremd')
}

/** Buchen ist nur mit ausführbarer Vorschau und freiem Schalter erlaubt. */
export const vorschauBuchbar = (v: AuszahlungVorschau | null | undefined): boolean => !!v && v.ausfuehrbar && v.schalter.frei

// ---------------------------------------------------------------------------
// Kontoumsätze
// ---------------------------------------------------------------------------

/** Status, in denen ein Kontoumsatz noch offen (buchbar) ist. */
export const KONTOUMSATZ_OFFEN: BankBuchungStatus[] = ['importiert', 'erkannt', 'vorschlag', 'unklar']
/** Wert des Filters `status` der Kontoumsatz-Liste (kommagetrennt). */
export const KONTOUMSATZ_OFFEN_FILTER = KONTOUMSATZ_OFFEN.join(',')

export const normalisiereIban = (iban: string | null | undefined): string => (iban ?? '').replace(/\s+/g, '').toUpperCase()

type UmsatzKern = Pick<BankBuchung, 'betrag' | 'status'>
export const istOffenerAusgang = (b: UmsatzKern): boolean => Number(b.betrag) < 0 && KONTOUMSATZ_OFFEN.includes(b.status)
export const istOffenerEingang = (b: UmsatzKern): boolean => Number(b.betrag) > 0 && KONTOUMSATZ_OFFEN.includes(b.status)

/** IBAN-Treffer eines Ausgangs zum Mieterkonto: Gegen-IBAN gehört dem Mieter oder die Erkennung hat dieses Konto vorgeschlagen. */
export function istIbanTreffer(
  b: Pick<BankBuchung, 'auftraggeber_iban' | 'erkannt_personenkonto' | 'mieter_alternativen'>,
  konto: Pick<PersonenkontoSaldo, 'id' | 'eigentuemer_ibans'>,
): boolean {
  const iban = normalisiereIban(b.auftraggeber_iban)
  if (iban && (konto.eigentuemer_ibans ?? []).some(i => normalisiereIban(i) === iban)) return true
  if (b.erkannt_personenkonto === konto.id) return true
  return (b.mieter_alternativen ?? []).some(a => a.personenkonto_id === konto.id)
}

export interface UmsatzAuswahl {
  buchung: BankBuchung
  treffer: boolean
}

/** Offene Ausgänge für die Auswahl: IBAN-Treffer zuerst, dann neueste zuerst. */
export function ausgangsKandidaten(liste: BankBuchung[], konto?: Pick<PersonenkontoSaldo, 'id' | 'eigentuemer_ibans'> | null): UmsatzAuswahl[] {
  return liste
    .filter(istOffenerAusgang)
    .map(buchung => ({ buchung, treffer: konto ? istIbanTreffer(buchung, konto) : false }))
    .sort((a, b) => Number(b.treffer) - Number(a.treffer) || b.buchung.buchungsdatum.localeCompare(a.buchung.buchungsdatum))
}

/** Passende Rücklauf-Eingänge zu einer Auszahlung: offen, genau der Auszahlungsbetrag, nicht vor dem Auszahlungsdatum; IBAN-Treffer zuerst. */
export function ruecklaufKandidaten(liste: BankBuchung[], a: Pick<MietGuthabenAuszahlung, 'betrag' | 'datum' | 'empfaenger_iban'>): UmsatzAuswahl[] {
  const erwartet = normalisiereIban(a.empfaenger_iban)
  return liste
    .filter(b => istOffenerEingang(b) && cent(b.betrag) === cent(a.betrag) && b.buchungsdatum >= a.datum)
    .map(buchung => ({ buchung, treffer: !!erwartet && normalisiereIban(buchung.auftraggeber_iban) === erwartet }))
    .sort((x, y) => Number(y.treffer) - Number(x.treffer) || x.buchung.buchungsdatum.localeCompare(y.buchung.buchungsdatum))
}

// ---------------------------------------------------------------------------
// Mieterkonto
// ---------------------------------------------------------------------------

/** Zeile „Guthaben-Auszahlung“ im Kontoauszug (Backend: typ 'buchung' mit `auszahlung_id`). */
export const istAuszahlungsZeile = (pos: Pick<KontoauszugPosition, 'auszahlung_id'>): boolean => !!pos.auszahlung_id

/** Guthaben des Mieterkontos: Summe der Guthaben aktiver Zahlungszeilen (nur Anzeige; auszahlbar entscheidet die Vorschau). */
export function summeGuthaben(positionen: KontoauszugPosition[] | undefined): number {
  const c = (positionen ?? [])
    .filter(p => !!p.zahlung_id && !p.storniert && p.status !== 'zurueckgegeben' && (p.guthaben ?? 0) > 0)
    .reduce((s, p) => s + cent(p.guthaben ?? 0), 0)
  return c / 100
}

/** Knopf „Guthaben auszahlen“ nur bei Guthaben > 0. */
export const kannGuthabenAuszahlen = (positionen: KontoauszugPosition[] | undefined): boolean => summeGuthaben(positionen) > 0

/** „ausgezahlt 50,00 €“ an einer Zahlungszeile; null, wenn nichts ausgezahlt wurde. */
export function ausgezahltText(pos: Pick<KontoauszugPosition, 'betrag_ausgezahlt'>): string | null {
  const b = pos.betrag_ausgezahlt ?? 0
  return b > 0 ? `ausgezahlt ${kautionEuro(b)}` : null
}

/** Abstimmung A-GA1: Eintrag mit Differenz. */
export function abstimmungTitel(e: { kennung: string; titel: string; betrag: string | null }): string {
  const diff = e.betrag !== null && e.betrag !== undefined && cent(e.betrag) !== 0 ? `: Differenz ${kautionEuro(e.betrag)}` : ''
  return `${e.kennung} ${e.titel}${diff}`
}

/** Tooltip der gesperrten Zahlungs-Storno-Aktion, solange aus der Zahlung ausgezahlt wurde (Backend: 400, erst die Auszahlung stornieren). */
export const STORNO_ERST_AUSZAHLUNG = 'Aus dieser Zahlung wurde Guthaben ausgezahlt: erst die Guthaben-Auszahlung stornieren'
