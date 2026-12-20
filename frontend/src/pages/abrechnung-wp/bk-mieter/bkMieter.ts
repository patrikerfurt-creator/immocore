import { apiFehler } from '../../../api/fehler'
import type { BKHinweis, BKSchluesselArt } from '../../../api/mietBkStammdaten'
import type {
  BKAbrechnung, BKAbrechnungDetail, BKBuchungsstatus, BKKostenposition, BKKostenpositionEingabe, BKMieterabrechnung, BKQuelle, BKSchalter,
  BKStatus, BKVerbuchungMieter, BKVerbuchungsvorschau, BKFristAmpelDaten, BKFristZustand, BKVersandSchalter, BKVersandMieter, BKVersandZustand,
  BKVersandweg, BKZugangArt, BKZugangArtManuell, BKVersandvorschau,
} from '../../../api/mietBkAbrechnung'
import { heuteIso } from '../../buchhaltung/mietKaution'

/**
 * Reine Darstellungs-, Spiegel- und Eingabe-Helfer der Betriebskostenabrechnung Mieter (Stufe 6e). Keine Fachlogik: Berechnung,
 * Hindernisse, Schalter und Buchungen entscheidet ausschließlich das Backend. Hier stehen Texte, Formatierer, die Verfügbarkeit der
 * Aktionen nach Status (Spiegel der Statusmaschine; das Backend lehnt Verstöße ohnehin ab) und der Aufbau der Eingaben.
 *
 * Steuerfreie Verträge (N71): In `*_netto` steht dort der Brutto-Betrag (Semantik 6b). Das UI zeigt dann nur einen Betrag aus den
 * Brutto-Feldern und nie eine USt-Zahl.
 */

export { heuteIso }

// ---------------------------------------------------------------------------
// Texte
// ---------------------------------------------------------------------------

export const STATUS_LABEL: Record<BKStatus, string> = {
  entwurf: 'Entwurf', berechnet: 'Berechnet', geprueft: 'Geprüft', verbucht: 'Verbucht', versendet: 'Versendet',
  storniert: 'Storniert', ersetzt: 'Ersetzt',
}

export const STATUS_KLASSE: Record<BKStatus, string> = {
  entwurf: 'bg-gray-100 text-gray-700',
  berechnet: 'bg-blue-100 text-blue-800',
  geprueft: 'bg-indigo-100 text-indigo-800',
  verbucht: 'bg-green-100 text-green-800',
  versendet: 'bg-emerald-100 text-emerald-800',
  storniert: 'bg-red-100 text-red-700',
  ersetzt: 'bg-slate-200 text-slate-600',
}

export const SCHLUESSEL_LABEL: Record<BKSchluesselArt, string> = {
  flaeche: 'Wohn-/Nutzfläche', einheiten: 'Je Einheit', personen: 'Personenzahl', mea: 'MEA', direkt: 'Direkt',
  verbrauch: 'Verbrauch', extern: 'Extern (Messdienst)',
}
export const SCHLUESSEL_ARTEN = Object.keys(SCHLUESSEL_LABEL) as BKSchluesselArt[]

export const QUELLE_LABEL: Record<BKQuelle, string> = {
  buchungen: 'aus Buchungen', manuell: 'manuell', extern_heizkosten: 'Heizkosten Messdienst', weg_abrechnung: 'aus WEG-Abrechnung',
}

export const UMLAGE_LABEL = {
  abrechnung: 'Abrechnung', pauschale: 'Pauschale (keine Abrechnung)', keine: 'keine Umlage',
} as const

export const ART_LABEL = { wohnraum: 'Wohnraum', gewerbe: 'Gewerbe' } as const

export const BUCHUNGSSTATUS_LABEL: Record<BKBuchungsstatus, string> = {
  keine: 'nichts zu buchen', offen: 'noch nicht verbucht', nachzahlung: 'Nachzahlung verbucht', erstattung: 'Gutschrift verbucht',
  storniert: 'storniert',
}

export const ZEILE_ART_LABEL = { erloes: 'Erlös', ust: 'Umsatzsteuer', nebenbuch: 'nur Nebenbuch' } as const

export const HINWEIS_GESPERRT_TITEL = 'Verbuchen ist auf diesem System gesperrt'
export const HINWEIS_FRIST =
  'Die Abrechnung muss Wohnraum-Mietern spätestens 12 Monate nach Ende des Abrechnungszeitraums zugehen (§ 556 Abs. 3 BGB); '
  + 'danach ist eine Nachzahlung ausgeschlossen. Guthaben sind immer zu erstatten.'
export const HINWEIS_ABLEITUNG_VERWORFEN =
  'Die Änderung hat die berechneten Mieterabrechnungen verworfen; die Abrechnung steht wieder auf „Entwurf“. Bitte neu berechnen.'

// ---------------------------------------------------------------------------
// Formatierer
// ---------------------------------------------------------------------------

export const bkEuro = (v: string | number | null | undefined) =>
  Number(v ?? 0).toLocaleString('de-DE', { style: 'currency', currency: 'EUR' })

/** ISO-Datum/Zeitstempel -> "TT.MM.JJJJ" (ohne Zeitzonen-Effekte); leer -> "—". */
export function bkDatum(iso: string | null | undefined): string {
  if (!iso) return '—'
  const [j, m, t] = iso.slice(0, 10).split('-')
  return j && m && t ? `${t}.${m}.${j}` : iso
}

export function zeitraumText(von: string, bis: string): string {
  return `${bkDatum(von)} – ${bkDatum(bis)}`
}

/**
 * Betrag aus Eingabe ("1.428,50" / "1428.5") -> "1428.50"; null bei ungültig. Ohne Option muss der Betrag > 0 sein; mit
 * `nullErlaubt` ist auch 0 erlaubt. Negative Beträge sind nie erlaubt.
 */
export function bkBetragEingabe(eingabe: string, opt: { nullErlaubt?: boolean } = {}): string | null {
  const t = eingabe.trim().replace(/\s/g, '')
  if (!t) return null
  const norm = t.includes(',') ? t.replace(/\./g, '').replace(',', '.') : t
  if (!/^\d+(\.\d{1,2})?$/.test(norm)) return null
  const n = Number(norm)
  if (n === 0) return opt.nullErlaubt ? '0.00' : null
  return n.toFixed(2)
}

/** Dezimalstring -> ganze Cent (Rundungsfehler-frei für zweistellige Beträge). */
function cent(v: string | number | null | undefined): number {
  return Math.round(Number(v ?? 0) * 100)
}

/** "Nachzahlung 238,00 €" / "Erstattung 178,50 €" (ohne Vorzeichen) / "ausgeglichen"; gerechnet wird mit `ergebnis_brutto`. */
export function ergebnisText(m: Pick<BKMieterabrechnung, 'ergebnis_brutto'>): string {
  const c = cent(m.ergebnis_brutto)
  if (c > 0) return `Nachzahlung ${bkEuro(c / 100)}`
  if (c < 0) return `Erstattung ${bkEuro(Math.abs(c) / 100)}`
  return 'ausgeglichen'
}

/** "19.00" -> "19 %"; "7.50" -> "7,5 %". */
export function ustSatzText(satz: string | number | null | undefined): string {
  const n = Number(satz ?? 0)
  return `${n.toLocaleString('de-DE', { maximumFractionDigits: 2 })} %`
}

// ---------------------------------------------------------------------------
// Steuerfrei (E5/N71)
// ---------------------------------------------------------------------------

type SteuerAnzeige = { steuerpflichtig: true; netto: string; ust: string; brutto: string } | { steuerpflichtig: false; betrag: string }

export const istSteuerpflichtig = (m: Pick<BKMieterabrechnung, 'umsatzsteuer_option'>) => m.umsatzsteuer_option === true

/** Kosten des Mieters: steuerpflichtig netto/USt/brutto, steuerfrei nur ein Betrag (`kosten_brutto`), nie eine USt-Zahl. */
export function kostenAnzeige(m: BKMieterabrechnung): SteuerAnzeige {
  if (istSteuerpflichtig(m)) return { steuerpflichtig: true, netto: m.kosten_netto, ust: m.kosten_ust, brutto: m.kosten_brutto }
  return { steuerpflichtig: false, betrag: m.kosten_brutto }
}

