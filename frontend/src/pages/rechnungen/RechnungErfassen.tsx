import { useEffect, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { rechnungenApi } from '../../api/rechnungen'
import { objekteApi } from '../../api/objekte'
import { buchhaltungApi } from '../../api/buchhaltung'
import { wkzApi } from '../../api/wkz'
import { vorgaengeApi } from '../../api/vorgaenge'
import type { AmpelErgebnis, Einheit, Kreditor, Konto, ObjektList, Rechnung, VorgangTyp, VorsteuerKz } from '../../types'
import { Ampelpunkt } from './Ampel'
import { KleinbetragVorschlag, NettoUstBruttoAnzeige, VorsteuerRadio } from './VorsteuerBausteine'
import {
  ANTEILIG_NACHBUCHUNG_HINWEIS, anteiligHinweisText, formatCent, formatQuote, hatVorsteuerabzug, istVorsteuerObjekt, jahrDesDatums,
  normalisiereBetrag, rechnungFehler, ungueltigeVorsteuerEingabe, zuCent,
} from './vorsteuerHilfen'
import { useAnteiligStatus } from './useAnteiligStatus'
import { istZhSev } from '../buchhaltung/ustVoranmeldungHilfen'

interface FormState {
  kreditor_id: string
  objekt_id: string
  aufwandskonto_id: string
  rechnungsnummer: string
  rechnungsdatum: string
  faelligkeitsdatum: string
  betrag_netto: string
  betrag_brutto: string
  mwst_satz: string
  betrag_haushaltsnah: string
  ist_schlussrechnung: boolean
  ist_gutschrift: boolean
  sepa_lastschrift: boolean
  skonto_prozent: string
  skonto_betrag: string
  skonto_faellig_bis: string
  kostenverursacher_id: string
  leistungsbeschreibung: string
  // Vorsteuer ZH/SEV (Stufe 5b-3) — nur in Objekten mit Umsatzsteuer sichtbar/gesendet
  ust_betrag: string
  vorsteuer_kz: VorsteuerKz
}

const LEER: FormState = {
  kreditor_id: '', objekt_id: '', aufwandskonto_id: '', rechnungsnummer: '',
  rechnungsdatum: '', faelligkeitsdatum: '', betrag_netto: '', betrag_brutto: '',
  mwst_satz: '', betrag_haushaltsnah: '', ist_schlussrechnung: false,
  ist_gutschrift: false, sepa_lastschrift: false,
  skonto_prozent: '', skonto_betrag: '', skonto_faellig_bis: '',
  kostenverursacher_id: '', leistungsbeschreibung: '',
  ust_betrag: '', vorsteuer_kz: '',
}

// Split-Position: betrag bleibt BRUTTO; ust_satz/ust_betrag nur bei Vorsteuer-Objekten
interface SplitRow { aufwandskonto: string; betrag: string; ust_satz: string; ust_betrag: string }
const LEERER_SPLIT: SplitRow = { aufwandskonto: '', betrag: '', ust_satz: '', ust_betrag: '' }

// Formularfeld → Schlüssel im Ampel-Detail (erkennung_details)
const FELD_AMPEL: Record<string, string> = {
  kreditor_id: 'kreditor',
  betrag_brutto: 'betrag_brutto',
  rechnungsnummer: 'rechnungsnummer',
  rechnungsdatum: 'rechnungsdatum',
  betrag_haushaltsnah: 'betrag_haushaltsnah',
  skonto_prozent: 'skonto',
  kostenverursacher_id: 'kostenverursacher',
}

function istAufwandskonto(k: Konto): boolean {
  const nr = Number(k.kontonummer)
  return k.direktes_buchen || (nr >= 50000 && nr <= 55999)
}

export default function RechnungErfassen() {
  const { id } = useParams<{ id?: string }>()
  const navigate = useNavigate()

  const [form, setForm] = useState<FormState>(LEER)
  const [rechnung, setRechnung] = useState<Rechnung | null>(null)
  const [ampel, setAmpel] = useState<AmpelErgebnis | null>(null)
  const [kreditoren, setKreditoren] = useState<Kreditor[]>([])
  const [objekte, setObjekte] = useState<ObjektList[]>([])
  const [einheiten, setEinheiten] = useState<Einheit[]>([])
  const [konten, setKonten] = useState<Konto[]>([])
  const [einheitSuche, setEinheitSuche] = useState('')
  const [gelbGeprueft, setGelbGeprueft] = useState(false)
  const [busy, setBusy] = useState(false)
  const [fehler, setFehler] = useState<string | null>(null)
  const [pdfUrl, setPdfUrl] = useState<string | null>(null)
  const pdfUrlRef = useRef<string | null>(null)
  const [aufteilen, setAufteilen] = useState(false)
  const [wkzAnzahl, setWkzAnzahl] = useState(0)
  const [splits, setSplits] = useState<SplitRow[]>([{ ...LEERER_SPLIT }, { ...LEERER_SPLIT }])
  // Ist das gewählte Objekt ZH/SEV MIT Umsatzsteuer? (umsatzsteuer_pflichtig steht nur im Objekt-Detail, nicht in der Liste)
  const [objektSteuer, setObjektSteuer] = useState<{ id: string; aktiv: boolean } | null>(null)

  // Ablehnen & Vorgang erstellen
  const [vorgangTypen, setVorgangTypen] = useState<VorgangTyp[]>([])
  const [zeigeVorgang, setZeigeVorgang] = useState(false)
  const [vorgangBusy, setVorgangBusy] = useState(false)
  const [vorgangFehler, setVorgangFehler] = useState<string | null>(null)
  const [vForm, setVForm] = useState({
    typ: '', betreff: '', beschreibung: '', objekt_id: '', begruendung: '',
  })

  const set = <K extends keyof FormState>(k: K, v: FormState[K]) =>
    setForm(f => ({ ...f, [k]: v }))

  // Stammdaten laden
  useEffect(() => {
    rechnungenApi.kreditoren().then(setKreditoren).catch(() => {})
    objekteApi.list().then(setObjekte).catch(() => {})
    vorgaengeApi.typenListe().then(setVorgangTypen).catch(() => {})
  }, [])

  // Bestehende Rechnung laden
  useEffect(() => {
    if (!id) return
    rechnungenApi.get(id).then(r => {
      setRechnung(r)
      setForm({
        kreditor_id: r.kreditor ?? '', objekt_id: r.objekt ?? '',
        // Vorkontierung: gesetztes Aufwandskonto, sonst KI-/Regel-Kontovorschlag
        aufwandskonto_id: r.aufwandskonto ?? r.vorgeschlagenes_konto_id ?? '',
        rechnungsnummer: r.rechnungsnummer ?? '',
        rechnungsdatum: r.rechnungsdatum ?? '', faelligkeitsdatum: r.faelligkeitsdatum ?? '',
        betrag_netto: r.betrag_netto ?? '', betrag_brutto: r.betrag_brutto ?? '',
        mwst_satz: r.mwst_satz ?? '', betrag_haushaltsnah: r.betrag_haushaltsnah ?? '',
        ist_schlussrechnung: r.ist_schlussrechnung, ist_gutschrift: r.ist_gutschrift,
        sepa_lastschrift: r.sepa_lastschrift, skonto_prozent: r.skonto_prozent ?? '',
        skonto_betrag: r.skonto_betrag ?? '', skonto_faellig_bis: r.skonto_faellig_bis ?? '',
        kostenverursacher_id: r.kostenverursacher ?? '', leistungsbeschreibung: r.leistungsbeschreibung ?? '',
        ust_betrag: r.ust_betrag ?? '', vorsteuer_kz: r.vorsteuer_kz ?? '',
      })
      if (r.splits && r.splits.length >= 2) {
        setAufteilen(true)
        setSplits(r.splits.map(s => ({
          aufwandskonto: s.aufwandskonto, betrag: s.betrag, ust_satz: s.ust_satz ?? '', ust_betrag: s.ust_betrag ?? '',
        })))
      }
      if (r.erkennung_ampel) {
        setAmpel({
          ampel: r.erkennung_ampel,
          gesamt_konfidenz: Number(r.erkennung_gesamt_konfidenz ?? 0),
          felder: r.erkennung_details ?? {},
        })
      }
    }).catch(() => setFehler('Rechnung konnte nicht geladen werden.'))
  }, [id])

  // PDF-Vorschau laden (parallel neben dem Formular)
  useEffect(() => {
    if (!id || !rechnung?.pfad) return
    let cancelled = false
    rechnungenApi.getPdfBlobUrl(id).then(url => {
      if (cancelled) { URL.revokeObjectURL(url); return }
      if (pdfUrlRef.current) URL.revokeObjectURL(pdfUrlRef.current)
      pdfUrlRef.current = url
      setPdfUrl(url)
    }).catch(() => {})
    return () => { cancelled = true }
  }, [id, rechnung?.pfad])

  // Blob-URL beim Verlassen freigeben
  useEffect(() => () => { if (pdfUrlRef.current) URL.revokeObjectURL(pdfUrlRef.current) }, [])

  // Bereits mit dieser Rechnung verknüpfte WKZ-Vorlagen (für den Button-Hinweis)
  useEffect(() => {
    if (!id) { setWkzAnzahl(0); return }
    wkzApi.vorlagenJeRechnung(id).then(vs => setWkzAnzahl(vs.length)).catch(() => {})
  }, [id])

  // Vorsteuer-Felder nur bei ZH/SEV mit Umsatzsteuer: Typ aus der Objektliste, Steuerpflicht aus dem Objekt-Detail.
  useEffect(() => {
    const oid = form.objekt_id
    if (!oid) { setObjektSteuer(null); return }
    const typ = objekte.find(o => o.id === oid)?.objekt_typ
    if (!typ) { setObjektSteuer(null); return }
    if (!istZhSev(typ)) { setObjektSteuer({ id: oid, aktiv: false }); return }
    let abgebrochen = false
    objekteApi.get(oid)
      .then(o => { if (!abgebrochen) setObjektSteuer({ id: oid, aktiv: istVorsteuerObjekt(o.objekt_typ, o.umsatzsteuer_pflichtig) }) })
      .catch(() => { if (!abgebrochen) setObjektSteuer(null) })
    return () => { abgebrochen = true }
  }, [form.objekt_id, objekte])
  const vorsteuerAktiv = objektSteuer?.id === form.objekt_id && objektSteuer.aktiv
  // Nach der Freigabe mit Vorsteuerabzug sind Kennzeichen, USt und Splits fest (Snapshot im Backend).
  const vorsteuerFest = !!rechnung?.op_buchung && hatVorsteuerabzug(rechnung.vorsteuer_kz)
  // „anteilig“ (Stufe 5c-5a): nur Gemeinkosten (ohne Kostenverursacher), nach Freischaltung, mit aktivem vorläufigem Schlüssel des
  // Jahres des Rechnungsdatums (Backend: Rechnungsdatum, sonst heute). Zulässig wird es erst durch die Prüfung des Backends.
  const anteiligStatus = useAnteiligStatus({
    objektId: form.objekt_id, jahr: jahrDesDatums(form.rechnungsdatum), hatKostenverursacher: !!form.kostenverursacher_id,
    aktiv: vorsteuerAktiv,
  })

  // Objektabhängige Listen (Einheiten für Kostenverursacher, Aufwandskonten)
  useEffect(() => {
    if (!form.objekt_id) { setEinheiten([]); setKonten([]); return }
    objekteApi.listEinheiten({ objekt: form.objekt_id }).then(setEinheiten).catch(() => setEinheiten([]))
    // Konten sind jahresgebunden: die Liste muss zum Rechnungsdatum passen.
    // Sonst enthält sie die Konten des laufenden Wirtschaftsjahres, während die
    // Vorkontierung auf das Konto des Belegjahres zeigt — das <select> findet
    // dann keine passende Option und wirkt leer, obwohl ein Konto gesetzt ist.
    const jahr = /^\d{4}-/.test(form.rechnungsdatum) ? form.rechnungsdatum.slice(0, 4) : undefined
    buchhaltungApi.konten(form.objekt_id, jahr ? { jahr } : undefined)
      .then(ks => setKonten(ks.filter(istAufwandskonto)))
      // Fehler sichtbar machen: eine leere Kontoauswahl ohne Hinweis sieht aus
      // wie „es gibt keine Konten" statt „der Abruf ist fehlgeschlagen".
      .catch(() => {
        setKonten([])
        setFehler(`Aufwandskonten konnten nicht geladen werden${jahr ? ` (Wirtschaftsjahr ${jahr})` : ''}.`)
      })
  }, [form.objekt_id, form.rechnungsdatum])

  const einheitenGefiltert = useMemo(() => {
    const q = einheitSuche.trim().toLowerCase()
    if (!q) return einheiten
    return einheiten.filter(e =>
      e.einheit_nr.toLowerCase().includes(q) || (e.lage ?? '').toLowerCase().includes(q))
  }, [einheiten, einheitSuche])

  const feldAmpel = (feld: keyof FormState) => {
    const key = FELD_AMPEL[feld]
    const fa = key && ampel?.felder?.[key] ? ampel.felder[key] : null
    if (!fa) return null
    // Fix 2: rotes Kernfeld mit manuell eingetragenem Wert → gelb "geprüft"
    const wert = String((form as unknown as Record<string, unknown>)[feld] ?? '').trim()
    if (fa.ampel === 'rot' && wert !== ''
        && ['kreditor_id', 'betrag_brutto', 'rechnungsnummer'].includes(feld as string)) {
      return { ...fa, ampel: 'gelb' as const, hinweis: 'Manuell nachgetragen — geprüft' }
    }
    return fa
  }

  // Ein rotes Kernfeld blockiert die Freigabe nur, solange der Buchhalter es
  // NICHT ausgefüllt hat. Manuell nachgetragene Werte gelten als geprüft.
  const kritischRot = useMemo(() => {
    const formFeld: Record<string, string> = {
      kreditor: 'kreditor_id', betrag_brutto: 'betrag_brutto', rechnungsnummer: 'rechnungsnummer',
    }
    return !!ampel && Object.entries(ampel.felder).some(([n, f]) => {
      if (f.ampel !== 'rot' || !(n in formFeld)) return false
      const wert = String((form as unknown as Record<string, unknown>)[formFeld[n]] ?? '').trim()
      return wert === ''
    })
  }, [ampel, form])
  const hatGelb = useMemo(
    () => !!ampel && Object.values(ampel.felder).some(f => f.ampel === 'gelb'), [ampel])

  const ocrAusfuehren = async () => {
    if (!id) return
    setBusy(true); setFehler(null)
    try {
      const res = await rechnungenApi.ocr(id)
      const e = res.extraktion as Record<string, string | boolean | null>
      setForm(f => ({
        ...f,
        rechnungsnummer: (e.rechnungsnummer as string) ?? f.rechnungsnummer,
        rechnungsdatum: (e.rechnungsdatum as string) ?? f.rechnungsdatum,
        faelligkeitsdatum: (e.faelligkeitsdatum as string) ?? f.faelligkeitsdatum,
        betrag_netto: e.betrag_netto != null ? String(e.betrag_netto) : f.betrag_netto,
        betrag_brutto: e.betrag_brutto != null ? String(e.betrag_brutto) : f.betrag_brutto,
        mwst_satz: e.mwst_satz != null ? String(e.mwst_satz) : f.mwst_satz,
        betrag_haushaltsnah: e.betrag_haushaltsnah != null ? String(e.betrag_haushaltsnah) : f.betrag_haushaltsnah,
        skonto_prozent: e.skonto_prozent != null ? String(e.skonto_prozent) : f.skonto_prozent,
        skonto_betrag: e.skonto_betrag != null ? String(e.skonto_betrag) : f.skonto_betrag,
        skonto_faellig_bis: (e.skonto_faellig_bis as string) ?? f.skonto_faellig_bis,
        ist_schlussrechnung: Boolean(e.ist_schlussrechnung) || f.ist_schlussrechnung,
        ist_gutschrift: Boolean(e.ist_gutschrift) || f.ist_gutschrift,
        leistungsbeschreibung: (e.leistungsbeschreibung as string) ?? f.leistungsbeschreibung,
      }))
      setAmpel(res.ampel)
    } catch {
      setFehler('OCR fehlgeschlagen.')
    } finally { setBusy(false) }
  }

  const payloadBauen = (modus: 'entwurf' | 'zur_freigabe') => {
    const payload: Record<string, unknown> = { ...form, modus }
    // Vorsteuer-Felder nur bei ZH/SEV mit Umsatzsteuer senden; sonst bleibt das Verhalten (und der gespeicherte USt-Betrag) unverändert.
    if (vorsteuerAktiv) {
      payload.ust_betrag = normalisiereBetrag(form.ust_betrag) ?? form.ust_betrag
    } else {
      delete payload.ust_betrag
      delete payload.vorsteuer_kz
    }
    if (id) payload.id = id
    if (aufteilen) {
      payload.splits = splits
        .filter(s => s.aufwandskonto && s.betrag)
        .map(s => ({
          aufwandskonto: s.aufwandskonto, betrag: s.betrag.replace(',', '.'),
          ...(vorsteuerAktiv ? {
            ust_satz: normalisiereBetrag(s.ust_satz) ?? s.ust_satz,
            ust_betrag: normalisiereBetrag(s.ust_betrag) ?? s.ust_betrag,
          } : {}),
        }))
    } else {
      payload.splits = []   // ohne Aufteilung: evtl. vorhandene Splits entfernen
    }
    return payload as Record<string, unknown> & { modus: typeof modus }
  }

  /** „WKZ aus dieser Rechnung anlegen": erst den aktuellen Stand als Entwurf
   *  sichern (sonst gehen Korrekturen im Formular verloren), dann in den
   *  WKZ-Wizard mit vorbelegten Werten und PDF-Vorschau. Es wird nur das PDF
   *  als Beleg geteilt — die Rechnung bleibt eine eigenständige Rechnung und
   *  läuft unverändert ihren normalen Weg. */
  const wkzAnlegen = async () => {
    if (!id) return
    const eingabeFehler = vorsteuerEingabeFehler()
    if (eingabeFehler) { setFehler(eingabeFehler); return }
    setBusy(true); setFehler(null)
    try {
      await rechnungenApi.erfassen(payloadBauen('entwurf'))
      const params = new URLSearchParams()
      params.set('rechnung_id', id)
      if (form.kreditor_id)     params.set('kreditor_id', form.kreditor_id)
      if (form.objekt_id)       params.set('objekt_id', form.objekt_id)
      if (form.betrag_brutto)   params.set('betrag', form.betrag_brutto.replace(',', '.'))
      if (form.rechnungsnummer) params.set('bezeichnung', form.rechnungsnummer)
      navigate(`/buchhaltung/wkz-vorlagen/neu?${params.toString()}`)
    } catch (e) {
      const data = (e as { response?: { data?: { error?: unknown } } }).response?.data?.error
      setFehler(typeof data === 'string' ? data
        : 'Rechnung konnte vor dem Anlegen der WKZ nicht gespeichert werden — bitte Pflichtfelder prüfen.')
    } finally { setBusy(false) }
  }

  // Rechnung ablehnen (ohne Vorgang) — Begründung per Prompt, dann zurück in die Inbox.
  const ablehnen = async () => {
    if (!id) return
    const grund = window.prompt('Begründung der Ablehnung:')
    if (grund == null) return
    setBusy(true); setFehler(null)
    try {
      await rechnungenApi.ablehnen(id, grund)
      navigate('/rechnungen/inbox')
    } catch (e) {
      const data = (e as { response?: { data?: { error?: unknown } } }).response?.data?.error
      setFehler(typeof data === 'string' ? data : 'Ablehnen fehlgeschlagen.')
    } finally { setBusy(false) }
  }

  // Dialog „Ablehnen & Vorgang erstellen" öffnen — mit Werten aus der Rechnung vorbelegt.
  const vorgangDialogOeffnen = () => {
    const kreditorName = rechnung?.kreditor_name || rechnung?.lieferant_name || ''
    const nr = form.rechnungsnummer || rechnung?.rechnungsnummer || ''
    setVForm({
      typ: '',
      betreff: ['Rechnungsklärung', kreditorName, nr].filter(Boolean).join(' – '),
      beschreibung: `Abgelehnte Rechnung${nr ? ` ${nr}` : ''}${kreditorName ? ` von ${kreditorName}` : ''}`
        + `${form.betrag_brutto ? ` über ${form.betrag_brutto} €` : ''}.`,
      objekt_id: form.objekt_id || '',
      begruendung: '',
    })
    setVorgangFehler(null)
    setZeigeVorgang(true)
  }

  // Ablehnen + Vorgang anlegen (atomar im Backend), danach in den neuen Vorgang springen.
  const ablehnenUndVorgangAbsenden = async () => {
    if (!id) return
    if (!vForm.typ) { setVorgangFehler('Bitte einen Vorgangstyp wählen.'); return }
    if (!vForm.betreff.trim()) { setVorgangFehler('Bitte einen Betreff angeben.'); return }
    if (!vForm.objekt_id) { setVorgangFehler('Bitte ein Objekt wählen.'); return }
    setVorgangBusy(true); setVorgangFehler(null)
    try {
      const res = await rechnungenApi.ablehnenUndVorgang(id, {
        typ: vForm.typ,
        betreff: vForm.betreff.trim(),
        beschreibung: vForm.beschreibung.trim() || undefined,
        objekt_id: vForm.objekt_id,
        // Kostenverursacher nur mitgeben, wenn er zum gewählten Objekt passt.
        einheit_id: (rechnung?.kostenverursacher && vForm.objekt_id === form.objekt_id)
          ? rechnung.kostenverursacher : undefined,
        begruendung: vForm.begruendung.trim() || undefined,
      })
      navigate(`/vorgaenge/${res.vorgang_id}`)
    } catch (e) {
      const data = (e as { response?: { data?: { error?: unknown } } }).response?.data?.error
      setVorgangFehler(typeof data === 'string' ? data : 'Vorgang konnte nicht angelegt werden.')
    } finally { setVorgangBusy(false) }
  }

  // Unlesbare USt-/Satz-Eingaben würden vom Backend stillschweigend geleert — vorher abfangen.
  const vorsteuerEingabeFehler = () => vorsteuerAktiv
    ? ungueltigeVorsteuerEingabe(form.ust_betrag, aufteilen ? splits : null)
    : null

  const speichern = async (modus: 'entwurf' | 'zur_freigabe') => {
    const eingabeFehler = vorsteuerEingabeFehler()
    if (eingabeFehler) { setFehler(eingabeFehler); return }
    setBusy(true); setFehler(null)
    try {
      const r = await rechnungenApi.erfassen(payloadBauen(modus))
      setRechnung(r)
      if (r.erkennung_ampel) {
        setAmpel({
          ampel: r.erkennung_ampel,
          gesamt_konfidenz: Number(r.erkennung_gesamt_konfidenz ?? 0),
          felder: r.erkennung_details ?? {},
        })
      }
      navigate('/rechnungen/inbox')
    } catch (e) {
      // Fehlertext des Backends (String oder Feld-Dict); ohne Antwort der allgemeine Hinweis.
      const standard = 'Speichern fehlgeschlagen — bitte Pflichtfelder prüfen.'
      setFehler((e as { response?: { data?: unknown } }).response?.data ? rechnungFehler(e, standard) : standard)
    } finally { setBusy(false) }
  }

  const splitSumme = splits.reduce((a, r) => a + (parseFloat(r.betrag.replace(',', '.')) || 0), 0)
  const brutto = parseFloat((form.betrag_brutto || '').replace(',', '.')) || 0
  const splitPasst = Math.abs(splitSumme - brutto) < 0.005
  // Summe der Split-USt (nur Anzeige, ganzzahlig in Cent) gegen den USt-Betrag der Rechnung
  const splitUstCent = splits.reduce((a, r) => a + (zuCent(r.ust_betrag) ?? 0), 0)
  const rechnungUstCent = zuCent(form.ust_betrag)
  const freigebenGesperrt = kritischRot || (hatGelb && !gelbGeprueft) || (aufteilen && !splitPasst)

  const feldWrap = (feld: keyof FormState, label: string, node: ReactNode) => {
    const fa = feldAmpel(feld)
    return (
      <label className="block">
        <span className="flex items-center gap-1.5 text-xs text-gray-500 mb-1">
          {label}
          {fa && <Ampelpunkt ampel={fa.ampel} title={fa.hinweis} />}
        </span>
        {node}
        {fa && fa.ampel !== 'gruen' && fa.hinweis && (
          <span className="block text-xs text-amber-700 mt-0.5">{fa.hinweis}</span>
        )}
      </label>
    )
  }

  const inp = 'w-full border rounded px-2 py-1.5 text-sm'

  // Split-Helfer
  const setSplitRow = (i: number, feld: keyof SplitRow, v: string) =>
    setSplits(prev => prev.map((r, idx) => idx === i ? { ...r, [feld]: v } : r))
  const addSplit = () => setSplits(prev => [...prev, { ...LEERER_SPLIT }])
  const removeSplit = (i: number) => setSplits(prev => prev.length <= 2 ? prev : prev.filter((_, idx) => idx !== i))

  return (
    <div className={pdfUrl ? 'flex items-start min-h-screen' : ''}>
    <div className={pdfUrl ? 'flex-1 min-w-0 p-6 overflow-y-auto' : 'p-6 max-w-3xl'}>
      <div className="flex items-center justify-between mb-4">
        <h1 className="text-xl font-semibold text-gray-800">
          {id ? 'Rechnung bearbeiten' : 'Rechnung erfassen'}
        </h1>
        {id && rechnung?.pfad && (
          <div className="flex gap-2">
            <button onClick={ocrAusfuehren} disabled={busy}
                    className="px-3 py-1.5 text-sm rounded bg-gray-100 hover:bg-gray-200 disabled:opacity-50">
              OCR-Vorbefüllung
            </button>
          </div>
        )}
      </div>

      {/* Verifikations-Ampel gesamt */}
      <div className="mb-5 p-3 border rounded bg-gray-50 flex items-center justify-between">
        <Ampelpunkt ampel={ampel?.ampel ?? null} gross konfidenz={ampel?.gesamt_konfidenz} />
        {hatGelb && (
          <label className="flex items-center gap-2 text-sm text-gray-700">
            <input type="checkbox" checked={gelbGeprueft} onChange={e => setGelbGeprueft(e.target.checked)} />
            Gelbe Felder geprüft
          </label>
        )}
      </div>

      {/* KI-/Import-Hinweis */}
      {rechnung && (rechnung.leistungstext || rechnung.vorgeschlagenes_konto_id) && (
        <div className="mb-3 p-2.5 rounded bg-indigo-50 border border-indigo-100 text-sm text-indigo-800">
          🤖 Per KI/Import vorbefüllt (Kreditor, Betrag, Leistungstext
          {rechnung.vorgeschlagenes_konto_label ? `, Kontovorschlag: ${rechnung.vorgeschlagenes_konto_label}` : ''}).
          Bitte prüfen und ergänzen.
        </div>
      )}

      {/* Grund für Prüffall / Duplikat — Klartext statt technischem Code */}
      {(rechnung?.status === 'prueffall' || rechnung?.status === 'duplikat' || rechnung?.duplikat_typ) && (
        <div className="mb-3 p-3 rounded bg-orange-50 border border-orange-200 text-sm text-orange-900">
          <div className="font-semibold mb-1">
            {rechnung?.status === 'prueffall' ? '⚠ Prüffall — warum?' : '⚠ Duplikat-Verdacht — warum?'}
          </div>
          <div>
            {rechnung?.pruefgrund
              || `Zur Prüfung zurückgehalten${rechnung?.duplikat_typ ? ` (${rechnung.duplikat_typ})` : ''}.`}
          </div>
          {rechnung?.duplikat_von_dateiname && (
            <div className="mt-1 text-orange-700">
              Bereits erfasst als: <span className="font-mono">{rechnung.duplikat_von_dateiname}</span>
            </div>
          )}
        </div>
      )}

      {fehler && <div className="mb-3 text-sm text-red-600">{fehler}</div>}

      <div className="grid grid-cols-2 gap-4">
        {feldWrap('kreditor_id', 'Kreditor', (
          <select className={inp} value={form.kreditor_id} onChange={e => set('kreditor_id', e.target.value)}>
            <option value="">— wählen —</option>
            {kreditoren.map(k => <option key={k.id} value={k.id}>{k.name}{k.kreditorennummer ? ` [${k.kreditorennummer}]` : ''}</option>)}
          </select>
        ))}
        {feldWrap('objekt_id', 'Objekt', (
          <select className={inp} value={form.objekt_id} onChange={e => { set('objekt_id', e.target.value); set('aufwandskonto_id', ''); set('kostenverursacher_id', '') }}>
            <option value="">— wählen —</option>
            {objekte.map(o => <option key={o.id} value={o.id}>{o.bezeichnung}</option>)}
          </select>
        ))}

        {feldWrap('rechnungsnummer', 'Rechnungsnummer', (
          <input className={inp} value={form.rechnungsnummer} onChange={e => set('rechnungsnummer', e.target.value)} />
        ))}
        {feldWrap('rechnungsdatum', 'Rechnungsdatum', (
          <input type="date" className={inp} value={form.rechnungsdatum} onChange={e => set('rechnungsdatum', e.target.value)} />
        ))}

        {feldWrap('betrag_netto', 'Betrag netto', (
          <input className={inp} value={form.betrag_netto} onChange={e => set('betrag_netto', e.target.value)} inputMode="decimal" />
        ))}
        {feldWrap('betrag_brutto', 'Betrag brutto', (
          <input className={inp} value={form.betrag_brutto} onChange={e => set('betrag_brutto', e.target.value)} inputMode="decimal" />
        ))}

        {feldWrap('mwst_satz', 'MwSt-Satz (%)', (
          <input className={inp} value={form.mwst_satz} onChange={e => set('mwst_satz', e.target.value)} inputMode="decimal" />
        ))}
        {feldWrap('faelligkeitsdatum', 'Fälligkeit', (
          <input type="date" className={inp} value={form.faelligkeitsdatum} onChange={e => set('faelligkeitsdatum', e.target.value)} />
        ))}

        {feldWrap('aufwandskonto_id', 'Aufwandskonto (50000–55999)', (
          <select className={inp} value={form.aufwandskonto_id} onChange={e => set('aufwandskonto_id', e.target.value)}>
            <option value="">— wählen —</option>
            {konten.map(k => <option key={k.id} value={k.id}>{k.kontonummer} — {k.kontoname}</option>)}
          </select>
        ))}
        {feldWrap('betrag_haushaltsnah', '§35a Lohnkostenanteil', (
          <input className={inp} value={form.betrag_haushaltsnah} onChange={e => set('betrag_haushaltsnah', e.target.value)} inputMode="decimal" />
        ))}
      </div>

      {/* Vorsteuer ZH/SEV (nur Objekte mit Umsatzsteuer) */}
      {vorsteuerAktiv && (
        <div className="mt-4 p-3 border rounded space-y-3" data-testid="vorsteuer-block">
          <div className="text-sm font-medium text-gray-700">Umsatzsteuer / Vorsteuer</div>
          <div className="grid grid-cols-2 gap-4 items-end">
            <label className="block">
              <span className="text-xs text-gray-500 mb-1 block">USt-Betrag (laut Rechnung)</span>
              <input
                className={inp} inputMode="decimal" value={form.ust_betrag} disabled={vorsteuerFest}
                onChange={e => set('ust_betrag', e.target.value)}
              />
              {aufteilen && <span className="block text-xs text-gray-500 mt-0.5">Bei Aufteilung: Summe der Split-USt.</span>}
            </label>
            {!aufteilen && !vorsteuerFest && (
              <KleinbetragVorschlag
                brutto={form.betrag_brutto} satz={form.mwst_satz} nettoLeer={zuCent(form.betrag_netto) == null}
                onUebernehmen={(u, n) => { set('ust_betrag', u); if (n != null) set('betrag_netto', n) }}
              />
            )}
          </div>
          <NettoUstBruttoAnzeige netto={form.betrag_netto} ust={form.ust_betrag} brutto={form.betrag_brutto} />
          <VorsteuerRadio
            name="vorsteuer_kz" wert={form.vorsteuer_kz} disabled={vorsteuerFest}
            onChange={kz => set('vorsteuer_kz', kz)} anteilig={anteiligStatus}
          />
          {form.vorsteuer_kz === 'anteilig' && anteiligStatus.art !== 'verfuegbar' && anteiligStatus.art !== 'laedt' && (
            <p className="text-xs text-orange-700" data-testid="vorsteuer-anteilig-nicht-moeglich">
              „Vorsteuer anteilig“ ist gewählt, aber derzeit nicht möglich: {anteiligHinweisText(anteiligStatus)}
            </p>
          )}
          {form.vorsteuer_kz === 'anteilig' && (
            <div className="rounded border border-sky-200 bg-sky-50 px-3 py-2 text-xs text-sky-900 space-y-0.5" data-testid="vorsteuer-anteilig-entwurf">
              {rechnung?.vorsteuer_kz === 'anteilig' && rechnung.vorsteuer_quote != null ? (
                <>
                  <div>
                    Stand der letzten Speicherung: Quote <span className="font-semibold" data-testid="vorsteuer-anteilig-quote">{formatQuote(rechnung.vorsteuer_quote)}</span>
                    {rechnung.vorsteuer_betrag != null && (
                      <>, abziehbare Vorsteuer <span className="font-semibold tabular-nums" data-testid="vorsteuer-anteilig-betrag">{formatCent(zuCent(rechnung.vorsteuer_betrag))}</span></>
                    )}
                    {' '}(Vorschau aus dem vorläufigen Vorsteuerschlüssel).
                  </div>
                </>
              ) : (
                <div data-testid="vorsteuer-anteilig-ungespeichert">
                  Quote und abziehbarer Betrag erscheinen nach dem Speichern (Vorschau aus dem vorläufigen Vorsteuerschlüssel).
                </div>
              )}
              <div className="text-sky-800">
                Verbindlich ist die Quote des Schlüssels im Jahr der Freigabe (Buchungsdatum). {ANTEILIG_NACHBUCHUNG_HINWEIS}
              </div>
            </div>
          )}
          <p className="text-xs text-gray-400">
            Die Entscheidung kann auch erst in der Rechnungsfreigabe (Stufe 2) getroffen werden; dort ist sie Pflicht.
          </p>
          {vorsteuerFest && (
            <p className="text-xs text-amber-800">
              Mit Vorsteuerabzug freigegeben — Kennzeichen, Beträge und Splits sind festgeschrieben.
            </p>
          )}
        </div>
      )}

      {/* Kostenverursacher-Dropdown mit Suche */}
      <div className="mt-4">
        <span className="text-xs text-gray-500 mb-1 block">Kostenverursacher (optional) — Einheit der Liegenschaft</span>
        <input className={`${inp} mb-1`} placeholder="Suche nach Einheit-Nr. oder Lage…"
               value={einheitSuche} onChange={e => setEinheitSuche(e.target.value)} disabled={!form.objekt_id} />
        <select className={inp} value={form.kostenverursacher_id} onChange={e => set('kostenverursacher_id', e.target.value)} disabled={!form.objekt_id}>
          <option value="">— kein Kostenverursacher —</option>
          {einheitenGefiltert.map(e => <option key={e.id} value={e.id}>{e.einheit_nr} — {e.lage}</option>)}
        </select>
      </div>

      {/* Skonto-Block */}
      <div className="mt-4 p-3 border rounded">
        <div className="text-sm font-medium text-gray-700 mb-2">Skonto</div>
        <div className="grid grid-cols-3 gap-4">
          {feldWrap('skonto_prozent', 'Prozent', (
            <input className={inp} value={form.skonto_prozent} onChange={e => set('skonto_prozent', e.target.value)} inputMode="decimal" />
          ))}
          <label className="block">
            <span className="text-xs text-gray-500 mb-1 block">Betrag</span>
            <input className={inp} value={form.skonto_betrag} onChange={e => set('skonto_betrag', e.target.value)} inputMode="decimal" />
          </label>
          <label className="block">
            <span className="text-xs text-gray-500 mb-1 block">Fällig bis</span>
            <input type="date" className={inp} value={form.skonto_faellig_bis} onChange={e => set('skonto_faellig_bis', e.target.value)} />
          </label>
        </div>
      </div>

      {/* Kennzeichen + Zahlweg */}
      <div className="flex flex-wrap items-center gap-6 mt-4">
        <label className="flex items-center gap-2 text-sm text-gray-700">
          <input type="checkbox" checked={form.ist_schlussrechnung} onChange={e => set('ist_schlussrechnung', e.target.checked)} />
          Schlussrechnung
        </label>
        <label className="flex items-center gap-2 text-sm text-gray-700">
          <input type="checkbox" checked={form.ist_gutschrift} onChange={e => set('ist_gutschrift', e.target.checked)} />
          Gutschrift
        </label>
        <label className="flex items-center gap-2 text-sm text-gray-700">
          Zahlweg:
          <select className="border rounded px-2 py-1 text-sm"
                  value={form.sepa_lastschrift ? 'lastschrift' : 'ueberweisung'}
                  onChange={e => set('sepa_lastschrift', e.target.value === 'lastschrift')}>
            <option value="ueberweisung">Überweisung</option>
            <option value="lastschrift">Lastschrift</option>
          </select>
        </label>
      </div>

      {/* Rechnung aufteilen (Splits) */}
      <div className="mt-4 p-3 border rounded">
        <label className="flex items-center gap-2 text-sm font-medium text-gray-700">
          <input type="checkbox" checked={aufteilen} onChange={e => setAufteilen(e.target.checked)} disabled={!form.objekt_id} />
          Rechnung auf mehrere Aufwandskonten aufteilen
        </label>
        {aufteilen && (
          <div className="mt-3 space-y-2">
            {splits.map((row, i) => (
              <div key={i} className={`grid ${vorsteuerAktiv ? 'grid-cols-[1fr_120px_80px_110px_28px]' : 'grid-cols-[1fr_130px_28px]'} gap-2 items-center`}>
                <select className="border rounded px-2 py-1.5 text-sm" value={row.aufwandskonto}
                        onChange={e => setSplitRow(i, 'aufwandskonto', e.target.value)}>
                  <option value="">— Konto —</option>
                  {konten.map(k => <option key={k.id} value={k.id}>{k.kontonummer} — {k.kontoname}</option>)}
                </select>
                <input className="border rounded px-2 py-1.5 text-sm text-right" inputMode="decimal"
                       placeholder="0.00" value={row.betrag} onChange={e => setSplitRow(i, 'betrag', e.target.value)} />
                {vorsteuerAktiv && (
                  <>
                    <input className="border rounded px-2 py-1.5 text-sm text-right" inputMode="decimal"
                           placeholder="Satz %" aria-label={`Steuersatz Position ${i + 1}`} disabled={vorsteuerFest}
                           value={row.ust_satz} onChange={e => setSplitRow(i, 'ust_satz', e.target.value)} />
                    <input className="border rounded px-2 py-1.5 text-sm text-right" inputMode="decimal"
                           placeholder="USt" aria-label={`USt Position ${i + 1}`} disabled={vorsteuerFest}
                           value={row.ust_betrag} onChange={e => setSplitRow(i, 'ust_betrag', e.target.value)} />
                  </>
                )}
                <button type="button" onClick={() => removeSplit(i)} disabled={splits.length <= 2}
                        className="text-gray-300 hover:text-red-400 disabled:opacity-30 text-lg">×</button>
              </div>
            ))}
            {vorsteuerAktiv && (
              <div className="text-xs text-gray-600" data-testid="vorsteuer-split-ust-summe">
                Summe Split-USt {formatCent(splitUstCent)}
                {rechnungUstCent != null && (
                  splitUstCent === rechnungUstCent
                    ? <span className="text-green-700"> = USt-Betrag der Rechnung ✓</span>
                    : <span className="text-orange-600"> ≠ USt-Betrag der Rechnung ({formatCent(rechnungUstCent)})</span>
                )}
                <span className="block text-gray-400">Position: Betrag = Brutto; Steuersatz und USt je Position sind für den Vorsteuerabzug Pflicht.</span>
              </div>
            )}
            <div className="flex items-center justify-between text-xs pt-1">
              <button type="button" onClick={addSplit} className="text-blue-600 hover:underline">+ Zeile</button>
              <span className={splitPasst ? 'text-green-700' : 'text-orange-600'}>
                Summe {splitSumme.toFixed(2)} € von {brutto.toFixed(2)} € {splitPasst ? '✓' : ''}
              </span>
            </div>
          </div>
        )}
      </div>

      <label className="block mt-4">
        <span className="text-xs text-gray-500 mb-1 block">Leistungsbeschreibung</span>
        <textarea className={inp} rows={2} value={form.leistungsbeschreibung} onChange={e => set('leistungsbeschreibung', e.target.value)} />
      </label>

      {/* Aktionen — Stufe 1 prüft nur, gebucht wird erst in Stufe 2 (v1.1) */}
      <div className="flex items-center gap-3 mt-6">
        <button onClick={() => speichern('entwurf')} disabled={busy}
                className="px-3 py-2 text-sm rounded bg-gray-100 hover:bg-gray-200 disabled:opacity-50">
          Entwurf speichern
        </button>
        <button onClick={() => speichern('zur_freigabe')} disabled={busy || freigebenGesperrt}
                title={kritischRot ? 'Rotes kritisches Feld — bitte korrigieren'
                  : hatGelb && !gelbGeprueft ? 'Gelbe Felder bitte bestätigen'
                  : aufteilen && !splitPasst ? 'Split-Summe muss dem Bruttobetrag entsprechen'
                  : 'Prüfung abschließen und an die Rechnungsfreigabe (Stufe 2) übergeben'}
                className="px-4 py-2 text-sm rounded bg-blue-600 text-white hover:bg-blue-700 disabled:opacity-50">
          Geprüft → zur Freigabe
        </button>

        {/* Ablehnen — nur bei bestehender Rechnung (sie muss erfasst sein) */}
        {id && (
          <div className="ml-auto flex items-center gap-3">
            <button onClick={ablehnen} disabled={busy}
                    title="Rechnung ablehnen (ohne Vorgang)"
                    className="px-3 py-2 text-sm rounded border border-red-300 text-red-700 hover:bg-red-50 disabled:opacity-50">
              Ablehnen
            </button>
            <button onClick={vorgangDialogOeffnen} disabled={busy}
                    title="Rechnung ablehnen und daraus einen Vorgang anlegen (Beleg wird verknüpft)"
                    className="px-4 py-2 text-sm rounded bg-red-600 text-white hover:bg-red-700 disabled:opacity-50">
              Ablehnen &amp; Vorgang erstellen
            </button>
          </div>
        )}
      </div>

      {/* Wiederkehrende Zahlung (WKZ) aus diesem Beleg — nur bei bestehender Rechnung */}
      {id && (
        <div className="mt-5 border rounded-lg px-4 py-3 bg-gray-50">
          <div className="text-xs font-semibold text-gray-500 uppercase tracking-wide mb-2">
            Wiederkehrende Zahlung
          </div>
          {wkzAnzahl > 0 && (
            <p className="text-xs text-gray-500 mb-2">
              Bereits {wkzAnzahl} WKZ-Vorlage{wkzAnzahl > 1 ? 'n' : ''} mit dieser Rechnung verknüpft.
            </p>
          )}
          <button onClick={wkzAnlegen} disabled={busy}
                  className="px-3 py-2 text-sm rounded bg-white border hover:bg-gray-100 disabled:opacity-50">
            {wkzAnzahl === 0
              ? '↻ WKZ aus dieser Rechnung anlegen'
              : '↻ Zusätzlich WKZ aus dieser Rechnung anlegen'}
          </button>
          <p className="text-xs text-gray-500 mt-2">
            Bescheid oder Vertrag als wiederkehrende Zahlung führen: der aktuelle Stand wird als
            Entwurf gesichert, danach öffnet der WKZ-Wizard mit Kreditor, Objekt und Betrag aus
            dieser Rechnung. Die Rechnung bleibt im Rechnungseingang, bis du die Erfassung mit
            „Geprüft → zur Freigabe" abschließt — erst dann verlässt sie den normalen Zahlweg.
            Freigegeben wird dann die WKZ-Vorlage unter „Rechnungsfreigabe".
          </p>
        </div>
      )}
      {/* Dialog: Ablehnen & Vorgang erstellen */}
      {zeigeVorgang && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4"
             onClick={() => !vorgangBusy && setZeigeVorgang(false)}>
          <div className="bg-white rounded-lg shadow-xl w-full max-w-lg p-5" onClick={e => e.stopPropagation()}>
            <h2 className="text-lg font-semibold text-gray-800 mb-1">Ablehnen &amp; Vorgang erstellen</h2>
            <p className="text-xs text-gray-500 mb-4">
              Die Rechnung wird abgelehnt und ein neuer Vorgang angelegt. Der Rechnungsbeleg (PDF)
              wird dem Vorgang verknüpft.
            </p>

            {vorgangFehler && <div className="mb-3 text-sm text-red-600">{vorgangFehler}</div>}

            <div className="flex flex-col gap-3">
              <label className="block">
                <span className="text-xs text-gray-500 mb-1 block">Vorgangstyp *</span>
                <select className={inp} value={vForm.typ}
                        onChange={e => {
                          const typId = e.target.value
                          const typ = vorgangTypen.find(t => t.id === typId)
                          setVForm(f => ({
                            ...f, typ: typId,
                            betreff: f.betreff || (typ ? typ.bezeichnung : ''),
                          }))
                        }}>
                  <option value="">— wählen —</option>
                  {vorgangTypen.map(t => <option key={t.id} value={t.id}>{t.bezeichnung}</option>)}
                </select>
              </label>

              <label className="block">
                <span className="text-xs text-gray-500 mb-1 block">Objekt *</span>
                <select className={inp} value={vForm.objekt_id}
                        onChange={e => setVForm(f => ({ ...f, objekt_id: e.target.value }))}>
                  <option value="">— wählen —</option>
                  {objekte.map(o => <option key={o.id} value={o.id}>{o.bezeichnung}</option>)}
                </select>
              </label>

              <label className="block">
                <span className="text-xs text-gray-500 mb-1 block">Betreff *</span>
                <input className={inp} value={vForm.betreff}
                       onChange={e => setVForm(f => ({ ...f, betreff: e.target.value }))} />
              </label>

              <label className="block">
                <span className="text-xs text-gray-500 mb-1 block">Beschreibung</span>
                <textarea className={inp} rows={2} value={vForm.beschreibung}
                          onChange={e => setVForm(f => ({ ...f, beschreibung: e.target.value }))} />
              </label>

              <label className="block">
                <span className="text-xs text-gray-500 mb-1 block">Begründung der Ablehnung</span>
                <textarea className={inp} rows={2} value={vForm.begruendung}
                          onChange={e => setVForm(f => ({ ...f, begruendung: e.target.value }))} />
              </label>
            </div>

            <div className="flex items-center justify-end gap-3 mt-5">
              <button onClick={() => setZeigeVorgang(false)} disabled={vorgangBusy}
                      className="px-3 py-2 text-sm rounded bg-gray-100 hover:bg-gray-200 disabled:opacity-50">
                Abbrechen
              </button>
              <button onClick={ablehnenUndVorgangAbsenden} disabled={vorgangBusy}
                      className="px-4 py-2 text-sm rounded bg-red-600 text-white hover:bg-red-700 disabled:opacity-50">
                {vorgangBusy ? 'Wird angelegt…' : 'Ablehnen & Vorgang anlegen'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>{/* Ende Formular-Bereich */}

    {/* PDF-Vorschau parallel */}
    {pdfUrl && (
      <div className="w-[45%] shrink-0 sticky top-0 h-screen border-l border-gray-200 bg-gray-50">
        <div className="flex items-center justify-between px-3 py-2 border-b border-gray-200 bg-white">
          <span className="text-xs font-semibold text-gray-500 uppercase tracking-wide">PDF-Vorschau</span>
          {id && (
            <button onClick={() => rechnungenApi.openPdf(id).catch(() => {})}
                    className="text-xs text-blue-600 hover:underline">↗ In neuem Tab</button>
          )}
        </div>
        <iframe src={pdfUrl} className="w-full border-0" style={{ height: 'calc(100vh - 41px)' }} title="Rechnungs-PDF" />
      </div>
    )}
    </div>
  )
}
