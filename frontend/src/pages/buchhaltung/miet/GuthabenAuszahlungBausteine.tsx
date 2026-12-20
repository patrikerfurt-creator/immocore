import { useQuery, type QueryClient } from '@tanstack/react-query'
import { buchhaltungApi } from '../../../api/buchhaltung'
import type {
  AuszahlungSchalter, AuszahlungVorschau,
} from '../../../api/mietGuthabenAuszahlung'
import { invalidiereMietZahlung } from '../MietZahlungDialoge'
import { BuchungszeilenTabelle } from '../MietKautionBausteine'
import { zahlungQuelleLabel } from '../mieterkonto'
import { kautionDatum, kautionEuro } from '../mietKaution'
import {
  KONTOUMSATZ_OFFEN_FILTER, UST_NOETIG_HINWEIS, hindernisse, schalterSperrtext, warnungen, type HinweisAnzeige,
} from './guthabenAuszahlung'

export const gaInputCls =
  'w-full text-sm border border-gray-300 rounded px-2.5 py-1.5 focus:outline-none focus:ring-1 focus:ring-primary-400'
export const gaLabelCls = 'block text-xs font-medium text-gray-600 mb-1'

/** Query-Schlüssel der Guthaben-Auszahlung (Liste je Mieterkonto, Abstimmung je Objekt, Kandidaten je Kontoumsatz). */
export const GA_QUERY = 'miet-guthaben-auszahlung'

/** Nach jeder Auszahlung/Storno neu laden: Auszahlungen, Mieterkonto (Kontoauszug, Salden, Guthaben), E-Banking-Umsätze. */
export function invalidiereGuthabenAuszahlung(qc: QueryClient) {
  qc.invalidateQueries({ queryKey: [GA_QUERY] })
  qc.invalidateQueries({ queryKey: ['e-banking-buchungen'] })
  invalidiereMietZahlung(qc)
}

/** Offene Kontoumsätze (Ausgänge und Eingänge) des Objekts; Filterung nach Richtung im Aufrufer. */
export function useOffeneKontoumsaetze(objektId: string, enabled = true) {
  return useQuery({
    queryKey: ['e-banking-buchungen', 'ga-offen', objektId],
    queryFn: () => buchhaltungApi.eBankingBuchungen({ objekt: objektId, status: KONTOUMSATZ_OFFEN_FILTER }),
    enabled: enabled && !!objektId,
  })
}

/** Sperrbanner: die Auszahlung ist nicht freigegeben (Umgebungsschalter oder technische Sperre). Nur Anzeige, keine Umgehung. */
export function SchalterSperrBanner({ schalter }: { schalter: AuszahlungSchalter | null | undefined }) {
  const text = schalterSperrtext(schalter)
  if (!text) return null
  return (
    <div role="status" className="text-sm text-gray-700 bg-gray-100 border border-gray-300 rounded px-3 py-2" data-testid="ga-sperre">
      <p className="font-medium">Guthaben-Auszahlung noch nicht freigegeben</p>
      <p>{text}</p>
      <p className="text-xs text-gray-500 mt-1">Vorschau ist möglich, Buchen und Stornieren nicht.</p>
    </div>
  )
}

function HinweisListe({ eintraege, art, testid }: { eintraege: HinweisAnzeige[]; art: 'hindernis' | 'warnung'; testid: string }) {
  if (eintraege.length === 0) return null
  const farbe = art === 'hindernis' ? 'text-red-900 bg-red-50 border-red-300' : 'text-amber-900 bg-amber-50 border-amber-300'
  return (
    <ul className={`text-xs border rounded px-3 py-2 space-y-1.5 ${farbe}`} data-testid={testid}>
      {eintraege.map((h, i) => (
        <li key={`${h.code}-${i}`} data-code={h.code}>
          <span className="font-semibold">{h.titel}</span>
          <span>{': '}{h.text}</span>
          {h.hinweis && <span className="block opacity-80">{h.hinweis}</span>}
        </li>
      ))}
    </ul>
  )
}

