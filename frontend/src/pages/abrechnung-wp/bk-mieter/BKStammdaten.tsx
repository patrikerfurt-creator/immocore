import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { mietBkStammdatenApi, type BKKostenzuordnung } from '../../../api/mietBkStammdaten'
import { mietvertraegeApi, type Mietvertrag } from '../../../api/mietvertraege'
import { objekteApi } from '../../../api/objekte'
import { apiFehler } from '../../../api/fehler'
import { Button } from '../../../components/ui/Button'
import { FehlerText } from '../../../components/DialogRahmen'
import { MietvertragDialog } from '../../mietvertraege/MietvertragDialog'
import { artStatus, type BKArtWahl } from '../../mietvertraege/mietvertragBk'
import { ART_LABEL, SCHLUESSEL_LABEL, UMLAGE_LABEL, bkDatum } from './bkMieter'
import { bkTh, invalidiereBK } from './BKBausteine'
import { BKArtBestaetigen } from './BKArtBestaetigen'
import { BKBestaetigenDialog } from './BKDialoge'
import { BKHinweisListe, type HinweisAktionEreignis } from './BKHinweisListe'
import { BKKostenzuordnungDialog } from './BKKostenzuordnungDialog'
import { BKObjektFelderKarte, BKVorbelegungKarte } from './BKStammdatenKarten'
import { BKVermieterWarnung } from './BKVermieterWarnung'

export const ZUORDNUNG_HINWEIS = 'Für eine Änderung ab einem Stichtag eine neue Zuordnung mit späterem „gültig ab“ anlegen.'

