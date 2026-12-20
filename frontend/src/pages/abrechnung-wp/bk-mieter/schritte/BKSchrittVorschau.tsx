import { useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { apiFehler } from '../../../../api/fehler'
import { mietBkAbrechnungApi, type BKMieterabrechnung } from '../../../../api/mietBkAbrechnung'
import { Button } from '../../../../components/ui/Button'
import { FehlerText } from '../../../../components/DialogRahmen'
import { bkAktionen, bkEuro, nurHindernisse, vermieterGruende } from '../bkMieter'
import { BKAktionsButton, BKFehlerAnzeige, BKWeiter, bkTh, bkThR } from '../BKBausteine'
import { BKAltsystemVzDialog } from '../BKDialoge'
import { BKMieterErgebnisTabelle } from '../BKMieterErgebnisTabelle'
import { useBKVorschau } from '../bkQueries'
import { useBKAktion } from '../useBKAktion'
import type { SchrittProps } from './BKSchrittTypen'

/** Schritt 5: Vorschau (Entwurf) bzw. gespeicherte Mieterabrechnungen (ab „berechnet“), Vermieteranteil, Summen; „Berechnen und speichern“. */
export function BKSchrittVorschau({ abrechnung: a, onWaehle, onAenderung }: SchrittProps) {
  const qc = useQueryClient()
  const vorschau = useBKVorschau(a.id, true)
  const [altsystem, setAltsystem] = useState<BKMieterabrechnung | null>(null)
  const aktionen = bkAktionen(a)
  const vorher = a.status
  const berechne = useBKAktion(a.id, () => mietBkAbrechnungApi.berechne(a.id))
  const v = vorschau.data
  // Entwurf: Zahlen aus der Vorschau; ab „berechnet“: die gespeicherten Mieterabrechnungen.
  const zeilen = a.status === 'entwurf' ? (v?.mieterabrechnungen ?? []) : a.mieterabrechnungen
  const summen = v?.summen ?? {
    kosten: a.summe_kosten, umgelegt: a.summe_umgelegt, vermieteranteil: a.summe_vermieteranteil, vermieteranteil_netto: '0.00',
    nicht_umlagefaehig: a.summe_nicht_umlagefaehig,
  }
  const hindernisse = nurHindernisse(v?.hindernisse ?? a.hindernisse)
  const sperrgrund = !aktionen.berechnen.erlaubt ? aktionen.berechnen.grund
    : !a.berechenbar ? 'Es bestehen Hindernisse (siehe Hinweisliste); erst dann kann berechnet werden.' : null

  return (
    <section className="bg-white border rounded-lg p-4 space-y-4" data-testid="bk-schritt-vorschau">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-sm font-semibold text-gray-800">
          Vorschau {a.status === 'entwurf' ? '(noch nicht gespeichert)' : '(gespeicherte Berechnung)'}
        </h2>
        <Button size="sm" variant="secondary" onClick={() => qc.invalidateQueries({ queryKey: ['miet-bk', 'vorschau', a.id] })}
          disabled={vorschau.isFetching} data-testid="bk-vorschau-aktualisieren">
          {vorschau.isFetching ? 'Lade…' : 'Aktualisieren'}
        </Button>
      </div>
      {vorschau.isError && <FehlerText text={apiFehler(vorschau.error, 'Die Vorschau konnte nicht geladen werden.')} />}
      {a.status === 'entwurf' && vorschau.isLoading && <p className="text-sm text-gray-500">Lade…</p>}

      {hindernisse.length > 0 && (
        <div className="rounded border border-red-300 bg-red-50 px-3 py-2 text-sm text-red-800" data-testid="bk-vorschau-hindernisse">
          <p className="text-xs font-semibold">Hindernisse ({hindernisse.length})</p>
          <ul className="list-disc pl-5">{hindernisse.map((h, i) => <li key={`${h.code}-${i}`}>{h.meldung}</li>)}</ul>
        </div>
      )}

      <BKMieterErgebnisTabelle zeilen={zeilen} editierbar={aktionen.kostenBearbeiten.erlaubt} onAltsystem={setAltsystem} korrektur={a.version > 1} />

      {v && v.vermieteranteil.length > 0 && (
        <div data-testid="bk-vermieteranteil">
          <h3 className="text-sm font-semibold text-gray-800 mb-1">Vermieteranteil</h3>
          <table className="w-full text-sm">
            <thead className="bg-gray-50"><tr><th className={bkTh}>Position</th><th className={bkTh}>Grund</th><th className={bkThR}>Netto</th><th className={bkThR}>Brutto</th></tr></thead>
            <tbody className="divide-y">
              {v.vermieteranteil.map(z => (
                <tr key={z.kostenposition} data-testid="bk-vermieteranteil-zeile">
                  <td className="px-3 py-2">{z.bezeichnung}</td>
                  <td className="px-3 py-2 text-gray-700">{vermieterGruende(z.gruende).join('; ') || '—'}</td>
                  <td className="px-3 py-2 text-right">{bkEuro(z.netto)}</td><td className="px-3 py-2 text-right">{bkEuro(z.brutto)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <dl className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-sm bg-gray-50 border rounded p-3" data-testid="bk-summenbox">
        <div><dt className="text-xs text-gray-600">Kosten gesamt</dt><dd className="font-medium">{bkEuro(summen.kosten)}</dd></div>
        <div><dt className="text-xs text-gray-600">Umgelegt auf Mieter</dt><dd>{bkEuro(summen.umgelegt)}</dd></div>
        <div><dt className="text-xs text-gray-600">Vermieteranteil</dt><dd>{bkEuro(summen.vermieteranteil)}</dd></div>
        <div><dt className="text-xs text-gray-600">Nicht umlagefähig</dt><dd>{bkEuro(summen.nicht_umlagefaehig)}</dd></div>
      </dl>
      <p className="text-xs text-gray-500">Kosten gesamt = Umgelegt + Vermieteranteil; nicht umlagefähige Kosten sind darin nicht enthalten.</p>

      <div className="flex flex-wrap items-center gap-3">
        <BKAktionsButton freigabe={aktionen.berechnen} zusatzGrund={aktionen.berechnen.erlaubt ? sperrgrund : null}
          variant="primary" laeuft={berechne.laeuft} testid="bk-berechnen" onClick={() => berechne.ausfuehren()}>
          {berechne.laeuft ? 'Berechne…' : 'Berechnen und speichern'}
        </BKAktionsButton>
      </div>
      <BKFehlerAnzeige fehler={berechne.fehler} />
      <BKWeiter von="vorschau" onWaehle={onWaehle} />
      {altsystem && <BKAltsystemVzDialog abrechnungId={a.id} mieter={altsystem} onClose={() => setAltsystem(null)} onGespeichert={() => onAenderung(vorher)} />}
    </section>
  )
}
