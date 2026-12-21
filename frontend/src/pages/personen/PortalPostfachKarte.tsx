import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  PortalZustellung, zustellungBenachrichtigungWiederholen, zustellungBereitstellen,
  zustellungenLaden, zustellungZurueckziehen, ZustellungStatus,
} from '../../api/portal'
import { dokumenteApi } from '../../api/dokumente'
import { Button } from '../../components/ui/Button'

/**
 * „Portal-Postfach“ einer Person: Zustellungen mit Status, Zeitstempeln, Kopie und Porto
 * (Spec §6, E5/E11/E12/E18/E22). Keine Fachlogik hier, alles liefert das Backend.
 */
export const ZUSTELLUNG_STATUS_LABEL: Record<ZustellungStatus, string> = {
  bereitgestellt: 'Bereitgestellt',
  benachrichtigt: 'Benachrichtigt',
  benachrichtigung_fehlgeschlagen: 'Benachrichtigung fehlgeschlagen',
  abgerufen: 'Abgerufen',
  zurueckgezogen: 'Zurückgezogen',
}

const STATUS_STIL: Record<ZustellungStatus, string> = {
  bereitgestellt: 'bg-yellow-100 text-yellow-800',
  benachrichtigt: 'bg-blue-100 text-blue-700',
  benachrichtigung_fehlgeschlagen: 'bg-red-100 text-red-700',
  abgerufen: 'bg-green-100 text-green-800',
  zurueckgezogen: 'bg-gray-100 text-gray-600',
}

const KOPIE_STATUS_LABEL: Record<PortalZustellung['kopie_status'], string> = {
  nicht_noetig: 'nicht nötig', offen: 'offen', erledigt: 'erledigt', fehlgeschlagen: 'fehlgeschlagen',
}
const KOPIE_KANAL_LABEL: Record<PortalZustellung['kopie_kanal'], string> = {
  keine: 'Keine', email: 'E-Mail', post: 'Post',
}

function zeit(wert: string | null): string {
  return wert ? new Date(wert).toLocaleString('de-DE') : '–'
}

export function euro(cent: number | null): string {
  if (cent === null || cent === undefined) return '–'
  return (cent / 100).toLocaleString('de-DE', { style: 'currency', currency: 'EUR' })
}

function fehlertext(fehler: unknown, ersatz: string): string {
  const data = (fehler as { response?: { data?: { detail?: string; grund?: string[] } } })?.response?.data
  return data?.detail ?? data?.grund?.[0] ?? ersatz
}

function ZurueckziehenDialog({
  zustellung, onClose,
}: { zustellung: PortalZustellung; onClose: () => void }) {
  const qc = useQueryClient()
  const [grund, setGrund] = useState('')
  const [fehler, setFehler] = useState<string | null>(null)
  const mut = useMutation({
    mutationFn: () => zustellungZurueckziehen(zustellung.id, grund.trim()),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['portal-postfach'] }); onClose() },
    onError: e => setFehler(fehlertext(e, 'Zurückziehen fehlgeschlagen.')),
  })
  function senden() {
    if (!grund.trim()) { setFehler('Bitte einen Grund angeben.'); return }
    setFehler(null)
    mut.mutate()
  }
  return (
    <div role="dialog" aria-label="Zustellung zurückziehen"
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/40">
      <div className="bg-white rounded-lg shadow-lg p-5 w-full max-w-md space-y-3">
        <h3 className="font-semibold text-gray-800">Zustellung zurückziehen</h3>
        <p className="text-sm text-gray-600">
          „{zustellung.titel}“ ist danach im Portal nicht mehr abrufbar.
        </p>
        <label className="block text-sm text-gray-700">
          Grund (Pflicht)
          <textarea
            value={grund} onChange={e => setGrund(e.target.value)} rows={3}
            className="mt-1 w-full rounded border border-gray-300 px-2 py-1.5 text-sm"
          />
        </label>
        {fehler && <p className="text-sm text-red-600">{fehler}</p>}
        <div className="flex justify-end gap-2">
          <Button variant="secondary" size="sm" onClick={onClose}>Abbrechen</Button>
          <Button variant="danger" size="sm" disabled={mut.isPending} onClick={senden}>Zurückziehen</Button>
        </div>
      </div>
    </div>
  )
}

