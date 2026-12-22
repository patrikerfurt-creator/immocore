import type { ObjektTyp, VorlagenAnlass, VorlagenDokTyp, VorlagenKanal, VorlagenVersionStatus, ZustellKanal } from '../../types'

// Spiegel von Vorlage.ANLASS_CHOICES / KANAL_CHOICES / VorlagenVersion.STATUS_CHOICES (Backend).
export const ANLASS_LABEL: Record<VorlagenAnlass, string> = {
  eigentuemer_begruessung: 'Begrüßung neuer Eigentümer',
  eigentuemer_verabschiedung: 'Verabschiedung Voreigentümer',
  mahnung_stufe_1: 'Mahnung Stufe 1 (Zahlungserinnerung)',
  mahnung_stufe_2: 'Mahnung Stufe 2',
  mahnung_stufe_3: 'Mahnung Stufe 3 (letzte Mahnung)',
  etv_einladung: 'Einladung Eigentümerversammlung',
  eigentuemer_allgemein: 'Allgemeines Eigentümerschreiben',
  vorgang_antwort: 'Vorgangsantwort',
  sonderumlage: 'Sonderumlage',
}

export const ANLASS_OPTIONEN = (Object.keys(ANLASS_LABEL) as VorlagenAnlass[]).map(value => ({
  value, label: ANLASS_LABEL[value],
}))

// Spiegel von korrespondenz/dok_typen.py: Anzeige, erlaubte Objektarten, Standard je Anlass.
export const DOK_TYP_LABEL: Record<VorlagenDokTyp, string> = {
  allg_schriftverkehr: 'Allg. Schriftverkehr',
  weg_abrechnung: 'WEG-Abrechnung',
  einzelwirtschaftsplan: 'Einzelwirtschaftsplan',
  mahnung: 'Mahnung',
  bk_abrechnung: 'BK-Abrechnung',
  einladung_etv: 'Einladung ETV',
  sonderumlage: 'Sonderumlage',
}

export const DOK_TYP_OPTIONEN = (Object.keys(DOK_TYP_LABEL) as VorlagenDokTyp[]).map(value => ({
  value, label: DOK_TYP_LABEL[value],
}))

const ALLE_OBJEKTARTEN: ObjektTyp[] = ['WEG', 'ZH', 'SEV']

export const DOK_TYP_OBJEKTARTEN: Record<VorlagenDokTyp, ObjektTyp[]> = {
  allg_schriftverkehr: ALLE_OBJEKTARTEN,
  weg_abrechnung: ['WEG'],
  einzelwirtschaftsplan: ['WEG'],
  mahnung: ALLE_OBJEKTARTEN,
  bk_abrechnung: ['ZH', 'SEV'],
  einladung_etv: ALLE_OBJEKTARTEN,
  sonderumlage: ALLE_OBJEKTARTEN,
}

/** Standard-Dok-Typ zum Anlass einer neuen Vorlage (wie Backend `dok_typen.aus_anlass`). */
export function dokTypAusAnlass(anlass: string): VorlagenDokTyp {
  if (anlass.startsWith('mahnung_stufe_')) return 'mahnung'
  if (anlass === 'etv_einladung') return 'einladung_etv'
  if (anlass === 'sonderumlage') return 'sonderumlage'
  if (anlass === 'bk_abrechnung_mieter') return 'bk_abrechnung'
  return 'allg_schriftverkehr'
}

export function dokTypPasstZuObjektart(dokTyp: VorlagenDokTyp, objektTyp: ObjektTyp | null | undefined): boolean {
  return !objektTyp || (DOK_TYP_OBJEKTARTEN[dokTyp] ?? ALLE_OBJEKTARTEN).includes(objektTyp)
}

/** Dok-Typen, die zur Objektart passen (ohne Objektart: alle). */
export function dokTypOptionenFuer(objektTyp: ObjektTyp | null | undefined) {
  return DOK_TYP_OPTIONEN.filter(o => dokTypPasstZuObjektart(o.value, objektTyp))
}

/** Hinweistext, wenn eine Vorlage nicht zur Objektart passt (spiegelt die Backend-Meldung). */
export function dokTypObjektHinweis(dokTyp: VorlagenDokTyp, objektTyp: ObjektTyp | null | undefined): string | null {
  if (dokTypPasstZuObjektart(dokTyp, objektTyp)) return null
  return `Vorlage mit Dok-Typ ${DOK_TYP_LABEL[dokTyp]} ist nur für ${DOK_TYP_OBJEKTARTEN[dokTyp].join(' und ')}-Objekte.`
}

export const KANAL_LABEL: Record<VorlagenKanal, string> = {
  brief: 'Brief',
  email: 'E-Mail',
  beides: 'Brief und E-Mail',
}

/** Tatsächlicher Zustellweg je Empfänger im Serienlauf (Portal / E-Mail / E-Post). */
export const ZUSTELL_KANAL_LABEL: Record<ZustellKanal, string> = {
  portal: 'Portal',
  email: 'E-Mail',
  epost: 'E-Post',
}

/** Label für den `kanal` eines Schreibens – deckt Vorlagen- UND Zustellkanäle ab. */
export const SCHREIBEN_KANAL_LABEL: Record<string, string> = {
  brief: 'Brief',
  email: 'E-Mail',
  beides: 'Brief und E-Mail',
  portal: 'Portal',
  epost: 'E-Post',
}

export const VERSION_STATUS_LABEL: Record<VorlagenVersionStatus, string> = {
  entwurf: 'Entwurf',
  freigegeben: 'Freigegeben',
  abgeloest: 'Abgelöst',
}

/** Kurzform von `fehlerText` für synchrone Fehler (Axios-Response mit JSON). */
export function fehlerMeldung(error: unknown, fallback: string): string {
  // @ts-expect-error axios error shape
  const data = error?.response?.data
  if (!data) return fallback
  if (typeof data === 'string') return data
  if (data.detail) return String(data.detail)
  const werte = Object.values(data as Record<string, unknown>).flat()
  return werte.length > 0 ? werte.join(' ') : fallback
}
