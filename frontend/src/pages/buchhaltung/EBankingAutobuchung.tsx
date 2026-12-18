import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { mietAutobuchungApi } from '../../api/mietAutobuchung'
import { AUTOBUCHUNG_PFAD, bannerZaehlerText, grundTexte, umsatzHinweis, zaehlerWert } from './mietAutobuchung'

const TON_KLASSE = {
  gruen: 'bg-green-100 text-green-800',
  blau: 'bg-blue-100 text-blue-800',
  grau: 'bg-gray-100 text-gray-700',
  orange: 'bg-orange-100 text-orange-800',
}

/**
 * E-Banking, Kopf der Umsatzliste eines Miet-Objekts: „X automatisch gebuchte Zahlungen warten auf Prüfung“ mit Link zur Prüfliste.
 * Nichts bei 0 und bei Fehlern (der Hinweis ist nur ein Komfort).
 */
export function AutobuchungZaehlerBanner({ objektId }: { objektId: string }) {
  const zaehler = useQuery({
    queryKey: ['miet-autobuchung', 'zaehler', objektId],
    queryFn: () => mietAutobuchungApi.zaehler(objektId),
    retry: false,
  })
  const n = zaehlerWert(zaehler.data)
  if (n < 1) return null
  return (
    <div role="status" className="mb-3 p-3 bg-amber-50 border border-amber-300 rounded text-sm text-amber-900 flex justify-between gap-3" data-testid="autobuchung-zaehler-banner">
      <span>{bannerZaehlerText(n)}.</span>
      <Link to={`${AUTOBUCHUNG_PFAD}?objekt=${objektId}`} className="text-blue-700 hover:underline whitespace-nowrap" data-testid="autobuchung-zaehler-link">
        Zur Prüfliste
      </Link>
    </div>
  )
}

/** E-Banking, Detail eines Umsatzes: Hinweis zum Auto-Entscheid („Auto-gebucht“ / „Würde automatisch buchen (Probelauf)“), falls einer existiert. */
export function AutobuchungUmsatzHinweis({ kontoumsatzId, objektId }: { kontoumsatzId: string; objektId: string }) {
  const q = useQuery({
    queryKey: ['miet-autobuchung', 'entscheid-umsatz', kontoumsatzId],
    queryFn: () => mietAutobuchungApi.entscheide({ kontoumsatz: kontoumsatzId }),
    retry: false,
  })
  const entscheid = q.data?.[0]
  const hinweis = umsatzHinweis(entscheid)
  if (!entscheid || !hinweis) return null
  const gruende = entscheid.ergebnis === 'abgelehnt' ? grundTexte(entscheid) : []
  return (
    <section data-testid="autobuchung-umsatz-hinweis">
      <h3 className="text-xs font-semibold text-gray-400 uppercase tracking-wide mb-2">Auto-Buchung</h3>
      <div className="rounded-lg bg-gray-50 p-3 space-y-1.5 text-sm">
        <span className={`inline-flex items-center px-2 py-0.5 rounded text-xs font-medium ${TON_KLASSE[hinweis.ton]}`} data-testid="autobuchung-umsatz-badge">
          {hinweis.text}
        </span>
        {gruende.length > 0 && (
          <ul className="list-disc pl-4 text-xs text-gray-600">{gruende.map((g, i) => <li key={i}>{g}</li>)}</ul>
        )}
        <div>
          <Link to={`${AUTOBUCHUNG_PFAD}?objekt=${objektId}`} className="text-xs text-blue-700 hover:underline">Zur Prüfliste</Link>
        </div>
      </div>
    </section>
  )
}
