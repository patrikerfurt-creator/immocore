import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { mietKautionApi, type KautionBewegung, type KautionPhase, type MietKautionDetail } from '../../api/mietKaution'
import { apiFehler } from '../../api/fehler'
import { Button } from '../../components/ui/Button'
import { FehlerText } from '../../components/DialogRahmen'
import { istMieterkonto } from './mieterkonto'
import {
  KautionBankDialog, KautionEroeffnungDialog, KautionPhaseDialog, KautionStornoDialog, KautionVerrechnungDialog,
  type KautionBankArt,
} from './MietKautionDialoge'
import { SchalterAusHinweis } from './MietKautionBausteine'
import {
  ANLAGEART_LABEL, BEWEGUNG_TYP_LABEL, PHASE_LABEL, RATEN_HINWEIS, VERRECHNUNG_HINWEIS, ZAHLSTATUS_LABEL, ZINS_ABGESCHLOSSEN_HINWEIS,
  bewegungStornierbar, bewegungsBetragText, heuteIso, kautionAktionen, kautionDatum, kautionEuro, rateAnzeigen,
  type Aktionsstatus,
} from './mietKaution'
import type { PersonenkontoSaldo } from '../../types'

const PHASE_KLASSE: Record<KautionPhase, string> = {
  laufend: 'bg-blue-100 text-blue-800',
  abrechnung: 'bg-amber-100 text-amber-800',
  abgeschlossen: 'bg-gray-200 text-gray-700',
}

type DialogZustand =
  | { art: KautionBankArt }
  | { art: 'eroeffnung' }
  | { art: 'verrechnung' }
  | { art: 'phase'; ziel: KautionPhase }
  | { art: 'storno'; bewegung: KautionBewegung }
  | null

/** Detail der Kaution des Vertrags eines Mieterkontos (null = keine Kaution angelegt). */
export function useKautionVertrag(konto: PersonenkontoSaldo) {
  const mietvertragId = konto.mietvertrag_id
  const aktiv = istMieterkonto(konto) && !!mietvertragId
  const liste = useQuery({
    queryKey: ['miet-kaution', 'liste', 'vertrag', mietvertragId],
    queryFn: () => mietKautionApi.liste({ mietvertrag: mietvertragId! }),
    enabled: aktiv,
  })
  const kautionId = liste.data?.kautionen[0]?.id
  const detail = useQuery({
    queryKey: ['miet-kaution', 'detail', kautionId],
    queryFn: () => mietKautionApi.detail(kautionId!),
    enabled: !!kautionId,
  })
  return { liste, detail, kautionId }
}

function Kennzahl({ label, wert, testid }: { label: string; wert: string; testid: string }) {
  return (
    <div>
      <div className="text-xs text-gray-500">{label}</div>
      <div className="text-base font-semibold tabular-nums text-gray-900" data-testid={testid}>{wert}</div>
    </div>
  )
}

function AktionsButton({
  status, onClick, children, variant = 'secondary', testid,
}: {
  status: Aktionsstatus; onClick: () => void; children: string; variant?: 'secondary' | 'primary'; testid: string
}) {
  return (
    <Button
      variant={variant} size="sm" disabled={!status.erlaubt} title={status.grund} onClick={onClick} data-testid={testid}
    >
      {children}
    </Button>
  )
}

