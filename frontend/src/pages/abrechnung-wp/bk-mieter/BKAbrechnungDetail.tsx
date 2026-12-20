import { useRef, useState } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { apiFehler } from '../../../api/fehler'
import { mietBkAbrechnungApi, type BKAbrechnungDetail as BKAbrechnungDaten, type BKStatus } from '../../../api/mietBkAbrechnung'
import { FehlerText } from '../../../components/DialogRahmen'
import {
  HINWEIS_ABLEITUNG_VERWORFEN, SCHRITTE, bkAktionen, bkDatum, kette, schrittStatus, startSchritt, stornoFreigabe, zeitraumText, type Schritt,
} from './bkMieter'
import {
  BKAktionsButton, BKFehlerAnzeige, BKFristAmpel, BKStatusBadge, invalidiereBK,
} from './BKBausteine'
import { BKAbstimmungBox } from './BKAbstimmungBox'
import { BKBestaetigenDialog, BKKorrekturDialog, BKStornoDialog, BKZuruecksetzenDialog } from './BKDialoge'
import { BKHinweisListe, type HinweisAktionEreignis } from './BKHinweisListe'
import { BKKettePanel } from './BKKettePanel'
import { BKSchrittleiste } from './BKSchrittleiste'
import { BKVertragDialogLader } from './BKVertragDialogLader'
import { useBKListe, useBKVerbuchungsvorschau } from './bkQueries'
import { useBKAktion } from './useBKAktion'
import { BKSchrittExtern } from './schritte/BKSchrittExtern'
import { BKSchrittKosten } from './schritte/BKSchrittKosten'
import { BKSchrittNutzer } from './schritte/BKSchrittNutzer'
import { BKSchrittPruefen } from './schritte/BKSchrittPruefen'
import { BKSchrittVerbuchen } from './schritte/BKSchrittVerbuchen'
import { BKSchrittVersand } from './schritte/BKSchrittVersand'
import { BKSchrittVorschau } from './schritte/BKSchrittVorschau'
import { BKSchrittZeitraum } from './schritte/BKSchrittZeitraum'

const LISTEN_PFAD = '/abrechnung-wp/bk-mieter'
const SCHRITT_IDS = SCHRITTE.map(s => s.id) as readonly string[]

/** Detailseite einer BK-Abrechnung (Mieter): Kopf, Hinweise, Schrittleiste und der gewählte Schritt (Schritte 1 bis 8, Korrektur und Storno ab Stufe 6e-3). */
export function BKAbrechnungDetail() {
  const { id = '' } = useParams<{ id: string }>()
  const detail = useQuery({ queryKey: ['miet-bk', 'detail', id], queryFn: () => mietBkAbrechnungApi.detail(id), enabled: !!id })
  if (detail.isLoading) return <p className="text-sm text-gray-500">Lade…</p>
  if (detail.isError || !detail.data) {
    return (
      <div className="space-y-2">
        <FehlerText text={apiFehler(detail.error, 'Die Abrechnung konnte nicht geladen werden.')} />
        <Link className="text-sm text-primary-600 hover:underline" to={LISTEN_PFAD}>Zur Liste der Abrechnungen</Link>
      </div>
    )
  }
  return <DetailInhalt key={id} abrechnung={detail.data} />
}