/** Vorauszahlungs-Soll: steuerfrei summiert netto + USt zu einem Betrag. */
export function vzAnzeige(m: BKMieterabrechnung): SteuerAnzeige {
  const netto = cent(m.vz_soll_netto)
  const ust = cent(m.vz_soll_ust)
  if (istSteuerpflichtig(m)) {
    return { steuerpflichtig: true, netto: m.vz_soll_netto, ust: m.vz_soll_ust, brutto: ((netto + ust) / 100).toFixed(2) }
  }
  return { steuerpflichtig: false, betrag: ((netto + ust) / 100).toFixed(2) }
}

// ---------------------------------------------------------------------------
// Hinweise (E4: `hindernisse` enthält alle Schweren)
// ---------------------------------------------------------------------------

export const nurHindernisse = (l: BKHinweis[] | null | undefined): BKHinweis[] => (l ?? []).filter(h => h.schwere === 'hindernis')
export const nurWarnungen = (l: BKHinweis[] | null | undefined): BKHinweis[] => (l ?? []).filter(h => h.schwere === 'warnung')
export const nurInfos = (l: BKHinweis[] | null | undefined): BKHinweis[] => (l ?? []).filter(h => h.schwere === 'info')

export type HinweisGruppe = 'stammdaten' | 'vertraege' | 'kosten' | 'verteilung' | 'verbuchung' | 'sonstige'

const GRUPPEN_CODES: Record<Exclude<HinweisGruppe, 'sonstige'>, string[]> = {
  stammdaten: [
    'kein_wirtschaftsjahr', 'konto_ohne_zuordnung', 'kostenart_inaktiv', 'schluessel_fehlt', 'schluessel_typ_passt_nicht', 'schluessel_werte',
    'arge_konto_ohne_extern', 'gewerbe_art_auf_betriebskostenkonto', 'erloeskonto_41610_fehlt', 'konto_fehlt',
  ],
  vertraege: [
    'personenzahl_fehlt', 'mietverhaeltnis_art_fehlt', 'vertrag_ohne_kostenarten', 'gewerbe_art_bei_wohnraum', 'vertrag_ueberlappung',
    'personenkonto_fehlt', 'personenkonto_falsch', 'personenkonto_archiviert',
  ],
  kosten: [
    'kosten_veraltet', 'kosten_nicht_ermittelt', 'kostenpositionen_manuell', 'heizkosten_extern_ohne_daten', 'heizkosten_doppelt_umgelegt',
    'buchung_ohne_beleg_ust', 'kosten_nicht_umgelegt', 'entwurf_buchungen_ignoriert', 'beleg_ohne_ust_angabe',
    'vorsteuer_ausgleich_ausgeschlossen', 'keine_einheiten',
  ],
  // Gruppe „verteilung“ hat im Design keine eigenen Codes (Platz für künftige Verteilungs-Hinweise); unbekannte Codes -> sonstige.
  verteilung: [],
  verbuchung: [
    'status_nicht_geprueft', 'vorversion_inaktiv', 'abrechnungsdatum_ungueltig', 'ust_bei_steuerfrei', 'rundung_inkonsistent', 'wj_fehlt',
    'wj_geschlossen', 'va_zeitraum_verbucht', 'frist_abgelaufen', 'frist_abgelaufen_gewerbe', 'frist_knapp', 'bk_korrektur_vertrag_entfallen',
    'bk_korrektur_steuerstatus_geaendert', 'korrektur_gutschrift_offene_nachzahlung_ist', 'korrektur_gegenposten_offen',
    'vermieter_steuerangaben_fehlen',
  ],
}

export const HINWEIS_GRUPPE: Record<string, HinweisGruppe> = Object.fromEntries(
  (Object.entries(GRUPPEN_CODES) as Array<[HinweisGruppe, string[]]>).flatMap(([gruppe, codes]) => codes.map(c => [c, gruppe])),
)

export const HINWEIS_GRUPPE_LABEL: Record<HinweisGruppe, string> = {
  stammdaten: 'Stammdaten', vertraege: 'Verträge', kosten: 'Kosten', verteilung: 'Verteilung', verbuchung: 'Verbuchung', sonstige: 'Sonstige',
}

/** Gruppiert nach Themenbereich; unbekannte Codes landen in `sonstige`. */
export function gruppiereHinweise(l: BKHinweis[] | null | undefined): Record<HinweisGruppe, BKHinweis[]> {
  const ergebnis: Record<HinweisGruppe, BKHinweis[]> = { stammdaten: [], vertraege: [], kosten: [], verteilung: [], verbuchung: [], sonstige: [] }
  for (const h of l ?? []) ergebnis[HINWEIS_GRUPPE[h.code] ?? 'sonstige'].push(h)
  return ergebnis
}

export type HinweisAktion =
  'stammdaten' | 'vertrag' | 'art_bestaetigen' | 'kosten_ermitteln' | 'verteilerschluessel' | 'extern' | 'neu_berechnen' | 'objekt'

export const STAMMDATEN_PFAD = '/abrechnung-wp/bk-mieter?tab=stammdaten'

export const HINWEIS_AKTION: Record<string, HinweisAktion> = {
  konto_ohne_zuordnung: 'stammdaten',
  kostenart_inaktiv: 'stammdaten',
  schluessel_fehlt: 'stammdaten',
  schluessel_typ_passt_nicht: 'stammdaten',
  gewerbe_art_auf_betriebskostenkonto: 'stammdaten',
  schluessel_werte: 'verteilerschluessel',
  mietverhaeltnis_art_fehlt: 'art_bestaetigen',
  personenzahl_fehlt: 'vertrag',
  vertrag_ohne_kostenarten: 'vertrag',
  gewerbe_art_bei_wohnraum: 'vertrag',
  kosten_veraltet: 'kosten_ermitteln',
  kosten_nicht_ermittelt: 'kosten_ermitteln',
  heizkosten_extern_ohne_daten: 'extern',
  vermieter_steuerangaben_fehlen: 'objekt',
}

/** Zusatztext je Hinweis-Code (ergänzt die Meldung des Backends um den Weg zur Lösung). */
export const HINWEIS_ZUSATZ: Record<string, string> = {
  vermieter_steuerangaben_fehlen:
    'Bitte am Objekt (Objekt bearbeiten, nur Zinshaus/SEV) Vermieter-Name, -Anschrift und Steuernummer oder USt-IdNr. pflegen – wird für steuerpflichtige BK-Abrechnungen benötigt.',
}

// ---------------------------------------------------------------------------
// Aktionen nach Status (Spiegel der Statusmaschine)
// ---------------------------------------------------------------------------

export type AktionsName =
  'kostenBearbeiten' | 'berechnen' | 'pruefen' | 'pruefungZuruecknehmen' | 'zuruecksetzen' | 'loeschen' | 'korrektur' | 'stornieren'
export type AktionsFreigabe = { erlaubt: boolean; grund?: string }

const FEST: readonly BKStatus[] = ['verbucht', 'versendet', 'storniert', 'ersetzt']
export const istFesterStatus = (s: BKStatus): boolean => FEST.includes(s)

const ja = (): AktionsFreigabe => ({ erlaubt: true })
const nein = (grund: string): AktionsFreigabe => ({ erlaubt: false, grund })
const festGrund = (s: BKStatus) => `Die Abrechnung ist ${STATUS_LABEL[s].toLowerCase()}; Änderungen nur über eine Korrekturversion.`

