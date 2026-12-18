import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { mietKautionApi, type KautionAnlageart, type MietKautionDetail } from '../../api/mietKaution'
import { apiFehler } from '../../api/fehler'
import { Button } from '../../components/ui/Button'
import { FehlerText } from '../../components/DialogRahmen'
import { SchalterAusHinweis, invalidiereKaution, kautionInputCls as inputCls, kautionLabelCls as labelCls, useKautionsGeldkonten } from '../buchhaltung/MietKautionBausteine'
import {
  ANLAGEARTEN, ANLAGEART_LABEL, BAR_ANLAGEARTEN, PHASE_LABEL, RATEN_HINWEIS, fehlerStatus, kautionBetragEingabe, kautionEuro, kautionFehlertext,
  neueRateZeile, ratenSumme, betragZuEingabe,
} from '../buchhaltung/mietKaution'
import {
  KAUTION_STAMMDATEN_HINWEIS, baueAendernPayload, baueAnlegenPayload, leereKautionWerte, sollGeaendert, werteAusKaution,
  type KautionFormWerte, type RatenModus,
} from './mietKautionFormular'
import type { Mietvertrag } from '../../api/mietvertraege'

/** Gibt es zum Vertrag schon eine Mietkaution? (undefined = lädt.) Steuert die Schreibsperre des Feldes „Kaution“. */
export function useHatMietKaution(mietvertragId: string | null | undefined): boolean | undefined {
  const q = useQuery({
    queryKey: ['miet-kaution', 'liste', 'vertrag', mietvertragId],
    queryFn: () => mietKautionApi.liste({ mietvertrag: mietvertragId! }),
    enabled: !!mietvertragId,
    retry: false,
  })
  if (!mietvertragId) return false
  if (q.isError) return false
  return q.data ? q.data.kautionen.length > 0 : undefined
}

function WarnBox({ texte, testid }: { texte: string[]; testid: string }) {
  if (texte.length === 0) return null
  return (
    <div role="status" aria-label="Hinweise zur Mietkaution" className="rounded-lg border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-900" data-testid={testid}>
      <p className="font-semibold mb-1">Hinweise zur Mietkaution (§ 551 BGB, nicht blockierend)</p>
      <ul className="list-disc pl-5 space-y-1">{texte.map((t, i) => <li key={i}>{t}</li>)}</ul>
    </div>
  )
}

/**
 * Abschnitt „Mietkaution“ der Mietvertrag-Maske (nur bei einem gespeicherten Vertrag): Anlegen bzw. Ändern der Kautionsstammdaten
 * (Soll, Wohnraum, Anlageart und -konto, Raten) mit eigenem Speichern-Knopf. Die Hinweise nach § 551 BGB kommen vom Backend
 * (`vorbelegung/` vor der Anlage, danach das Detail der Kaution) und blockieren nie.
 */
