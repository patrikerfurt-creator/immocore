import { useEffect, useState } from 'react'
import { rechnungenApi } from '../../api/rechnungen'
import type { FreigabeEingabe } from '../../api/rechnungen'
import type { Rechnung, RechnungList, VorsteuerKz } from '../../types'
import { DialogRahmen, FehlerText } from '../../components/DialogRahmen'
import { Button } from '../../components/ui/Button'
import {
  BuchungsvorschauBox, KleinbetragVorschlag, NettoUstBruttoAnzeige, VorsteuerRadio,
} from './VorsteuerBausteine'
import { formatCent, normalisiereBetrag, pruefeFreigabeEingaben, rechnungFehler, zuCent } from './vorsteuerHilfen'
import { formatEuro } from '../buchhaltung/ustVoranmeldungHilfen'

const inp = 'w-40 border rounded px-2 py-1 text-sm text-right'

/**
 * Freigabe-Dialog für Eingangsrechnungen in ZH/SEV-Objekten MIT Umsatzsteuer (Stufe 5b-3).
 * Pflichtwahl „voll / nicht abziehbar“ (ohne Vorbelegung), USt-Betrag laut Rechnung, Buchungsvorschau (nur Anzeige),
 * Vorprüfung (nur Bedienhilfe) und Anzeige der Backend-Warnungen. Verbindlich prüft und bucht das Backend.
 *
 * Split-Positionen werden schreibgeschützt angezeigt: Satz und USt je Position stammen aus der Erfassung (Stufe 1).
 */