function Kostenzuordnungen({ objektId, zuordnungen }: { objektId: string; zuordnungen: BKKostenzuordnung[] }) {
  const qc = useQueryClient()
  const [dialog, setDialog] = useState<{ zuordnung: BKKostenzuordnung | null } | null>(null)
  const [loeschen, setLoeschen] = useState<BKKostenzuordnung | null>(null)
  return (
    <section className="bg-white border rounded-lg p-4 space-y-3" data-testid="bk-zuordnungen">
      <div className="flex items-center justify-between">
        <h2 className="text-sm font-semibold text-gray-800">Kostenzuordnungen</h2>
        <Button size="sm" onClick={() => setDialog({ zuordnung: null })} data-testid="bk-zuordnung-neu">Neue Zuordnung</Button>
      </div>
      {zuordnungen.length === 0 ? (
        <p className="text-sm text-gray-500" data-testid="bk-zuordnungen-leer">Noch keine Kostenzuordnung.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="bg-gray-50"><tr>
              <th className={bkTh}>Konto</th><th className={bkTh}>Kostenart</th><th className={bkTh}>Schlüsselart</th>
              <th className={bkTh}>Verteilerschlüssel</th><th className={bkTh}>Gültig ab</th><th className={bkTh}>Umlegen</th>
              <th className={bkTh}>Bemerkung</th><th className={bkTh}>Warnungen</th><th />
            </tr></thead>
            <tbody className="divide-y">
              {zuordnungen.map(z => (
                <tr key={z.id} data-testid="bk-zuordnung-zeile">
                  <td className="px-3 py-2 font-mono">{z.kontonummer}</td>
                  <td className="px-3 py-2">{z.kostenart_bezeichnung}</td>
                  <td className="px-3 py-2">{SCHLUESSEL_LABEL[z.schluessel_art]}</td>
                  <td className="px-3 py-2">{z.verteilerschluessel_bezeichnung ?? '—'}</td>
                  <td className="px-3 py-2">{bkDatum(z.gueltig_ab)}</td>
                  <td className="px-3 py-2">{z.umlegen ? 'ja' : 'nein'}</td>
                  <td className="px-3 py-2 text-gray-600">{z.bemerkung}</td>
                  <td className="px-3 py-2">
                    {z.warnungen.length > 0 && (
                      <ul className="text-xs text-amber-800 space-y-0.5" data-testid="bk-zuordnung-warnungen">
                        {z.warnungen.map((w, i) => <li key={i}>{w}</li>)}
                      </ul>
                    )}
                  </td>
                  <td className="px-3 py-2 whitespace-nowrap text-right space-x-2">
                    <button type="button" className="text-xs text-primary-600 hover:underline" onClick={() => setDialog({ zuordnung: z })}>Ändern</button>
                    <button type="button" className="text-xs text-red-600 hover:underline" onClick={() => setLoeschen(z)}>Löschen</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="text-xs text-gray-500">{ZUORDNUNG_HINWEIS}</p>
      {dialog && <BKKostenzuordnungDialog objektId={objektId} zuordnung={dialog.zuordnung} onClose={() => setDialog(null)} />}
      {loeschen && (
        <BKBestaetigenDialog
          titel="Kostenzuordnung löschen"
          text={`Die Zuordnung von Konto ${loeschen.kontonummer} (${loeschen.kostenart_bezeichnung}, gültig ab ${bkDatum(loeschen.gueltig_ab)}) wird gelöscht.`}
          aktion="Löschen"
          onBestaetigen={async () => { await mietBkStammdatenApi.zuordnungLoeschen(loeschen.id); invalidiereBK(qc) }}
          onClose={() => setLoeschen(null)}
        />
      )}
    </section>
  )
}

function kostenartenText(v: Mietvertrag): string {
  if (v.bk_umlage_modell !== 'abrechnung') return '—'
  const n = v.bk_kostenarten?.length ?? 0
  const zusatz = n > 0 ? ` + ${n} ${n === 1 ? 'Zusatzart' : 'Zusatzarten'}` : ''
  return v.bk_alle_betrkv ? `alle BetrKV${zusatz}` : n > 0 ? `${n} ${n === 1 ? 'Kostenart' : 'Kostenarten'}` : 'keine'
}

function Vertragsuebersicht({ vertraege, onBearbeiten }: {
  vertraege: { isLoading: boolean; isError: boolean; error: unknown; data?: Mietvertrag[] }
  onBearbeiten: (v: Mietvertrag) => void
}) {
  const liste = [...(vertraege.data ?? [])].sort((a, b) => a.einheit_nr.localeCompare(b.einheit_nr, 'de', { numeric: true }))
  return (
    <section className="bg-white border rounded-lg p-4 space-y-3" data-testid="bk-vertraege">
      <h2 className="text-sm font-semibold text-gray-800">Verträge im Objekt</h2>
      {vertraege.isLoading && <p className="text-sm text-gray-500">Lade…</p>}
      {vertraege.isError && <FehlerText text={apiFehler(vertraege.error, 'Die Verträge konnten nicht geladen werden.')} />}
      {vertraege.data && liste.length === 0 && <p className="text-sm text-gray-500">Keine Mietverträge im Objekt.</p>}
      {liste.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="bg-gray-50"><tr>
              <th className={bkTh}>Einheit</th><th className={bkTh}>Mieter</th><th className={bkTh}>Vertrag</th><th className={bkTh}>Status</th>
              <th className={bkTh}>Wohnraum/Gewerbe</th><th className={bkTh}>Umlagemodell</th><th className={bkTh}>Kostenarten</th><th />
            </tr></thead>
            <tbody className="divide-y">
              {liste.map(v => {
                const st = artStatus(v)
                return (
                  <tr key={v.id} data-testid="bk-vertrag-zeile" className="align-top">
                    <td className="px-3 py-2">{v.einheit_nr}</td>
                    <td className="px-3 py-2">{v.mieter_name}</td>
                    <td className="px-3 py-2 font-mono">{v.vertragsnummer}</td>
                    <td className="px-3 py-2">{v.status}</td>
                    <td className="px-3 py-2" data-testid="bk-vertrag-art">
                      {st === 'bestaetigt' ? (
                        <span className="inline-block rounded px-2 py-0.5 text-xs bg-green-100 text-green-800">
                          {ART_LABEL[v.mietverhaeltnis_art as BKArtWahl]} – bestätigt
                        </span>
                      ) : (
                        <div className="space-y-1">
                          <span className="inline-block rounded px-2 py-0.5 text-xs bg-amber-100 text-amber-900">nicht bestätigt</span>
                          <BKArtBestaetigen mietvertragId={v.id} />
                        </div>
                      )}
                    </td>
                    <td className="px-3 py-2">{UMLAGE_LABEL[v.bk_umlage_modell ?? 'keine']}</td>
                    <td className="px-3 py-2">{kostenartenText(v)}</td>
                    <td className="px-3 py-2 text-right whitespace-nowrap">
                      <Button size="sm" variant="secondary" onClick={() => onBearbeiten(v)}>Vertrag bearbeiten</Button>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}

/** Tab „Stammdaten“ der BK-Abrechnung Mieter: Objektfelder, Hindernisse, Vorbelegung, Kostenzuordnungen, Verträge im Objekt. */
export function BKStammdaten({ objektId }: { objektId: string }) {
  const [vertragId, setVertragId] = useState<string | null>(null)
  const stammdaten = useQuery({
    queryKey: ['miet-bk', 'stammdaten', objektId],
    queryFn: () => mietBkStammdatenApi.stammdaten(objektId),
  })
  const vertraege = useQuery({
    queryKey: ['mietvertraege', 'bk-objekt', objektId],
    queryFn: () => mietvertraegeApi.list({ objekt: objektId }),
  })
  const objekt = useQuery({ queryKey: ['objekte', objektId], queryFn: () => objekteApi.get(objektId) })

  if (stammdaten.isLoading) return <p className="text-sm text-gray-500">Lade…</p>
  if (stammdaten.isError || !stammdaten.data) {
    return <FehlerText text={apiFehler(stammdaten.error, 'Die Stammdaten konnten nicht geladen werden.')} />
  }
  const d = stammdaten.data
  const aufVertrag = (e: HinweisAktionEreignis) => { if (e.aktion === 'vertrag' && e.hinweis.mietvertrag_id) setVertragId(e.hinweis.mietvertrag_id) }
  const offenerVertrag = vertraege.data?.find(v => v.id === vertragId) ?? null

  return (
    <div className="space-y-4" data-testid="bk-stammdaten">
      <BKObjektFelderKarte objektId={objektId} felder={d.objekt} />
      <BKVermieterWarnung objekt={objekt.data} vertraege={vertraege.data} />
      <BKHinweisListe hinweise={d.hindernisse} objektId={objektId} aufStammdatenSeite onAktion={aufVertrag} />
      <BKVorbelegungKarte objektId={objektId} vorbelegung={d.vorbelegung} />
      <Kostenzuordnungen objektId={objektId} zuordnungen={d.zuordnungen} />
      <Vertragsuebersicht vertraege={vertraege} onBearbeiten={v => setVertragId(v.id)} />
      {offenerVertrag && (
        <MietvertragDialog
          einheit={{ id: offenerVertrag.einheit, einheit_nr: offenerVertrag.einheit_nr }}
          vertrag={offenerVertrag}
          objektUmsatzsteuerPflichtig={objekt.data?.umsatzsteuer_pflichtig ?? false}
          einheitTyp={objekt.data?.einheiten.find(e => e.id === offenerVertrag.einheit)?.einheit_typ ?? null}
          objektTyp={d.objekt.objekt_typ}
          onClose={() => setVertragId(null)}
        />
      )}
    </div>
  )
}
