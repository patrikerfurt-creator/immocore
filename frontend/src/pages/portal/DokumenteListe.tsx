import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { dokumentLaden, meineDokumente, PortalDokument } from '../../api/portal'
import { usePortalKontext } from './PortalKontextContext'
import { gruppiere } from './dokumentGruppen'

/**
 * Dokumentenliste des Portal-Postfachs (Spec §6).
 *
 * Wird im Reiter „Dokumente“ je Einheit und auf der Seite /portal/dokumente
 * verwendet. Alle queryKeys beginnen mit ['portal', 'dokumente'], damit ein
 * Abruf mit einem Prefix-Invalidate Liste und Zähler zugleich erneuert.
 */
export const DOKUMENTE_KEY = ['portal', 'dokumente'] as const

function datum(wert: string | null): string {
  return wert ? new Date(wert).toLocaleDateString('de-DE') : '—'
}

/** Datei per Blob holen (Header geht über den Portal-Client mit) und anzeigen oder speichern. */
async function oeffnen(dok: PortalDokument, art: 'ansicht' | 'download') {
  // Das Fenster wird synchron im Klick geöffnet, sonst blockiert der Browser es nach dem await.
  const fenster = art === 'ansicht' ? window.open('', '_blank') : null
  try {
    const blob = await dokumentLaden(dok.id, art)
    const url = URL.createObjectURL(new Blob([blob], { type: 'application/pdf' }))
    if (art === 'ansicht') {
      if (fenster) fenster.location.href = url
      else window.open(url, '_blank')
    } else {
      const a = document.createElement('a')
      a.href = url
      a.download = /\.pdf$/i.test(dok.titel) ? dok.titel : `${dok.titel}.pdf`
      document.body.appendChild(a)
      a.click()
      a.remove()
    }
    // Die URL bleibt kurz bestehen, damit das neue Fenster sie noch laden kann.
    setTimeout(() => URL.revokeObjectURL(url), 60_000)
  } catch (e) {
    fenster?.close()
    throw e
  }
}

