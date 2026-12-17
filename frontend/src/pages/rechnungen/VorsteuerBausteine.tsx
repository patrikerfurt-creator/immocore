import { useState } from 'react'
import { Link, useInRouterContext } from 'react-router-dom'
import type { VorsteuerKz } from '../../types'
import {
  ANTEILIG_NACHBUCHUNG_HINWEIS, BUCHUNGSDATUM_HINWEIS, GEMISCHT_HINWEIS, VORSTEUER_AUFTEILUNG_PFAD, VORSTEUER_KZ_LABEL, anteiligHinweisText,
  berechneAnteiligeVorsteuer, buchungsvorschau, formatCent, formatQuote, istKleinbetrag, nettoUstBrutto,
  normalisiereBetrag, ustVorschlagKleinbetrag, zuCent,
} from './vorsteuerHilfen'
import type { AnteiligEingabe, AnteiligStatus, BuchungsvorschauEingabe } from './vorsteuerHilfen'
import { formatEuro } from '../buchhaltung/ustVoranmeldungHilfen'

/** Kleine Anzeige-Bausteine der Vorsteuer-Masken (Erfassung und Freigabe). Reine Darstellung, keine Finanzlogik. */

/**
 * Optionales Buchungsdatum der Freigabe (Standard leer = das Backend bucht zum Rechnungsdatum). Gilt für alle Kennzeichen; es
 * bestimmt nur die Buchungsperiode (und bei „anteilig“ das Jahr des Vorsteuerschlüssels).
 */
export function BuchungsdatumFeld({ wert, onChange, disabled }: { wert: string; onChange: (v: string) => void; disabled?: boolean }) {
  return (
    <div className="space-y-1" data-testid="vorsteuer-buchungsdatum-feld">
      <div className="flex items-center gap-3">
        <label htmlFor="vorsteuer-buchungsdatum" className="text-xs text-gray-600 w-48">Buchungsdatum (optional)</label>
        <input
          id="vorsteuer-buchungsdatum" type="date" className="border rounded px-2 py-1 text-sm" value={wert} disabled={disabled}
          onChange={e => onChange(e.target.value)}
        />
        {wert !== '' && (
          <button type="button" className="text-xs text-blue-700 hover:underline" onClick={() => onChange('')} disabled={disabled}>
            Zurücksetzen
          </button>
        )}
      </div>
      <p className="text-xs text-gray-500" data-testid="vorsteuer-buchungsdatum-hinweis">{BUCHUNGSDATUM_HINWEIS}</p>
    </div>
  )
}

/** Zeile „Netto + USt = Brutto“ mit Konsistenzanzeige (brutto − netto = USt; nur Anzeige). */
export function NettoUstBruttoAnzeige({ netto, ust, brutto }: { netto: string; ust: string; brutto: string }) {
  const n = nettoUstBrutto(netto, ust, brutto)
  return (
    <div className="text-xs" data-testid="vorsteuer-nub">
      <div className="text-gray-700">
        Netto {formatCent(n.netto)} + USt {formatCent(n.ust)} = Brutto {formatCent(n.brutto)}
      </div>
      {n.konsistent === true && <div className="text-green-700" data-testid="vorsteuer-nub-ok">✓ Brutto − Netto = USt</div>}
      {n.konsistent === false && (
        <div className="text-orange-700" data-testid="vorsteuer-nub-abweichung">
          ⚠ Brutto − Netto = {formatCent(n.differenz)}, ausgewiesene USt {formatCent(n.ust)} — Beträge prüfen
          (Brutto muss Netto + USt entsprechen).
        </div>
      )}
      {n.konsistent === null && (
        <div className="text-gray-400">Netto-, USt- und Bruttobetrag eintragen, um die Summe zu prüfen.</div>
      )}
    </div>
  )
}

/**
 * Erklärung, warum „anteilig“ (noch) nicht wählbar ist; bei fehlendem Schlüssel mit Link auf die Seite zur Feststellung
 * (`/buchhaltung/vorsteuer-aufteilung`, entsteht in Stufe 5c-5b). Außerhalb eines Routers ein einfacher Link.
 */
