import { useState } from 'react'
import type { BKKostenart } from '../../api/mietBkStammdaten'
import type { BKUmlageModell, Mietvertrag } from '../../api/mietvertraege'
import { ART_LABEL, UMLAGE_LABEL, bkDatum } from '../abrechnung-wp/bk-mieter/bkMieter'
import { fehlerTexte } from './mietvertragFormular'
import { artStatus, kostenartenFuerArt, type BKArtWahl, type MietvertragBKWerte } from './mietvertragBk'

interface Props {
  value: MietvertragBKWerte
  onChange: (w: MietvertragBKWerte) => void
  /** Gespeicherter Vertrag (Bearbeiten) bzw. null (Anlegen). */
  vertrag: Mietvertrag | null
  kostenarten: BKKostenart[]
  /** Feldfehler des Backends (`mietverhaeltnis_art`, `bk_umlage_modell`, `bk_alle_betrkv`, `bk_kostenarten`). */
  fehler: Record<string, unknown>
}

function Fehler({ texte, testid }: { texte: string[]; testid: string }) {
  if (texte.length === 0) return null
  return (
    <ul role="alert" className="text-xs text-red-600 space-y-0.5 mt-1" data-testid={testid}>
      {texte.map((t, i) => <li key={i}>{t}</li>)}
    </ul>
  )
}

const artBtn = 'px-3 py-1.5 text-sm rounded border border-gray-300 bg-white text-gray-700 hover:bg-gray-50 focus:outline-none focus:ring-2 focus:ring-primary-500'

/**
 * Abschnitt „Betriebskosten“ der Mietvertrag-Maske: Wohnraum/Gewerbe (nur per ausdrücklichem Klick, nie vorausgewählt, nie aus dem
 * Vorschlag), Umlagemodell und vereinbarte Kostenarten. Die Bestätigung selbst setzt das Backend beim Speichern, sobald das Feld im
 * Payload steht (siehe `baueBkPayload`).
 */
