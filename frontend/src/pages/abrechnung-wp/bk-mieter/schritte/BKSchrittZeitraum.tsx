import { bkDatum, bkEuro, zeitraumText, HINWEIS_FRIST } from '../bkMieter'
import { BKFristAmpel, BKWeiter } from '../BKBausteine'
import { useBKStammdaten, useBKWirtschaftsjahre } from '../bkQueries'
import type { SchrittProps } from './BKSchrittTypen'

const QUELLE_TEXT = { buchungen: 'aus Buchungen', manuell: 'manuell erfasst' } as const

/** Schritt 1 (nur lesen): Zeitraum, Wirtschaftsjahr, Frist, Summen und die Kostenquelle des Objekts. */
export function BKSchrittZeitraum({ abrechnung: a, objektId, onWaehle }: SchrittProps) {
  const stammdaten = useBKStammdaten(objektId)
  const wjs = useBKWirtschaftsjahre(objektId)
  const wj = wjs.data?.find(w => w.id === a.wirtschaftsjahr)
  const quelle = stammdaten.data?.objekt.bk_kostenquelle
  return (
    <section className="bg-white border rounded-lg p-4 space-y-3" data-testid="bk-schritt-zeitraum">
      <h2 className="text-sm font-semibold text-gray-800">Zeitraum</h2>
      <dl className="grid grid-cols-1 sm:grid-cols-3 gap-3 text-sm">
        <div><dt className="text-xs font-medium text-gray-600">Abrechnungszeitraum</dt><dd data-testid="bk-zeitraum-text">{zeitraumText(a.zeitraum_von, a.zeitraum_bis)}</dd></div>
        <div><dt className="text-xs font-medium text-gray-600">Wirtschaftsjahr</dt><dd>{wj ? `Wirtschaftsjahr ${wj.jahr}` : '—'}</dd></div>
        <div><dt className="text-xs font-medium text-gray-600">Kostenquelle des Objekts</dt><dd data-testid="bk-zeitraum-quelle">{quelle ? QUELLE_TEXT[quelle] : '—'}</dd></div>
        <div>
          <dt className="text-xs font-medium text-gray-600">Frist (§ 556 Abs. 3 BGB)</dt>
          <dd className="space-y-1"><BKFristAmpel abrechnung={a} /><p className="text-xs text-gray-500">Frist bis {bkDatum(a.frist_bis)}</p></dd>
        </div>
        <div><dt className="text-xs font-medium text-gray-600">Kosten gesamt</dt><dd>{bkEuro(a.summe_kosten)}</dd></div>
        <div><dt className="text-xs font-medium text-gray-600">Umgelegt / Vermieteranteil</dt><dd>{bkEuro(a.summe_umgelegt)} / {bkEuro(a.summe_vermieteranteil)}</dd></div>
      </dl>
      <p className="text-xs text-gray-500">{HINWEIS_FRIST}</p>
      <BKWeiter von="zeitraum" onWaehle={onWaehle} />
    </section>
  )
}
