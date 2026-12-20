import { Fragment, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { apiFehler } from '../../../api/fehler'
import { mietBkAbrechnungApi, type BKAbrechnung } from '../../../api/mietBkAbrechnung'
import { Button } from '../../../components/ui/Button'
import { FehlerText } from '../../../components/DialogRahmen'
import { STAMMDATEN_PFAD, bkDatum, bkEuro, gruppiereListe, zeitraumText } from './bkMieter'
import { BKFristAmpel, BKSchalterBanner, BKStatusBadge, bkTh, bkThR } from './BKBausteine'
import { NeueBKAbrechnungDialog } from './NeueBKAbrechnungDialog'
import { useBKListe } from './bkQueries'

function Zeile({ a, vorversion }: { a: BKAbrechnung; vorversion?: boolean }) {
  return (
    <tr className={vorversion ? 'bg-gray-50 text-gray-500' : ''} data-testid={vorversion ? 'bk-vorversion-zeile' : 'bk-liste-zeile'}>
      <td className={`px-3 py-2 whitespace-nowrap ${vorversion ? 'pl-8' : ''}`}>{zeitraumText(a.zeitraum_von, a.zeitraum_bis)}</td>
      <td className="px-3 py-2 whitespace-nowrap">
        V{a.version}
        {a.version > 1 && <span className="ml-1 inline-block rounded px-1.5 py-0.5 text-xs bg-amber-100 text-amber-900">Korrektur</span>}
      </td>
      <td className="px-3 py-2"><BKStatusBadge status={a.status} /></td>
      <td className="px-3 py-2"><BKFristAmpel abrechnung={a} /></td>
      <td className="px-3 py-2 text-right">{bkEuro(a.summe_kosten)}</td>
      <td className="px-3 py-2 text-right">{bkEuro(a.summe_umgelegt)}</td>
      <td className="px-3 py-2 text-right">{bkEuro(a.summe_vermieteranteil)}</td>
      <td className="px-3 py-2 whitespace-nowrap">{bkDatum(a.abrechnungsdatum)}</td>
      <td className="px-3 py-2 text-right">
        <Link className="text-sm text-primary-600 hover:underline" to={`/abrechnung-wp/bk-mieter/${a.id}`} data-testid="bk-oeffnen">Öffnen</Link>
      </td>
    </tr>
  )
}

/** Tab „Abrechnungen“: Liste je Zeitraum mit maßgeblicher Version, Fristampel und aufklappbaren Vorversionen; „Neue Abrechnung“. */
export function BKAbrechnungsListe({ objektId }: { objektId: string }) {
  const navigate = useNavigate()
  const liste = useBKListe(objektId)
  const [neu, setNeu] = useState(false)
  const [offen, setOffen] = useState<Record<string, boolean>>({})
  const gruppen = gruppiereListe(liste.data ?? [])
  // Schalterstand (Verbuchen gesperrt?) steht nur an der Verbuchungsvorschau; eine Abrechnung genügt als Stichprobe.
  const stichprobe = gruppen[0]?.massgeblich
  const schalter = useQuery({
    queryKey: ['miet-bk', 'verbuchungsvorschau', stichprobe?.id, 'schalter'],
    queryFn: () => mietBkAbrechnungApi.verbuchungsvorschau(stichprobe!.id),
    enabled: !!stichprobe,
    retry: false,
    select: v => v.schalter,
  })

  return (
    <div className="space-y-4" data-testid="bk-abrechnungen">
      <div className="flex items-center justify-between">
        <h2 className="text-sm font-semibold text-gray-800">Abrechnungen</h2>
        <Button size="sm" onClick={() => setNeu(true)} data-testid="bk-neue-abrechnung">Neue Abrechnung</Button>
      </div>
      {schalter.data && <BKSchalterBanner schalter={schalter.data} />}
      {liste.isLoading && <p className="text-sm text-gray-500">Lade…</p>}
      {liste.isError && <FehlerText text={apiFehler(liste.error, 'Die Abrechnungen konnten nicht geladen werden.')} />}
      {liste.data && gruppen.length === 0 && (
        <div className="bg-white border rounded-lg p-4 text-sm text-gray-600 space-y-1" data-testid="bk-liste-leer">
          <p>Noch keine Abrechnung. Vorher die Stammdaten prüfen (Kostenzuordnung, Verträge).</p>
          <Link className="text-primary-600 hover:underline" to={`${STAMMDATEN_PFAD}&objekt=${objektId}`}>Zu den Stammdaten</Link>
        </div>
      )}
      {gruppen.length > 0 && (
        <div className="bg-white border rounded-lg overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="bg-gray-50"><tr>
              <th className={bkTh}>Zeitraum</th><th className={bkTh}>Version</th><th className={bkTh}>Status</th><th className={bkTh}>Frist</th>
              <th className={bkThR}>Kosten gesamt</th><th className={bkThR}>Umgelegt</th><th className={bkThR}>Vermieteranteil</th>
              <th className={bkTh}>Abrechnungsdatum</th><th />
            </tr></thead>
            <tbody className="divide-y">
              {gruppen.map(g => (
                <Fragment key={g.zeitraum_von}>
                  <Zeile a={g.massgeblich} />
                  {g.vorversionen.length > 0 && (
                    <tr>
                      <td colSpan={9} className="px-3 py-1 pl-8">
                        <button type="button" className="text-xs text-gray-600 hover:underline" aria-expanded={!!offen[g.zeitraum_von]}
                          onClick={() => setOffen(o => ({ ...o, [g.zeitraum_von]: !o[g.zeitraum_von] }))} data-testid="bk-vorversionen-toggle">
                          {offen[g.zeitraum_von] ? 'Ältere Versionen ausblenden' : `${g.vorversionen.length} ältere ${g.vorversionen.length === 1 ? 'Version' : 'Versionen'} anzeigen`}
                        </button>
                      </td>
                    </tr>
                  )}
                  {offen[g.zeitraum_von] && g.vorversionen.map(v => <Zeile key={v.id} a={v} vorversion />)}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {neu && (
        <NeueBKAbrechnungDialog objektId={objektId} vorhandene={liste.data ?? []} onClose={() => setNeu(false)}
          onAngelegt={id => { setNeu(false); navigate(`/abrechnung-wp/bk-mieter/${id}`) }} />
      )}
    </div>
  )
}
