import { useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { mietBkAbrechnungApi, type BKVerbuchungsvorschau } from '../../../../api/mietBkAbrechnung'
import type { BKHinweis } from '../../../../api/mietBkStammdaten'
import { useIstSuperuser } from '../../../../api/me'
import { Button } from '../../../../components/ui/Button'
import {
  BESTAETIGUNG_VERBUCHEN, TEXT_AUSNAHME_NUR_ADMIN, HINWEIS_VERBUCHT_UNVERAENDERLICH, abrechnungsdatumGrenzen, abrechnungsdatumHinweis, bkDatum, bkEuro, heuteIso,
  istFesterStatus, verbuchenFreigabe,
} from '../bkMieter'
import { BKFehlerAnzeige, BKSchalterBanner, bkInputCls, bkLabelCls } from '../BKBausteine'
import { BKHinweisListe } from '../BKHinweisListe'
import { BKBuchungszeilenTabelle, BKFristAusnahmeFeld } from '../BKVerbuchenBausteine'
import { invalidiereNachBuchung } from '../bkNachBuchung'
import { useBKVerbuchungsvorschau } from '../bkQueries'
import { useBKAktion } from '../useBKAktion'
import type { SchrittProps } from './BKSchrittTypen'

interface Props extends SchrittProps {
  /** Nach erfolgreichem Verbuchen (die Seite zeigt „Verbucht.“ und der Schritt springt zu „Versand“). */
  onVerbucht?: () => void
}

/** Hindernisse und Warnungen der Vorschau ohne Doppelte (die Backend-Listen können sich überschneiden). */
function hinweiseAus(vv: BKVerbuchungsvorschau): BKHinweis[] {
  const gesehen = new Set<string>()
  const ergebnis: BKHinweis[] = []
  for (const h of [...vv.hindernisse, ...vv.warnungen]) {
    const k = `${h.code}|${h.meldung}|${h.mietvertrag_id ?? ''}|${h.konto ?? ''}`
    if (!gesehen.has(k)) { gesehen.add(k); ergebnis.push(h) }
  }
  return ergebnis
}

/**
 * Schritt 7: Verbuchen. Ob gebucht werden darf, entscheidet allein der Schalterstand der Verbuchungsvorschau (E6): Ist das Verbuchen
 * gesperrt (auch die technische Sperre der Folgestellen), zeigt der Schritt nur den Hinweis und der Button bleibt deaktiviert. Das UI
 * baut keine Umgehung.
 */
export function BKSchrittVerbuchen({ abrechnung: a, objektId, onWaehle, onVertrag, onVerbucht }: Props) {
  const qc = useQueryClient()
  const heute = heuteIso()
  const grenzen = abrechnungsdatumGrenzen(a.zeitraum_bis, heute)
  const [datum, setDatum] = useState(heute)
  const [ausnahme, setAusnahme] = useState('')
  const [bestaetigtFuer, setBestaetigtFuer] = useState<string | null>(null)
  const istSuperuser = useIstSuperuser()
  const fest = istFesterStatus(a.status)

  const q = useBKVerbuchungsvorschau(a.id, datum, !fest && !!datum)
  const vv = q.data
  // Die Bestätigung gilt nur für genau diesen Stand (Datum und Prüfsumme); jede Änderung setzt sie zurück.
  const stand = vv ? `${datum}|${vv.vorschau_hash}` : null
  const bestaetigt = stand !== null && bestaetigtFuer === stand

  const zuruecknehmen = useBKAktion(a.id, () => mietBkAbrechnungApi.pruefungZuruecknehmen(a.id))
  const verbuchen = useBKAktion(
    a.id,
    (d: { vorschau_hash: string; abrechnungsdatum: string; frist_ausnahme_begruendung?: string }) => mietBkAbrechnungApi.verbuchen(a.id, d),
    {
      onErfolg: () => { setBestaetigtFuer(null); invalidiereNachBuchung(qc); onVerbucht?.(); onWaehle('versand') },
      onFehler: () => setBestaetigtFuer(null),
    },
  )

  if (fest) {
    return (
      <section className="bg-white border rounded-lg p-4 space-y-2" data-testid="bk-schritt-verbuchen">
        <h2 className="text-sm font-semibold text-gray-800">Verbuchen</h2>
        {a.status === 'verbucht' || a.status === 'versendet' ? (
          <p className="text-sm text-gray-700" data-testid="bk-verbuchen-fest">
            Die Abrechnung wurde {a.verbucht_am ? `am ${bkDatum(a.verbucht_am)} ` : ''}verbucht (Abrechnungsdatum {bkDatum(a.abrechnungsdatum)}). {HINWEIS_VERBUCHT_UNVERAENDERLICH}
          </p>
        ) : (
          <p className="text-sm text-gray-700" data-testid="bk-verbuchen-fest">Diese Version ist {a.status === 'storniert' ? 'storniert' : 'durch eine Korrekturversion ersetzt'} und wird nicht mehr verbucht.</p>
        )}
      </section>
    )
  }

  const freigabe = vv
    ? verbuchenFreigabe(vv, { istSuperuser, ausnahmeText: ausnahme, bestaetigt })
    : { erlaubt: false, grund: q.isError ? 'Die Verbuchungsvorschau konnte nicht geladen werden.' : 'Verbuchungsvorschau wird geladen…', ausnahmeNoetig: false, ausnahmeMoeglich: false }
  const datumHinweis = abrechnungsdatumHinweis(datum, grenzen)
  const hinweise = vv ? hinweiseAus(vv) : []

  function ausfuehren() {
    if (!vv || !freigabe.erlaubt) return
    // Die Ausnahme geht nur mit, wenn sie wirklich nötig ist und ein Superuser sie erteilt; sonst nie.
    const ausnahmeText = freigabe.ausnahmeMoeglich ? ausnahme.trim() : ''
    verbuchen.ausfuehren({
      vorschau_hash: vv.vorschau_hash,
      abrechnungsdatum: vv.abrechnungsdatum,
      ...(ausnahmeText ? { frist_ausnahme_begruendung: ausnahmeText } : {}),
    })
  }

  return (
    <section className="bg-white border rounded-lg p-4 space-y-3" data-testid="bk-schritt-verbuchen">
      <h2 className="text-sm font-semibold text-gray-800">Verbuchen</h2>
      {vv && <BKSchalterBanner schalter={vv.schalter} />}

      <div className="max-w-xs">
        <label htmlFor="bk-abrechnungsdatum" className={bkLabelCls}>Abrechnungsdatum</label>
        <input id="bk-abrechnungsdatum" type="date" className={bkInputCls} value={datum} min={grenzen.min} max={grenzen.max}
          onChange={e => setDatum(e.target.value)} data-testid="bk-abrechnungsdatum" />
      </div>
      {datumHinweis && <p className="text-xs text-amber-800" data-testid="bk-datum-hinweis">{datumHinweis}</p>}

      {q.isLoading && <p className="text-sm text-gray-500" data-testid="bk-verbuchen-laedt">Lade Verbuchungsvorschau…</p>}
      {q.isError && !vv && <BKFehlerAnzeige fehler={{ text: 'Die Verbuchungsvorschau konnte nicht geladen werden.', hindernisse: [] }} />}

      {vv?.veraltet && (
        <div className="rounded border border-red-300 bg-red-50 px-3 py-2 text-sm text-red-800 space-y-1" data-testid="bk-verbuchen-veraltet">
          <p>Die gespeicherten Zahlen sind veraltet (Kosten oder Vorauszahlungen haben sich geändert). Bitte die Prüfung zurücknehmen und neu berechnen.</p>
          <Button type="button" size="sm" variant="secondary" disabled={zuruecknehmen.laeuft} onClick={() => zuruecknehmen.ausfuehren()}
            data-testid="bk-verbuchen-zuruecknehmen">Prüfung zurücknehmen</Button>
          <BKFehlerAnzeige fehler={zuruecknehmen.fehler} />
        </div>
      )}

      {vv && (
        <>
          <BKBuchungszeilenTabelle mieter={vv.mieter} />
          <p className="text-sm text-gray-700" data-testid="bk-verbuchen-summen">
            Nachzahlungen {bkEuro(vv.summen.nachzahlung)}, Erstattungen {bkEuro(vv.summen.erstattung)}.
          </p>
          <BKHinweisListe hinweise={hinweise} objektId={objektId} abrechnungId={a.id}
            onAktion={e => {
              if (e.aktion === 'vertrag' && e.hinweis.mietvertrag_id) onVertrag?.(e.hinweis.mietvertrag_id)
              else if (e.aktion === 'extern') onWaehle('extern')
            }} />
        </>
      )}

      {freigabe.ausnahmeMoeglich && <BKFristAusnahmeFeld value={ausnahme} onChange={setAusnahme} />}
      {freigabe.ausnahmeNoetig && !istSuperuser && (
        <p className="text-xs text-gray-600" data-testid="bk-frist-ausnahme-gesperrt">{TEXT_AUSNAHME_NUR_ADMIN}</p>
      )}

      <label className="flex items-start gap-2 text-sm text-gray-800 border border-amber-300 bg-amber-50 rounded px-3 py-2" data-testid="bk-verbuchen-bestaetigung">
        <input type="checkbox" className="mt-0.5" checked={bestaetigt} disabled={!vv}
          onChange={e => setBestaetigtFuer(e.target.checked ? stand : null)} />
        <span>{BESTAETIGUNG_VERBUCHEN}</span>
      </label>

      <div className="flex flex-wrap items-center gap-3">
        <Button type="button" variant="primary" onClick={ausfuehren} disabled={!freigabe.erlaubt || verbuchen.laeuft}
          title={freigabe.erlaubt ? undefined : freigabe.grund} data-testid="bk-verbuchen">
          {verbuchen.laeuft ? 'Verbuche…' : 'Verbuchen'}
        </Button>
        {!freigabe.erlaubt && freigabe.grund && <span className="text-xs text-gray-500" data-testid="bk-verbuchen-grund">{freigabe.grund}</span>}
      </div>
      <BKFehlerAnzeige fehler={verbuchen.fehler} />
    </section>
  )
}
