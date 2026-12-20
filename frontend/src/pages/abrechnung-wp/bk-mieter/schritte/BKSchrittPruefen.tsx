import { useState } from 'react'
import { mietBkAbrechnungApi } from '../../../../api/mietBkAbrechnung'
import { bkAktionen, bkDatum, nurWarnungen } from '../bkMieter'
import { BKAktionsButton, BKFehlerAnzeige, BKWeiter } from '../BKBausteine'
import { BKZuruecksetzenDialog } from '../BKDialoge'
import { useBKAktion } from '../useBKAktion'
import type { SchrittProps } from './BKSchrittTypen'

/** Schritt 6: berechnet -> geprüft (und zurück). Bei veralteten Zahlen (409) Hinweis und Sprung zur Vorschau; bei veralteten Kosten neu ermitteln. */
export function BKSchrittPruefen({ abrechnung: a, onWaehle, onAenderung }: SchrittProps) {
  const [zurueck, setZurueck] = useState(false)
  const aktionen = bkAktionen(a)
  const vorher = a.status
  const pruefen = useBKAktion(a.id, () => mietBkAbrechnungApi.pruefen(a.id))
  const zuruecknehmen = useBKAktion(a.id, () => mietBkAbrechnungApi.pruefungZuruecknehmen(a.id))
  const kosten = useBKAktion(a.id, () => mietBkAbrechnungApi.ermittleKosten(a.id), { onErfolg: () => onAenderung(vorher) })
  const warnungen = nurWarnungen(a.warnungen)
  const code = pruefen.fehler?.code
  const veraltet = code === 'veraltet'
  const kostenVeraltet = code === 'kosten_veraltet' || code === 'kosten_nicht_ermittelt'

  return (
    <section className="bg-white border rounded-lg p-4 space-y-3" data-testid="bk-schritt-pruefen">
      <h2 className="text-sm font-semibold text-gray-800">Prüfen</h2>
      {a.geprueft_am && <p className="text-sm text-gray-700" data-testid="bk-geprueft-am">Geprüft am {bkDatum(a.geprueft_am)}.</p>}
      {a.status === 'entwurf' && <p className="text-sm text-gray-600">Die Abrechnung ist noch ein Entwurf: bitte zuerst berechnen (Schritt Vorschau).</p>}
      <div className="flex flex-wrap items-center gap-3">
        {a.status !== 'geprueft' && (
          <BKAktionsButton freigabe={aktionen.pruefen} variant="primary" laeuft={pruefen.laeuft} testid="bk-pruefen" onClick={() => pruefen.ausfuehren()}>
            {pruefen.laeuft ? 'Prüfe…' : 'Als geprüft markieren'}
          </BKAktionsButton>
        )}
        {a.status === 'geprueft' && (
          <BKAktionsButton freigabe={aktionen.pruefungZuruecknehmen} laeuft={zuruecknehmen.laeuft} testid="bk-pruefung-zuruecknehmen"
            onClick={() => zuruecknehmen.ausfuehren()}>
            {zuruecknehmen.laeuft ? 'Nehme zurück…' : 'Prüfung zurücknehmen'}
          </BKAktionsButton>
        )}
        <BKAktionsButton freigabe={aktionen.zuruecksetzen} testid="bk-zuruecksetzen-pruefen" onClick={() => setZurueck(true)}>Auf Entwurf zurücksetzen</BKAktionsButton>
      </div>
      <BKFehlerAnzeige fehler={pruefen.fehler} />
      <BKFehlerAnzeige fehler={zuruecknehmen.fehler} />
      {veraltet && (
        <div className="rounded border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-900 space-y-1" data-testid="bk-pruefen-veraltet">
          <p>Die gespeicherten Zahlen sind veraltet. Bitte in der Vorschau neu berechnen.</p>
          <button type="button" className="text-sm text-primary-600 hover:underline" onClick={() => onWaehle('vorschau')} data-testid="bk-zur-vorschau">Zur Vorschau</button>
        </div>
      )}
      {kostenVeraltet && (
        <div className="space-y-1" data-testid="bk-pruefen-kosten-veraltet">
          <BKAktionsButton freigabe={aktionen.kostenBearbeiten} laeuft={kosten.laeuft} testid="bk-pruefen-kosten-neu" onClick={() => kosten.ausfuehren()}>
            Kosten neu ermitteln
          </BKAktionsButton>
          <BKFehlerAnzeige fehler={kosten.fehler} />
        </div>
      )}
      {warnungen.length > 0 && (
        <div className="rounded border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-900" data-testid="bk-pruefen-warnungen">
          <p className="text-xs font-semibold">Warnungen ({warnungen.length})</p>
          <ul className="list-disc pl-5">{warnungen.map((h, i) => <li key={`${h.code}-${i}`}>{h.meldung}</li>)}</ul>
        </div>
      )}
      <BKWeiter von="pruefen" onWaehle={onWaehle} />
      {zurueck && <BKZuruecksetzenDialog abrechnungId={a.id} onClose={() => setZurueck(false)} />}
    </section>
  )
}
