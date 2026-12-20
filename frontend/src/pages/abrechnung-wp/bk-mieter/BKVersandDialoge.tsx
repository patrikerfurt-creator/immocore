import { useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Button } from '../../../components/ui/Button'
import { DialogRahmen } from '../../../components/DialogRahmen'
import { mietBkAbrechnungApi, type BKMieterabrechnung, type BKVersandweg, type BKZugangArtManuell } from '../../../api/mietBkAbrechnung'
import {
  HINWEIS_ZUGANG_BEWEIS, MIN_NACHWEIS_AENDERUNG, VERSANDWEGE_MANUELL, VERSANDWEG_LABEL, ZUGANG_ARTEN_MANUELL, ZUGANG_ART_LABEL, bkDatum, heuteIso,
  versandManuellFehler, zugangEingabeFehler,
} from './bkMieter'
import { BKFehlerAnzeige, bkInputCls, bkLabelCls } from './BKBausteine'
import { invalidiereNachBuchung } from './bkNachBuchung'
import { useBKAktion } from './useBKAktion'

function Kopf({ m }: { m: BKMieterabrechnung }) {
  return <p className="text-sm text-gray-700" data-testid="bk-versand-dialog-mieter">{m.mieter_name} <span className="text-xs text-gray-500">{m.vertragsnummer}</span></p>
}

interface ManuellProps { abrechnungId: string; mieter: BKMieterabrechnung; onClose: () => void }

/**
 * Versand außerhalb des Systems vermerken (Persönlich, Bote, Einschreiben, eigener Mailversand ...). Der Nachweis ist Pflicht; der Vermerk ist
 * danach nicht mehr änderbar (Set-once). 409 `schreiben_offen` und `versand_vorhanden` erklärt der Fehlertext.
 */
export function BKVersandManuellDialog({ abrechnungId, mieter, onClose }: ManuellProps) {
  const qc = useQueryClient()
  const heute = heuteIso()
  const [weg, setWeg] = useState<BKVersandweg>('persoenlich')
  const [datum, setDatum] = useState(heute)
  const [nachweis, setNachweis] = useState('')
  const aktion = useBKAktion(abrechnungId, () => mietBkAbrechnungApi.versandManuell(mieter.id!, { versandweg: weg, versendet_am: datum, nachweis: nachweis.trim() }), {
    onErfolg: () => { invalidiereNachBuchung(qc); onClose() },
  })
  const eingabeFehler = versandManuellFehler({ datum, nachweis }, heute)
  return (
    <DialogRahmen titel="Versand manuell vermerken" onClose={onClose}
      footer={(
        <>
          <Button variant="secondary" onClick={onClose} disabled={aktion.laeuft}>Abbrechen</Button>
          <Button onClick={() => aktion.ausfuehren()} disabled={aktion.laeuft || !!eingabeFehler} title={eingabeFehler ?? undefined} data-testid="bk-versand-manuell-speichern">
            {aktion.laeuft ? 'Speichere…' : 'Versand vermerken'}
          </Button>
        </>
      )}>
      <Kopf m={mieter} />
      <p className="text-xs text-gray-600">
        Nur für einen Versand außerhalb des Systems. Der Vermerk lässt sich danach nicht mehr ändern; der Nachweis wird im Nachweis-Journal der Mieterabrechnung festgehalten.
      </p>
      <div>
        <label htmlFor="bk-vm-weg" className={bkLabelCls}>Versandweg</label>
        <select id="bk-vm-weg" className={bkInputCls} value={weg} onChange={e => setWeg(e.target.value as BKVersandweg)}>
          {VERSANDWEGE_MANUELL.map(w => <option key={w} value={w}>{VERSANDWEG_LABEL[w]}</option>)}
        </select>
      </div>
      <div>
        <label htmlFor="bk-vm-datum" className={bkLabelCls}>Versanddatum</label>
        <input id="bk-vm-datum" type="date" className={bkInputCls} value={datum} max={heute} onChange={e => setDatum(e.target.value)} />
      </div>
      <div>
        <label htmlFor="bk-vm-nachweis" className={bkLabelCls}>Nachweis (Pflicht)</label>
        <textarea id="bk-vm-nachweis" className={bkInputCls} rows={3} value={nachweis} onChange={e => setNachweis(e.target.value)}
          placeholder="z. B. Einlieferungsbeleg, Übergabeprotokoll" />
      </div>
      {eingabeFehler && nachweis.length > 0 && <p className="text-xs text-amber-700" data-testid="bk-versand-manuell-hinweis">{eingabeFehler}</p>}
      <BKFehlerAnzeige fehler={aktion.fehler} />
    </DialogRahmen>
  )
}

interface ZugangProps { abrechnungId: string; mieter: BKMieterabrechnung; onClose: () => void }

/**
 * Zugang erfassen (Datum, Art, Nachweis). Ist schon ein Zugang gesetzt, ist das Ändern nur Superusern erlaubt (der Aufrufer sperrt den Button; das Backend
 * antwortet sonst mit 403) und braucht eine Begründung ab 10 Zeichen. Der alte Wert bleibt im Nachweis-Journal erhalten.
 */