export function AnteiligHinweis({ status }: { status: AnteiligStatus }) {
  const imRouter = useInRouterContext()
  const text = anteiligHinweisText(status)
  if (text == null) return null
  const farbe = status.art === 'laedt' ? 'text-gray-500' : 'text-orange-700'
  if (status.art === 'kein_schluessel') {
    const [vorLink] = text.split('Buchhaltung → Vorsteuer-Aufteilung')
    const linkText = 'Buchhaltung → Vorsteuer-Aufteilung'
    return (
      <p className={`text-xs ${farbe}`} data-testid="vorsteuer-anteilig-hinweis" data-status={status.art}>
        {vorLink}
        {imRouter
          ? <Link to={VORSTEUER_AUFTEILUNG_PFAD} className="underline text-blue-700">{linkText}</Link>
          : <a href={VORSTEUER_AUFTEILUNG_PFAD} className="underline text-blue-700">{linkText}</a>}
        {' feststellen.'}
      </p>
    )
  }
  return <p className={`text-xs ${farbe}`} data-testid="vorsteuer-anteilig-hinweis" data-status={status.art}>{text}</p>
}

/**
 * Radio „Vorsteuerabzug: voll / anteilig / nicht abziehbar“ — ohne Vorbelegung (`wert === ''`). Die Option „anteilig“ erscheint,
 * wenn `anteilig` (Bewertung aus `useAnteiligStatus`) übergeben wird; nicht wählbar mit erklärendem Text, solange sie nicht
 * `verfuegbar` ist. Ohne `anteilig` (z. B. WEG gibt es hier nie) bleibt die Auswahl bei „voll / nicht“.
 */
export function VorsteuerRadio({
  name, wert, onChange, disabled = false, anteilig,
}: {
  name: string; wert: VorsteuerKz; onChange: (kz: 'voll' | 'nicht' | 'anteilig') => void; disabled?: boolean
  anteilig?: AnteiligStatus
}) {
  const optionen = anteilig ? (['voll', 'anteilig', 'nicht'] as const) : (['voll', 'nicht'] as const)
  return (
    <fieldset className="space-y-1" disabled={disabled}>
      <legend className="text-xs text-gray-500 mb-1">Vorsteuerabzug *</legend>
      {optionen.map(kz => {
        const gesperrt = kz === 'anteilig' && anteilig?.art !== 'verfuegbar'
        return (
          <label key={kz} className={`flex items-center gap-2 text-sm ${gesperrt ? 'text-gray-400' : 'text-gray-700'}`}>
            <input
              type="radio" name={name} value={kz} checked={wert === kz} disabled={gesperrt} onChange={() => onChange(kz)}
            />
            {VORSTEUER_KZ_LABEL[kz]}
          </label>
        )
      })}
      {anteilig && <AnteiligHinweis status={anteilig} />}
      <p className="text-xs text-gray-500" data-testid="vorsteuer-gemischt-hinweis">{GEMISCHT_HINWEIS}</p>
    </fieldset>
  )
}

/**
 * Anzeige bei „anteilig“: Jahr, Quote, abziehbarer und nicht abziehbarer Betrag (berechnet wie im Backend, nur Anzeige; das Backend
 * rechnet beim Freigeben verbindlich neu).
 */
export function AnteiligAnzeige({ jahr, quote, eingabe }: { jahr: number; quote: string; eingabe: Omit<AnteiligEingabe, 'quote'> }) {
  const r = berechneAnteiligeVorsteuer({ ...eingabe, quote })
  return (
    <div className="rounded border border-sky-200 bg-sky-50 px-3 py-2 text-xs text-sky-900 space-y-0.5" data-testid="vorsteuer-anteilig-info">
      <div>
        Vorläufiger Vorsteuerschlüssel <span data-testid="vorsteuer-anteilig-jahr">{jahr}</span>: Quote{' '}
        <span className="font-semibold" data-testid="vorsteuer-anteilig-quote">{formatQuote(quote)}</span>
      </div>
      {r ? (
        <>
          <div>
            Abziehbare Vorsteuer: <span className="font-semibold tabular-nums" data-testid="vorsteuer-anteilig-abziehbar">{formatCent(r.abziehbar)}</span>
            {' · '}Nicht abziehbar (bleibt im Aufwand):{' '}
            <span className="font-semibold tabular-nums" data-testid="vorsteuer-anteilig-nicht-abziehbar">{formatCent(r.nichtAbziehbar)}</span>
          </div>
          <div className="text-sky-800">
            Je Position auf 0,01 abgerundet (auch bei Gutschrift) — nur Anzeige, beim Freigeben rechnet das System verbindlich.
          </div>
        </>
      ) : (
        <div className="text-orange-700">Abziehbarer Betrag nicht berechenbar — USt-Betrag prüfen.</div>
      )}
    </div>
  )
}