export function bkAktionen(a: Pick<BKAbrechnung, 'status' | 'ersetzt_durch'>): Record<AktionsName, AktionsFreigabe> {
  const s = a.status
  const fest = istFesterStatus(s)
  const bearbeitbar = s === 'entwurf' || s === 'berechnet'
  const nichtBearbeitbar = (): AktionsFreigabe => nein(s === 'geprueft' ? 'Zuerst die Prüfung zurücknehmen.' : festGrund(s))
  const verbucht = s === 'verbucht' || s === 'versendet'
  return {
    kostenBearbeiten: bearbeitbar ? ja() : nichtBearbeitbar(),
    berechnen: bearbeitbar ? ja() : nichtBearbeitbar(),
    pruefen: s === 'berechnet' ? ja() : nein(
      s === 'entwurf' ? 'Zuerst berechnen.' : s === 'geprueft' ? 'Die Abrechnung ist bereits geprüft.' : festGrund(s),
    ),
    pruefungZuruecknehmen: s === 'geprueft' ? ja() : nein('Nur eine geprüfte Abrechnung kann zurückgenommen werden.'),
    zuruecksetzen: s === 'berechnet' || s === 'geprueft' ? ja() : nein(s === 'entwurf' ? 'Die Abrechnung ist bereits ein Entwurf.' : festGrund(s)),
    loeschen: s === 'entwurf' ? ja() : nein('Nur ein Entwurf kann gelöscht werden.'),
    korrektur: verbucht
      ? (a.ersetzt_durch == null ? ja() : nein('Es gibt bereits eine Folgeversion.'))
      : nein(fest ? festGrund(s) : 'Eine Korrekturversion gibt es nur zu einer verbuchten Abrechnung.'),
    stornieren: verbucht
      ? (a.ersetzt_durch == null ? ja() : nein('Erst den offenen Korrekturentwurf löschen.'))
      : nein('Nur eine verbuchte Abrechnung kann storniert werden.'),
  }
}

// ---------------------------------------------------------------------------
// Verbuchen-Freigabe (E6/E7)
// ---------------------------------------------------------------------------

export const AUSNAHME_MIN_ZEICHEN = 10
export const TEXT_AUSNAHME_NUR_ADMIN = 'Abrechnungsfrist abgelaufen; eine Ausnahme darf nur ein Administrator erteilen.'

export interface VerbuchenFreigabe { erlaubt: boolean; grund?: string; ausnahmeNoetig: boolean; ausnahmeMoeglich: boolean }

export function verbuchenFreigabe(
  vv: Pick<BKVerbuchungsvorschau, 'status' | 'veraltet' | 'schalter' | 'hindernisse'>,
  opt: { istSuperuser: boolean; ausnahmeText: string; bestaetigt: boolean },
): VerbuchenFreigabe {
  const h = nurHindernisse(vv.hindernisse)
  const ausnahmeNoetig = h.length > 0 && h.every(x => x.code === 'frist_abgelaufen')
  const ausnahmeMoeglich = ausnahmeNoetig && opt.istSuperuser
  const sperre = (grund: string): VerbuchenFreigabe => ({ erlaubt: false, grund, ausnahmeNoetig, ausnahmeMoeglich })

  if (vv.status !== 'geprueft') return sperre('Nur eine geprüfte Abrechnung kann verbucht werden.')
  if (vv.veraltet) return sperre('Die Zahlen sind veraltet: bitte Prüfung zurücknehmen und neu berechnen.')
  if (!vv.schalter.frei) return sperre(vv.schalter.grund ?? HINWEIS_GESPERRT_TITEL)
  if (ausnahmeNoetig) {
    if (!opt.istSuperuser) return sperre(TEXT_AUSNAHME_NUR_ADMIN)
    if (opt.ausnahmeText.trim().length < AUSNAHME_MIN_ZEICHEN) {
      return sperre(`Bitte die Ausnahme mit mindestens ${AUSNAHME_MIN_ZEICHEN} Zeichen begründen.`)
    }
  } else if (h.length > 0) {
    return sperre(h.length === 1 ? '1 Hindernis verhindert das Verbuchen.' : `${h.length} Hindernisse verhindern das Verbuchen.`)
  }
  if (!opt.bestaetigt) return sperre('Bitte bestätigen, dass die Buchungszeilen geprüft wurden.')
  return { erlaubt: true, ausnahmeNoetig, ausnahmeMoeglich }
}

/** Stornieren: zuerst der Schalter (Vorschau muss geladen sein), dann die Statusregel. Den USt-Schalter prüft das Backend (409). */
export function stornoFreigabe(a: Pick<BKAbrechnung, 'status' | 'ersetzt_durch'>, schalter?: BKSchalter | null): AktionsFreigabe {
  if (!schalter) return nein('Schalterstand wird geladen…')
  if (!schalter.aktiv || !schalter.folgestellen_fertig) return nein(schalter.grund ?? 'Stornieren ist auf diesem System gesperrt.')
  return bkAktionen(a).stornieren
}

// ---------------------------------------------------------------------------
// Fristampel (N62)
// ---------------------------------------------------------------------------

export type FristStufe = 'gruen' | 'gelb' | 'orange' | 'rot' | 'erledigt' | 'keine'

const TAG_MS = 86_400_000
function utcTage(iso: string): number {
  const [j, m, t] = iso.slice(0, 10).split('-').map(Number)
  return Math.round(Date.UTC(j, (m || 1) - 1, t || 1) / TAG_MS)
}
/** Differenz in ganzen Tagen (b - a) rein über das Datum, ohne Zeitzoneneffekte. */
export const tageZwischen = (a: string, b: string): number => utcTage(b) - utcTage(a)

export const FRIST_KNAPP_TAGE = 14
export const FRIST_GELB_TAGE = 60

export function fristAmpel(
  a: Pick<BKAbrechnung, 'status' | 'frist_bis' | 'versendet_am'>, heute: string,
): { stufe: FristStufe; text: string } {
  if (a.status === 'storniert' || a.status === 'ersetzt') return { stufe: 'keine', text: '' }
  if (a.status === 'versendet') return { stufe: 'erledigt', text: `versendet am ${bkDatum(a.versendet_am)}` }
  const d = tageZwischen(heute, a.frist_bis)
  if (d < 0) return { stufe: 'rot', text: `Frist abgelaufen am ${bkDatum(a.frist_bis)}` }
  if (d === 0) return { stufe: 'orange', text: 'Frist endet heute' }
  const text = `Frist endet am ${bkDatum(a.frist_bis)} (noch ${d} ${d === 1 ? 'Tag' : 'Tage'})`
  if (d <= FRIST_KNAPP_TAGE) return { stufe: 'orange', text }
  if (d <= FRIST_GELB_TAGE) return { stufe: 'gelb', text }
  return { stufe: 'gruen', text }
}

export const FRIST_KLASSE: Record<FristStufe, string> = {
  gruen: 'bg-green-100 text-green-800', gelb: 'bg-yellow-100 text-yellow-800', orange: 'bg-orange-100 text-orange-800',
  rot: 'bg-red-100 text-red-700', erledigt: 'bg-emerald-100 text-emerald-800', keine: 'bg-gray-100 text-gray-500',
}

// ---------------------------------------------------------------------------
// Versionskette und Liste (N67)
// ---------------------------------------------------------------------------

const OFFEN: readonly BKStatus[] = ['entwurf', 'berechnet', 'geprueft']
const AKTIV: readonly BKStatus[] = ['verbucht', 'versendet']

/** Alle Versionen desselben Objekts mit demselben `zeitraum_von` wie `id`, nach Version aufsteigend (Basis: Objektliste). */
export function kette(alle: BKAbrechnung[], id: string): BKAbrechnung[] {
  const ziel = alle.find(a => a.id === id)
  if (!ziel) return []
  return alle.filter(a => a.objekt === ziel.objekt && a.zeitraum_von === ziel.zeitraum_von).sort((a, b) => a.version - b.version)
}

export const aktiveVersion = (k: BKAbrechnung[]): BKAbrechnung | null => k.find(a => AKTIV.includes(a.status)) ?? null
export const offeneVersion = (k: BKAbrechnung[]): BKAbrechnung | null => k.find(a => OFFEN.includes(a.status)) ?? null

export interface ListenGruppe {
  zeitraum_von: string
  zeitraum_bis: string
  massgeblich: BKAbrechnung
  vorversionen: BKAbrechnung[]
}

