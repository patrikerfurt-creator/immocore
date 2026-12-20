import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import { Button } from '../../../components/ui/Button'
import { DialogRahmen, FehlerText } from '../../../components/DialogRahmen'
import {
  mietBkAbrechnungApi, type BKAbrechnung, type BKAbrechnungDetail, type BKKostenposition, type BKKostenpositionEingabe, type BKMieterabrechnung, type BKQuelle,
} from '../../../api/mietBkAbrechnung'
import type { BKKostenart, BKSchluesselArt } from '../../../api/mietBkStammdaten'
import {
  MIN_BEGRUENDUNG, QUELLE_LABEL, STORNO_SPERRE_TEXT, stornoKettenText, SCHLUESSEL_ARTEN, SCHLUESSEL_LABEL, baueAltsystemVz, baueExterneVerteilung, baueKostenposition, betragFeld, bkEuro,
  bkFehler, bkFehlerText, externeVerteilungSumme, gespeicherteExterneVerteilung, istSteuerpflichtig, positionBruttoAnzeige,
  type ExterneVerteilungZeile, type PositionWerte,
} from './bkMieter'
import { BKFehlerAnzeige, bkInputCls, bkLabelCls, bkTh, bkThR } from './BKBausteine'
import { invalidiereNachBuchung } from './bkNachBuchung'
import { useBKAktion } from './useBKAktion'

interface BestaetigenProps {
  titel: string
  text: string
  /** Beschriftung des Bestätigen-Buttons. */
  aktion: string
  /** Führt die Aktion aus; ein Fehler (axios) bleibt mit dem Backend-Text im Dialog sichtbar. */
  onBestaetigen: () => Promise<unknown>
  onClose: () => void
  danger?: boolean
}

/** Generischer Bestätigungsdialog (z. B. Löschen einer Kostenzuordnung). Der Button ist gesperrt, solange die Aktion läuft. */
export function BKBestaetigenDialog({ titel, text, aktion, onBestaetigen, onClose, danger = true }: BestaetigenProps) {
  const [laeuft, setLaeuft] = useState(false)
  const [fehler, setFehler] = useState<string | null>(null)
  async function ausfuehren() {
    setLaeuft(true)
    setFehler(null)
    try {
      await onBestaetigen()
      onClose()
    } catch (e) {
      setFehler(bkFehlerText(bkFehler(e)))
    } finally {
      setLaeuft(false)
    }
  }
  return (
    <DialogRahmen titel={titel} onClose={onClose}
      footer={(
        <>
          <Button variant="secondary" onClick={onClose} disabled={laeuft}>Abbrechen</Button>
          <Button variant={danger ? 'danger' : 'primary'} onClick={ausfuehren} disabled={laeuft} data-testid="bk-bestaetigen">
            {laeuft ? 'Bitte warten…' : aktion}
          </Button>
        </>
      )}>
      <p className="text-sm text-gray-700 whitespace-pre-line">{text}</p>
      {fehler && <FehlerText text={fehler} />}
    </DialogRahmen>
  )
}

// ---------------------------------------------------------------------------
// Stufe 6e-2: Kostenposition, externe Verteilung, Altsystem-Vorauszahlung, Zurücksetzen
// ---------------------------------------------------------------------------

const QUELLEN_MANUELL: Array<Exclude<BKQuelle, 'buchungen'>> = ['manuell', 'extern_heizkosten', 'weg_abrechnung']

function FeldFehler({ text }: { text?: string }) {
  return text ? <p role="alert" className="text-xs text-red-600 mt-0.5">{text}</p> : null
}

function Zaehler({ text, mindestens = MIN_BEGRUENDUNG }: { text: string; mindestens?: number }) {
  const n = text.trim().length
  return <p className={`text-xs mt-0.5 ${n >= mindestens ? 'text-gray-500' : 'text-amber-700'}`} data-testid="bk-zaehler">{n} Zeichen (mind. {mindestens})</p>
}

interface PositionProps {
  abrechnungId: string
  kostenarten: BKKostenart[]
  onClose: () => void
  /** Nach dem Speichern (der Dialog schließt sich danach selbst). */
  onGespeichert?: () => void
}

