import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { mietKautionApi, type KautionVorschau, type KautionZinsVerteilungVorschau } from '../../api/mietKaution'
import { apiFehler } from '../../api/fehler'
import { FehlerText } from '../../components/DialogRahmen'
import type { BankBuchung } from '../../types'
import {
  BestaetigungsBox, KautionVorschauAnzeige, SchalterAusHinweis, ZinsVerteilungVorschauAnzeige, kautionInputCls as inputCls,
  kautionLabelCls as labelCls, useVorschauZustand,
} from './MietKautionBausteine'
import {
  EBANKING_ART_LABEL, PHASE_LABEL, artBrauchtVertrag, baueEBankingKautionBody, ebankingArten, ebankingFehlend, kautionBetragEingabe,
  kautionEuro, type EBankingKautionBody, type KautionEBankingArt,
} from './mietKaution'

const ART_HINWEIS: Record<KautionEBankingArt, string> = {
  eingang: 'Zahlung des Mieters auf die Kaution (Soll Bank / Haben 1650); höchstens bis zur offenen Kaution. Mieterkonto, Mietsaldo und Offene Posten bleiben unberührt.',
  split: 'Die Überweisung enthält Kaution und Miete: Der Kautionsanteil wird als Eingang gebucht, der Rest als Mietzahlung (Tilgung wie üblich). Beide Teile entstehen gemeinsam und werden nur gemeinsam storniert.',
  zins: 'Zinsgutschrift der Bank für genau einen Vertrag (netto, Soll Bank / Haben 1650); nur Barkaution mit Anlagekonto, nicht für abgeschlossene Kautionen.',
  zins_verteilung: 'Eine Zinsgutschrift des Sammel-Treuhandkontos wird nach dem Tagesbestand der Kautionen im Zinszeitraum auf die Mieter verteilt. Ohne Auswahl: alle zinsfähigen Kautionen des Objekts.',
  rueckzahlung: 'Rückzahlung an den Mieter (Soll 1650 / Haben Bank); höchstens bis zum Bestand. Ein Ausgang an die Mieter-IBAN wird nie automatisch gebucht.',
}

/**
 * E-Banking, Buchungsart „Mietkaution“ (nur ZH/SEV): Art (nach Richtung des Umsatzes), Pflichtauswahl des Mietvertrags (nie vorausgewählt),
 * Pflicht-Vorschau mit Hash. Gebucht wird über „Bestätigen & Verbuchen“ des Slide-Overs; `onBody` meldet den Body erst, wenn eine
 * aktuelle Vorschau (und bei Pflichtbestätigung die Checkbox) vorliegt, sonst null. Es wird nichts gelernt.
 */