function ZustellungZeile({ z }: { z: PortalZustellung }) {
  const qc = useQueryClient()
  const [offen, setOffen] = useState(false)
  const [dialog, setDialog] = useState(false)
  const [fehler, setFehler] = useState<string | null>(null)
  const wiederholen = useMutation({
    mutationFn: () => zustellungBenachrichtigungWiederholen(z.id),
    onSuccess: () => { setFehler(null); qc.invalidateQueries({ queryKey: ['portal-postfach'] }) },
    onError: e => setFehler(fehlertext(e, 'Erneutes Senden fehlgeschlagen.')),
  })

  return (
    <li className="rounded border border-gray-200 p-3 space-y-1.5 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium text-gray-800">{z.titel}</span>
        <span className={`px-2 py-0.5 rounded text-xs font-medium ${STATUS_STIL[z.status]}`}>
          {ZUSTELLUNG_STATUS_LABEL[z.status]}
        </span>
        {z.porto_fehlt && (
          <span className="px-2 py-0.5 rounded text-xs font-medium bg-orange-100 text-orange-800">Porto fehlt</span>
        )}
      </div>
      {z.zu_haenden && <p className="text-gray-600">zu Händen {z.zusteller_name}</p>}
      <p className="text-xs text-gray-500">
        {z.objekt_bezeichnung}{z.einheit_bezeichnung ? ` · ${z.einheit_bezeichnung}` : ''}
      </p>
      <dl className="grid grid-cols-2 gap-x-4 gap-y-0.5 text-xs text-gray-600 sm:grid-cols-3">
        <div><dt className="inline text-gray-400">Bereitgestellt: </dt><dd className="inline">{zeit(z.bereitgestellt_am)}</dd></div>
        <div><dt className="inline text-gray-400">Benachrichtigt: </dt><dd className="inline">{zeit(z.benachrichtigt_am)}</dd></div>
        <div><dt className="inline text-gray-400">Erinnert: </dt><dd className="inline">{zeit(z.erinnert_am)}</dd></div>
        <div><dt className="inline text-gray-400">Zuerst abgerufen: </dt><dd className="inline">{zeit(z.zuerst_abgerufen_am)}</dd></div>
        <div><dt className="inline text-gray-400">Zuletzt abgerufen: </dt><dd className="inline">{zeit(z.zuletzt_abgerufen_am)}</dd></div>
        <div><dt className="inline text-gray-400">Abrufe: </dt><dd className="inline">{z.abruf_anzahl}</dd></div>
      </dl>
      <p className="text-xs text-gray-600">
        Kopie: {KOPIE_KANAL_LABEL[z.kopie_kanal]}
        {z.kopie_kanal !== 'keine' && ` (${KOPIE_STATUS_LABEL[z.kopie_status]})`}
        {z.kopie_kanal === 'post' && (
          <>
            {' · '}
            {z.post_kostenfrei ? 'kostenfrei' : (
              <>Seiten {z.seiten ?? '–'}, Blatt {z.blatt ?? '–'}, Porto {euro(z.porto_cent)}
                {z.porto_stufe_bezeichnung ? ` (${z.porto_stufe_bezeichnung})` : ''}, Kosten {euro(z.kosten_cent)}</>
            )}
          </>
        )}
      </p>
      {z.status === 'benachrichtigung_fehlgeschlagen' && z.benachrichtigung_fehler && (
        <p className="text-xs text-red-600">{z.benachrichtigung_fehler}</p>
      )}
      {z.kopie_fehler && <p className="text-xs text-red-600">{z.kopie_fehler}</p>}
      {z.status === 'zurueckgezogen' && (
        <p className="text-xs text-gray-600">
          Zurückgezogen {zeit(z.zurueckgezogen_am)} von {z.zurueckgezogen_von_name || '–'}: {z.zurueckgezogen_grund}
        </p>
      )}
      <div className="flex flex-wrap items-center gap-2 pt-1">
        {z.abrufe.length > 0 && (
          <button type="button" className="text-xs text-primary-700 underline" onClick={() => setOffen(o => !o)}>
            {offen ? 'Abrufe ausblenden' : `Abrufe anzeigen (${z.abrufe.length})`}
          </button>
        )}
        {z.status === 'benachrichtigung_fehlgeschlagen' && (
          <Button variant="secondary" size="sm" disabled={wiederholen.isPending} onClick={() => wiederholen.mutate()}>
            Benachrichtigung erneut senden
          </Button>
        )}
        {z.status !== 'zurueckgezogen' && (
          <Button variant="danger" size="sm" onClick={() => setDialog(true)}>Zurückziehen</Button>
        )}
      </div>
      {offen && (
        <ul className="text-xs text-gray-600 bg-gray-50 rounded p-2 space-y-0.5">
          {z.abrufe.map((a, i) => (
            <li key={i}>{zeit(a.zeitpunkt)} · {a.art} · {a.ip}</li>
          ))}
        </ul>
      )}
      {fehler && <p className="text-xs text-red-600">{fehler}</p>}
      {dialog && <ZurueckziehenDialog zustellung={z} onClose={() => setDialog(false)} />}
    </li>
  )
}

