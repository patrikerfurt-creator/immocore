import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import { mietBkAbrechnungApi, type BKMieterabrechnung, type BKPdfDownload, type BKVersandSchalter } from '../../../../api/mietBkAbrechnung'
import { useIstSuperuser } from '../../../../api/me'
import { Button } from '../../../../components/ui/Button'
import {
  BUCHUNGSSTATUS_LABEL, HINWEIS_NACH_VERBUCHEN, HINWEIS_PDF_ENTWURF, HINWEIS_VERSAND_GESPERRT_TITEL, KANAL_LABEL, SCHREIBEN_STATUS_LABEL, VERSANDWEG_LABEL,
  VERSAND_ZUSTAND_LABEL, ZUGANG_ART_LABEL, bkDatum, bkFehler, ergebnisText, idsBereit, idsVersendbar, istVersandfaehig, ohneVertragPraefix, pdfErzeugenFreigabe,
  rechnungsnummerAnzeige, versandFreigabe, versandHinweisLabel, versandManuellFreigabe, versandZeilen, zugangFreigabe, type BKFehler, type VersandZeile,
} from '../bkMieter'
import { BKAktionsButton, BKFehlerAnzeige, BKFristAmpelBackend, bkTh } from '../BKBausteine'
import { speicherePdf } from '../bkDownload'
import { invalidiereNachBuchung } from '../bkNachBuchung'
import { useBKVersandvorschau } from '../bkQueries'
import { BKVersandManuellDialog, BKZugangDialog, BKZugangUebernehmenDialog } from '../BKVersandDialoge'
import { useBKAktion } from '../useBKAktion'
import type { SchrittProps } from './BKSchrittTypen'

/** Grauer Kasten, solange PDF-Erzeugung und Versand gesperrt sind. Entscheidend ist allein der Schalterstand des Backends; das UI baut keine Umgehung. */
function BKVersandSperreBanner({ schalter }: { schalter: BKVersandSchalter }) {
  if (schalter.frei) return null
  return (
    <div className="rounded border border-gray-300 bg-gray-100 px-3 py-2 text-sm text-gray-700 space-y-0.5" data-testid="bk-versand-gesperrt">
      <p className="font-medium">{HINWEIS_VERSAND_GESPERRT_TITEL}</p>
      {schalter.grund && <p>{schalter.grund}</p>}
      {!schalter.folgestellen_fertig && <p className="text-xs">Technische Sperre bis zur ausdrücklichen Freigabe (Steuerberater/Anwalt, Test vor Prod).</p>}
    </div>
  )
}

type DownloadId = 'sammel' | 'belegliste' | string