export function DokumenteListe({
  einheitId = null, mitFilterNeu = false,
}: { einheitId?: string | null; mitFilterNeu?: boolean }) {
  const { eigentuemerId, istBevollmaechtigter } = usePortalKontext()
  const qc = useQueryClient()
  const [nurNeue, setNurNeue] = useState(false)
  const [fehler, setFehler] = useState<string | null>(null)
  const [zugeklappt, setZugeklappt] = useState<string[]>([])

  const { data, isLoading, isError } = useQuery({
    queryKey: [...DOKUMENTE_KEY, 'liste', eigentuemerId, einheitId, nurNeue],
    queryFn: () => meineDokumente({ eigentuemerId, einheitId, ungelesen: nurNeue }),
  })

  const abruf = useMutation({
    mutationFn: ({ dok, art }: { dok: PortalDokument; art: 'ansicht' | 'download' }) => oeffnen(dok, art),
    onSuccess: () => {
      setFehler(null)
      qc.invalidateQueries({ queryKey: DOKUMENTE_KEY })
    },
    onError: () => setFehler('Das Dokument konnte nicht geladen werden.'),
  })

  if (isLoading) return <p className="mt-[18px] text-sm text-portal-soft">Wird geladen…</p>
  if (isError) {
    return <p className="mt-[18px] text-sm text-portal-debit">Die Dokumente konnten nicht geladen werden.</p>
  }

  const liste = data ?? []
  const spalteEigentuemer = istBevollmaechtigter
  const spalten = 3 + (spalteEigentuemer ? 1 : 0) + (einheitId ? 0 : 1)
  const umschalten = (titel: string) => setZugeklappt(
    alt => alt.includes(titel) ? alt.filter(t => t !== titel) : [...alt, titel])

  return (
    <div className="mt-[18px]">
      {mitFilterNeu && (
        <label className="flex items-center gap-2 mb-3 text-[13.5px] text-portal-ink">
          <input type="checkbox" checked={nurNeue} onChange={e => setNurNeue(e.target.checked)} />
          Nur neue Dokumente
        </label>
      )}
      {fehler && <p className="mb-2 text-sm text-portal-debit">{fehler}</p>}
      {liste.length === 0 ? (
        <div className="px-6 py-[26px] text-center text-[13.5px] text-portal-soft bg-white border border-dashed border-portal-line rounded-[10px]">
          {nurNeue ? 'Keine neuen Dokumente.' : 'Noch keine Dokumente im Portal.'}
        </div>
      ) : (
        <div className="bg-white border border-portal-line rounded-[10px] overflow-x-auto">
          <table className="w-full text-[13.5px]">
            <thead>
              <tr className="text-left text-xs text-portal-soft border-b border-portal-line">
                <th className="px-4 py-2.5 font-semibold">Dokument</th>
                {spalteEigentuemer && <th className="px-4 py-2.5 font-semibold">Eigentümer</th>}
                {!einheitId && <th className="px-4 py-2.5 font-semibold">Einheit</th>}
                <th className="px-4 py-2.5 font-semibold">Bereitgestellt</th>
                <th className="px-4 py-2.5" />
              </tr>
            </thead>
            {gruppiere(liste).map(gruppe => {
              const offen = !zugeklappt.includes(gruppe.titel)
              return (
                <tbody key={gruppe.titel} className="border-b border-portal-line last:border-0">
                  <tr className="bg-portal-brand-soft">
                    <th colSpan={spalten} scope="colgroup" className="p-0 text-left font-semibold">
                      <button
                        type="button" aria-expanded={offen} onClick={() => umschalten(gruppe.titel)}
                        className="w-full flex items-center gap-2 px-4 py-2 text-left text-portal-brand"
                      >
                        <span aria-hidden="true" className="w-3 text-xs">{offen ? '▾' : '▸'}</span>
                        <span>{gruppe.titel}</span>
                        <span className="text-xs font-normal text-portal-soft">({gruppe.dokumente.length})</span>
                        {gruppe.anzahlNeu > 0 && (
                          <span className="px-1.5 py-0.5 rounded bg-white text-portal-brand text-[11px]">
                            {gruppe.anzahlNeu} neu
                          </span>
                        )}
                      </button>
                    </th>
                  </tr>
                  {offen && gruppe.dokumente.map(dok => (
                    <tr key={dok.id} className="border-b border-portal-line last:border-0">
                      <td className="px-4 py-2.5">
                        <span className={dok.neu ? 'font-semibold' : ''}>{dok.titel}</span>
                        {dok.neu && (
                          <span className="ml-2 px-1.5 py-0.5 rounded bg-portal-brand-soft text-portal-brand text-[11px] font-semibold">
                            Neu
                          </span>
                        )}
                      </td>
                      {spalteEigentuemer && <td className="px-4 py-2.5">{dok.eigentuemer_name}</td>}
                      {!einheitId && (
                        <td className="px-4 py-2.5">
                          {dok.objekt_bezeichnung}
                          {dok.einheit_bezeichnung ? <div className="text-xs text-portal-soft">{dok.einheit_bezeichnung}</div> : null}
                        </td>
                      )}
                      <td className="px-4 py-2.5 whitespace-nowrap">{datum(dok.bereitgestellt_am)}</td>
                      <td className="px-4 py-2.5 whitespace-nowrap text-right">
                        <button
                          type="button" disabled={abruf.isPending}
                          onClick={() => abruf.mutate({ dok, art: 'ansicht' })}
                          aria-label={`${dok.titel} ansehen`}
                          className="mr-3 font-semibold text-portal-brand hover:underline"
                        >
                          Ansehen
                        </button>
                        <button
                          type="button" disabled={abruf.isPending}
                          onClick={() => abruf.mutate({ dok, art: 'download' })}
                          aria-label={`${dok.titel} herunterladen`}
                          className="font-semibold text-portal-soft hover:text-portal-ink hover:underline"
                        >
                          Herunterladen
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              )
            })}
          </table>
        </div>
      )}
    </div>
  )
}

export function PortalDokumenteSeite() {
  return (
    <div>
      <h1 className="text-lg font-bold mt-6">Meine Dokumente</h1>
      <DokumenteListe mitFilterNeu />
    </div>
  )
}