export function VorsteuerFreigabeDialog({
  rechnung, basis, onClose, onFreigegeben,
}: {
  rechnung: RechnungList
  /** Unveränderte Teile der bisherigen Freigabe (Kontokorrektur, Lernen), werden mitgesendet. */
  basis: Pick<FreigabeEingabe, 'aufwandskonto_id' | 'lernen'>
  onClose: () => void
  onFreigegeben: () => void
}) {
  const [detail, setDetail] = useState<Rechnung | null>(null)
  const [ladeFehler, setLadeFehler] = useState<string | null>(null)
  const [kz, setKz] = useState<VorsteuerKz>('')
  const [ust, setUst] = useState('')
  const [busy, setBusy] = useState(false)
  const [fehler, setFehler] = useState<string | null>(null)
  const [warnungen, setWarnungen] = useState<string[] | null>(null)

  useEffect(() => {
    let abgebrochen = false
    rechnungenApi.get(rechnung.id)
      .then(d => {
        if (abgebrochen) return
        setDetail(d)
        setKz(d.vorsteuer_kz ?? '')          // nur eine bereits getroffene Entscheidung — nie geraten
        setUst(d.ust_betrag ?? '')
      })
      .catch(e => { if (!abgebrochen) setLadeFehler(rechnungFehler(e, 'Die Rechnung konnte nicht geladen werden.')) })
    return () => { abgebrochen = true }
  }, [rechnung.id])

  const splits = detail?.splits ?? []
  const istSplit = splits.length > 0
  const netto = detail?.betrag_netto ?? ''
  const brutto = detail?.betrag_brutto ?? rechnung.betrag_brutto ?? ''
  const satz = detail?.mwst_satz ?? ''

  const pruefEingabe = {
    kz, netto, brutto, ust, satz,
    splits: splits.map(s => ({ betrag: s.betrag, satz: s.ust_satz ?? '', ust: s.ust_betrag ?? '' })),
  }
  const einwaende = detail ? pruefeFreigabeEingaben(pruefEingabe) : []
  const fertig = warnungen !== null

  async function freigeben() {
    if (!detail) return
    setFehler(null)
    const probleme = pruefeFreigabeEingaben(pruefEingabe)
    if (probleme.length > 0) { setFehler(probleme.join('\n')); return }
    setBusy(true)
    try {
      const antwort = await rechnungenApi.freigeben(rechnung.id, {
        ...basis,
        vorsteuer_kz: kz,
        ...(kz === 'voll' ? { ust_betrag: normalisiereBetrag(ust) ?? ust } : {}),
      })
      const w = antwort?.warnungen ?? []
      if (w.length > 0) setWarnungen(w)
      else onFreigegeben()
    } catch (e) {
      setFehler(rechnungFehler(e, 'Freigabe fehlgeschlagen.'))
    } finally { setBusy(false) }
  }

  const titel = `Freigabe mit Vorsteuer — ${rechnung.kreditor_name || rechnung.lieferant_name || 'Rechnung'}${rechnung.rechnungsnummer ? ` ${rechnung.rechnungsnummer}` : ''}`

  if (fertig) {
    return (
      <DialogRahmen titel="Rechnung freigegeben" onClose={onFreigegeben} footer={<Button onClick={onFreigegeben}>Schließen</Button>}>
        <p className="text-sm text-green-800">Die Rechnung wurde freigegeben; die Buchungen sind festgeschrieben.</p>
        <div className="rounded border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-900 space-y-1" data-testid="vorsteuer-warnungen">
          <p className="font-semibold">Hinweise des Systems</p>
          {warnungen!.map(w => <p key={w} className="text-xs">{w}</p>)}
        </div>
      </DialogRahmen>
    )
  }

  return (
    <DialogRahmen
      titel={titel}
      onClose={onClose}
      breit
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={busy}>Abbrechen</Button>
          <Button onClick={freigeben} disabled={busy || !detail || einwaende.length > 0}
                  title={einwaende.length > 0 ? einwaende[0] : undefined}>
            {busy ? 'Gebe frei…' : 'Freigeben'}
          </Button>
        </>
      }
    >
      {ladeFehler && <FehlerText text={ladeFehler} />}
      {!detail && !ladeFehler && <p className="text-sm text-gray-500">Lade Rechnung…</p>}
      {detail && (
        <>
          <p className="text-sm text-gray-700">
            Objekt {rechnung.objekt_bezeichnung ?? '—'} (Zinshaus/SEV mit Umsatzsteuer) · Brutto{' '}
            <span className="font-semibold">{formatEuro(normalisiereBetrag(brutto))}</span>
            {detail.ist_gutschrift && <span className="ml-2 text-amber-700">Gutschrift</span>}
          </p>

          <VorsteuerRadio name={`vorsteuer-kz-${rechnung.id}`} wert={kz} onChange={setKz} />

          {kz === 'voll' && (
            <div className="space-y-2 border rounded px-3 py-2" data-testid="vorsteuer-betraege">
              <div className="flex items-center gap-3">
                <label htmlFor="vorsteuer-ust" className="text-xs text-gray-600 w-48">USt-Betrag (laut Rechnung)</label>
                <input
                  id="vorsteuer-ust" className={inp} inputMode="decimal" value={ust}
                  onChange={e => setUst(e.target.value)}
                />
                <span className="text-xs text-gray-500">
                  {istSplit ? 'Summe der Split-USt' : `Steuersatz ${satz ? `${satz} %` : '—'}`}
                </span>
              </div>
              {!istSplit && (
                <KleinbetragVorschlag
                  brutto={brutto} satz={satz} nettoLeer={zuCent(netto) == null} disabled={zuCent(netto) == null}
                  onUebernehmen={u => setUst(u)}
                />
              )}
              <NettoUstBruttoAnzeige netto={netto} ust={ust} brutto={brutto} />
              {zuCent(netto) == null && (
                <p className="text-xs text-orange-700">
                  Der Nettobetrag fehlt an der Rechnung — bitte in der Erfassung (Stufe 1) ergänzen.
                </p>
              )}
            </div>
          )}

          {kz === 'voll' && istSplit && (
            <table className="w-full text-xs border rounded" aria-label="Split-Positionen">
              <thead className="bg-gray-50 text-gray-600">
                <tr>
                  <th className="text-left px-2 py-1">Konto</th>
                  <th className="text-right px-2 py-1">Brutto</th>
                  <th className="text-right px-2 py-1">Satz</th>
                  <th className="text-right px-2 py-1">USt</th>
                </tr>
              </thead>
              <tbody>
                {splits.map((s, i) => (
                  <tr key={s.id} className="border-t" data-testid="vorsteuer-split">
                    <td className="px-2 py-1">{s.aufwandskonto_label ?? `Position ${i + 1}`}</td>
                    <td className="px-2 py-1 text-right tabular-nums">{formatCent(zuCent(s.betrag))}</td>
                    <td className="px-2 py-1 text-right">{s.ust_satz != null ? `${s.ust_satz} %` : <span className="text-red-600">fehlt</span>}</td>
                    <td className="px-2 py-1 text-right tabular-nums">
                      {s.ust_betrag != null ? formatCent(zuCent(s.ust_betrag)) : <span className="text-red-600">fehlt</span>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}

          {einwaende.length > 0 && (
            <ul className="list-disc ml-5 text-xs text-orange-700 space-y-0.5" data-testid="vorsteuer-vorpruefung">
              {einwaende.map(t => <li key={t}>{t}</li>)}
            </ul>
          )}

          {kz !== '' && einwaende.length === 0 && (
            <BuchungsvorschauBox
              eingabe={{
                kz, brutto, ust, istGutschrift: detail.ist_gutschrift,
                splits: istSplit ? splits.map(s => ({ satz: s.ust_satz ?? '', ust: s.ust_betrag ?? '' })) : undefined,
              }}
            />
          )}
        </>
      )}
      {fehler && <FehlerText text={fehler} />}
    </DialogRahmen>
  )
}