/** Dokumente dieser Person; die Dokumenten-API kennt keinen Personenfilter, daher clientseitig. */
function BereitstellenFormular({ personId }: { personId: string }) {
  const qc = useQueryClient()
  const [dokumentId, setDokumentId] = useState('')
  const [fehler, setFehler] = useState<string | null>(null)
  const dokumente = useQuery({
    queryKey: ['dokumente', 'person', personId],
    queryFn: async () => {
      const alle = await dokumenteApi.list()
      return alle.filter(d => (d as unknown as { person?: string | null }).person === personId)
    },
  })
  const mut = useMutation({
    mutationFn: () => zustellungBereitstellen(personId, dokumentId),
    onSuccess: () => {
      setFehler(null); setDokumentId('')
      qc.invalidateQueries({ queryKey: ['portal-postfach'] })
    },
    onError: e => setFehler(fehlertext(e, 'Bereitstellen fehlgeschlagen.')),
  })
  const liste = dokumente.data ?? []
  return (
    <div className="space-y-2 pt-2 border-t border-gray-100">
      <div className="flex flex-wrap items-center gap-2">
        <select
          aria-label="Dokument auswählen" value={dokumentId} onChange={e => setDokumentId(e.target.value)}
          className="rounded border border-gray-300 px-2 py-1.5 text-sm max-w-xs"
        >
          <option value="">{dokumente.isLoading ? 'Wird geladen…' : 'Dokument auswählen…'}</option>
          {liste.map(d => <option key={d.id} value={d.id}>{d.dateiname}</option>)}
        </select>
        <Button size="sm" disabled={!dokumentId || mut.isPending} onClick={() => mut.mutate()}>
          Dokument bereitstellen
        </Button>
      </div>
      {!dokumente.isLoading && liste.length === 0 && (
        <p className="text-xs text-gray-400">Zu dieser Person sind keine Dokumente abgelegt.</p>
      )}
      {fehler && <p className="text-sm text-red-600">{fehler}</p>}
    </div>
  )
}

export function PortalPostfachKarte({ personId }: { personId: string }) {
  const { data, isLoading, isError } = useQuery({
    queryKey: ['portal-postfach', personId],
    queryFn: () => zustellungenLaden({ person: personId }),
  })
  return (
    <div className="rounded-lg border border-gray-200 p-5 space-y-3">
      <h2 className="text-sm font-semibold text-gray-700 uppercase tracking-wide">Portal-Postfach</h2>
      {isLoading && <p className="text-sm text-gray-400">Wird geladen…</p>}
      {isError && <p className="text-sm text-red-600">Das Postfach konnte nicht geladen werden.</p>}
      {data && data.length === 0 && <p className="text-sm text-gray-500">Noch keine Zustellungen im Portal.</p>}
      {data && data.length > 0 && (
        <ul className="space-y-2">{data.map(z => <ZustellungZeile key={z.id} z={z} />)}</ul>
      )}
      <BereitstellenFormular personId={personId} />
    </div>
  )
}
