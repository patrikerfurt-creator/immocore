import { useEffect, useState } from 'react'
import { vorsteuerSchluesselApi } from '../../api/vorsteuerSchluessel'
import type { SchluesselVorschau } from '../../api/vorsteuerSchluessel'
import { bewerteAnteiligOption, rechnungFehler } from './vorsteuerHilfen'
import type { AnteiligStatus } from './vorsteuerHilfen'

/**
 * Lädt die Schlüssel-Vorschau (aktiver vorläufiger Schlüssel, Freischaltungs-Flag) zu Objekt + Jahr und bewertet damit die Option
 * „Vorsteuer anteilig“ (`bewerteAnteiligOption`). Bei Kostenverursacher (kein Gemeinkosten-Fall) oder ohne Objekt wird nichts geladen.
 * Reine Anzeige-Hilfe: zulässig ist „anteilig“ nur nach der verbindlichen Prüfung des Backends bei Speichern/Freigabe.
 */
export function useAnteiligStatus(
  { objektId, jahr, hatKostenverursacher, aktiv = true }:
  { objektId: string | null | undefined; jahr: number; hatKostenverursacher: boolean; aktiv?: boolean },
): AnteiligStatus {
  const [ergebnis, setErgebnis] = useState<{ key: string; vorschau: SchluesselVorschau | null; fehler: string | null } | null>(null)
  const key = `${objektId ?? ''}:${jahr}`
  const laden = aktiv && !!objektId && !hatKostenverursacher

  useEffect(() => {
    if (!laden || !objektId) return
    let abgebrochen = false
    vorsteuerSchluesselApi.vorschau({ objekt: objektId, jahr, art: 'vorlaeufig' })
      .then(v => { if (!abgebrochen) setErgebnis({ key, vorschau: v, fehler: null }) })
      .catch(e => {
        if (!abgebrochen) setErgebnis({ key, vorschau: null, fehler: rechnungFehler(e, 'Die Vorsteuer-Vorschau konnte nicht geladen werden.') })
      })
    return () => { abgebrochen = true }
  }, [laden, objektId, jahr, key])

  const aktuell = ergebnis?.key === key ? ergebnis : null
  return bewerteAnteiligOption({
    jahr, hatKostenverursacher, vorschau: aktuell?.vorschau ?? null, fehler: aktuell?.fehler ?? null, laedt: aktuell == null,
  })
}
