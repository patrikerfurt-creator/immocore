import { useQuery } from '@tanstack/react-query'
import { ustVoranmeldungApi } from '../../api/ustVoranmeldung'
import { apiFehler } from '../../api/fehler'
import {
  FINANZAMT_SAEUMNIS_HINWEIS, formatEuro, istOffeneVoranmeldung, offenerBetragText, ohneVorzeichen, richtungPasst,
  richtungsHinweis, zeitraumLabel,
} from './ustVoranmeldungHilfen'

/** Konten, die in ZH/SEV nur über Voranmeldung bzw. Finanzamt-Zahlung bebucht werden (Backend-Riegel E7). */
export const UST_VERRECHNUNGSKONTEN = ['1776', '1576', '1780']

/**
 * E-Banking, Buchungsart „USt-Zahlung/Erstattung Finanzamt“: Auswahl des Voranmeldungszeitraums aus den verbuchten,
 * noch offenen Voranmeldungen des Objekts. Zeigt nur an; Richtung, Obergrenze (Betrag <= offener Betrag) und alle
 * weiteren Prüfungen liegen im Backend.
 */
export function UStFinanzamtAuswahl({
  objektId, umsatzBetrag, zeitraumVon, onWaehle,
}: {
  objektId: string
  /** Betrag des Kontoumsatzes (Ausgang negativ, Eingang positiv). */
  umsatzBetrag: string
  zeitraumVon: string
  onWaehle: (zeitraumVon: string) => void
}) {
  const q = useQuery({
    queryKey: ['ust-voranmeldung', 'offene', objektId],
    queryFn: () => ustVoranmeldungApi.liste({ objekt: objektId, status: 'verbucht' }),
    select: liste => liste.filter(istOffeneVoranmeldung),
  })

  return (
    <div className="mb-3 space-y-2" data-testid="ust-finanzamt-auswahl">
      <p className="text-xs text-gray-500">Voranmeldungszeitraum auswählen</p>
      <p className="text-xs text-gray-600" data-testid="ust-finanzamt-richtung">{richtungsHinweis(umsatzBetrag)}</p>
      <p className="text-xs text-gray-500">{FINANZAMT_SAEUMNIS_HINWEIS}</p>
      {q.isError && (
        <p role="alert" className="text-sm text-red-600 whitespace-pre-line">
          {apiFehler(q.error, 'Die Voranmeldungen konnten nicht geladen werden.')}
        </p>
      )}
      <div className="border rounded overflow-hidden max-h-56 overflow-y-auto">
        <table className="w-full text-xs" aria-label="Offene Voranmeldungen">
          <thead className="bg-gray-50 sticky top-0">
            <tr>
              <th className="px-2 py-1.5 w-7" />
              <th className="text-left px-2 py-1.5 text-gray-600">Zeitraum</th>
              <th className="text-right px-2 py-1.5 text-gray-600">Offener Betrag</th>
            </tr>
          </thead>
          <tbody>
            {q.isLoading ? (
              <tr><td colSpan={3} className="px-2 py-5 text-center text-gray-400">Lade Voranmeldungen…</td></tr>
            ) : (q.data ?? []).length === 0 ? (
              <tr>
                <td colSpan={3} className="px-2 py-5 text-center text-gray-400">
                  Keine verbuchte Voranmeldung mit offenem Betrag
                </td>
              </tr>
            ) : (q.data ?? []).map(va => {
              const passt = richtungPasst(umsatzBetrag, va.offener_betrag)
              const gewaehlt = zeitraumVon === va.zeitraum_von
              return (
                <tr
                  key={va.id}
                  onClick={() => passt && onWaehle(gewaehlt ? '' : va.zeitraum_von)}
                  title={passt ? undefined : 'Die Richtung des Umsatzes passt nicht zum offenen Betrag dieses Zeitraums.'}
                  className={`border-t transition-colors ${passt ? 'cursor-pointer' : 'opacity-50 cursor-not-allowed'} ${
                    gewaehlt ? 'bg-blue-50' : passt ? 'hover:bg-gray-50' : ''
                  }`}
                >
                  <td className="px-2 py-2 text-center">
                    <input
                      type="radio" checked={gewaehlt} readOnly disabled={!passt}
                      className="pointer-events-none"
                      aria-label={`Zeitraum ${zeitraumLabel(va.zeitraum_von, va.zeitraum_bis)}`}
                    />
                  </td>
                  <td className="px-2 py-2">{zeitraumLabel(va.zeitraum_von, va.zeitraum_bis)}</td>
                  <td className="px-2 py-2 text-right tabular-nums">
                    {offenerBetragText(va.offener_betrag)}
                    <span className="block text-[10px] text-gray-400">
                      Obergrenze {formatEuro(ohneVorzeichen(va.offener_betrag))}
                    </span>
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </div>
  )
}