/** Je `zeitraum_von` eine Gruppe, absteigend; vorne die maßgebliche Version (offene, sonst aktive, sonst neueste). */
export function gruppiereListe(liste: BKAbrechnung[]): ListenGruppe[] {
  const nachStart = new Map<string, BKAbrechnung[]>()
  for (const a of liste) nachStart.set(a.zeitraum_von, [...(nachStart.get(a.zeitraum_von) ?? []), a])
  const gruppen: ListenGruppe[] = []
  for (const [von, versionen] of nachStart) {
    const neueste = [...versionen].sort((a, b) => b.version - a.version)
    const massgeblich = neueste.find(a => OFFEN.includes(a.status)) ?? neueste.find(a => AKTIV.includes(a.status)) ?? neueste[0]
    gruppen.push({
      zeitraum_von: von, zeitraum_bis: massgeblich.zeitraum_bis, massgeblich,
      vorversionen: neueste.filter(a => a.id !== massgeblich.id),
    })
  }
  return gruppen.sort((a, b) => (a.zeitraum_von < b.zeitraum_von ? 1 : a.zeitraum_von > b.zeitraum_von ? -1 : 0))
}

// ---------------------------------------------------------------------------
// Neue Abrechnung
// ---------------------------------------------------------------------------

/** Von-/Bis-Monat ("JJJJ-MM") -> erster/letzter Tag; sonst ein Fehlertext (Ende vor Beginn, mehr als 12 Monate, fehlende Angabe). */
export function zeitraumAusMonaten(vonMonat: string, bisMonat: string): { zeitraum_von: string; zeitraum_bis: string } | string {
  const re = /^(\d{4})-(\d{2})$/
  const v = re.exec(vonMonat)
  const b = re.exec(bisMonat)
  if (!v || !b) return 'Bitte Beginn und Ende des Zeitraums wählen.'
  const vj = Number(v[1]); const vm = Number(v[2]); const bj = Number(b[1]); const bm = Number(b[2])
  if (vm < 1 || vm > 12 || bm < 1 || bm > 12) return 'Bitte Beginn und Ende des Zeitraums wählen.'
  const monate = (bj - vj) * 12 + (bm - vm) + 1
  if (monate < 1) return 'Das Ende des Zeitraums liegt vor dem Beginn.'
  if (monate > 12) return 'Der Abrechnungszeitraum darf höchstens 12 Monate umfassen.'
  const letzter = new Date(Date.UTC(bj, bm, 0)).getUTCDate()
  return { zeitraum_von: `${v[1]}-${v[2]}-01`, zeitraum_bis: `${b[1]}-${b[2]}-${String(letzter).padStart(2, '0')}` }
}

/** Ende eines Wirtschaftsjahres (ISO); `jahr` = Beginnjahr, `beginn_monat` 1..12. */
export function wirtschaftsjahrEnde(wj: { jahr: number; beginn_monat: number }): string {
  const d = new Date(Date.UTC(wj.jahr + 1, wj.beginn_monat - 1, 0))
  return `${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, '0')}-${String(d.getUTCDate()).padStart(2, '0')}`
}

/** Neuestes Wirtschaftsjahr, dessen Ende vor `heute` liegt, sonst das neueste. */
export function standardWirtschaftsjahr<T extends { jahr: number; beginn_monat: number }>(wjs: T[], heute: string): T | null {
  if (wjs.length === 0) return null
  const neueste = [...wjs].sort((a, b) => b.jahr - a.jahr)
  return neueste.find(w => wirtschaftsjahrEnde(w) < heute) ?? neueste[0]
}

// ---------------------------------------------------------------------------
// Externe Verteilung
// ---------------------------------------------------------------------------

export interface ExterneVerteilungZeile { mietvertrag: string; netto: string; brutto: string }

/**
 * Baut die `verteilung` für `externe-verteilung/`: leere Zeilen entfallen, Beträge laufen über `bkBetragEingabe` (0 erlaubt),
 * Brutto unter Netto ist ein Fehler. Übersteigt die Summe den Positionsbetrag, gibt es nur einen Hinweis (verbindlich prüft das Backend).
 */
export function baueExterneVerteilung(
  zeilen: ExterneVerteilungZeile[], positionBrutto?: string | number | null,
): { verteilung: Record<string, { betrag_netto: string; betrag_brutto: string }>; fehler: string[]; hinweis: string | null } {
  const verteilung: Record<string, { betrag_netto: string; betrag_brutto: string }> = {}
  const fehler: string[] = []
  let summeBrutto = 0
  for (const z of zeilen) {
    if (!z.netto.trim() && !z.brutto.trim()) continue
    const netto = bkBetragEingabe(z.netto, { nullErlaubt: true })
    const brutto = bkBetragEingabe(z.brutto, { nullErlaubt: true })
    if (netto === null || brutto === null) {
      fehler.push(`Vertrag ${z.mietvertrag}: Netto und Brutto bitte als Betrag angeben (0 ist erlaubt).`)
      continue
    }
    if (cent(brutto) < cent(netto)) {
      fehler.push(`Vertrag ${z.mietvertrag}: Der Bruttobetrag darf nicht unter dem Nettobetrag liegen.`)
      continue
    }
    verteilung[z.mietvertrag] = { betrag_netto: netto, betrag_brutto: brutto }
    summeBrutto += cent(brutto)
  }
  const hinweis = positionBrutto != null && summeBrutto > cent(positionBrutto)
    ? 'Die Summe der Messdienst-Beträge übersteigt den Betrag der Kostenposition.'
    : null
  return { verteilung, fehler, hinweis }
}

// ---------------------------------------------------------------------------
// Fehler
// ---------------------------------------------------------------------------

export interface BKFehler { text: string; status?: number; code?: string; hindernisse: BKHinweis[] }

/** Liest `error`, `code` und `hindernisse` aus der Antwort; sonst (Feld-Dict, Netzwerk) `apiFehler`. */
export function bkFehler(e: unknown): BKFehler {
  const status = (e as { response?: { status?: number } })?.response?.status
  const data = (e as { response?: { data?: unknown } })?.response?.data
  let code: string | undefined
  let hindernisse: BKHinweis[] = []
  if (data && typeof data === 'object' && !Array.isArray(data)) {
    const d = data as Record<string, unknown>
    if (typeof d.code === 'string') code = d.code
    if (Array.isArray(d.hindernisse)) {
      hindernisse = d.hindernisse.filter((h): h is BKHinweis => !!h && typeof h === 'object' && typeof (h as BKHinweis).meldung === 'string')
    }
  }
  return { text: apiFehler(e, 'Die Aktion ist fehlgeschlagen.'), status, code, hindernisse }
}

const CODE_ZUSATZ: Record<string, string> = {
  veraltet: 'Bitte neu berechnen.',
  kosten_veraltet: 'Bitte zuerst die Kosten neu ermitteln.',
  kosten_nicht_ermittelt: 'Bitte zuerst die Kosten neu ermitteln.',
  status: 'Der Stand hat sich geändert; die Seite wurde neu geladen.',
  offener_nachfolger: 'Erst den Korrekturentwurf löschen.',
  schreiben_offen: 'Das offene Anschreiben bitte erst versenden oder in der Korrespondenz verwerfen.',
  schreiben_fehlt: 'Bitte zuerst den Versand vorbereiten.',
  versand_vorhanden: 'Ein bereits vermerkter Versand lässt sich nicht mehr ändern.',
  zugang_ohne_pdf: 'Bitte zuerst die finalen PDFs erzeugen.',
  zugang_ohne_versand: 'Der Zugang kann erst nach dem vermerkten Versand erfasst werden.',
}

/**
 * Anzeigetext zum Fehler: Backend-Text plus je Code ein Zusatz (Neuberechnung, Neuladen, Sperre). Bei einem 403 steht der Zusatz der
 * Fristausnahme; im Kontext „zugang“ (Ändern eines gesetzten Zugangs) der passende Hinweis.
 */
export function bkFehlerText(f: BKFehler, kontext?: 'zugang'): string {
  let text = f.text
  if (f.code === 'schalter_aus' || f.code === 'ust_schalter_aus') text = `Gesperrt: ${text}`
  let zusatz: string | undefined
  if (f.status === 403) zusatz = kontext === 'zugang' ? ZUGANG_403_TEXT : 'Nur ein Administrator darf diese Ausnahme erteilen.'
  else if (f.code) zusatz = CODE_ZUSATZ[f.code]
  return zusatz && !text.includes(zusatz) ? `${text}\n${zusatz}` : text
}