/** Schritt 8: Ausgabe und Versand der BK-Abrechnung (Stufen 6d-1 bis 6d-3): PDFs, Versandvorschau, Versand, Zugang und Frist je Mieter. */
export function BKSchrittVersand({ abrechnung: a, objektId }: SchrittProps) {
  const qc = useQueryClient()
  const istSuperuser = useIstSuperuser()
  const [brief, setBrief] = useState(false)
  const kanal = brief ? 'brief' : undefined
  const vq = useBKVersandvorschau(a.id, kanal, true)
  const vv = vq.data
  const [lade, setLade] = useState<DownloadId | null>(null)
  const [downloadFehler, setDownloadFehler] = useState<BKFehler | null>(null)
  const [letzterDownload, setLetzterDownload] = useState<{ name: string; art: BKPdfDownload['art'] } | null>(null)
  const [manuell, setManuell] = useState<BKMieterabrechnung | null>(null)
  const [zugang, setZugang] = useState<BKMieterabrechnung | null>(null)
  const [uebernehmen, setUebernehmen] = useState<BKMieterabrechnung[] | null>(null)
  const [meldung, setMeldung] = useState<string | null>(null)

  const fest = istVersandfaehig(a.status)
  const schalter = vv?.schalter
  const zeilen = versandZeilen(a, vv)
  const stand = vv?.versandstand ?? a.versandstand

  const pdfFreigabe = pdfErzeugenFreigabe(a, schalter)
  const vorbereitenFreigabe = versandFreigabe(vv, 'vorbereiten')
  const versendenFreigabe = versandFreigabe(vv, 'versenden')

  const nachAktion = (text: string) => () => { setMeldung(text); invalidiereNachBuchung(qc) }
  const erzeugen = useBKAktion(a.id, () => mietBkAbrechnungApi.pdfErzeugen(a.id), { onErfolg: nachAktion('Die finalen PDFs sind im DMS abgelegt.') })
  const vorbereiten = useBKAktion(a.id, () => mietBkAbrechnungApi.versandVorbereiten(a.id, { mieterabrechnung_ids: idsBereit(vv), ...(brief ? { kanal: 'brief' as const } : {}) }), {
    onErfolg: nachAktion('Die Anschreiben sind vorbereitet (Status „zur Prüfung“).'),
  })
  const versenden = useBKAktion(a.id, () => mietBkAbrechnungApi.versenden(a.id, { mieterabrechnung_ids: idsVersendbar(vv), ...(brief ? { kanal: 'brief' as const } : {}) }), {
    onErfolg: nachAktion('Der Versand wurde angestoßen; der Stand wird nach dem Versand aktualisiert.'),
  })

  async function herunterladen(id: DownloadId, holen: () => Promise<BKPdfDownload>, fallback: string) {
    setLade(id)
    setDownloadFehler(null)
    try {
      const d = await holen()
      setLetzterDownload({ name: speicherePdf(d, fallback), art: d.art })
    } catch (e) {
      setDownloadFehler(bkFehler(e))
    } finally {
      setLade(null)
    }
  }

  const vorschlagZeilen = a.mieterabrechnungen.filter(m => m.zugang_vorschlag?.uebernehmbar)
  const luecke = erzeugen.fehler?.hindernisse.some(h => h.code === 'vermieter_steuerangaben_fehlen')
  const mitSteuer = a.mieterabrechnungen.some(m => m.umsatzsteuer_option)

  return (
    <section className="bg-white border rounded-lg p-4 space-y-4" data-testid="bk-schritt-versand">
      <h2 className="text-sm font-semibold text-gray-800">Ausgabe und Versand</h2>
      {!fest && <p className="text-sm text-gray-700 bg-gray-50 border rounded px-3 py-2" data-testid="bk-versand-hinweis">{HINWEIS_NACH_VERBUCHEN}</p>}
      {schalter && <BKVersandSperreBanner schalter={schalter} />}
      {vq.isError && !vv && <BKFehlerAnzeige fehler={{ text: 'Die Versandvorschau konnte nicht geladen werden.', hindernisse: [] }} />}

      <div className="space-y-2" data-testid="bk-pdf-bereich">
        <h3 className="text-xs font-semibold text-gray-600 uppercase tracking-wide">PDF</h3>
        <p className="text-xs text-amber-900" data-testid="bk-pdf-entwurf-hinweis">{HINWEIS_PDF_ENTWURF}</p>
        <div className="flex flex-wrap items-center gap-2">
          <Button type="button" size="sm" variant="secondary" disabled={lade !== null || a.mieterabrechnungen.length === 0}
            onClick={() => herunterladen('sammel', () => mietBkAbrechnungApi.sammelPdf(a.id), `BK_Sammel_V${a.version}.pdf`)} data-testid="bk-pdf-sammel">
            {lade === 'sammel' ? 'Lade…' : 'Sammel-PDF (alle Mieter)'}
          </Button>
          <Button type="button" size="sm" variant="secondary" disabled={lade !== null}
            onClick={() => herunterladen('belegliste', () => mietBkAbrechnungApi.belegliste(a.id), `BK_Belegliste_V${a.version}.pdf`)} data-testid="bk-pdf-belegliste">
            {lade === 'belegliste' ? 'Lade…' : 'Belegliste'}
          </Button>
          <BKAktionsButton freigabe={pdfFreigabe} variant="primary" laeuft={erzeugen.laeuft} testid="bk-pdf-erzeugen" onClick={() => erzeugen.ausfuehren()}>
            {erzeugen.laeuft ? 'Erzeuge…' : 'Finale PDFs erzeugen'}
          </BKAktionsButton>
        </div>
        {letzterDownload && (
          <p className="text-xs text-gray-600" data-testid="bk-pdf-ergebnis" data-art={letzterDownload.art ?? ''}>
            {letzterDownload.name}: {letzterDownload.art === 'final' ? 'finales PDF' : letzterDownload.art === 'belegliste' ? 'Belegliste' : 'ENTWURF (Wasserzeichen)'}
          </p>
        )}
        <BKFehlerAnzeige fehler={downloadFehler} />
        <BKFehlerAnzeige fehler={erzeugen.fehler} />
        {luecke && (
          <Link className="text-xs text-primary-600 hover:underline" to={`/objekte/${objektId}`} data-testid="bk-pdf-objekt-link">Vermieterangaben am Objekt pflegen</Link>
        )}
        {mitSteuer && <p className="text-xs text-gray-500">Steuerpflichtige Mieterabrechnungen brauchen die Vermieterangaben (Name, Anschrift, Steuernummer oder USt-IdNr.) am Objekt.</p>}
      </div>

      {stand && (
        <p className="text-sm text-gray-700" data-testid="bk-versandstand">
          Finale PDFs {stand.mit_pdf} von {stand.gesamt}, versendet {stand.versendet} von {stand.gesamt}, Zugang erfasst {stand.zugegangen} von {stand.gesamt}.
        </p>
      )}

      {a.mieterabrechnungen.length === 0 ? (
        <p className="text-sm text-gray-500">Noch keine Mieterabrechnungen.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm" data-testid="bk-versand-tabelle">
            <thead className="bg-gray-50"><tr>
              <th className={bkTh}>Mieter</th><th className={bkTh}>Empfänger / Kanal</th><th className={bkTh}>Buchung</th><th className={bkTh}>PDF</th>
              <th className={bkTh}>Schreiben</th><th className={bkTh}>Versand</th><th className={bkTh}>Zugang</th><th className={bkTh}>Frist</th>
              <th className={bkTh}>Hinweise</th><th />
            </tr></thead>
            <tbody className="divide-y">
              {zeilen.map(z => (
                <VersandZeileAnsicht key={z.m.id ?? z.m.mietvertrag} z={z} kopfStatus={a.status} istSuperuser={istSuperuser}
                  onManuell={() => setManuell(z.m)} onZugang={() => setZugang(z.m)} onUebernehmen={() => setUebernehmen([z.m])}
                  laeuft={lade} onPdf={() => herunterladen(z.m.id ?? z.m.mietvertrag, () => mietBkAbrechnungApi.mieterabrechnungPdf(z.m.id!), `BK_${z.m.vertragsnummer}.pdf`)} />
              ))}
            </tbody>
          </table>
        </div>
      )}

      <div className="space-y-2" data-testid="bk-versand-aktionen">
        <h3 className="text-xs font-semibold text-gray-600 uppercase tracking-wide">Versand</h3>
        <label className="flex items-center gap-2 text-sm text-gray-700">
          <input type="checkbox" checked={brief} onChange={e => setBrief(e.target.checked)} data-testid="bk-versand-brief" />
          Als Brief versenden (statt E-Mail erzwingen)
        </label>
        <div className="flex flex-wrap items-center gap-3">
          <BKAktionsButton freigabe={vorbereitenFreigabe} laeuft={vorbereiten.laeuft} testid="bk-versand-vorbereiten" onClick={() => vorbereiten.ausfuehren()}>
            Versand vorbereiten
          </BKAktionsButton>
          <BKAktionsButton freigabe={versendenFreigabe} variant="primary" laeuft={versenden.laeuft} testid="bk-versenden" onClick={() => versenden.ausfuehren()}>
            Versenden
          </BKAktionsButton>
          <Button type="button" size="sm" variant="secondary" onClick={() => vq.refetch()} disabled={vq.isFetching} data-testid="bk-versand-aktualisieren">Aktualisieren</Button>
        </div>
        <p className="text-xs text-gray-500">„Versand vorbereiten“ legt je Mieter das Anschreiben an (Status „zur Prüfung“). Erst „Versenden“ gibt es frei und stößt den Versand an.</p>
        {vorschlagZeilen.length > 0 && (
          <div className="flex flex-wrap items-center gap-3" data-testid="bk-zugang-vorschlaege">
            <Button type="button" size="sm" variant="secondary" onClick={() => setUebernehmen(vorschlagZeilen)} data-testid="bk-zugang-uebernehmen-alle">
              Zugangsvorschläge übernehmen ({vorschlagZeilen.length})
            </Button>
            <span className="text-xs text-gray-500">Nur eine Vermutung; den Zugang muss der Vermieter beweisen.</span>
          </div>
        )}
        {meldung && <p className="text-sm text-green-800" data-testid="bk-versand-meldung">{meldung}</p>}
        <BKFehlerAnzeige fehler={vorbereiten.fehler} />
        <BKFehlerAnzeige fehler={versenden.fehler} />
      </div>

      {manuell && <BKVersandManuellDialog abrechnungId={a.id} mieter={manuell} onClose={() => setManuell(null)} />}
      {zugang && <BKZugangDialog abrechnungId={a.id} mieter={zugang} onClose={() => setZugang(null)} />}
      {uebernehmen && <BKZugangUebernehmenDialog abrechnungId={a.id} zeilen={uebernehmen} onClose={() => setUebernehmen(null)} />}
    </section>
  )
}