function RatenTabelle({ k }: { k: MietKautionDetail }) {
  const { zeilen, rueckstand } = rateAnzeigen(k.raten, k.bestand, heuteIso())
  if (zeilen.length === 0) return null
  return (
    <div className="space-y-1" data-testid="kaution-raten">
      <h4 className="text-xs font-semibold text-gray-700">Raten (Soll {kautionEuro(k.soll_betrag)})</h4>
      <table className="text-xs w-full max-w-xl" aria-label="Kautionsraten">
        <thead className="text-gray-500">
          <tr>
            <th className="text-left font-medium pr-3">Nr.</th>
            <th className="text-left font-medium pr-3">Fällig am</th>
            <th className="text-right font-medium pr-3">Betrag</th>
            <th className="text-left font-medium">Stand</th>
          </tr>
        </thead>
        <tbody>
          {zeilen.map(r => (
            <tr key={r.id} data-testid="kaution-rate">
              <td className="pr-3">{r.nr}</td>
              <td className="pr-3">{kautionDatum(r.faellig_am)}</td>
              <td className="pr-3 text-right tabular-nums">{kautionEuro(r.betrag)}</td>
              <td className={r.rueckstaendig ? 'text-red-700 font-medium' : 'text-gray-600'}>
                {r.status === 'bezahlt' ? 'gedeckt' : r.status === 'teilweise' ? 'teilweise gedeckt' : 'offen'}
                {r.rueckstaendig ? ' – im Rückstand' : ''}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="text-xs text-gray-600" data-testid="kaution-rueckstand">
        Rückstand fälliger Raten: <span className={rueckstand > 0 ? 'font-semibold text-red-700' : 'font-semibold'}>{kautionEuro(rueckstand)}</span>
      </p>
      <p className="text-xs text-gray-500">{RATEN_HINWEIS}</p>
    </div>
  )
}

function BewegungenTabelle({
  k, onStorno,
}: { k: MietKautionDetail; onStorno: (b: KautionBewegung) => void }) {
  if (k.bewegungen.length === 0) {
    return <p className="text-xs text-gray-400" data-testid="kaution-keine-bewegungen">Noch keine Bewegungen.</p>
  }
  return (
    <div className="overflow-x-auto border rounded">
      <table className="w-full text-xs" aria-label="Kautionsbewegungen">
        <thead className="bg-gray-50 border-b">
          <tr>
            <th className="text-left px-2 py-1">Datum</th>
            <th className="text-left px-2 py-1">Art</th>
            <th className="text-right px-2 py-1">Betrag</th>
            <th className="text-left px-2 py-1">Beleg / Grund</th>
            <th className="text-left px-2 py-1">Status</th>
            <th className="px-2 py-1" />
          </tr>
        </thead>
        <tbody>
          {k.bewegungen.map(b => {
            const storniert = !!b.storniert_am
            return (
              <tr key={b.id} className={`border-t align-top ${storniert ? 'text-gray-400' : ''}`} data-testid="kaution-bewegung">
                <td className="px-2 py-1 whitespace-nowrap">{kautionDatum(b.datum)}</td>
                <td className="px-2 py-1">{BEWEGUNG_TYP_LABEL[b.typ] ?? b.typ_text}</td>
                <td className="px-2 py-1 text-right tabular-nums whitespace-nowrap">{bewegungsBetragText(b.betrag)}</td>
                <td className="px-2 py-1">
                  {b.grund || b.ohne_kontoumsatz_grund || (b.kontoumsatz_id ? 'Kontoumsatz' : '')}
                  {b.kapest_info ? ` · ${b.kapest_info}` : ''}
                </td>
                <td className="px-2 py-1">
                  {storniert ? 'storniert' : b.typ === 'storno' ? 'Gegenbuchung' : ''}
                </td>
                <td className="px-2 py-1 text-right">
                  {bewegungStornierbar(b) && (
                    <Button
                      variant="ghost" size="sm" onClick={() => onStorno(b)} disabled={!k.kaution_aktiv}
                      title={k.kaution_aktiv ? undefined : 'Noch nicht freigegeben'}
                      aria-label={`${BEWEGUNG_TYP_LABEL[b.typ]} vom ${kautionDatum(b.datum)} stornieren`}
                    >
                      Stornieren
                    </Button>
                  )}
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

/** Karte „Kaution“ am Mieterkonto: Soll, Bestand, Zinsen, Raten, Bewegungen, Phase, Anlage und die Aktionen je Phase/Bestand. */
export function MietKautionKarte({ konto }: { konto: PersonenkontoSaldo }) {
  const { liste, detail, kautionId } = useKautionVertrag(konto)
  const [dialog, setDialog] = useState<DialogZustand>(null)

  if (!istMieterkonto(konto) || !konto.mietvertrag_id) return null
  if (liste.isError) return <FehlerText text={apiFehler(liste.error, 'Die Mietkaution konnte nicht geladen werden.')} />
  if (!liste.data) return null
  if (!kautionId) {
    return (
      <div className="bg-white rounded-lg border px-4 py-2 mb-4 text-xs text-gray-500" data-testid="kaution-keine">
        Mietkaution: keine angelegt. Soll, Raten und Anlage pflegen Sie am Mietvertrag (Vertragsmanagement, Mietvertrag bearbeiten).
      </div>
    )
  }
  if (detail.isError) return <FehlerText text={apiFehler(detail.error, 'Die Mietkaution konnte nicht geladen werden.')} />
  const k = detail.data
  if (!k) return null

  const steuerpflichtig = konto.umsatzsteuer_option === true
  const a = kautionAktionen(k, steuerpflichtig)
  const zu = () => setDialog(null)
  const anlage = [
    ANLAGEART_LABEL[k.anlageart], k.anlage_institut, k.anlage_iban,
    k.anlage_bank_sachkonto_nr ? `Konto ${k.anlage_bank_sachkonto_nr}` : '', k.anlage_kontonr_text,
  ].filter(Boolean).join(' · ')

  return (
    <div className="bg-white rounded-lg border p-4 mb-4 space-y-3" data-testid="kaution-karte">
      <div className="flex items-start justify-between gap-4">
        <div className="flex items-center gap-2">
          <h3 className="text-sm font-semibold text-gray-800">Kaution</h3>
          <span className={`px-1.5 py-0.5 rounded text-[11px] font-medium ${PHASE_KLASSE[k.phase]}`} data-testid="kaution-phase">
            {PHASE_LABEL[k.phase]}
          </span>
          <span className="text-xs text-gray-500" data-testid="kaution-zahlstatus">{ZAHLSTATUS_LABEL[k.zahlstatus]}</span>
        </div>
      </div>

      {!k.kaution_aktiv && <SchalterAusHinweis />}

      <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
        <Kennzahl label="Soll" wert={kautionEuro(k.soll_betrag)} testid="kaution-soll" />
        <Kennzahl label="Bestand" wert={kautionEuro(k.bestand)} testid="kaution-bestand" />
        <Kennzahl label="Offen" wert={kautionEuro(k.offen)} testid="kaution-offen" />
        <Kennzahl label="Zinsen (netto, kumuliert)" wert={kautionEuro(k.zinsen_kumuliert)} testid="kaution-zinsen" />
      </div>
      <p className="text-xs text-gray-600" data-testid="kaution-anlage">Anlage: {anlage}</p>

      {k.warnungen.length > 0 && (
        <ul className="text-xs text-amber-900 bg-amber-50 border border-amber-300 rounded px-3 py-2 list-disc pl-6" data-testid="kaution-warnungen">
          {k.warnungen.map(w => <li key={w.code}>{w.text}</li>)}
        </ul>
      )}
      {k.phasen_hinweise.length > 0 && (
        <ul className="text-xs text-blue-900 bg-blue-50 border border-blue-200 rounded px-3 py-2 list-disc pl-6" data-testid="kaution-phasen-hinweise">
          {k.phasen_hinweise.map(h => <li key={h.code}>{h.text}</li>)}
        </ul>
      )}

      <div className="flex flex-wrap gap-2" data-testid="kaution-aktionen">
        <AktionsButton status={a.eingang} onClick={() => setDialog({ art: 'eingang' })} testid="kaution-aktion-eingang" variant="primary">
          Eingang erfassen
        </AktionsButton>
        <AktionsButton status={a.eroeffnung} onClick={() => setDialog({ art: 'eroeffnung' })} testid="kaution-aktion-eroeffnung">
          Altbestand übernehmen
        </AktionsButton>
        <AktionsButton status={a.zins} onClick={() => setDialog({ art: 'zins' })} testid="kaution-aktion-zins">
          Zinsen
        </AktionsButton>
        <AktionsButton status={a.rueckzahlung} onClick={() => setDialog({ art: 'rueckzahlung' })} testid="kaution-aktion-rueckzahlung">
          Rückzahlung
        </AktionsButton>
        <AktionsButton status={a.verrechnung} onClick={() => setDialog({ art: 'verrechnung' })} testid="kaution-aktion-verrechnung">
          Verrechnung / Einbehalt
        </AktionsButton>
        {k.phase === 'laufend' && (
          <AktionsButton
            status={k.kaution_aktiv ? a.zurAbrechnung : { erlaubt: false, grund: 'Noch nicht freigegeben' }}
            onClick={() => setDialog({ art: 'phase', ziel: 'abrechnung' })} testid="kaution-aktion-abrechnung"
          >
            Zur Abrechnungsphase
          </AktionsButton>
        )}
        {k.phase === 'abrechnung' && (
          <>
            <AktionsButton
              status={k.kaution_aktiv ? a.abschliessen : { erlaubt: false, grund: 'Noch nicht freigegeben' }}
              onClick={() => setDialog({ art: 'phase', ziel: 'abgeschlossen' })} testid="kaution-aktion-abschliessen"
            >
              Kaution abschließen
            </AktionsButton>
            <AktionsButton
              status={k.kaution_aktiv ? a.zurueckLaufend : { erlaubt: false, grund: 'Noch nicht freigegeben' }}
              onClick={() => setDialog({ art: 'phase', ziel: 'laufend' })} testid="kaution-aktion-laufend"
            >
              Zurück ins laufende Mietverhältnis
            </AktionsButton>
          </>
        )}
      </div>
      {k.phase === 'abgeschlossen' && (
        <p className="text-xs text-gray-500" data-testid="kaution-abgeschlossen-hinweis">
          Die Kaution ist abgeschlossen. {ZINS_ABGESCHLOSSEN_HINWEIS} Ein Storno einer Verrechnung/Rückzahlung öffnet die Abrechnungsphase wieder.
        </p>
      )}
      {k.phase === 'abrechnung' && <p className="text-xs text-gray-500">{VERRECHNUNG_HINWEIS}</p>}

      <RatenTabelle k={k} />
      <BewegungenTabelle k={k} onStorno={b => setDialog({ art: 'storno', bewegung: b })} />

      {dialog && ('art' in dialog) && (dialog.art === 'eingang' || dialog.art === 'zins' || dialog.art === 'rueckzahlung') && (
        <KautionBankDialog art={dialog.art} kaution={k} onClose={zu} />
      )}
      {dialog?.art === 'eroeffnung' && <KautionEroeffnungDialog kaution={k} onClose={zu} />}
      {dialog?.art === 'verrechnung' && (
        <KautionVerrechnungDialog kaution={k} personenkontoId={konto.id} steuerpflichtig={steuerpflichtig} onClose={zu} />
      )}
      {dialog?.art === 'phase' && <KautionPhaseDialog kaution={k} ziel={dialog.ziel} onClose={zu} />}
      {dialog?.art === 'storno' && <KautionStornoDialog kaution={k} bewegung={dialog.bewegung} onClose={zu} />}
    </div>
  )
}
