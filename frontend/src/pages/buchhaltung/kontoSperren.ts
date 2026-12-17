import type { Konto } from '../../types'
import { UST_VERRECHNUNGSKONTEN } from './UStFinanzamtAuswahl'

/**
 * Konten, die in ZH/SEV-Objekten NICHT über freie Konto-Auswahllisten bebucht werden (Stufe 5c-6b, Nutzerentscheidung B):
 * Vorsteuer 1576 (nur Rechnungsfreigabe, Jahresausgleich und USt-Voranmeldung) und Verrechnungskonto Finanzamt 1780 (nur
 * Finanzamt-Zahlung/Voranmeldung). 1776 (Umsatzsteuer) ist hier bewusst NICHT enthalten: Die Dialogbuchhaltung hat es bisher nie
 * gesperrt und die Entscheidung nennt nur 1576/1780 — im E-Banking bleibt es über `UST_VERRECHNUNGSKONTEN` gesperrt.
 * Das Backend sperrt verbindlich; das Frontend bietet die Konten nur nicht mehr an.
 */
export const MANUELL_GESPERRTE_KONTEN: readonly string[] = UST_VERRECHNUNGSKONTEN.filter(nr => nr !== '1776')

export const MANUELL_GESPERRT_HINWEIS =
  'In Mietobjekten (Zinshaus/SEV) stehen Vorsteuer (1576) und Verrechnungskonto Finanzamt (1780) hier nicht zur Auswahl — '
  + 'sie werden nur über Rechnungsfreigabe, USt-Voranmeldung bzw. Finanzamt-Zahlung bebucht.'

/** True, wenn das Konto im Mietobjekt (`istMietobjekt`) für die freie Kontowahl gesperrt ist. WEG: nie. */
export function istManuellGesperrt(kontonummer: string, istMietobjekt: boolean): boolean {
  return istMietobjekt && MANUELL_GESPERRTE_KONTEN.includes(kontonummer)
}

/** Konten für freie Auswahllisten: im Mietobjekt ohne 1576/1780, sonst unverändert. */
export function ohneGesperrteKonten<T extends Pick<Konto, 'kontonummer'>>(konten: T[], istMietobjekt: boolean): T[] {
  return istMietobjekt ? konten.filter(k => !istManuellGesperrt(k.kontonummer, true)) : konten
}