/**
 * Kleinbetragsrechnung (≤ 250 € brutto, nur Steuersatz): „USt aus Satz herausrechnen“ als VORSCHLAG. Erst „Übernehmen“
 * trägt die Werte ein; das Backend prüft verbindlich.
 */
export function KleinbetragVorschlag({
  brutto, satz, nettoLeer, onUebernehmen, disabled = false,
}: {
  brutto: string; satz: string; nettoLeer: boolean; disabled?: boolean
  onUebernehmen: (ust: string, netto: string | null) => void
}) {
  const [vorschlag, setVorschlag] = useState<{ ust: string; netto: string } | null>(null)
  if (!istKleinbetrag(brutto)) return null
  const hatSatz = ustVorschlagKleinbetrag(brutto, satz) !== null
  return (
    <div className="space-y-1" data-testid="vorsteuer-kleinbetrag">
      <button
        type="button" disabled={disabled || !hatSatz}
        title={hatSatz ? 'Kleinbetragsrechnung (bis 250 € brutto): USt aus dem Steuersatz herausrechnen' : 'Bitte zuerst den Steuersatz eintragen'}
        className="px-2 py-1 text-xs rounded border border-gray-300 bg-white hover:bg-gray-50 disabled:opacity-50"
        onClick={() => setVorschlag(ustVorschlagKleinbetrag(brutto, satz))}
      >
        USt aus Satz herausrechnen
      </button>
      {vorschlag && (
        <div className="text-xs rounded border border-amber-300 bg-amber-50 text-amber-900 px-2 py-1.5" data-testid="vorsteuer-kleinbetrag-vorschlag">
          Vorschlag (Kleinbetragsrechnung): USt {formatEuro(vorschlag.ust)}
          {nettoLeer ? <>, Netto {formatEuro(vorschlag.netto)}</> : null} bei {satz.trim()} % aus {formatEuro(normalisiereBetrag(brutto))} brutto,
          kaufmännisch auf Cent gerundet. Bitte mit dem Beleg abgleichen.
          <span className="ml-2">
            <button
              type="button" className="underline text-blue-700 mr-2"
              onClick={() => { onUebernehmen(vorschlag.ust, nettoLeer ? vorschlag.netto : null); setVorschlag(null) }}
            >
              Übernehmen
            </button>
            <button type="button" className="underline text-gray-600" onClick={() => setVorschlag(null)}>Verwerfen</button>
          </span>
        </div>
      )}
    </div>
  )
}

/** Buchungssätze der Freigabe als reine Anzeige (aus den Formularwerten; gebucht wird im Backend). */
export function BuchungsvorschauBox({ eingabe }: { eingabe: BuchungsvorschauEingabe }) {
  const zeilen = buchungsvorschau(eingabe)
  if (!zeilen) return null
  const voll = eingabe.kz === 'voll'
  const anteilig = eingabe.kz === 'anteilig'
  return (
    <div className="rounded border border-gray-200 bg-gray-50 px-3 py-2" data-testid="vorsteuer-buchungsvorschau">
      <div className="text-xs font-semibold text-gray-600 mb-1">Buchungsvorschau (nur Anzeige)</div>
      <table className="w-full text-xs">
        <tbody>
          {zeilen.map((z, i) => (
            <tr key={i} data-testid="vorsteuer-buchungszeile">
              <td className="pr-2 py-0.5 text-gray-500">{z.text}</td>
              <td className="pr-2 py-0.5">Soll {z.soll}</td>
              <td className="pr-2 py-0.5">/ Haben {z.haben}</td>
              <td className="py-0.5 text-right tabular-nums whitespace-nowrap">{z.betrag}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {anteilig && (
        <div className="text-xs text-gray-600 mt-1" data-testid="vorsteuer-buchungsvorschau-op">
          Kreditor-OP: {formatCent(zuCent(eingabe.brutto))} (Brutto{eingabe.istGutschrift ? ', Gutschrift' : ''}).
        </div>
      )}
      {(voll || anteilig) && (
        <div className="text-xs text-amber-800 mt-1">
          Die Buchungen werden festgeschrieben; Vorsteuerkennzeichen, Beträge und Splits sind danach fest.
          Korrektur nur über „Freigabe stornieren“ (unbezahlt) bzw. Gutschrift.
        </div>
      )}
      {anteilig && <div className="text-xs text-amber-800 mt-1">{ANTEILIG_NACHBUCHUNG_HINWEIS}</div>}
    </div>
  )
}