function DetailInhalt({ abrechnung: a }: { abrechnung: BKAbrechnungDaten }) {
  const navigate = useNavigate()
  const qc = useQueryClient()
  const [params, setParams] = useSearchParams()
  const startRef = useRef<Schritt | null>(null)
  if (startRef.current === null) startRef.current = startSchritt(a)
  const param = params.get('schritt')
  const aktiv: Schritt = (param && SCHRITT_IDS.includes(param) ? param : startRef.current) as Schritt
  const [verworfen, setVerworfen] = useState(false)
  const [loeschen, setLoeschen] = useState(false)
  const [zurueck, setZurueck] = useState(false)
  const [korrektur, setKorrektur] = useState(false)
  const [storno, setStorno] = useState(false)
  const [verbuchtMeldung, setVerbuchtMeldung] = useState(false)
  const [vertragId, setVertragId] = useState<string | null>(null)
  const [aktionFehlerText, setAktionFehlerText] = useState<string | null>(null)

  const liste = useBKListe(a.objekt)
  const versionen = kette(liste.data ?? [], a.id)
  const aktionen = bkAktionen(a)
  // Storno braucht den Schalterstand: bei einer verbuchten Abrechnung lädt die Seite die Verbuchungsvorschau (nur lesend).
  const verbucht = a.status === 'verbucht' || a.status === 'versendet'
  const schalterQ = useBKVerbuchungsvorschau(a.id, undefined, verbucht)
  const stornoF = !verbucht
    ? aktionen.stornieren
    : schalterQ.isError && !schalterQ.data
      ? { erlaubt: false, grund: 'Der Schalterstand konnte nicht geladen werden.' }
      : stornoFreigabe(a, schalterQ.data?.schalter)
  const status = schrittStatus(a)
  const ermitteln = useBKAktion(a.id, () => mietBkAbrechnungApi.ermittleKosten(a.id), { onErfolg: () => aenderung(a.status) })
  const berechnen = useBKAktion(a.id, () => mietBkAbrechnungApi.berechne(a.id))

  function waehle(s: Schritt) {
    const neu = new URLSearchParams(params)
    neu.set('schritt', s)
    setParams(neu, { replace: true })
  }
  /** N74: Hat die Änderung berechnete Mieterabrechnungen verworfen, steht der feste Hinweis bis zur nächsten Berechnung. */
  function aenderung(statusVorher: BKStatus) {
    if (statusVorher === 'berechnet' || statusVorher === 'geprueft') setVerworfen(true)
  }
  function hinweisAktion(e: HinweisAktionEreignis) {
    setAktionFehlerText(null)
    if (e.aktion === 'vertrag' && e.hinweis.mietvertrag_id) setVertragId(e.hinweis.mietvertrag_id)
    else if (e.aktion === 'extern') waehle('extern')
    else if (e.aktion === 'kosten_ermitteln' || e.aktion === 'neu_berechnen') {
      const frei = e.aktion === 'kosten_ermitteln' ? aktionen.kostenBearbeiten : aktionen.berechnen
      if (!frei.erlaubt) { setAktionFehlerText(frei.grund ?? 'Die Aktion ist nicht möglich.'); return }
      if (e.aktion === 'kosten_ermitteln') ermitteln.ausfuehren()
      else berechnen.ausfuehren()
    }
  }

  const nachfolgerVersion = a.ersetzt_durch ? (versionen.find(v => v.id === a.ersetzt_durch)?.version ?? a.version + 1) : null
  const vorgaengerVersion = a.ersetzt ? (versionen.find(v => v.id === a.ersetzt)?.version ?? a.version - 1) : null

  return (
    <div className="space-y-4" data-testid="bk-detail">
      <div className="space-y-2">
        <Link className="text-sm text-primary-600 hover:underline" to={LISTEN_PFAD}>Alle Abrechnungen</Link>
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-xl font-semibold text-gray-800">
            Betriebskostenabrechnung {a.objekt_bezeichnung}, {zeitraumText(a.zeitraum_von, a.zeitraum_bis)}
          </h1>
          <span className="text-sm font-medium text-gray-700" data-testid="bk-version">V{a.version}</span>
          <BKStatusBadge status={a.status} />
          <BKFristAmpel abrechnung={a} />
        </div>
        {(a.abrechnungsdatum || a.verbucht_am) && (
          <p className="text-sm text-gray-600" data-testid="bk-kopf-daten">
            {a.abrechnungsdatum && <>Abrechnungsdatum {bkDatum(a.abrechnungsdatum)}. </>}
            {a.verbucht_am && <>Verbucht am {bkDatum(a.verbucht_am)}.</>}
          </p>
        )}
        {a.status === 'storniert' && (
          <div className="rounded border border-red-300 bg-red-50 px-3 py-2 text-sm text-red-800" data-testid="bk-storniert-kasten">
            Storniert am {bkDatum(a.storniert_am)}. Grund: {a.storno_grund || '—'}
          </div>
        )}
        {a.status === 'ersetzt' && a.ersetzt_durch && (
          <p className="text-sm text-gray-700" data-testid="bk-ersetzt-hinweis">
            Ersetzt durch <Link className="text-primary-600 hover:underline" to={`${LISTEN_PFAD}/${a.ersetzt_durch}`}>V{nachfolgerVersion}</Link>.
          </p>
        )}
        {a.version > 1 && a.ersetzt && (
          <p className="text-sm text-gray-700" data-testid="bk-korrektur-hinweis">
            <Link className="text-primary-600 hover:underline" to={`${LISTEN_PFAD}/${a.ersetzt}`}>Korrektur zu V{vorgaengerVersion}</Link>
          </p>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-4" data-testid="bk-kopfaktionen">
        <BKAktionsButton freigabe={aktionen.loeschen} variant="danger" testid="bk-loeschen" onClick={() => setLoeschen(true)}>Löschen</BKAktionsButton>
        <BKAktionsButton freigabe={aktionen.zuruecksetzen} testid="bk-zuruecksetzen" onClick={() => setZurueck(true)}>Auf Entwurf zurücksetzen</BKAktionsButton>
        <BKAktionsButton freigabe={aktionen.korrektur} testid="bk-korrektur" onClick={() => setKorrektur(true)}>Korrekturversion anlegen</BKAktionsButton>
        <BKAktionsButton freigabe={stornoF} variant="danger" testid="bk-stornieren" onClick={() => setStorno(true)}>Stornieren</BKAktionsButton>
      </div>
      {aktionFehlerText && <FehlerText text={aktionFehlerText} />}
      <BKFehlerAnzeige fehler={ermitteln.fehler} />
      <BKFehlerAnzeige fehler={berechnen.fehler} />

      {verworfen && a.status === 'entwurf' && (
        <div className="rounded border border-blue-200 bg-blue-50 px-3 py-2 text-sm text-blue-900 flex items-start justify-between gap-3" data-testid="bk-ableitung-verworfen">
          <span>{HINWEIS_ABLEITUNG_VERWORFEN}</span>
          <button type="button" className="text-xs text-blue-800 hover:underline" onClick={() => setVerworfen(false)}>Schließen</button>
        </div>
      )}

      {verbuchtMeldung && (
        <div className="rounded border border-green-300 bg-green-50 px-3 py-2 text-sm text-green-900 flex items-start justify-between gap-3" data-testid="bk-verbucht-meldung">
          <span>Verbucht.</span>
          <button type="button" className="text-xs text-green-800 hover:underline" onClick={() => setVerbuchtMeldung(false)}>Schließen</button>
        </div>
      )}

      <BKHinweisListe hinweise={a.hindernisse} objektId={a.objekt} abrechnungId={a.id} eingeklapptStart onAktion={hinweisAktion} />

      <BKSchrittleiste aktiv={aktiv} onWaehle={waehle} status={status} />

      <SchrittInhalt aktiv={aktiv} abrechnung={a} onWaehle={waehle} onAenderung={aenderung} onVertrag={setVertragId} onVerbucht={() => setVerbuchtMeldung(true)} />

      <BKKettePanel kette={versionen} aktuelleId={a.id} />
      <BKAbstimmungBox eintraege={a.abstimmung} />

      {loeschen && (
        <BKBestaetigenDialog
          titel="Abrechnung löschen"
          text={`Der Entwurf V${a.version} (${zeitraumText(a.zeitraum_von, a.zeitraum_bis)}) wird gelöscht, mit allen Kostenpositionen.`}
          aktion="Löschen"
          onBestaetigen={async () => {
            await mietBkAbrechnungApi.loeschen(a.id)
            invalidiereBK(qc)
            qc.removeQueries({ queryKey: ['miet-bk', 'detail', a.id] })
            navigate(LISTEN_PFAD, { replace: true })
          }}
          onClose={() => setLoeschen(false)}
        />
      )}
      {zurueck && <BKZuruecksetzenDialog abrechnungId={a.id} onClose={() => setZurueck(false)} onZurueckgesetzt={() => { setVerworfen(false); waehle('vorschau') }} />}
      {korrektur && <BKKorrekturDialog abrechnung={a} onClose={() => setKorrektur(false)} onAngelegt={neueId => navigate(`${LISTEN_PFAD}/${neueId}`)} />}
      {storno && <BKStornoDialog abrechnung={a} onClose={() => setStorno(false)} />}
      {vertragId && (
        <BKVertragDialogLader mietvertragId={vertragId} objektId={a.objekt} onClose={() => { setVertragId(null); invalidiereBK(qc) }} />
      )}
    </div>
  )
}

function SchrittInhalt({ aktiv, abrechnung, onWaehle, onAenderung, onVertrag, onVerbucht }: {
  aktiv: Schritt; abrechnung: BKAbrechnungDaten; onWaehle: (s: Schritt) => void; onAenderung: (s: BKStatus) => void; onVertrag: (id: string) => void
  onVerbucht: () => void
}) {
  const props = { abrechnung, objektId: abrechnung.objekt, onWaehle, onAenderung, onVertrag }
  switch (aktiv) {
    case 'zeitraum': return <BKSchrittZeitraum {...props} />
    case 'kosten': return <BKSchrittKosten {...props} />
    case 'extern': return <BKSchrittExtern {...props} />
    case 'nutzer': return <BKSchrittNutzer {...props} />
    case 'vorschau': return <BKSchrittVorschau {...props} />
    case 'pruefen': return <BKSchrittPruefen {...props} />
    case 'verbuchen': return <BKSchrittVerbuchen {...props} onVerbucht={onVerbucht} />
    case 'versand': return <BKSchrittVersand {...props} />
  }
}