export function MietvertragBKFelder({ value, onChange, vertrag, kostenarten, fehler }: Props) {
  const status = artStatus(vertrag)
  const [aendern, setAendern] = useState(false)
  const gespeichert = vertrag?.mietverhaeltnis_art || ''
  const vorschlag = vertrag?.mietverhaeltnis_art_vorschlag || ''
  const effektiveArt = value.artGeklickt ?? gespeichert

  const setze = (teil: Partial<MietvertragBKWerte>) => onChange({ ...value, ...teil })
  const waehleArt = (art: BKArtWahl) => { setze({ artGeklickt: art }); setAendern(false) }
  const zeigeButtons = value.artGeklickt === null && (status !== 'bestaetigt' || aendern)

  const auswahl = kostenartenFuerArt(kostenarten, effektiveArt, value.kostenarten)
  const gewerbeZusatzVorhanden = kostenarten.some(k => k.gewerbe_zusatz)
  const toggleKostenart = (id: string) =>
    setze({ kostenarten: value.kostenarten.includes(id) ? value.kostenarten.filter(k => k !== id) : [...value.kostenarten, id] })

  return (
    <fieldset className="space-y-3 border border-gray-200 rounded-lg px-4 py-3" data-testid="bk-felder">
      <legend className="px-1 text-xs font-semibold text-gray-700">Betriebskosten</legend>

      <div data-testid="bk-art">
        <span className="block text-xs font-medium text-gray-600 mb-1">Wohnraum oder Gewerbe</span>
        {value.artGeklickt !== null ? (
          <p className="text-sm text-gray-800" data-testid="bk-art-geklickt">
            Wird beim Speichern bestätigt: <strong>{ART_LABEL[value.artGeklickt]}</strong>{' '}
            <button type="button" className="text-primary-600 hover:underline text-xs" onClick={() => setze({ artGeklickt: null })}>
              Rückgängig
            </button>
          </p>
        ) : status === 'bestaetigt' && !aendern ? (
          <p className="text-sm text-gray-800" data-testid="bk-art-bestaetigt">
            {ART_LABEL[gespeichert as BKArtWahl]} – bestätigt am {bkDatum(vertrag?.mietverhaeltnis_art_bestaetigt_am)}{' '}
            <button type="button" className="text-primary-600 hover:underline text-xs" onClick={() => setAendern(true)}>
              Ändern
            </button>
          </p>
        ) : null}

        {zeigeButtons && (
          <div className="rounded border border-amber-300 bg-amber-50 px-3 py-2 space-y-2" data-testid="bk-art-unbestaetigt">
            <p className="text-sm font-medium text-amber-900">Bitte bestätigen: Wohnraum oder Gewerbe?</p>
            <p className="text-xs text-amber-900">
              {vorschlag
                ? `Vorschlag aus dem Einheitentyp: ${ART_LABEL[vorschlag as BKArtWahl]} (wird nicht automatisch übernommen).`
                : 'Kein Vorschlag aus dem Einheitentyp.'}
              {status === 'unbestaetigt' && ` Gespeicherter, aber noch nicht bestätigter Wert: ${ART_LABEL[gespeichert as BKArtWahl]}.`}
            </p>
            <div className="flex gap-2">
              <button type="button" className={artBtn} aria-pressed={false} data-testid="bk-art-wohnraum" onClick={() => waehleArt('wohnraum')}>
                Wohnraum bestätigen
              </button>
              <button type="button" className={artBtn} aria-pressed={false} data-testid="bk-art-gewerbe" onClick={() => waehleArt('gewerbe')}>
                Gewerbe bestätigen
              </button>
              {aendern && (
                <button type="button" className="text-xs text-gray-600 hover:underline" onClick={() => setAendern(false)}>Abbrechen</button>
              )}
            </div>
          </div>
        )}
        <Fehler texte={fehlerTexte(fehler.mietverhaeltnis_art)} testid="bk-fehler-art" />
      </div>

      <div className="max-w-xs">
        <label htmlFor="mv-bk-umlage" className="block text-xs font-medium text-gray-600 mb-1">Betriebskosten: Umlagemodell</label>
        <select id="mv-bk-umlage" className="w-full border border-gray-300 rounded px-3 py-2 text-sm"
          value={value.umlageModell} onChange={e => setze({ umlageModell: e.target.value as BKUmlageModell })}>
          {(Object.keys(UMLAGE_LABEL) as BKUmlageModell[]).map(m => <option key={m} value={m}>{UMLAGE_LABEL[m]}</option>)}
        </select>
        <Fehler texte={fehlerTexte(fehler.bk_umlage_modell)} testid="bk-fehler-umlage" />
      </div>

      {value.umlageModell === 'abrechnung' && (
        <div data-testid="bk-kostenarten">
          <span className="block text-xs font-medium text-gray-600 mb-1">Vereinbarte Kostenarten</span>
          <label className="flex items-center gap-2 text-sm text-gray-800 mb-1">
            <input type="checkbox" checked={value.alleBetrkv} onChange={e => setze({ alleBetrkv: e.target.checked })} />
            Alle Betriebskosten nach BetrKV § 2
          </label>
          <Fehler texte={fehlerTexte(fehler.bk_alle_betrkv)} testid="bk-fehler-alle" />
          {value.alleBetrkv && (
            <p className="text-xs text-gray-500 mb-1">Die Einzelarten sind durch „alle nach BetrKV“ abgedeckt; zusätzlich gewählte Zusatzarten bleiben möglich.</p>
          )}
          <ul className="grid grid-cols-1 sm:grid-cols-2 gap-x-4 gap-y-1">
            {auswahl.map(({ kostenart: k, ungueltig }) => {
              const betrkvAbgedeckt = value.alleBetrkv && k.betrkv_nr !== null
              return (
                <li key={k.id}>
                  <label className={`flex items-center gap-2 text-sm ${ungueltig ? 'text-red-700' : betrkvAbgedeckt ? 'text-gray-400' : 'text-gray-800'}`}>
                    <input type="checkbox" disabled={betrkvAbgedeckt} checked={betrkvAbgedeckt || value.kostenarten.includes(k.id)}
                      onChange={() => toggleKostenart(k.id)} />
                    <span>
                      {k.betrkv_nr !== null ? `${k.betrkv_nr}. ` : ''}{k.bezeichnung}
                      {betrkvAbgedeckt && <span className="text-xs"> (durch „alle nach BetrKV“ abgedeckt)</span>}
                      {ungueltig && <span className="text-xs"> (bei Wohnraum nicht zulässig)</span>}
                    </span>
                  </label>
                </li>
              )
            })}
          </ul>
          {effektiveArt !== 'gewerbe' && gewerbeZusatzVorhanden && (
            <p className="text-xs text-gray-500 mt-1" data-testid="bk-hinweis-zusatzarten">Verwaltung/Instandhaltung nur bei Gewerbe.</p>
          )}
          <Fehler texte={fehlerTexte(fehler.bk_kostenarten)} testid="bk-fehler-kostenarten" />
        </div>
      )}
      {value.umlageModell !== 'abrechnung' && <Fehler texte={fehlerTexte(fehler.bk_kostenarten)} testid="bk-fehler-kostenarten" />}
    </fieldset>
  )
}