/** Vorschau: Teile je Quellzahlung, Buchungszeile, Empfänger, Hindernisse und Warnungen. */
export function AuszahlungVorschauAnzeige({ v }: { v: AuszahlungVorschau }) {
  return (
    <section className="space-y-2 border rounded px-3 py-2" data-testid="ga-vorschau">
      <h3 className="text-sm font-semibold text-gray-800">Vorschau</h3>
      <p className="text-xs text-gray-600">
        Vertrag {v.vertragsnummer} · {v.mieter_name} · Konto {v.kontonummer}
        {v.datum ? ` · ${kautionDatum(v.datum)}` : ''}
        {v.betrag ? <> · Betrag <span className="font-semibold">{kautionEuro(v.betrag)}</span></> : null}
        {v.bank_konto ? ` · Bank ${v.bank_konto}` : ''}
      </p>
      <p className="text-xs text-gray-700" data-testid="ga-auszahlbar">
        Auszahlbares Guthaben zum Datum: <span className="font-semibold">{kautionEuro(v.auszahlbar_gesamt)}</span>
        {Number(v.offene_posten_faellig) > 0 && <> · fällige offene Posten: <span className="font-semibold">{kautionEuro(v.offene_posten_faellig)}</span></>}
      </p>

      {v.teile.length > 0 && (
        <div className="overflow-x-auto border rounded">
          <table className="w-full text-xs" aria-label="Teile je Quellzahlung">
            <thead className="bg-gray-50 border-b">
              <tr>
                <th className="text-left px-2 py-1">Zahlung</th>
                <th className="text-left px-2 py-1">Datum</th>
                <th className="text-left px-2 py-1">Quelle</th>
                <th className="text-right px-2 py-1">Guthaben vorher</th>
                <th className="text-right px-2 py-1">Auszahlung</th>
                <th className="text-right px-2 py-1">Rest</th>
              </tr>
            </thead>
            <tbody>
              {v.teile.map(t => (
                <tr key={t.zahlung_id} className="border-t" data-testid="ga-teil">
                  <td className="px-2 py-1 font-mono">{t.belegnr || '—'}</td>
                  <td className="px-2 py-1 whitespace-nowrap">{kautionDatum(t.zahlungsdatum)}</td>
                  <td className="px-2 py-1">{zahlungQuelleLabel(t.quelle)}</td>
                  <td className="px-2 py-1 text-right tabular-nums">{kautionEuro(t.guthaben_vorher)}</td>
                  <td className="px-2 py-1 text-right tabular-nums font-semibold">{kautionEuro(t.betrag)}</td>
                  <td className="px-2 py-1 text-right tabular-nums">{kautionEuro(t.guthaben_nachher)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {v.buchungszeilen.length > 0 && <BuchungszeilenTabelle zeilen={v.buchungszeilen} testid="ga-buchungszeile" />}

      <dl className="text-xs grid grid-cols-[auto,1fr] gap-x-3 gap-y-0.5" data-testid="ga-empfaenger">
        <dt className="text-gray-500">Empfänger</dt>
        <dd>{v.empfaenger.name || '—'}</dd>
        <dt className="text-gray-500">IBAN</dt>
        <dd className="font-mono">{v.empfaenger.iban || '—'}{v.empfaenger.abweichend ? ' (abweichend, begründet)' : ''}</dd>
        <dt className="text-gray-500">Verwendungszweck</dt>
        <dd>{v.empfaenger.verwendungszweck_vorschlag || '—'}</dd>
      </dl>

      {v.ust_noetig && (
        <p className="text-xs text-amber-900 bg-amber-50 border border-amber-300 rounded px-3 py-2" data-testid="ga-ust-noetig">{UST_NOETIG_HINWEIS}</p>
      )}
      <HinweisListe eintraege={hindernisse(v)} art="hindernis" testid="ga-hindernisse" />
      <HinweisListe eintraege={warnungen(v)} art="warnung" testid="ga-warnungen" />
    </section>
  )
}

/** Warnungen einer Antwort (z. B. nach dem Storno). */
export function WarnungsListe({ eintraege }: { eintraege: HinweisAnzeige[] }) {
  return <HinweisListe eintraege={eintraege} art="warnung" testid="ga-warnungen" />
}