/** Manuelle Kostenposition (Quelle manuell, Heizkosten Messdienst oder aus WEG-Abrechnung); Begründung ist Pflicht (mind. 10 Zeichen). */
export function BKKostenpositionDialog({ abrechnungId, kostenarten, onClose, onGespeichert }: PositionProps) {
  const [w, setW] = useState<PositionWerte>({
    kostenart: '', quelle: 'manuell', konto: '', bezeichnung: '', netto: '', ust: '', schluessel: 'flaeche', begruendung: '',
  })
  const [felder, setFelder] = useState<Record<string, string>>({})
  const aktion = useBKAktion(abrechnungId, (payload: BKKostenpositionEingabe) => mietBkAbrechnungApi.positionAnlegen(abrechnungId, payload), {
    onErfolg: () => { onGespeichert?.(); onClose() },
  })
  const set = <K extends keyof PositionWerte>(k: K, v: PositionWerte[K]) => setW(alt => ({ ...alt, [k]: v }))
  const aktive = kostenarten.filter(k => k.aktiv)
  const brutto = positionBruttoAnzeige(w.netto, w.ust)
  const begruendungOk = w.begruendung.trim().length >= MIN_BEGRUENDUNG

  function speichern() {
    const r = baueKostenposition(w)
    if ('fehler' in r) { setFelder(r.fehler); return }
    setFelder({})
    aktion.ausfuehren(r.payload)
  }

  return (
    <DialogRahmen titel="Manuelle Kostenposition" onClose={onClose}
      footer={(
        <>
          <Button variant="secondary" onClick={onClose} disabled={aktion.laeuft}>Abbrechen</Button>
          <Button onClick={speichern} disabled={aktion.laeuft || !begruendungOk} data-testid="bk-position-speichern"
            title={begruendungOk ? undefined : `Bitte eine Begründung mit mindestens ${MIN_BEGRUENDUNG} Zeichen angeben.`}>
            {aktion.laeuft ? 'Speichern…' : 'Speichern'}
          </Button>
        </>
      )}>
      <div>
        <label htmlFor="bk-pos-kostenart" className={bkLabelCls}>Kostenart</label>
        <select id="bk-pos-kostenart" className={bkInputCls} value={w.kostenart} onChange={e => set('kostenart', e.target.value)}>
          <option value="">— bitte wählen —</option>
          {aktive.map(k => <option key={k.id} value={k.id}>{k.bezeichnung}</option>)}
        </select>
        <FeldFehler text={felder.kostenart} />
      </div>
      <div className="grid grid-cols-2 gap-3">
        <div>
          <label htmlFor="bk-pos-quelle" className={bkLabelCls}>Quelle</label>
          <select id="bk-pos-quelle" className={bkInputCls} value={w.quelle}
            onChange={e => {
              const quelle = e.target.value as PositionWerte['quelle']
              setW(alt => ({
                ...alt, quelle,
                schluessel: quelle === 'extern_heizkosten' && alt.schluessel === 'flaeche' ? 'extern'
                  : quelle !== 'extern_heizkosten' && alt.schluessel === 'extern' ? 'flaeche' : alt.schluessel,
              }))
            }}>
            {QUELLEN_MANUELL.map(q => <option key={q} value={q}>{QUELLE_LABEL[q]}</option>)}
          </select>
        </div>
        <div>
          <label htmlFor="bk-pos-schluessel" className={bkLabelCls}>Schlüsselart</label>
          <select id="bk-pos-schluessel" className={bkInputCls} value={w.schluessel} onChange={e => set('schluessel', e.target.value as BKSchluesselArt)}>
            {SCHLUESSEL_ARTEN.map(a => <option key={a} value={a}>{SCHLUESSEL_LABEL[a]}</option>)}
          </select>
        </div>
      </div>
      <div className="grid grid-cols-2 gap-3">
        <div>
          <label htmlFor="bk-pos-konto" className={bkLabelCls}>Kostenkonto (optional, 50000 bis 55999)</label>
          <input id="bk-pos-konto" className={bkInputCls} inputMode="numeric" value={w.konto} onChange={e => set('konto', e.target.value)} />
          <FeldFehler text={felder.kontonummer} />
        </div>
        <div>
          <label htmlFor="bk-pos-bezeichnung" className={bkLabelCls}>Bezeichnung</label>
          <input id="bk-pos-bezeichnung" className={bkInputCls} value={w.bezeichnung} onChange={e => set('bezeichnung', e.target.value)} />
          <FeldFehler text={felder.bezeichnung} />
        </div>
      </div>
      <div className="grid grid-cols-3 gap-3">
        <div>
          <label htmlFor="bk-pos-netto" className={bkLabelCls}>Netto (€)</label>
          <input id="bk-pos-netto" className={bkInputCls} inputMode="decimal" value={w.netto} onChange={e => set('netto', e.target.value)} />
          <FeldFehler text={felder.betrag_netto} />
        </div>
        <div>
          <label htmlFor="bk-pos-ust" className={bkLabelCls}>USt laut Beleg (€)</label>
          <input id="bk-pos-ust" className={bkInputCls} inputMode="decimal" value={w.ust} onChange={e => set('ust', e.target.value)} />
          <FeldFehler text={felder.ust_beleg} />
        </div>
        <div>
          <span className={bkLabelCls}>Brutto</span>
          <p className="text-sm py-1.5" data-testid="bk-pos-brutto">{brutto !== null ? bkEuro(brutto) : '—'}</p>
        </div>
      </div>
      <div>
        <label htmlFor="bk-pos-begruendung" className={bkLabelCls}>Begründung (Pflicht)</label>
        <textarea id="bk-pos-begruendung" className={bkInputCls} rows={3} value={w.begruendung} onChange={e => set('begruendung', e.target.value)} />
        <Zaehler text={w.begruendung} />
        <FeldFehler text={felder.begruendung} />
      </div>
      <BKFehlerAnzeige fehler={aktion.fehler} />
    </DialogRahmen>
  )
}