// ---------------------------------------------------------------------------
// Schritte des Detail-Wizards (Abschnitt 4.3)
// ---------------------------------------------------------------------------

export type Schritt = 'zeitraum' | 'kosten' | 'extern' | 'nutzer' | 'vorschau' | 'pruefen' | 'verbuchen' | 'versand'
export const SCHRITTE: Array<{ id: Schritt; label: string }> = [
  { id: 'zeitraum', label: 'Zeitraum' },
  { id: 'kosten', label: 'Kosten' },
  { id: 'extern', label: 'Heizkosten/extern' },
  { id: 'nutzer', label: 'Nutzer & Leerstand' },
  { id: 'vorschau', label: 'Vorschau' },
  { id: 'pruefen', label: 'Prüfen' },
  { id: 'verbuchen', label: 'Verbuchen' },
  { id: 'versand', label: 'Versand' },
]
export type SchrittZustand = 'ok' | 'offen' | 'hindernis' | 'gesperrt'

export function startSchritt(a: Pick<BKAbrechnungDetail, 'status' | 'kostenpositionen'>): Schritt {
  switch (a.status) {
    case 'entwurf': return a.kostenpositionen.length === 0 ? 'kosten' : 'vorschau'
    case 'berechnet': return 'pruefen'
    case 'geprueft': return 'verbuchen'
    case 'verbucht':
    case 'versendet': return 'versand'
    default: return 'vorschau'
  }
}

const hatExterneVerteilung = (h: Record<string, unknown> | null | undefined) => !!h && h.externe_verteilung != null

export function schrittStatus(d: BKAbrechnungDetail): Record<Schritt, SchrittZustand> {
  const gruppen = gruppiereHinweise(nurHindernisse(d.hindernisse))
  const fest = istFesterStatus(d.status)
  const externOffen = d.kostenpositionen.some(
    p => (p.schluessel === 'extern' || p.schluessel === 'verbrauch') && !hatExterneVerteilung(p.herkunft),
  )
  const z: Record<Schritt, SchrittZustand> = {
    zeitraum: 'ok',
    kosten: gruppen.kosten.length > 0 ? 'hindernis' : d.kostenpositionen.length > 0 ? 'ok' : 'offen',
    extern: externOffen ? 'offen' : 'ok',
    nutzer: gruppen.vertraege.length > 0 ? 'hindernis' : d.nutzungsabschnitte.length > 0 ? 'ok' : 'offen',
    vorschau: d.berechenbar ? 'ok' : 'offen',
    pruefen: d.status === 'geprueft' || d.status === 'verbucht' || d.status === 'versendet' ? 'ok' : 'offen',
    verbuchen: d.status === 'verbucht' || d.status === 'versendet' ? 'ok' : 'offen',
    versand: d.status === 'versendet' ? 'ok' : 'offen',
  }
  if (fest) for (const s of ['kosten', 'extern', 'nutzer', 'vorschau', 'pruefen'] as const) z[s] = 'gesperrt'
  return z
}

// ---------------------------------------------------------------------------
// Stufe 6e-2: Liste, Kostenpositionen, externe Verteilung, Altsystem-Vorauszahlung
// ---------------------------------------------------------------------------

export const MIN_BEGRUENDUNG = 10

/** Erste Abrechnung (außer storniert/ersetzt) mit überlappendem Zeitraum: Ziel des Links bei „409: es gibt schon eine Abrechnung“. */
export function ueberlappendeAbrechnung(vorhandene: BKAbrechnung[], von: string, bis: string): BKAbrechnung | null {
  return vorhandene.find(
    a => a.status !== 'storniert' && a.status !== 'ersetzt' && a.zeitraum_von <= bis && a.zeitraum_bis >= von,
  ) ?? null
}

const VERMIETER_GRUND_LABEL: Record<string, string> = {
  leerstand: 'Leerstand',
  kein_umlagemodell: 'Vertrag ohne Betriebskostenumlage (Pauschale oder keine Umlage)',
  kostenart_nicht_vereinbart: 'Kostenart im Vertrag nicht vereinbart',
  extern_rest: 'Rest der Messdienst-Verteilung',
}

/** `gruende` des Vermieteranteils: Text direkt, Objekt (Grund -> Beträge) und Liste in Klartext (unbekannte Schlüssel unverändert). */
export function vermieterGruende(gruende: unknown): string[] {
  if (gruende == null) return []
  if (typeof gruende === 'string') return [VERMIETER_GRUND_LABEL[gruende] ?? gruende]
  if (Array.isArray(gruende)) return gruende.flatMap(g => vermieterGruende(g))
  if (typeof gruende === 'object') {
    return Object.entries(gruende as Record<string, unknown>).map(([grund, wert]) => {
      const name = VERMIETER_GRUND_LABEL[grund] ?? grund
      const brutto = wert && typeof wert === 'object' ? (wert as { brutto?: unknown }).brutto : undefined
      return brutto != null && brutto !== '' ? `${name}: ${bkEuro(brutto as string)}` : name
    })
  }
  return [String(gruende)]
}

/** Aufwand laut Buchungen und Abweichung zum Beleg einer Position (nur Quelle „buchungen“; sonst null). */
export function positionAbweichung(p: Pick<BKKostenposition, 'quelle' | 'herkunft'>): { gebucht: string | null; abweichung: string | null } {
  if (p.quelle !== 'buchungen' || !p.herkunft) return { gebucht: null, abweichung: null }
  const h = p.herkunft as { summe_gebucht?: unknown; abweichung?: { betrag?: unknown } | null }
  const gebucht = typeof h.summe_gebucht === 'string' ? h.summe_gebucht : null
  const abw = h.abweichung && typeof h.abweichung === 'object' && typeof h.abweichung.betrag === 'string' ? h.abweichung.betrag : null
  return { gebucht, abweichung: abw }
}
export const hatAbweichung = (abweichung: string | null): boolean => abweichung !== null && cent(abweichung) !== 0

export const ABWEICHUNG_HINWEIS =
  'Gebuchter Aufwand weicht vom Beleg ab, z. B. wegen nicht abziehbarer Vorsteuer; umgelegt wird der Belegwert.'

export const istExternePosition = (p: Pick<BKKostenposition, 'schluessel'>): boolean => p.schluessel === 'extern' || p.schluessel === 'verbrauch'

/** Gespeicherte externe Verteilung einer Position (`herkunft.externe_verteilung.je_vertrag`), sonst null. */
export function gespeicherteExterneVerteilung(
  p: Pick<BKKostenposition, 'herkunft'>,
): { jeVertrag: Record<string, { betrag_netto: string; betrag_brutto: string }>; begruendung: string } | null {
  const ev = (p.herkunft as { externe_verteilung?: { je_vertrag?: unknown; begruendung?: unknown } | null } | null)?.externe_verteilung
  if (!ev || typeof ev !== 'object' || !ev.je_vertrag || typeof ev.je_vertrag !== 'object') return null
  return { jeVertrag: ev.je_vertrag as Record<string, { betrag_netto: string; betrag_brutto: string }>, begruendung: typeof ev.begruendung === 'string' ? ev.begruendung : '' }
}

/** Zusammenfassung der Eingaben der externen Verteilung: Summe brutto und Rest (= Vermieteranteil) gegen den Positionsbetrag. */
export function externeVerteilungSumme(zeilen: ExterneVerteilungZeile[], positionBrutto: string | number): { summe: number; rest: number } {
  const summeCent = zeilen.reduce((s, z) => {
    const b = bkBetragEingabe(z.brutto, { nullErlaubt: true })
    return s + (b === null ? 0 : cent(b))
  }, 0)
  return { summe: summeCent / 100, rest: (cent(positionBrutto) - summeCent) / 100 }
}

export interface PositionWerte {
  kostenart: string; quelle: Exclude<BKQuelle, 'buchungen'>; konto: string; bezeichnung: string; netto: string; ust: string
  schluessel: BKSchluesselArt; begruendung: string
}

