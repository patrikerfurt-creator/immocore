import type { BankBuchung, BankBuchungTilgungsvorschau } from '../../types'
import { SOLLSTELLUNG_TYP_LABEL } from './NebenforderungBadge'
import {
  AMPEL_LABELS, KAUTION_VERWENDUNGSZWECK_HINWEIS, KAUTION_VORSCHLAG_TEXT, ampelFuer, istKautionVorschlag, nenntKaution, type Ampel,
} from './mieterVorschlag'

const EUR = (v: string | number) => Number(v).toLocaleString('de-DE', { style: 'currency', currency: 'EUR' })

const AMPEL_KLASSEN: Record<Ampel, string> = {
  gruen: 'bg-green-100 text-green-800',
  gelb:  'bg-yellow-100 text-yellow-800',
  rot:   'bg-red-100 text-red-700',
}

export const VORSCHAU_HINWEIS =
  'Vorschau – verbucht wird erst mit Bestätigen. Die Tilgung folgt der Standardreihenfolge.'

/** ISO-Datum (YYYY-MM-DD) -> MM.JJJJ ohne Zeitzonen-Umweg. */
function periodeText(iso: string): string {
  const m = /^(\d{4})-(\d{2})/.exec(iso)
  return m ? `${m[2]}.${m[1]}` : iso
}

function pct(konfidenz: string): string {
  return `${Math.round(Number(konfidenz) * 100)} %`
}

function VertragsstatusBadge({ status, anzeige }: { status: string; anzeige: string }) {
  if (status === 'aktiv') return <span className="text-gray-700">{anzeige}</span>
  const klasse = status === 'beendet' ? 'bg-red-100 text-red-700' : 'bg-amber-100 text-amber-800'
  return (
    <span className={`px-1.5 py-0.5 rounded text-[11px] font-medium ${klasse}`} data-testid="vertragsstatus-warnung">
      Vertrag {anzeige.toLowerCase()}
    </span>
  )
}