export interface ExternerVertrag { mietvertrag: string; vertragsnummer: string; mieter_name: string; einheit_nr: string }

interface ExternProps {
  abrechnungId: string
  position: BKKostenposition
  vertraege: ExternerVertrag[]
  onClose: () => void
  onGespeichert?: () => void
}

/** Messdienst-Beträge je Vertrag (Schlüsselart Extern/Verbrauch); der Rest zum Positionsbetrag bleibt beim Vermieter. */
export function BKExterneVerteilungDialog({ abrechnungId, position, vertraege, onClose, onGespeichert }: ExternProps) {
  const gespeichert = gespeicherteExterneVerteilung(position)
  const [zeilen, setZeilen] = useState<ExterneVerteilungZeile[]>(() => vertraege.map(v => {
    const g = gespeichert?.jeVertrag[v.mietvertrag]
    return { mietvertrag: v.mietvertrag, netto: g ? betragFeld(g.betrag_netto) : '', brutto: g ? betragFeld(g.betrag_brutto) : '' }
  }))
  const [begruendung, setBegruendung] = useState(gespeichert?.begruendung ?? '')
  const [lokal, setLokal] = useState<string[]>([])
  const aktion = useBKAktion(
    abrechnungId,
    (d: { verteilung: Record<string, { betrag_netto: string; betrag_brutto: string }>; begruendung: string }) =>
      mietBkAbrechnungApi.externeVerteilung(abrechnungId, position.id, d),
    { onErfolg: () => { onGespeichert?.(); onClose() } },
  )
  const setZeile = (i: number, feld: 'netto' | 'brutto', wert: string) =>
    setZeilen(alt => alt.map((z, j) => (j === i ? { ...z, [feld]: wert } : z)))
  const summe = externeVerteilungSumme(zeilen, position.betrag_brutto)
  const begruendungOk = begruendung.trim().length >= MIN_BEGRUENDUNG

  function speichern() {
    const r = baueExterneVerteilung(zeilen, position.betrag_brutto)
    const fehler = [...r.fehler]
    if (fehler.length === 0 && Object.keys(r.verteilung).length === 0) {
      fehler.push('Bitte mindestens einen Betrag erfassen (oder „Verteilung entfernen“ wählen).')
    }
    setLokal(fehler)
    if (fehler.length > 0) return
    aktion.ausfuehren({ verteilung: r.verteilung, begruendung: begruendung.trim() })
  }

  const hinweis = baueExterneVerteilung(zeilen, position.betrag_brutto).hinweis

  return (
    <DialogRahmen titel={`Messdienst-Beträge erfassen: ${position.bezeichnung}`} onClose={onClose} breit
      footer={(
        <>
          {gespeichert && (
            <Button variant="danger" onClick={() => aktion.ausfuehren({ verteilung: {}, begruendung: '' })} disabled={aktion.laeuft}
              data-testid="bk-ev-entfernen">Verteilung entfernen</Button>
          )}
          <Button variant="secondary" onClick={onClose} disabled={aktion.laeuft}>Abbrechen</Button>
          <Button onClick={speichern} disabled={aktion.laeuft || !begruendungOk} data-testid="bk-ev-speichern">
            {aktion.laeuft ? 'Speichern…' : 'Speichern'}
          </Button>
        </>
      )}>
      <p className="text-sm text-gray-700">
        Betrag der Position: {bkEuro(position.betrag_netto)} netto, {bkEuro(position.betrag_brutto)} brutto. Verträge ohne Betrag erhalten 0 (Warnung).
      </p>
      {vertraege.length === 0 ? (
        <p className="text-sm text-gray-500" data-testid="bk-ev-leer">Keine abrechenbaren Verträge im Zeitraum.</p>
      ) : (
        <table className="w-full text-sm">
          <thead className="bg-gray-50"><tr>
            <th className={bkTh}>Einheit</th><th className={bkTh}>Mieter</th><th className={bkThR}>Netto (€)</th><th className={bkThR}>Brutto (€)</th>
          </tr></thead>
          <tbody className="divide-y">
            {vertraege.map((v, i) => (
              <tr key={v.mietvertrag} data-testid="bk-ev-zeile">
                <td className="px-3 py-1.5">{v.einheit_nr}</td>
                <td className="px-3 py-1.5">{v.mieter_name} <span className="text-xs text-gray-500">{v.vertragsnummer}</span></td>
                <td className="px-3 py-1.5">
                  <input className={`${bkInputCls} text-right`} inputMode="decimal" aria-label={`Netto ${v.vertragsnummer}`}
                    value={zeilen[i].netto} onChange={e => setZeile(i, 'netto', e.target.value)} />
                </td>
                <td className="px-3 py-1.5">
                  <input className={`${bkInputCls} text-right`} inputMode="decimal" aria-label={`Brutto ${v.vertragsnummer}`}
                    value={zeilen[i].brutto} onChange={e => setZeile(i, 'brutto', e.target.value)} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <p className={`text-sm ${summe.rest < 0 ? 'text-red-700' : 'text-gray-700'}`} data-testid="bk-ev-summe">
        Summe brutto {bkEuro(summe.summe)} von {bkEuro(position.betrag_brutto)}; Rest (Vermieteranteil) {bkEuro(summe.rest)}
      </p>
      {hinweis && <p className="text-sm text-amber-800" data-testid="bk-ev-hinweis">{hinweis}</p>}
      <div>
        <label htmlFor="bk-ev-begruendung" className={bkLabelCls}>Begründung (Pflicht)</label>
        <textarea id="bk-ev-begruendung" className={bkInputCls} rows={2} value={begruendung} onChange={e => setBegruendung(e.target.value)} />
        <Zaehler text={begruendung} />
      </div>
      {lokal.length > 0 && <ul role="alert" className="text-sm text-red-600 list-disc pl-5">{lokal.map((t, i) => <li key={i}>{t}</li>)}</ul>}
      <BKFehlerAnzeige fehler={aktion.fehler} />
    </DialogRahmen>
  )
}

interface AltsystemProps {
  abrechnungId: string
  mieter: BKMieterabrechnung
  onClose: () => void
  onGespeichert?: () => void
}

/** Vorauszahlungen aus dem Altsystem je Vertrag. Steuerfrei: keine USt (§ 14c UStG), das Feld ist gesperrt. */
export function BKAltsystemVzDialog({ abrechnungId, mieter, onClose, onGespeichert }: AltsystemProps) {
  const steuerpflichtig = istSteuerpflichtig(mieter)
  const [netto, setNetto] = useState(betragFeld(mieter.vz_altsystem_netto))
  const [ust, setUst] = useState(steuerpflichtig ? betragFeld(mieter.vz_altsystem_ust) : '')
  const [begruendung, setBegruendung] = useState(mieter.vz_altsystem_begruendung ?? '')
  const [lokal, setLokal] = useState<string | null>(null)
  const aktion = useBKAktion(
    abrechnungId,
    (d: { netto: string; ust: string; begruendung: string }) => mietBkAbrechnungApi.altsystemVorauszahlung(abrechnungId, { mietvertrag: mieter.mietvertrag, ...d }),
    { onErfolg: () => { onGespeichert?.(); onClose() } },
  )
  const vorhanden = Number(mieter.vz_altsystem_netto) !== 0 || Number(mieter.vz_altsystem_ust) !== 0
  const ergebnis = baueAltsystemVz({ netto, ust, begruendung, steuerpflichtig })
  const nullEintrag = !('fehler' in ergebnis) && Number(ergebnis.netto) === 0 && Number(ergebnis.ust) === 0
  const begruendungFehlt = !nullEintrag && begruendung.trim().length < MIN_BEGRUENDUNG

  function speichern() {
    if ('fehler' in ergebnis) { setLokal(ergebnis.fehler); return }
    setLokal(null)
    aktion.ausfuehren(ergebnis)
  }

  return (
    <DialogRahmen titel={`Vorauszahlung Altsystem: ${mieter.mieter_name} (${mieter.vertragsnummer})`} onClose={onClose}
      footer={(
        <>
          {vorhanden && (
            <Button variant="danger" onClick={() => aktion.ausfuehren({ netto: '0.00', ust: '0.00', begruendung: '' })} disabled={aktion.laeuft}
              data-testid="bk-altsystem-entfernen">Eintrag entfernen</Button>
          )}
          <Button variant="secondary" onClick={onClose} disabled={aktion.laeuft}>Abbrechen</Button>
          <Button onClick={speichern} disabled={aktion.laeuft || begruendungFehlt} data-testid="bk-altsystem-speichern">
            {aktion.laeuft ? 'Speichern…' : 'Speichern'}
          </Button>
        </>
      )}>
      <p className="text-sm text-gray-700">
        Vorauszahlungen, die vor der Umstellung im Altsystem geleistet wurden und hier nicht gebucht sind. Sie mindern die Nachzahlung.
      </p>
      <div className="grid grid-cols-2 gap-3">
        <div>
          <label htmlFor="bk-alt-netto" className={bkLabelCls}>{steuerpflichtig ? 'Netto (€)' : 'Betrag (€)'}</label>
          <input id="bk-alt-netto" className={bkInputCls} inputMode="decimal" value={netto} onChange={e => setNetto(e.target.value)} />
        </div>
        <div>
          <label htmlFor="bk-alt-ust" className={bkLabelCls}>USt (€)</label>
          <input id="bk-alt-ust" className={bkInputCls} inputMode="decimal" value={ust} onChange={e => setUst(e.target.value)}
            disabled={!steuerpflichtig} placeholder={steuerpflichtig ? '' : 'steuerfrei'} />
        </div>
      </div>
      {!steuerpflichtig && <p className="text-xs text-gray-600" data-testid="bk-altsystem-steuerfrei">Steuerfreier Vertrag: Es wird keine Umsatzsteuer ausgewiesen (§ 14c UStG).</p>}
      <div>
        <label htmlFor="bk-alt-begruendung" className={bkLabelCls}>Begründung{nullEintrag ? '' : ' (Pflicht)'}</label>
        <textarea id="bk-alt-begruendung" className={bkInputCls} rows={2} value={begruendung} onChange={e => setBegruendung(e.target.value)} />
        {!nullEintrag && <Zaehler text={begruendung} />}
      </div>
      {lokal && <FehlerText text={lokal} />}
      <BKFehlerAnzeige fehler={aktion.fehler} />
    </DialogRahmen>
  )
}

/** Zurücksetzen auf Entwurf: verwirft die berechneten Mieterabrechnungen (Kosten, Positionen und Altsystem-Vorauszahlungen bleiben). */
export function BKZuruecksetzenDialog({ abrechnungId, onClose, onZurueckgesetzt }: { abrechnungId: string; onClose: () => void; onZurueckgesetzt?: () => void }) {
  const aktion = useBKAktion(abrechnungId, () => mietBkAbrechnungApi.zuruecksetzen(abrechnungId))
  return (
    <BKBestaetigenDialog
      titel="Auf Entwurf zurücksetzen"
      text="Die Mieterabrechnungen werden verworfen; Kosten, Positionen und Altsystem-Vorauszahlungen bleiben. Danach sind die Vertragsdaten wieder änderbar."
      aktion="Zurücksetzen"
      danger={false}
      onBestaetigen={async () => { await aktion.ausfuehrenAsync(); onZurueckgesetzt?.() }}
      onClose={onClose}
    />
  )
}

// ---------------------------------------------------------------------------
// Stufe 6e-3: Korrekturversion und Storno
// ---------------------------------------------------------------------------

interface KorrekturProps {
  abrechnung: Pick<BKAbrechnung, 'id' | 'version'>
  onClose: () => void
  /** Die neue Version (Entwurf) wurde angelegt (201); die Seite navigiert dorthin. */
  onAngelegt: (neueId: string) => void
}

/** Korrekturversion anlegen: neuer Entwurf V{n+1}; es wird nichts gebucht. Die API nimmt keinen Grund an (N75), daher kein Grundfeld. */
export function BKKorrekturDialog({ abrechnung, onClose, onAngelegt }: KorrekturProps) {
  const qc = useQueryClient()
  const n = abrechnung.version
  const aktion = useBKAktion(abrechnung.id, () => mietBkAbrechnungApi.korrektur(abrechnung.id), {
    onErfolg: r => {
      const neu = r as BKAbrechnungDetail | undefined
      if (neu?.id) {
        qc.setQueryData(['miet-bk', 'detail', neu.id], neu)
        onAngelegt(neu.id)
      }
      onClose()
    },
  })
  return (
    <DialogRahmen titel="Korrekturversion anlegen" onClose={onClose}
      footer={(
        <>
          <Button variant="secondary" onClick={onClose} disabled={aktion.laeuft}>Abbrechen</Button>
          <Button onClick={() => aktion.ausfuehren()} disabled={aktion.laeuft} data-testid="bk-korrektur-anlegen">
            {aktion.laeuft ? 'Lege an…' : 'Korrekturversion anlegen'}
          </Button>
        </>
      )}>
      <p className="text-sm text-gray-700" data-testid="bk-korrektur-text">
        Es wird eine neue Version V{n + 1} als Entwurf angelegt (Kostenpositionen und Altsystem-Vorauszahlungen werden übernommen). Es wird nichts gebucht.
        Beim späteren Verbuchen wird nur die Differenz gebucht und V{n} ersetzt.
      </p>
      <BKFehlerAnzeige fehler={aktion.fehler} />
    </DialogRahmen>
  )
}

interface StornoProps {
  abrechnung: Pick<BKAbrechnung, 'id' | 'version' | 'ersetzt_durch'>
  onClose: () => void
  onStorniert?: () => void
}

/** Storno der GANZEN Versionskette. Pflichtgrund ab 10 Zeichen; bei Sperren (409 `storno_blockiert`) steht je Sperre ein verständlicher Text. */
export function BKStornoDialog({ abrechnung, onClose, onStorniert }: StornoProps) {
  const qc = useQueryClient()
  const [grund, setGrund] = useState('')
  const aktion = useBKAktion(abrechnung.id, (g: string) => mietBkAbrechnungApi.stornieren(abrechnung.id, g), {
    onErfolg: () => { invalidiereNachBuchung(qc); onStorniert?.(); onClose() },
  })
  const grundOk = grund.trim().length >= MIN_BEGRUENDUNG
  const f = aktion.fehler
  const nachfolgerId = f?.code === 'offener_nachfolger' ? abrechnung.ersetzt_durch : null
  return (
    <DialogRahmen titel="Abrechnung stornieren" onClose={onClose}
      footer={(
        <>
          <Button variant="secondary" onClick={onClose} disabled={aktion.laeuft}>Abbrechen</Button>
          <Button variant="danger" onClick={() => aktion.ausfuehren(grund.trim())} disabled={aktion.laeuft || !grundOk} data-testid="bk-storno-bestaetigen">
            {aktion.laeuft ? 'Storniere…' : 'Stornieren'}
          </Button>
        </>
      )}>
      <p className="text-sm text-gray-700" data-testid="bk-storno-text">{stornoKettenText(abrechnung.version)}</p>
      <div>
        <label htmlFor="bk-storno-grund" className={bkLabelCls}>Grund (Pflicht)</label>
        <textarea id="bk-storno-grund" className={bkInputCls} rows={3} value={grund} onChange={e => setGrund(e.target.value)} />
        <Zaehler text={grund} />
      </div>
      {f && (
        <div className="space-y-1" data-testid="bk-storno-fehler">
          <FehlerText text={bkFehlerText(f)} />
          {f.code === 'storno_blockiert' && f.hindernisse.length > 0 && (
            <ul className="list-disc pl-5 text-sm text-red-700 space-y-1" data-testid="bk-storno-sperren">
              {f.hindernisse.map((h, i) => (
                <li key={`${h.code}-${i}`} data-code={h.code}>
                  <span className="font-medium">{STORNO_SPERRE_TEXT[h.code] ?? 'Das Storno ist gesperrt.'}</span> {h.meldung}
                </li>
              ))}
            </ul>
          )}
          {nachfolgerId && (
            <Link className="text-sm text-primary-600 hover:underline" to={`/abrechnung-wp/bk-mieter/${nachfolgerId}`} onClick={onClose} data-testid="bk-storno-nachfolger">
              Zum offenen Korrekturentwurf
            </Link>
          )}
        </div>
      )}
    </DialogRahmen>
  )
}