/** Eingabe der manuellen Kostenposition -> API-Payload oder Fehlertexte je Feld. Netto > 0, USt optional (leer = 0), Begründung ab 10 Zeichen. */
export function baueKostenposition(w: PositionWerte): { payload: BKKostenpositionEingabe } | { fehler: Record<string, string> } {
  const fehler: Record<string, string> = {}
  if (!w.kostenart) fehler.kostenart = 'Bitte eine Kostenart wählen.'
  if (!w.bezeichnung.trim()) fehler.bezeichnung = 'Bitte eine Bezeichnung angeben.'
  const konto = w.konto.trim()
  if (konto && !(/^\d{5}$/.test(konto) && Number(konto) >= 50000 && Number(konto) <= 55999)) {
    fehler.kontonummer = 'Bitte ein Kostenkonto aus dem Bereich 50000 bis 55999 angeben (oder leer lassen).'
  }
  const netto = bkBetragEingabe(w.netto)
  if (netto === null) fehler.betrag_netto = 'Bitte den Nettobetrag angeben (größer 0).'
  const ust = w.ust.trim() ? bkBetragEingabe(w.ust, { nullErlaubt: true }) : '0.00'
  if (ust === null) fehler.ust_beleg = 'Bitte die Umsatzsteuer laut Beleg als Betrag angeben (0 ist erlaubt).'
  if (w.begruendung.trim().length < MIN_BEGRUENDUNG) fehler.begruendung = `Bitte eine Begründung mit mindestens ${MIN_BEGRUENDUNG} Zeichen angeben.`
  if (Object.keys(fehler).length > 0 || netto === null || ust === null) return { fehler }
  return {
    payload: {
      kostenart: w.kostenart, kontonummer: konto || undefined, bezeichnung: w.bezeichnung.trim(), betrag_netto: netto, ust_beleg: ust,
      schluessel: w.schluessel, begruendung: w.begruendung.trim(), quelle: w.quelle,
    },
  }
}

/** Brutto der Position aus Netto + USt (nur Anzeige im Dialog); null bei ungültiger Eingabe. */
export function positionBruttoAnzeige(netto: string, ust: string): string | null {
  const n = bkBetragEingabe(netto)
  const u = ust.trim() ? bkBetragEingabe(ust, { nullErlaubt: true }) : '0.00'
  return n === null || u === null ? null : ((cent(n) + cent(u)) / 100).toFixed(2)
}

/**
 * Altsystem-Vorauszahlung: Netto und USt (steuerfrei: USt immer 0), Begründung ab 10 Zeichen, außer beide Beträge sind 0 (Eintrag entfernen).
 */
export function baueAltsystemVz(
  w: { netto: string; ust: string; begruendung: string; steuerpflichtig: boolean },
): { netto: string; ust: string; begruendung: string } | { fehler: string } {
  const netto = w.netto.trim() ? bkBetragEingabe(w.netto, { nullErlaubt: true }) : '0.00'
  const ust = w.steuerpflichtig && w.ust.trim() ? bkBetragEingabe(w.ust, { nullErlaubt: true }) : '0.00'
  if (netto === null) return { fehler: 'Bitte den Betrag als Zahl angeben (0 ist erlaubt).' }
  if (ust === null) return { fehler: 'Bitte die Umsatzsteuer als Zahl angeben (0 ist erlaubt).' }
  const null0 = cent(netto) === 0 && cent(ust) === 0
  const begruendung = null0 ? '' : w.begruendung.trim()
  if (!null0 && begruendung.length < MIN_BEGRUENDUNG) return { fehler: `Bitte eine Begründung mit mindestens ${MIN_BEGRUENDUNG} Zeichen angeben.` }
  return { netto, ust, begruendung }
}

/** Betrag für ein Eingabefeld: 0 oder leer -> '' , sonst deutsches Format ohne Tausenderpunkt ("1234,50"). */
export function betragFeld(v: string | number | null | undefined): string {
  const n = Number(v ?? 0)
  return n === 0 ? '' : n.toLocaleString('de-DE', { minimumFractionDigits: 2, maximumFractionDigits: 2, useGrouping: false })
}

// ---------------------------------------------------------------------------
// Stufe 6e-3: Verbuchen, Korrektur, Storno
// ---------------------------------------------------------------------------

/** Verständliche Texte zu den Sperrcodes des Stornos (409 `storno_blockiert`, Liste `hindernisse`). */
export const STORNO_SPERRE_TEXT: Record<string, string> = {
  storno_bezahlt: 'Die Nachzahlung ist bereits ganz oder teilweise bezahlt bzw. verrechnet.',
  storno_gemahnt: 'Zur Nachzahlung gibt es eine Mahnung oder Verzugszinsen. Zuerst die Mahnung stornieren.',
  storno_verrechnet: 'Die Gutschrift ist bereits verrechnet.',
  storno_ausgezahlt: 'Aus dieser Gutschrift wurde bereits ausgezahlt.',
}

export const HINWEIS_STORNO_KETTE =
  'Storniert wird die ganze Versionskette (V1…V{n}). Möglich nur, solange keine Nachzahlung bezahlt oder gemahnt und keine Gutschrift '
  + 'verrechnet oder ausgezahlt ist. Gegenbuchungen zum Datum des Originals, frühestens heute.'
export const stornoKettenText = (n: number): string => HINWEIS_STORNO_KETTE.replace('V{n}', `V${n}`)

export const HINWEIS_VERBUCHT_UNVERAENDERLICH =
  'Die Buchungen sind unveränderlich. Korrekturen nur über eine neue Version, ein Storno nur für die ganze Abrechnung (alle Versionen).'

export const BESTAETIGUNG_VERBUCHEN =
  'Ich habe die Buchungszeilen geprüft. Die Buchungen sind danach unveränderlich; Korrekturen nur über eine neue Version oder Storno der ganzen Abrechnung.'

/** Tag nach/vor einem ISO-Datum (reine Datumsrechnung, UTC). */
export function plusTage(iso: string, n: number): string {
  return new Date((utcTage(iso) + n) * TAG_MS).toISOString().slice(0, 10)
}

/** Grenzen des Abrechnungsdatums (N66): frühestens der Tag nach dem Zeitraumende, spätestens heute. */
export function abrechnungsdatumGrenzen(zeitraumBis: string, heute: string): { min: string; max: string } {
  return { min: plusTage(zeitraumBis, 1), max: heute }
}

/** Hinweistext, wenn das gewählte Datum außerhalb der Grenzen liegt (verbindlich entscheidet das Backend über ein Hindernis). */
export function abrechnungsdatumHinweis(datum: string, g: { min: string; max: string }): string | null {
  if (!datum) return 'Bitte ein Abrechnungsdatum wählen.'
  if (g.min > g.max) return `Der Abrechnungszeitraum ist noch nicht abgeschlossen: Das Abrechnungsdatum muss nach dem Zeitraumende (frühestens ${bkDatum(g.min)}) liegen.`
  if (datum < g.min) return `Das Abrechnungsdatum muss nach dem Zeitraumende liegen (frühestens ${bkDatum(g.min)}).`
  if (datum > g.max) return 'Das Abrechnungsdatum darf nicht in der Zukunft liegen.'
  return null
}

/** Steuerkennzeichen einer Buchungszeile: steuerfrei nie mit USt-Angabe (N71), sonst der Satz. */
export function steuerText(steuerpflichtig: boolean, satz: string | null | undefined, buchung: boolean): string {
  if (!buchung) return '—'
  return steuerpflichtig ? ustSatzText(satz) : 'steuerfrei'
}

/** Betrag der Mieter-Buchung: steuerfrei nur Brutto (Semantik 6b), steuerpflichtig netto/USt/brutto. */
export function buchungBetraege(m: Pick<BKVerbuchungMieter, 'umsatzsteuer_option' | 'netto' | 'ust' | 'brutto'>):
  { steuerpflichtig: true; netto: string; ust: string; brutto: string } | { steuerpflichtig: false; betrag: string } {
  return m.umsatzsteuer_option
    ? { steuerpflichtig: true, netto: m.netto, ust: m.ust, brutto: m.brutto }
    : { steuerpflichtig: false, betrag: m.brutto }
}

export const BUCHUNGSART_LABEL = { nachzahlung: 'Nachzahlung', erstattung: 'Erstattung', keine: 'nichts zu buchen' } as const
export const METHODE_LABEL = { soll: 'Soll-Versteuerung', ist: 'Ist-Versteuerung' } as Record<string, string>

