import { Link } from 'react-router-dom'
import { STAMMDATEN_PFAD } from './bkMieter'

/**
 * Platzhalter des Tabs „Abrechnungen“ (Stufe 6e-1). Die Liste mit Ampel, Versionen und „Neue Abrechnung“ folgt in Stufe 6e-2;
 * bis dahin zeigt der Tab nur den Hinweis auf die Stammdaten.
 */
export function BKAbrechnungsListe({ objektId }: { objektId: string }) {
  return (
    <div className="bg-white border rounded-lg p-4 space-y-2" data-testid="bk-abrechnungen-platzhalter">
      <p className="text-sm text-gray-700">
        Die Liste der Betriebskostenabrechnungen folgt mit dem nächsten Ausbauschritt. Vorher die Stammdaten prüfen
        (Kostenzuordnung, Verträge).
      </p>
      <Link className="text-sm text-primary-600 hover:underline" to={`${STAMMDATEN_PFAD}&objekt=${objektId}`}>Zu den Stammdaten</Link>
    </div>
  )
}