export function EBankingMietKaution({
  buchung, objektId, vorschlagVertragId, onBody,
}: {
  buchung: BankBuchung
  objektId: string
  /** Vertrag, den der Benutzer im Mieter-Vorschlag angeklickt hat (nie automatisch). */
  vorschlagVertragId?: string
  onBody: (body: EBankingKautionBody | null) => void
}) {
  const arten = ebankingArten(buchung.betrag)
  const [art, setArt] = useState<KautionEBankingArt>(arten[0])
  const [vertragId, setVertragId] = useState('')
  const [kautionBetrag, setKautionBetrag] = useState('')
  const [kapest, setKapest] = useState('')
  const [zinsVon, setZinsVon] = useState('')
  const [zinsBis, setZinsBis] = useState('')
  const [kautionIds, setKautionIds] = useState<string[]>([])

  // Ausdrückliche Wahl im Mieter-Vorschlag: Vertrag übernehmen (nur beim Wechsel der Prop).
  useEffect(() => {
    if (vorschlagVertragId) setVertragId(vorschlagVertragId)
  }, [vorschlagVertragId])

  const liste = useQuery({
    queryKey: ['miet-kaution', 'liste', 'objekt', objektId],
    queryFn: () => mietKautionApi.liste({ objekt: objektId }),
  })
  const kautionen = liste.data?.kautionen ?? []
  const gewaehlt = kautionen.find(k => k.mietvertrag_id === vertragId)
  const erkannteVertraege = (buchung.mieter_alternativen ?? []).map(a => a.mietvertrag_id)

  const fehlend = ebankingFehlend({ art, mietvertragId: vertragId, kautionBetrag, zinsVon, zinsBis })
  const gueltig = fehlend.length === 0 && (artBrauchtVertrag(art) ? !!gewaehlt : true)
  const schluessel = gueltig
    ? JSON.stringify([buchung.id, art, vertragId, kautionBetragEingabe(kautionBetrag), kapest.trim(), zinsVon, zinsBis, [...kautionIds].sort()])
    : null

  const z = useVorschauZustand<KautionVorschau | KautionZinsVerteilungVorschau>({
    schluessel,
    holeVorschau: async () => {
      const kontoumsatz = buchung.id
      switch (art) {
        case 'eingang': return mietKautionApi.eingangVorschau(gewaehlt!.id, { kontoumsatz })
        case 'rueckzahlung': return mietKautionApi.rueckzahlungVorschau(gewaehlt!.id, { kontoumsatz })
        case 'zins': return mietKautionApi.zinsVorschau(gewaehlt!.id, { kontoumsatz, kapest_info: kapest.trim() })
        case 'split': return mietKautionApi.splitVorschau(gewaehlt!.id, { kontoumsatz, kaution_betrag: kautionBetragEingabe(kautionBetrag)! })
        case 'zins_verteilung':
          return mietKautionApi.zinsVerteilungVorschau({
            kontoumsatz, zinszeitraum_von: zinsVon, zinszeitraum_bis: zinsBis, kaution_ids: kautionIds, kapest_info: kapest.trim(),
          })
      }
    },
  })

  // Body nur melden, wenn Vorschau aktuell und (falls verlangt) bestätigt ist.
  const hash = z.vorschau?.vorschau_hash ?? ''
  const bereit = z.buchenErlaubt
  const bestaetigt = z.bestaetigt
  useEffect(() => {
    onBody(bereit && hash
      ? baueEBankingKautionBody({
        art, mietvertragId: vertragId, kautionBetrag, kapestInfo: kapest, zinsVon, zinsBis, kautionIds, vorschauHash: hash,
        bestaetigt: z.verlangtBestaetigung && bestaetigt,
      })
      : null)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [bereit, hash, bestaetigt, schluessel])

  const toggleKaution = (id: string) => setKautionIds(l => (l.includes(id) ? l.filter(x => x !== id) : [...l, id]))
  const aktiv = liste.data?.kaution_aktiv

  return (
    <div className="mb-3 space-y-3" data-testid="ebanking-mietkaution">
      {aktiv === false && <SchalterAusHinweis />}

      {arten.length > 1 ? (
        <div>
          <label htmlFor="ek-art" className={labelCls}>Art der Kautionsbuchung</label>
          <select id="ek-art" className={inputCls} value={art} onChange={e => setArt(e.target.value as KautionEBankingArt)}>
            {arten.map(a => <option key={a} value={a}>{EBANKING_ART_LABEL[a]}</option>)}
          </select>
        </div>
      ) : (
        <p className="text-sm font-medium text-gray-700">{EBANKING_ART_LABEL[art]}</p>
      )}
      <p className="text-xs text-gray-600 bg-blue-50 border border-blue-200 rounded px-3 py-2" data-testid="ebanking-kaution-arthinweis">
        {ART_HINWEIS[art]}
      </p>

      {liste.isError && <FehlerText text={apiFehler(liste.error, 'Die Mietkautionen konnten nicht geladen werden.')} />}
      <div>
        <p className="text-xs text-gray-500 mb-1">
          {artBrauchtVertrag(art) ? 'Mietvertrag der Kaution wählen (Pflichtauswahl, es wird nichts vorausgewählt)'
            : 'Kautionen für die Verteilung (optional; ohne Auswahl alle zinsfähigen des Objekts)'}
        </p>
        <div className="border rounded overflow-hidden max-h-48 overflow-y-auto">
          <table className="w-full text-xs" aria-label="Mietkautionen des Objekts">
            <thead className="bg-gray-50 sticky top-0">
              <tr>
                <th className="px-2 py-1.5 w-7" />
                <th className="text-left px-2 py-1.5 text-gray-600">Vertrag / Mieter</th>
                <th className="text-left px-2 py-1.5 text-gray-600">Phase</th>
                <th className="text-right px-2 py-1.5 text-gray-600">Offen</th>
                <th className="text-right px-2 py-1.5 text-gray-600">Bestand</th>
              </tr>
            </thead>
            <tbody>
              {liste.isLoading ? (
                <tr><td colSpan={5} className="px-2 py-4 text-center text-gray-400">Lade Mietkautionen…</td></tr>
              ) : kautionen.length === 0 ? (
                <tr>
                  <td colSpan={5} className="px-2 py-4 text-center text-gray-400" data-testid="ebanking-kaution-keine">
                    Keine Mietkaution im Objekt angelegt (zuerst am Mietvertrag anlegen).
                  </td>
                </tr>
              ) : kautionen.map(k => {
                const markiert = artBrauchtVertrag(art) ? vertragId === k.mietvertrag_id : kautionIds.includes(k.id)
                return (
                  <tr
                    key={k.id}
                    onClick={() => (artBrauchtVertrag(art) ? setVertragId(vertragId === k.mietvertrag_id ? '' : k.mietvertrag_id) : toggleKaution(k.id))}
                    className={`border-t cursor-pointer transition-colors ${markiert ? 'bg-blue-50' : 'hover:bg-gray-50'}`}
                    data-testid="ebanking-kaution-zeile"
                  >
                    <td className="px-2 py-2 text-center">
                      <input
                        type={artBrauchtVertrag(art) ? 'radio' : 'checkbox'} checked={markiert} readOnly
                        className="pointer-events-none" aria-label={`Vertrag ${k.vertragsnummer}`}
                      />
                    </td>
                    <td className="px-2 py-2">
                      <span className="font-mono">{k.vertragsnummer}</span> {k.mieter_name}
                      {k.einheit_nr ? <span className="text-gray-400"> · Einheit {k.einheit_nr}</span> : null}
                      {erkannteVertraege.includes(k.mietvertrag_id) && (
                        <span className="ml-1 px-1 py-0.5 rounded text-[10px] bg-blue-100 text-blue-700">Vorschlag der Erkennung</span>
                      )}
                    </td>
                    <td className="px-2 py-2 text-gray-500">{PHASE_LABEL[k.phase]}</td>
                    <td className="px-2 py-2 text-right tabular-nums">{kautionEuro(k.offen)}</td>
                    <td className="px-2 py-2 text-right tabular-nums">{kautionEuro(k.bestand)}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      </div>

      {art === 'split' && (
        <div>
          <label htmlFor="ek-anteil" className={labelCls}>
            Kautionsanteil (EUR) — Umsatz {kautionEuro(buchung.betrag)}, der Rest ist der Mietanteil
          </label>
          <input
            id="ek-anteil" type="text" inputMode="decimal" className={inputCls} placeholder="0,00"
            value={kautionBetrag} onChange={e => setKautionBetrag(e.target.value)}
          />
        </div>
      )}
      {art === 'zins_verteilung' && (
        <div className="grid grid-cols-2 gap-3">
          <div>
            <label htmlFor="ek-von" className={labelCls}>Zinszeitraum von *</label>
            <input id="ek-von" type="date" className={inputCls} value={zinsVon} onChange={e => setZinsVon(e.target.value)} />
          </div>
          <div>
            <label htmlFor="ek-bis" className={labelCls}>Zinszeitraum bis *</label>
            <input id="ek-bis" type="date" className={inputCls} value={zinsBis} onChange={e => setZinsBis(e.target.value)} />
          </div>
        </div>
      )}
      {(art === 'zins' || art === 'zins_verteilung') && (
        <div>
          <label htmlFor="ek-kapest" className={labelCls}>Hinweis Kapitalertragsteuer (Freitext, optional)</label>
          <input
            id="ek-kapest" type="text" maxLength={200} className={inputCls} value={kapest} onChange={e => setKapest(e.target.value)}
          />
        </div>
      )}

      {fehlend.length > 0 && (
        <ul className="text-xs text-gray-500 list-disc ml-5" data-testid="ebanking-kaution-fehlend">
          {fehlend.map(f => <li key={f}>{f}</li>)}
        </ul>
      )}

      <div>
        <button
          type="button" onClick={z.zeigeVorschau} disabled={schluessel === null || z.vorschauLaeuft}
          className="px-3 py-1.5 text-sm border border-gray-300 rounded bg-white hover:bg-gray-50 disabled:opacity-50"
        >
          {z.vorschauLaeuft ? 'Prüfe…' : 'Vorschau'}
        </button>
        <span className="ml-2 text-xs text-gray-500">Verbucht wird erst mit „Bestätigen &amp; Verbuchen“, nachdem die Vorschau erstellt wurde.</span>
      </div>

      {z.vorschau && ('anteile' in z.vorschau
        ? <ZinsVerteilungVorschauAnzeige v={z.vorschau} />
        : <KautionVorschauAnzeige v={z.vorschau} />)}
      {z.vorschau?.bestaetigung_text && (
        <BestaetigungsBox text={z.vorschau.bestaetigung_text} checked={z.bestaetigt} onChange={z.setBestaetigt} />
      )}
      {z.veraltet && (
        <p className="text-xs text-amber-700" data-testid="kaution-vorschau-veraltet">
          Die Eingaben wurden geändert – bitte die Vorschau erneut erstellen.
        </p>
      )}
      {z.fehler && <FehlerText text={z.fehler} />}
    </div>
  )
}