// ---------------------------------------------------------------------------
// Ausgabe, Versand, Zugang und Frist (Stufe 6e-4; Backend 6d-1 bis 6d-3)
// ---------------------------------------------------------------------------

export const VERSANDWEG_LABEL: Record<BKVersandweg, string> = {
  email: 'E-Mail', brief: 'Brief', persoenlich: 'Persönlich übergeben', bote: 'Bote', einschreiben: 'Einschreiben', sonstig: 'Sonstiger Weg',
}
/** Wege für den manuellen Versandvermerk (Versand außerhalb des Systems). */
export const VERSANDWEGE_MANUELL: BKVersandweg[] = ['email', 'brief', 'persoenlich', 'bote', 'einschreiben', 'sonstig']

export const ZUGANG_ART_LABEL: Record<BKZugangArt, string> = {
  email_vermutet: 'E-Mail (vermuteter Zugang)', brief_vermutet: 'Brief (vermuteter Zugang)', einschreiben: 'Einschreiben', bote: 'Bote',
  persoenlich: 'Persönlich übergeben', sonstig: 'Sonstiger Nachweis',
}
/** Manuell erfassbare Zugangsarten; `*_vermutet` setzt nur die Übernahme des Vorschlags. */
export const ZUGANG_ARTEN_MANUELL: BKZugangArtManuell[] = ['einschreiben', 'bote', 'persoenlich', 'sonstig']

export const SCHREIBEN_STATUS_LABEL: Record<string, string> = {
  entwurf: 'Entwurf', zur_pruefung: 'zur Prüfung', freigegeben: 'freigegeben', versendet: 'versendet', verworfen: 'verworfen',
  versand_fehlgeschlagen: 'Versand fehlgeschlagen',
}
export const KANAL_LABEL: Record<string, string> = { brief: 'Brief', email: 'E-Mail', epost: 'E-Post', portal: 'Portal' }
/** Anschreiben, die der Versand noch anstoßen kann (Spiegel von `STATUS_SCHREIBEN_ZU_VERSENDEN`). */
const SCHREIBEN_ZU_VERSENDEN = ['zur_pruefung', 'freigegeben', 'versand_fehlgeschlagen']

export const VERSAND_ZUSTAND_LABEL: Record<BKVersandZustand, string> = {
  bereit: 'bereit', vorbereitet: 'vorbereitet', versendet: 'versendet', blockiert: 'blockiert',
}

export const HINWEIS_PDF_ENTWURF =
  'ENTWURF: Die PDFs tragen das Wasserzeichen „ENTWURF“, bis die finalen PDFs erzeugt sind. Nur das finale PDF im DMS ist der Beleg für den Mieter.'
export const HINWEIS_ZUGANG_BEWEIS =
  'Den Zugang der Abrechnung beim Mieter hat der Vermieter zu beweisen (§ 556 Abs. 3 BGB). Der Vorschlag ist nur eine Vermutung aus dem '
  + 'Versandtag (E-Mail: Versandtag, Brief: Versandtag + 4 Tage) und wird nie automatisch gesetzt. Bitte nur übernehmen, wenn kein besserer Nachweis vorliegt.'
export const HINWEIS_VERSAND_GESPERRT_TITEL = 'PDF-Erzeugung und Versand sind auf diesem System gesperrt'
export const HINWEIS_NACH_VERBUCHEN = 'Finale PDFs und Versand gibt es erst für eine verbuchte Abrechnung. Die Entwurfs-PDFs und die Belegliste stehen jederzeit bereit.'
export const ZUGANG_403_TEXT = 'Ein bereits erfasster Zugang darf nur ein Administrator (Superuser) ändern, mit einer Begründung von mindestens 10 Zeichen.'

/** Kurztext zu den Warn- und Hindernis-Codes der Versandvorschau. */
export const VERSAND_HINWEIS_LABEL: Record<string, string> = {
  anschrift_pruefen_ehemaliger_mieter: 'Anschrift prüfen (ehemaliger Mieter)',
  zugang_vor_frist_unsicher: 'Zugang vor Fristende unsicher',
  mailversand_inaktiv: 'E-Mail-Versand nicht freigeschaltet',
  pdf_fehlt: 'Finales PDF fehlt',
  vorlage_fehlt: 'Vorlage fehlt',
  status_nicht_versandfaehig: 'Status nicht versandfähig',
}
export const versandHinweisLabel = (code: string): string => VERSAND_HINWEIS_LABEL[code] ?? code
/** Die Meldungen des Backends beginnen mit „Vertrag <Nr>: “; in der Zeile des Vertrags ist das überflüssig. */
export const ohneVertragPraefix = (meldung: string): string => meldung.replace(/^Vertrag [^:]+: /, '')

// --- Fristampel des Backends (§ 556 Abs. 3 BGB) -----------------------------

export const FRIST_ZUSTAND_KLASSE: Record<BKFristZustand, string> = {
  keine: 'bg-gray-100 text-gray-500', info: 'bg-blue-100 text-blue-800', gruen: 'bg-green-100 text-green-800',
  gelb: 'bg-yellow-100 text-yellow-800', rot: 'bg-red-100 text-red-700',
}
/** Kurzbezeichnung je Code der Fristampel (der ausführliche Text des Backends steht im Tooltip bzw. darunter). */
export const FRIST_CODE_LABEL: Record<string, string> = {
  frist_abgelaufen: 'Frist abgelaufen', frist_knapp: 'Frist knapp', frist_naht: 'Frist naht', zugang_nach_frist: 'Zugang nach Frist',
  zugang_fristgerecht: 'Zugang fristgerecht', frist_offen: 'Frist offen', keine_ausschlussfrist: 'Gewerbe: keine Ausschlussfrist',
  keine_nachzahlung: 'keine Nachzahlung', nicht_aktiv: 'nicht aktiv', keine_mieterabrechnung: 'keine Mieterabrechnung',
}
/** Anzeige der Ampel: Kurztext (bei knapper/nahender Frist mit Resttagen) und der ausführliche Text des Backends. */
export function fristAmpelAnzeige(f: BKFristAmpelDaten): { zustand: BKFristZustand; code: string; kurz: string; text: string } {
  let kurz = FRIST_CODE_LABEL[f.code] ?? f.text
  if ((f.code === 'frist_knapp' || f.code === 'frist_naht') && Number.isFinite(f.tage_bis_frist)) {
    kurz = `${kurz} (noch ${f.tage_bis_frist} ${f.tage_bis_frist === 1 ? 'Tag' : 'Tage'})`
  }
  return { zustand: f.zustand, code: f.code, kurz, text: f.text }
}
/** Das Backend liefert die Ampel nur für feste Versionen (verbucht/versendet); davor gilt die Restlaufzeit-Ampel des Clients. */
export const backendAmpelGilt = (a: { status: BKStatus; fristampel?: BKFristAmpelDaten | null }): boolean =>
  (a.status === 'verbucht' || a.status === 'versendet') && !!a.fristampel

// --- Freigaben (Spiegel der Backend-Regeln; verbindlich entscheidet das Backend) ---

const VERSANDFAEHIG: readonly BKStatus[] = ['verbucht', 'versendet']
export const istVersandfaehig = (s: BKStatus): boolean => VERSANDFAEHIG.includes(s)

/** Grund, warum PDF-Erzeugung/Versand gesperrt sind (Schalter und harte Code-Sperre), sonst null. */
export function versandSperrgrund(schalter: BKVersandSchalter | null | undefined): string | null {
  if (!schalter) return null
  return schalter.frei ? null : (schalter.grund ?? 'PDF-Erzeugung und Versand sind auf diesem System gesperrt.')
}