export function MietKautionStammdaten({ vertrag }: { vertrag: Mietvertrag }) {
  const qc = useQueryClient()
  const liste = useQuery({
    queryKey: ['miet-kaution', 'liste', 'vertrag', vertrag.id],
    queryFn: () => mietKautionApi.liste({ mietvertrag: vertrag.id }),
  })
  const kautionId = liste.data?.kautionen[0]?.id
  const detail = useQuery({
    queryKey: ['miet-kaution', 'detail', kautionId],
    queryFn: () => mietKautionApi.detail(kautionId!),
    enabled: !!kautionId,
  })
  const vorbelegung = useQuery({
    queryKey: ['miet-kaution', 'vorbelegung', vertrag.id, vertrag.kaution],
    queryFn: () => mietKautionApi.vorbelegung(vertrag.id),
    enabled: liste.isSuccess,
  })
  const geldkonten = useKautionsGeldkonten(vertrag.objekt_id)

  const [werte, setWerte] = useState<KautionFormWerte>(leereKautionWerte)
  const [geladenFuer, setGeladenFuer] = useState<string | null>(null)
  const [fehler, setFehler] = useState<string[]>([])
  const [serverFehler, setServerFehler] = useState<string | null>(null)
  const [gespeichert, setGespeichert] = useState(false)

  const k: MietKautionDetail | undefined = kautionId ? detail.data : undefined
  const bereit = liste.isSuccess && (!kautionId || !!k) && (vorbelegung.isSuccess || vorbelegung.isError)

  // Formular einmal je Kaution/Vertrag aus den geladenen Daten füllen (nicht bei jedem Neuladen überschreiben).
  const quelle = kautionId ? `k-${kautionId}` : `neu-${vertrag.id}`
  useEffect(() => {
    if (!bereit || geladenFuer === quelle) return
    if (k) setWerte(werteAusKaution(k, geldkonten))
    else {
      const v = vorbelegung.data
      setWerte({
        ...leereKautionWerte(), soll: v?.soll_betrag && Number(v.soll_betrag) > 0 ? betragZuEingabe(v.soll_betrag) : '',
        wohnraum: v?.wohnraum ?? false,
      })
    }
    setGeladenFuer(quelle)
  }, [bereit, quelle, geladenFuer, k, vorbelegung.data, geldkonten])

  // Anlage-Konto nachziehen, sobald die Kontenliste da ist (Auflösung der Kontonummer).
  useEffect(() => {
    if (k && geladenFuer === quelle && werte.bankKontoId === '' && k.anlage_bank_sachkonto_nr) {
      const id = geldkonten.find(c => c.kontonummer === k.anlage_bank_sachkonto_nr)?.id
      if (id) setWerte(w => (w.bankKontoId === '' ? { ...w, bankKontoId: id } : w))
    }
  }, [k, geldkonten, geladenFuer, quelle, werte.bankKontoId])

  const speichern = useMutation({
    mutationFn: () => {
      if (k) {
        const { payload, fehler: f } = baueAendernPayload(werte)
        if (grundNoetig && !werte.grund.trim()) f.push('Bitte die Änderung des Soll-Betrags begründen (Pflicht nach der ersten Bewegung).')
        if (!payload || f.length > 0) { setFehler(f); return Promise.reject(new Error('lokal')) }
        return mietKautionApi.aendern(k.id, payload)
      }
      const { payload, fehler: f } = baueAnlegenPayload(vertrag.id, werte)
      if (!payload) { setFehler(f); return Promise.reject(new Error('lokal')) }
      return mietKautionApi.anlegen(payload)
    },
    onSuccess: (gespeicherteKaution) => {
      invalidiereKaution(qc)
      qc.invalidateQueries({ queryKey: ['mietvertraege'] })
      // Änderung: Formular aus der Antwort neu aufbauen; Anlage: das Formular füllt sich, sobald die neue Kaution geladen ist.
      if (k) setWerte(werteAusKaution(gespeicherteKaution, geldkonten))
      setGespeichert(true); setFehler([]); setServerFehler(null)
    },
    onError: (e: unknown) => {
      if ((e as Error)?.message === 'lokal') return
      setServerFehler(kautionFehlertext(apiFehler(e, 'Die Mietkaution konnte nicht gespeichert werden.'), fehlerStatus(e)))
    },
  })

  const set = (patch: Partial<KautionFormWerte>) => { setWerte(w => ({ ...w, ...patch })); setGespeichert(false) }
  const kautionAktiv = k ? k.kaution_aktiv : vorbelegung.data?.kaution_aktiv ?? liste.data?.kaution_aktiv ?? true
  const phaseGesperrt = !!k && k.phase !== 'laufend'
  const warnungen = (k ? k.warnungen : vorbelegung.data?.warnungen ?? []).map(w => w.text)
  const soll = kautionBetragEingabe(werte.soll)
  const summe = ratenSumme(werte.raten)
  const sollNeu = !!k && sollGeaendert(werte, k)
  const grundNoetig = sollNeu && !!k && k.bewegungen.length > 0
  const bar = BAR_ANLAGEARTEN.includes(werte.anlageart)

  if (liste.isError) return <FehlerText text={apiFehler(liste.error, 'Die Mietkaution konnte nicht geladen werden.')} />
  if (!bereit) return <p className="text-sm text-gray-500">Lade Mietkaution…</p>

  const vorschlagRaten = vorbelegung.data?.raten_vorschlag ?? []
  const vorschlagMoeglich = vorschlagRaten.length > 0 && soll !== null && Number(soll) === Number(vorbelegung.data?.soll_betrag ?? 0)
  const waehleModus = (m: RatenModus) => set({
    ratenModus: m, raten: m === 'eigene' && werte.raten.length === 0 ? [neueRateZeile()] : werte.raten,
  })

  return (
    <fieldset className="space-y-3" data-testid="kaution-stammdaten" disabled={phaseGesperrt}>
      <legend className="text-xs font-semibold text-gray-600 uppercase tracking-wide mb-1">Mietkaution</legend>

      {!kautionAktiv && <SchalterAusHinweis />}
      {phaseGesperrt && k && (
        <p className="text-xs text-gray-600 bg-gray-100 border border-gray-200 rounded px-3 py-2">
          Die Stammdaten sind nur im laufenden Mietverhältnis änderbar (Phase: {PHASE_LABEL[k.phase]}).
        </p>
      )}
      <p className="text-xs text-gray-500">
        {k
          ? `Mietkaution angelegt: Bestand ${kautionEuro(k.bestand)} von Soll ${kautionEuro(k.soll_betrag)}.`
          : 'Noch keine Mietkaution angelegt. Soll, Raten und Anlage werden hier erfasst; Eingänge und Rückzahlungen buchen Sie am Mieterkonto bzw. im E-Banking.'}
      </p>
      <WarnBox texte={warnungen} testid="kaution-stamm-warnungen" />

      <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
        <div>
          <label htmlFor="kst-soll" className={labelCls}>Soll-Betrag (EUR) *</label>
          <input
            id="kst-soll" type="text" inputMode="decimal" placeholder="0,00" className={`${inputCls} text-right`}
            value={werte.soll} onChange={e => set({ soll: e.target.value })}
          />
        </div>
        <div className="sm:col-span-2">
          <label htmlFor="kst-art" className={labelCls}>Anlageart</label>
          <select id="kst-art" className={inputCls} value={werte.anlageart} onChange={e => set({ anlageart: e.target.value as KautionAnlageart })}>
            {ANLAGEARTEN.map(a => <option key={a} value={a}>{ANLAGEART_LABEL[a]}</option>)}
          </select>
        </div>
      </div>
      <label className="flex items-center gap-2 text-sm text-gray-800">
        <input type="checkbox" checked={werte.wohnraum} onChange={e => set({ wohnraum: e.target.checked })} />
        Wohnraummiete (§ 551 BGB: Obergrenze, bis zu drei Raten, Anlagegebot)
      </label>
      {!bar && (
        <p className="text-xs text-gray-500">Bürgschaft, Versicherung, Sparbuch und Sonstige sind reine Stammdaten mit Status und nicht buchungsrelevant.</p>
      )}

      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
        <div>
          <label htmlFor="kst-bank" className={labelCls}>Anlage-Bank-Konto (Sachkonto 18xxx/Kasse)</label>
          <select id="kst-bank" className={inputCls} value={werte.bankKontoId} onChange={e => set({ bankKontoId: e.target.value })}>
            <option value="">— keines —</option>
            {geldkonten.map(c => <option key={c.id} value={c.id}>{c.kontonummer} — {c.kontoname}</option>)}
          </select>
        </div>
        <div>
          <label htmlFor="kst-iban" className={labelCls}>IBAN der Anlage</label>
          <input id="kst-iban" type="text" maxLength={40} className={inputCls} value={werte.iban} onChange={e => set({ iban: e.target.value })} />
        </div>
        <div>
          <label htmlFor="kst-institut" className={labelCls}>Institut</label>
          <input id="kst-institut" type="text" maxLength={120} className={inputCls} value={werte.institut} onChange={e => set({ institut: e.target.value })} />
        </div>
        <div>
          <label htmlFor="kst-kontonr" className={labelCls}>Kontonummer/Bezeichnung (Text)</label>
          <input id="kst-kontonr" type="text" maxLength={60} className={inputCls} value={werte.kontonrText} onChange={e => set({ kontonrText: e.target.value })} />
        </div>
      </div>

      <div className="space-y-2" data-testid="kaution-stamm-raten">
        <div className="flex flex-wrap items-end gap-3">
          {!k && (
            <div>
              <label htmlFor="kst-ratenmodus" className={labelCls}>Raten</label>
              <select id="kst-ratenmodus" className={inputCls} value={werte.ratenModus} onChange={e => waehleModus(e.target.value as RatenModus)}>
                <option value="keine">keine Raten (Einmalzahlung)</option>
                <option value="vorschlag">3-Raten-Vorschlag (beim Speichern berechnet)</option>
                <option value="eigene">eigene Raten</option>
              </select>
            </div>
          )}
          {k && <p className={labelCls}>Raten</p>}
          <Button
            type="button" variant="secondary" size="sm" disabled={!vorschlagMoeglich}
            title={vorschlagMoeglich ? undefined : 'Der Vorschlag gilt für den im Vertrag gespeicherten Betrag (Soll unverändert, größer 0).'}
            onClick={() => set({
              ratenModus: 'eigene',
              raten: vorschlagRaten.map(r => neueRateZeile(r.faellig_am, betragZuEingabe(r.betrag))),
            })}
          >
            3-Raten-Vorschlag übernehmen
          </Button>
          {werte.ratenModus === 'eigene' && (
            <Button type="button" variant="secondary" size="sm" onClick={() => set({ raten: [...werte.raten, neueRateZeile()] })}>
              Rate hinzufügen
            </Button>
          )}
        </div>
        {werte.ratenModus === 'eigene' && werte.raten.length > 0 && (
          <table className="text-sm">
            <tbody>
              {werte.raten.map((r, i) => (
                <tr key={r.key}>
                  <td className="pr-2 pb-2">
                    <input
                      type="date" className={inputCls} aria-label={`Rate ${i + 1} fällig am`} value={r.faellig_am}
                      onChange={e => set({ raten: werte.raten.map(z => (z.key === r.key ? { ...z, faellig_am: e.target.value } : z)) })}
                    />
                  </td>
                  <td className="pr-2 pb-2">
                    <input
                      type="text" inputMode="decimal" placeholder="0,00" className={`${inputCls} text-right`} aria-label={`Rate ${i + 1} Betrag`}
                      value={r.betrag}
                      onChange={e => set({ raten: werte.raten.map(z => (z.key === r.key ? { ...z, betrag: e.target.value } : z)) })}
                    />
                  </td>
                  <td className="pb-2">
                    <Button
                      type="button" variant="ghost" size="sm" aria-label={`Rate ${i + 1} entfernen`}
                      onClick={() => set({ raten: werte.raten.filter(z => z.key !== r.key) })}
                    >
                      Entfernen
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {werte.ratenModus === 'eigene' && werte.raten.length > 0 && (
          <p className="text-xs text-gray-600" data-testid="kaution-stamm-ratensumme">
            Summe der Raten {kautionEuro(summe)} · Soll {kautionEuro(soll ?? 0)} (die Summe muss dem Soll entsprechen)
          </p>
        )}
        <p className="text-xs text-gray-500">{RATEN_HINWEIS}</p>
      </div>

      {grundNoetig && (
        <div>
          <label htmlFor="kst-grund" className={labelCls}>Begründung der Änderung des Soll-Betrags (Pflicht nach der ersten Bewegung) *</label>
          <textarea id="kst-grund" rows={2} className={inputCls} value={werte.grund} onChange={e => set({ grund: e.target.value })} />
        </div>
      )}
      {sollNeu && k && k.raten.length > 0 && (
        <p className="text-xs text-amber-800">Der Soll-Betrag ändert sich: bitte die Raten neu angeben (Summe = Soll-Betrag).</p>
      )}
      <p className="text-xs text-gray-500">{KAUTION_STAMMDATEN_HINWEIS}</p>

      {fehler.length > 0 && (
        <ul role="alert" className="text-sm text-red-600 list-disc ml-5" data-testid="kaution-stamm-fehler">
          {fehler.map(f => <li key={f}>{f}</li>)}
        </ul>
      )}
      {serverFehler && <FehlerText text={serverFehler} />}
      {gespeichert && <p className="text-sm text-green-700" data-testid="kaution-stamm-gespeichert">Mietkaution gespeichert.</p>}
      <div>
        <Button
          type="button" size="sm" disabled={!kautionAktiv || speichern.isPending || phaseGesperrt}
          title={kautionAktiv ? undefined : 'Noch nicht freigegeben'}
          onClick={() => { setFehler([]); setServerFehler(null); speichern.mutate() }}
        >
          {speichern.isPending ? 'Speichere…' : k ? 'Mietkaution speichern' : 'Mietkaution anlegen'}
        </Button>
      </div>
    </fieldset>
  )
}