function Tilgungsvorschau({ v }: { v: BankBuchungTilgungsvorschau }) {
  return (
    <div className="mt-2">
      <p className="text-xs font-medium text-gray-600 mb-1">Tilgungsvorschau ({EUR(v.betrag)})</p>
      <div className="border rounded bg-white overflow-hidden max-h-48 overflow-y-auto">
        <table className="w-full text-xs" aria-label="Tilgungsvorschau">
          <thead className="bg-gray-50 sticky top-0">
            <tr>
              <th className="text-left px-2 py-1 text-gray-600">OPOS</th>
              <th className="text-left px-2 py-1 text-gray-600">Typ</th>
              <th className="text-left px-2 py-1 text-gray-600">Periode</th>
              <th className="text-right px-2 py-1 text-gray-600">Rest</th>
              <th className="text-right px-2 py-1 text-gray-600">Vorgesehen</th>
            </tr>
          </thead>
          <tbody>
            {v.zeilen.length === 0 ? (
              <tr>
                <td colSpan={5} className="px-2 py-3 text-center text-gray-400">Keine offenen Forderungen</td>
              </tr>
            ) : v.zeilen.map(z => (
              <tr key={z.sollstellung_id} className="border-t">
                <td className="px-2 py-1 font-mono">
                  {z.opos_nr}
                  {z.im_verwendungszweck_genannt && (
                    <span
                      className="ml-1 px-1 py-0.5 rounded text-[10px] bg-blue-100 text-blue-700 font-sans"
                      title="Diese OPOS-Nummer steht im Verwendungszweck"
                    >
                      im Verwendungszweck genannt
                    </span>
                  )}
                </td>
                <td className="px-2 py-1">{SOLLSTELLUNG_TYP_LABEL[z.typ] ?? z.typ}</td>
                <td className="px-2 py-1">{periodeText(z.periode)}</td>
                <td className="px-2 py-1 text-right tabular-nums">{EUR(z.rest)}</td>
                <td className="px-2 py-1 text-right tabular-nums">
                  {Number(z.vorgesehen) > 0 ? EUR(z.vorgesehen) : <span className="text-gray-300">—</span>}
                </td>
              </tr>
            ))}
            {Number(v.guthaben) > 0 && (
              <tr className="border-t bg-gray-50 font-medium">
                <td colSpan={4} className="px-2 py-1">Guthaben (Überschuss)</td>
                <td className="px-2 py-1 text-right tabular-nums">{EUR(v.guthaben)}</td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      {v.hinweise.map((h, i) => (
        <p key={i} className="text-xs text-amber-700 mt-1">{h}</p>
      ))}
      <p className="text-xs text-gray-500 mt-1">{VORSCHAU_HINWEIS}</p>
    </div>
  )
}

/**
 * Mieter-Vorschlag der Erkennung (Stufe 1m): nur Anzeige und Auswahlhilfe. Gebucht wird ausschliesslich ueber den
 * vorhandenen Debitor-Pfad (Bestaetigen & Verbuchen); die Erkennung bucht nie selbst.
 */
export function MieterVorschlagBox({
  buchung, selectedPKId, waehlbareKontoIds, onWaehle, onWaehleKaution,
}: {
  buchung: BankBuchung
  selectedPKId: string
  /** IDs der geladenen, aktiven Mieterkonten; undefined = Liste noch nicht geladen. */
  waehlbareKontoIds: string[] | undefined
  onWaehle: (personenkontoId: string) => void
  /** Kautionsvorschlag (Quelle `miet_kaution`): wechselt zur Art „Mietkaution“ mit diesem Vertrag (ohne zu buchen). */
  onWaehleKaution?: (mietvertragId: string) => void
}) {
  const detail = buchung.erkannt_personenkonto_detail
  const alternativen = buchung.mieter_alternativen ?? []
  const vorschau = buchung.mieter_tilgungsvorschau
  const mehrdeutig = buchung.erkennungs_quelle === 'miet_mehrdeutig'
  const kaution = istKautionVorschlag(buchung)
  const ampel = ampelFuer(buchung.erkennungs_konfidenz, buchung.erkennungs_quelle)
  // Bei mehrdeutiger Erkennung gehoert die Vorschau zur ersten Alternative: nur zeigen, wenn genau dieses Konto gewaehlt ist.
  const vorschauSichtbar = !!vorschau && (!mehrdeutig || selectedPKId === vorschau.personenkonto_id)
  const saldoRueckstand = detail ? Number(detail.saldo) < 0 : false

  return (
    <div className="mt-3 border border-blue-200 rounded-lg bg-white p-3 text-sm space-y-2" data-testid="mieter-vorschlag">
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs font-semibold text-gray-500 uppercase tracking-wide">Mieter-Vorschlag</span>
        {kaution ? (
          <span className="px-2 py-0.5 rounded text-xs font-medium bg-amber-100 text-amber-800" data-testid="mieter-kaution-badge">
            Kaution (nur Vorschlag)
          </span>
        ) : (
          <span
            className={`px-2 py-0.5 rounded text-xs font-medium ${AMPEL_KLASSEN[ampel]}`}
            data-testid="mieter-ampel"
            data-ampel={ampel}
          >
            {AMPEL_LABELS[ampel]}
          </span>
        )}
      </div>

      {nenntKaution(buchung) && (
        <div
          className="rounded border border-amber-300 bg-amber-50 px-2 py-1.5 text-xs text-amber-900"
          data-testid="mieter-kaution-hinweis" role="note"
        >
          <p className="font-semibold">{KAUTION_VERWENDUNGSZWECK_HINWEIS}</p>
          {kaution && <p>{KAUTION_VORSCHLAG_TEXT}</p>}
        </div>
      )}

      {kaution ? null : mehrdeutig ? (
        <p className="text-xs text-red-700">
          Mehrere Mieterkonten kommen in Frage – bitte unten eines auswählen. Es wird nichts vorausgewählt.
        </p>
      ) : detail && (
        <div className="space-y-1">
          {(
            [
              ['Mieter', `${detail.mieter} (PK ${detail.kontonummer})`],
              ['Vertragsnummer', detail.vertragsnummer || '—'],
              ['Einheit', detail.einheit_nr || '—'],
            ] as [string, string][]
          ).map(([label, wert]) => (
            <div key={label} className="flex justify-between gap-4">
              <span className="text-gray-500 flex-shrink-0">{label}</span>
              <span className="text-right">{wert}</span>
            </div>
          ))}
          <div className="flex justify-between gap-4">
            <span className="text-gray-500 flex-shrink-0">Vertragsstatus</span>
            <VertragsstatusBadge status={detail.vertragsstatus} anzeige={detail.vertragsstatus_anzeige} />
          </div>
          <div className="flex justify-between gap-4">
            <span className="text-gray-500 flex-shrink-0">Saldo</span>
            <span
              className={`tabular-nums ${saldoRueckstand ? 'text-red-600 font-medium' : ''}`}
              data-testid="mieter-saldo"
            >
              {EUR(detail.saldo)}{saldoRueckstand ? ' (Rückstand)' : ''}
            </span>
          </div>
        </div>
      )}

      {/* Die Begruendung (erkennungs_begruendung) steht bereits in der umgebenden Erkennungsbox direkt darueber. */}

      {alternativen.length > 0 && (
        <div>
          <p className="text-xs font-medium text-gray-600 mb-1">
            {kaution ? 'Mögliche Verträge (Mietkaution)' : mehrdeutig ? 'Mögliche Mieterkonten' : 'Alternativen'}
          </p>
          <ul className="border rounded divide-y" aria-label="Alternativen">
            {alternativen.map(a => {
              const gewaehlt = !kaution && selectedPKId === a.personenkonto_id
              const waehlbar = kaution ? !!onWaehleKaution : !waehlbareKontoIds || waehlbareKontoIds.includes(a.personenkonto_id)
              return (
                <li key={a.personenkonto_id}>
                  <button
                    type="button"
                    disabled={!waehlbar}
                    onClick={() => (kaution ? onWaehleKaution?.(a.mietvertrag_id) : onWaehle(a.personenkonto_id))}
                    title={
                      kaution ? 'Art „Mietkaution“ mit diesem Vertrag wählen (es wird noch nichts gebucht)'
                        : waehlbar ? 'Dieses Mieterkonto auswählen' : 'Kein aktives Mieterkonto – nicht auswählbar'
                    }
                    className={`w-full text-left px-2 py-1.5 text-xs flex justify-between gap-2 items-center ${
                      gewaehlt ? 'bg-blue-50' : 'hover:bg-gray-50'
                    } disabled:opacity-50 disabled:cursor-not-allowed`}
                  >
                    <span>
                      <span className="font-medium">{a.mieter}</span>
                      <span className="ml-1 text-gray-400">PK {a.kontonummer}</span>
                      <span className="ml-1 text-gray-500">
                        {a.vertragsnummer}{a.einheit_nr ? ` · Einheit ${a.einheit_nr}` : ''}
                      </span>
                      {a.vertragsstatus !== 'aktiv' && (
                        <span className="ml-1 text-amber-700">({a.vertragsstatus_anzeige})</span>
                      )}
                    </span>
                    <span className="tabular-nums text-gray-500 flex-shrink-0">{pct(a.konfidenz)}</span>
                  </button>
                </li>
              )
            })}
          </ul>
        </div>
      )}

      {!kaution && vorschauSichtbar && vorschau && <Tilgungsvorschau v={vorschau} />}
    </div>
  )
}