/** „Finale PDFs erzeugen“: nur verbucht/versendet, Schalter frei, bei steuerpflichtigen Verträgen auch der USt-Schalter, und nur wenn noch PDFs fehlen. */
export function pdfErzeugenFreigabe(
  a: Pick<BKAbrechnungDetail, 'status' | 'mieterabrechnungen'>, schalter: BKVersandSchalter | null | undefined,
): AktionsFreigabe {
  if (!istVersandfaehig(a.status)) return { erlaubt: false, grund: HINWEIS_NACH_VERBUCHEN }
  if (!schalter) return { erlaubt: false, grund: 'Schalterstand wird geladen…' }
  const sperre = versandSperrgrund(schalter)
  if (sperre) return { erlaubt: false, grund: sperre }
  const offen = a.mieterabrechnungen.filter(m => !m.dokument)
  if (offen.some(m => m.umsatzsteuer_option) && !schalter.ust_aktiv) {
    return { erlaubt: false, grund: 'Steuerpflichtige Mieterabrechnungen: zusätzlich Freigabe MIET_BK_ABRECHNUNG_UST_AKTIV nötig.' }
  }
  if (offen.length === 0) return { erlaubt: false, grund: 'Alle finalen PDFs sind bereits erzeugt.' }
  return { erlaubt: true }
}

/** IDs der Mieterabrechnungen, die der Versand gerade vorbereiten kann (Zustand „bereit“). */
export const idsBereit = (v: BKVersandvorschau | undefined): string[] => (v?.mieter ?? []).filter(m => m.zustand === 'bereit').map(m => m.mieterabrechnung)
/** IDs mit einem vorbereiteten Anschreiben, das noch versendet werden kann. */
export const idsVersendbar = (v: BKVersandvorschau | undefined): string[] =>
  (v?.mieter ?? []).filter(m => m.zustand === 'vorbereitet' && !!m.schreiben && SCHREIBEN_ZU_VERSENDEN.includes(m.schreiben.status)).map(m => m.mieterabrechnung)

const GLOBALE_VERSAND_HINDERNISSE = ['status_nicht_versandfaehig', 'vorlage_fehlt']

/** „Versand vorbereiten“ / „Versenden“. Gesperrt bei Schalter, globalem Hindernis (Status, Vorlage) oder wenn nichts zu tun ist. */
export function versandFreigabe(v: BKVersandvorschau | undefined, aktion: 'vorbereiten' | 'versenden'): AktionsFreigabe {
  if (!v) return { erlaubt: false, grund: 'Versandvorschau wird geladen…' }
  if (!istVersandfaehig(v.status)) return { erlaubt: false, grund: HINWEIS_NACH_VERBUCHEN }
  const sperre = versandSperrgrund(v.schalter)
  if (sperre) return { erlaubt: false, grund: sperre }
  const global = v.hindernisse.find(h => GLOBALE_VERSAND_HINDERNISSE.includes(h.code))
  if (global) return { erlaubt: false, grund: global.meldung }
  if (aktion === 'vorbereiten') {
    return idsBereit(v).length > 0 ? { erlaubt: true } : { erlaubt: false, grund: 'Es ist keine Mieterabrechnung zum Vorbereiten bereit (finales PDF nötig).' }
  }
  return idsVersendbar(v).length > 0 ? { erlaubt: true } : { erlaubt: false, grund: 'Es gibt kein vorbereitetes Anschreiben zum Versenden.' }
}

/** Manueller Versandvermerk je Mieterabrechnung: nur ohne vermerkten Versand und mit finalem PDF. */
export function versandManuellFreigabe(m: Pick<BKMieterabrechnung, 'versendet_am' | 'dokument'>, kopfStatus: BKStatus): AktionsFreigabe {
  if (!istVersandfaehig(kopfStatus)) return { erlaubt: false, grund: HINWEIS_NACH_VERBUCHEN }
  if (m.versendet_am) return { erlaubt: false, grund: 'Der Versand ist bereits vermerkt.' }
  if (!m.dokument) return { erlaubt: false, grund: 'Zuerst das finale PDF erzeugen.' }
  return { erlaubt: true }
}

export const MIN_NACHWEIS_AENDERUNG = 10

/** Zugang erfassen/ändern: ein gesetzter Zugang darf nur ein Superuser ändern (verbindlich prüft das Backend: 403). */
export function zugangFreigabe(m: Pick<BKMieterabrechnung, 'zugang_am'>, kopfStatus: BKStatus, istSuperuser: boolean): AktionsFreigabe & { aendern: boolean } {
  const aendern = !!m.zugang_am
  if (!istVersandfaehig(kopfStatus)) return { erlaubt: false, grund: HINWEIS_NACH_VERBUCHEN, aendern }
  if (aendern && !istSuperuser) return { erlaubt: false, grund: 'Ein erfasster Zugang darf nur ein Administrator (Superuser) ändern.', aendern }
  return { erlaubt: true, aendern }
}

/** Eingabeprüfung des Zugangsdialogs (Spiegel; Datumsgrenzen und Set-once prüft das Backend). `null` = in Ordnung. */
export function zugangEingabeFehler(
  w: { datum: string; nachweis: string }, o: { aendern: boolean; heute: string },
): string | null {
  if (!w.datum) return 'Bitte das Zugangsdatum angeben.'
  if (w.datum > o.heute) return 'Das Zugangsdatum darf nicht in der Zukunft liegen.'
  const n = w.nachweis.trim().length
  if (o.aendern) return n >= MIN_NACHWEIS_AENDERUNG ? null : `Bitte die Änderung mit mindestens ${MIN_NACHWEIS_AENDERUNG} Zeichen begründen.`
  return n > 0 ? null : 'Bitte einen Nachweis angeben (z. B. Einlieferungsbeleg, Empfangsbestätigung).'
}

/** Eingabeprüfung des manuellen Versandvermerks (Nachweis ist Pflicht). */
export function versandManuellFehler(w: { datum: string; nachweis: string }, heute: string): string | null {
  if (!w.datum) return 'Bitte das Versanddatum angeben.'
  if (w.datum > heute) return 'Das Versanddatum darf nicht in der Zukunft liegen.'
  return w.nachweis.trim() ? null : 'Bitte einen Nachweis angeben (z. B. Einlieferungsbeleg, Übergabeprotokoll).'
}

/** Rechnungsnummer nur bei steuerpflichtigen Verträgen (bei steuerfreien gibt es keine Rechnungsnummer). */
export const rechnungsnummerAnzeige = (m: Pick<BKMieterabrechnung, 'umsatzsteuer_option' | 'rechnungsnummer'>): string | null =>
  m.umsatzsteuer_option && m.rechnungsnummer ? m.rechnungsnummer : null

/** Zeile der Versandtabelle: Mieterabrechnung des Details, ergänzt um die Zeile der Versandvorschau (falls geladen). */
export interface VersandZeile { m: BKMieterabrechnung; v: BKVersandMieter | null }
export function versandZeilen(a: Pick<BKAbrechnungDetail, 'mieterabrechnungen'>, vorschau: BKVersandvorschau | undefined): VersandZeile[] {
  return a.mieterabrechnungen.map(m => ({ m, v: vorschau?.mieter.find(x => x.mieterabrechnung === m.id) ?? null }))
}

// --- Vermieter-Steuerangaben am Objekt (6d-1) ------------------------------

export const VERMIETER_FELDER = ['vermieter_name', 'vermieter_anschrift', 'vermieter_steuernummer', 'vermieter_ust_idnr'] as const
export type VermieterFeld = typeof VERMIETER_FELDER[number]
export const VERMIETER_LUECKE_LABEL = { name: 'Name', anschrift: 'Anschrift', steuernummer: 'Steuernummer oder USt-IdNr.' } as const
export type VermieterLuecke = keyof typeof VERMIETER_LUECKE_LABEL

/** Spiegel von `vermieter_steuerangaben_luecken`: Name, Anschrift und Steuernummer ODER USt-IdNr. (nur Anzeige; das PDF prüft das Backend). */
export function vermieterLuecken(o: Partial<Record<VermieterFeld, string | null>> | null | undefined): VermieterLuecke[] {
  const leer = (v: string | null | undefined) => !(v ?? '').trim()
  const luecken: VermieterLuecke[] = []
  if (leer(o?.vermieter_name)) luecken.push('name')
  if (leer(o?.vermieter_anschrift)) luecken.push('anschrift')
  if (leer(o?.vermieter_steuernummer) && leer(o?.vermieter_ust_idnr)) luecken.push('steuernummer')
  return luecken
}
export const HINWEIS_VERMIETER_STEUERANGABEN = 'wird für steuerpflichtige BK-Abrechnungen benötigt'