export function BKZugangDialog({ abrechnungId, mieter, onClose }: ZugangProps) {
  const qc = useQueryClient()
  const heute = heuteIso()
  const aendern = !!mieter.zugang_am
  const [datum, setDatum] = useState(mieter.zugang_am ?? heute)
  const vorArt = mieter.zugang_art && (ZUGANG_ARTEN_MANUELL as string[]).includes(mieter.zugang_art) ? mieter.zugang_art as BKZugangArtManuell : 'einschreiben'
  const [art, setArt] = useState<BKZugangArtManuell>(vorArt)
  const [nachweis, setNachweis] = useState('')
  const aktion = useBKAktion(abrechnungId, () => mietBkAbrechnungApi.zugangErfassen(mieter.id!, { zugang_am: datum, zugang_art: art, nachweis: nachweis.trim() }), {
    onErfolg: () => { invalidiereNachBuchung(qc); onClose() },
  })
  const eingabeFehler = zugangEingabeFehler({ datum, nachweis }, { aendern, heute })
  return (
    <DialogRahmen titel={aendern ? 'Zugang ändern' : 'Zugang erfassen'} onClose={onClose}
      footer={(
        <>
          <Button variant="secondary" onClick={onClose} disabled={aktion.laeuft}>Abbrechen</Button>
          <Button onClick={() => aktion.ausfuehren()} disabled={aktion.laeuft || !!eingabeFehler} title={eingabeFehler ?? undefined} data-testid="bk-zugang-speichern">
            {aktion.laeuft ? 'Speichere…' : aendern ? 'Zugang ändern' : 'Zugang erfassen'}
          </Button>
        </>
      )}>
      <Kopf m={mieter} />
      <p className="text-xs text-gray-600" data-testid="bk-zugang-beweis">{HINWEIS_ZUGANG_BEWEIS}</p>
      {aendern && (
        <p className="text-xs text-amber-800" data-testid="bk-zugang-aendern-hinweis">
          Der Zugang ist bereits erfasst ({bkDatum(mieter.zugang_am)}). Ändern darf nur ein Administrator, mit einer Begründung von mindestens {MIN_NACHWEIS_AENDERUNG} Zeichen;
          der bisherige Wert bleibt im Nachweis-Journal erhalten.
        </p>
      )}
      <div>
        <label htmlFor="bk-zg-datum" className={bkLabelCls}>Zugangsdatum</label>
        <input id="bk-zg-datum" type="date" className={bkInputCls} value={datum} max={heute} onChange={e => setDatum(e.target.value)} />
      </div>
      <div>
        <label htmlFor="bk-zg-art" className={bkLabelCls}>Art des Zugangs</label>
        <select id="bk-zg-art" className={bkInputCls} value={art} onChange={e => setArt(e.target.value as BKZugangArtManuell)}>
          {ZUGANG_ARTEN_MANUELL.map(a => <option key={a} value={a}>{ZUGANG_ART_LABEL[a]}</option>)}
        </select>
      </div>
      <div>
        <label htmlFor="bk-zg-nachweis" className={bkLabelCls}>{aendern ? `Begründung der Änderung (mind. ${MIN_NACHWEIS_AENDERUNG} Zeichen)` : 'Nachweis (Pflicht)'}</label>
        <textarea id="bk-zg-nachweis" className={bkInputCls} rows={3} value={nachweis} onChange={e => setNachweis(e.target.value)}
          placeholder={aendern ? '' : 'z. B. Einlieferungsbeleg, Empfangsbestätigung'} />
      </div>
      {eingabeFehler && nachweis.length > 0 && <p className="text-xs text-amber-700" data-testid="bk-zugang-hinweis">{eingabeFehler}</p>}
      <BKFehlerAnzeige fehler={aktion.fehler} kontext="zugang" />
    </DialogRahmen>
  )
}

interface UebernehmenProps { abrechnungId: string; zeilen: BKMieterabrechnung[]; onClose: () => void }

/**
 * Zugangsvorschlag übernehmen (nie automatisch). Der Vorschlag ist nur eine Vermutung aus dem Versandtag; den Zugang muss der Vermieter beweisen.
 * Alles oder nichts: Das Backend übernimmt entweder alle genannten Vorschläge oder keinen.
 */
export function BKZugangUebernehmenDialog({ abrechnungId, zeilen, onClose }: UebernehmenProps) {
  const qc = useQueryClient()
  const aktion = useBKAktion(abrechnungId, () => mietBkAbrechnungApi.zugangUebernehmen(abrechnungId, zeilen.map(z => z.id!)), {
    onErfolg: () => { invalidiereNachBuchung(qc); onClose() },
  })
  return (
    <DialogRahmen titel="Zugangsvorschlag übernehmen" onClose={onClose}
      footer={(
        <>
          <Button variant="secondary" onClick={onClose} disabled={aktion.laeuft}>Abbrechen</Button>
          <Button onClick={() => aktion.ausfuehren()} disabled={aktion.laeuft || zeilen.length === 0} data-testid="bk-zugang-uebernehmen-bestaetigen">
            {aktion.laeuft ? 'Übernehme…' : 'Vorschlag übernehmen'}
          </Button>
        </>
      )}>
      <p className="text-sm text-amber-900 bg-amber-50 border border-amber-300 rounded px-3 py-2" data-testid="bk-zugang-uebernehmen-hinweis">{HINWEIS_ZUGANG_BEWEIS}</p>
      <ul className="text-sm text-gray-800 space-y-1" data-testid="bk-zugang-uebernehmen-liste">
        {zeilen.map(z => (
          <li key={z.id}>
            {z.mieter_name} <span className="text-xs text-gray-500">{z.vertragsnummer}</span>: Zugang am {bkDatum(z.zugang_vorschlag?.zugang_am)}
            {z.zugang_vorschlag && <> ({ZUGANG_ART_LABEL[z.zugang_vorschlag.zugang_art]})</>}
          </li>
        ))}
      </ul>
      <BKFehlerAnzeige fehler={aktion.fehler} />
    </DialogRahmen>
  )
}