function VersandZeileAnsicht({ z, kopfStatus, istSuperuser, onManuell, onZugang, onUebernehmen, onPdf, laeuft }: {
  z: VersandZeile; kopfStatus: SchrittProps['abrechnung']['status']; istSuperuser: boolean
  onManuell: () => void; onZugang: () => void; onUebernehmen: () => void; onPdf: () => void; laeuft: DownloadId | null
}) {
  const { m, v } = z
  const manuellF = versandManuellFreigabe(m, kopfStatus)
  const zugangF = zugangFreigabe(m, kopfStatus, istSuperuser)
  const ampel = v?.fristampel ?? m.fristampel
  const rn = rechnungsnummerAnzeige(m)
  const schreiben = v?.schreiben ?? m.schreiben
  const hinweise = [...(v?.hindernisse ?? []), ...(v?.warnungen ?? [])]
  const vorschlag = m.zugang_vorschlag
  const versandweg = m.versandweg || v?.versandweg || ''
  return (
    <tr className="align-top" data-testid="bk-versand-zeile" data-zustand={v?.zustand ?? ''}>
      <td className="px-3 py-2">
        <div>{m.mieter_name}</div>
        <div className="text-xs text-gray-500">{m.vertragsnummer}, Einheit {m.einheit_nr}</div>
        <div className="text-xs text-gray-600" data-testid="bk-versand-ergebnis">{ergebnisText(m)}</div>
      </td>
      <td className="px-3 py-2" data-testid="bk-versand-empfaenger">
        {v ? (
          <>
            <div>{v.empfaenger_name}</div>
            <div className="text-xs text-gray-600" data-testid="bk-versand-kanal">{v.kanal ? (KANAL_LABEL[v.kanal] ?? v.kanal) : '—'}</div>
            {v.kanal_hinweis && <div className="text-xs text-amber-800">{v.kanal_hinweis}</div>}
            {v.zustand && <div className="text-xs text-gray-500" data-testid="bk-versand-zustand">{VERSAND_ZUSTAND_LABEL[v.zustand]}</div>}
          </>
        ) : '—'}
      </td>
      <td className="px-3 py-2 text-xs">
        <div data-testid="bk-versand-status">{m.buchungsstatus ? BUCHUNGSSTATUS_LABEL[m.buchungsstatus] : '—'}</div>
        {m.sollstellung && <div data-testid="bk-versand-opos">{m.sollstellung.opos_nr}, fällig {bkDatum(m.sollstellung.faellig_am)}</div>}
        {m.gutschrift && <div data-testid="bk-versand-gutschrift">Gutschrift</div>}
      </td>
      <td className="px-3 py-2 text-xs">
        <div data-testid="bk-versand-pdf">{m.dokument ? 'final im DMS' : 'Entwurf'}</div>
        {rn && <div className="text-gray-600" data-testid="bk-versand-rechnungsnummer">{rn}</div>}
        <button type="button" className="text-primary-600 hover:underline disabled:opacity-50" onClick={onPdf} disabled={laeuft !== null || !m.id} data-testid="bk-versand-pdf-laden">
          {laeuft === m.id ? 'Lade…' : m.dokument ? 'PDF laden' : 'Entwurf laden'}
        </button>
      </td>
      <td className="px-3 py-2 text-xs" data-testid="bk-versand-schreiben">
        {schreiben ? <>{schreiben.nummer}<div className="text-gray-600">{SCHREIBEN_STATUS_LABEL[schreiben.status] ?? schreiben.status}</div></> : '—'}
      </td>
      <td className="px-3 py-2 text-xs whitespace-nowrap" data-testid="bk-versand-versendet">
        {m.versendet_am ? <>{bkDatum(m.versendet_am)}<div className="text-gray-600">{versandweg ? VERSANDWEG_LABEL[versandweg] : ''}</div></> : '—'}
      </td>
      <td className="px-3 py-2 text-xs" data-testid="bk-versand-zugang">
        {m.zugang_am ? <>{bkDatum(m.zugang_am)}<div className="text-gray-600">{m.zugang_art ? ZUGANG_ART_LABEL[m.zugang_art] : ''}</div></> : '—'}
        {vorschlag && (
          <div className="mt-1 text-amber-800" data-testid="bk-zugang-vorschlag">
            Vorschlag: {bkDatum(vorschlag.zugang_am)} ({ZUGANG_ART_LABEL[vorschlag.zugang_art]})
            {!vorschlag.uebernehmbar && <> – liegt noch in der Zukunft</>}
          </div>
        )}
      </td>
      <td className="px-3 py-2">{ampel ? <BKFristAmpelBackend ampel={ampel} testid="bk-versand-frist" mitText /> : '—'}</td>
      <td className="px-3 py-2 text-xs">
        {hinweise.length === 0 ? '—' : (
          <ul className="space-y-1" data-testid="bk-versand-hinweise">
            {hinweise.map((h, i) => (
              <li key={`${h.code}-${i}`} data-code={h.code} className={h.schwere === 'hindernis' ? 'text-red-700' : 'text-amber-800'}>
                <span className="font-medium">{versandHinweisLabel(h.code)}</span>: {ohneVertragPraefix(h.meldung)}
              </li>
            ))}
          </ul>
        )}
      </td>
      <td className="px-3 py-2 whitespace-nowrap space-y-1 text-right">
        <div>
          <Button type="button" size="sm" variant="secondary" disabled={!manuellF.erlaubt} title={manuellF.grund} onClick={onManuell} data-testid="bk-versand-manuell">Versand manuell</Button>
        </div>
        <div>
          <Button type="button" size="sm" variant="secondary" disabled={!zugangF.erlaubt} title={zugangF.grund} onClick={onZugang} data-testid="bk-zugang-erfassen">
            {zugangF.aendern ? 'Zugang ändern' : 'Zugang erfassen'}
          </Button>
        </div>
        {vorschlag && (
          <div>
            <Button type="button" size="sm" variant="secondary" disabled={!vorschlag.uebernehmbar} onClick={onUebernehmen}
              title={vorschlag.uebernehmbar ? undefined : 'Der vermutete Zugang liegt noch in der Zukunft.'} data-testid="bk-zugang-uebernehmen">
              Vorschlag übernehmen
            </Button>
          </div>
        )}
      </td>
    </tr>
  )
}
