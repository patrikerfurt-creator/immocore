import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  mietKautionApi, type KautionBankEingabe, type KautionBewegung, type KautionPhase, type MietKautionDetail,
} from '../../api/mietKaution'
import { mietSollstellungApi, type MietSollstellung } from '../../api/mietSollstellung'
import { apiFehler } from '../../api/fehler'
import { Button } from '../../components/ui/Button'
import { DialogRahmen, FehlerText } from '../../components/DialogRahmen'
import { SOLLSTELLUNG_TYP_LABEL } from './NebenforderungBadge'
import {
  BestaetigungsBox, KautionVorschauAnzeige, SchalterAusHinweis, invalidiereKaution, kautionInputCls as inputCls,
  kautionLabelCls as labelCls, useKautionsGeldkonten, useVorschauFluss,
} from './MietKautionBausteine'
import {
  BEWEGUNG_TYP_LABEL, PHASE_HINWEIS_VERRECHNUNG, PHASE_LABEL, STORNO_HINWEIS, VERRECHNUNG_HINWEIS, ZINS_ABGESCHLOSSEN_HINWEIS,
  UST_VERRECHNUNG_HINWEIS, betragZuEingabe, bewegungsBetragText, fehlerStatus, heuteIso, kautionBetragEingabe, kautionDatum,
  kautionEuro, kautionFehlertext, vorbelegtesGeldkonto,
} from './mietKaution'

const KopfZeile = ({ k }: { k: MietKautionDetail }) => (
  <p className="text-sm text-gray-700" data-testid="kaution-dialog-kopf">
    Vertrag <span className="font-mono">{k.vertragsnummer}</span> — {k.mieter_name}
    {k.einheit_nr ? ` (Einheit ${k.einheit_nr})` : ''} · Soll {kautionEuro(k.soll_betrag)} · Bestand{' '}
    <span className="font-semibold">{kautionEuro(k.bestand)}</span>
  </p>
)

/** Der von `VorschauFuss` benötigte Ausschnitt von `useVorschauFluss`. */
interface FlussSteuerung {
  vorschau: unknown
  vorschauLaeuft: boolean
  zeigeVorschau: () => void
  buchenErlaubt: boolean
  bucht: boolean
  bucheJetzt: () => void
}

function VorschauFuss({
  fluss, buchenText, buchenTitel, onClose, kautionAktiv, extraGesperrt,
}: {
  fluss: FlussSteuerung
  buchenText: string
  buchenTitel?: string
  onClose: () => void
  kautionAktiv: boolean
  extraGesperrt?: boolean
}) {
  return (
    <>
      <Button variant="secondary" onClick={onClose}>Abbrechen</Button>
      <Button variant="secondary" disabled={fluss.vorschauLaeuft} onClick={fluss.zeigeVorschau}>
        {fluss.vorschauLaeuft ? 'Prüfe…' : 'Vorschau'}
      </Button>
      <Button
        disabled={!fluss.buchenErlaubt || fluss.bucht || !kautionAktiv || !!extraGesperrt}
        title={
          !kautionAktiv ? 'Noch nicht freigegeben'
            : !fluss.vorschau ? 'Zuerst eine aktuelle Vorschau erstellen'
              : !fluss.buchenErlaubt ? 'Zuerst die Bestätigung setzen' : buchenTitel
        }
        onClick={fluss.bucheJetzt}
      >
        {fluss.bucht ? 'Buche…' : buchenText}
      </Button>
    </>
  )
}

// ---------------------------------------------------------------------------
// Eingang, Zinsen, Rückzahlung (ohne Kontoumsatz, mit Begründung; Bankumsätze buchen Sie im E-Banking)
// ---------------------------------------------------------------------------

export type KautionBankArt = 'eingang' | 'zins' | 'rueckzahlung'

const BANK_ART: Record<KautionBankArt, { titel: string; button: string; fehler: string; hinweis: string }> = {
  eingang: {
    titel: 'Kautionseingang erfassen', button: 'Eingang buchen', fehler: 'Der Eingang konnte nicht gebucht werden.',
    hinweis: 'Zahlung des Mieters auf die Kaution: Soll Bank / Haben 1650. Bankumsätze buchen Sie bevorzugt im E-Banking (Art „Mietkaution“); '
      + 'hier nur ohne Kontoumsatz, mit Begründung/Beleg.',
  },
  zins: {
    titel: 'Zinsgutschrift erfassen', button: 'Zinsen buchen', fehler: 'Die Zinsgutschrift konnte nicht gebucht werden.',
    hinweis: 'Zinsen werden netto gutgeschrieben (Soll Bank / Haben 1650); eine einbehaltene Kapitalertragsteuer im Freitext vermerken. '
      + `${ZINS_ABGESCHLOSSEN_HINWEIS} Ein Sammel-Zinsumsatz für mehrere Verträge wird im E-Banking verteilt.`,
  },
  rueckzahlung: {
    titel: 'Rückzahlung an den Mieter', button: 'Rückzahlung buchen', fehler: 'Die Rückzahlung konnte nicht gebucht werden.',
    hinweis: 'Rückzahlung (Soll 1650 / Haben Bank), höchstens bis zum Bestand. In der Abrechnungsphase schließt eine Vollrückzahlung die Kaution '
      + 'automatisch ab. Eine Fehlbuchung korrigieren Sie nicht hiermit, sondern per Storno.',
  },
}

export function KautionBankDialog({ art, kaution, onClose }: { art: KautionBankArt; kaution: MietKautionDetail; onClose: () => void }) {
  const qc = useQueryClient()
  const text = BANK_ART[art]
  const geldkonten = useKautionsGeldkonten(kaution.objekt_id)
  const [bankId, setBankId] = useState('')
  const standardBetrag = art === 'rueckzahlung' ? kaution.bestand : art === 'eingang' ? kaution.offen : ''
  const [betrag, setBetrag] = useState(() => (Number(standardBetrag) > 0 ? betragZuEingabe(standardBetrag) : ''))
  const [datum, setDatum] = useState(heuteIso())
  const [grund, setGrund] = useState('')
  const [kapest, setKapest] = useState('')

  const bank = bankId || vorbelegtesGeldkonto(geldkonten, kaution.anlage_bank_sachkonto_nr)
  const betragNorm = kautionBetragEingabe(betrag)
  const fehlend: string[] = []
  if (!bank) fehlend.push('Bitte ein Bank-Sachkonto wählen.')
  if (betragNorm === null) fehlend.push('Bitte einen gültigen Betrag größer 0 eingeben.')
  if (!datum) fehlend.push('Bitte ein Datum angeben.')
  if (!grund.trim()) fehlend.push('Bitte eine Begründung bzw. den Beleg angeben (ohne Kontoumsatz Pflicht).')

  const eingabe: KautionBankEingabe | null = fehlend.length === 0
    ? { betrag: betragNorm, datum, bank_sachkonto: bank, ohne_kontoumsatz_grund: grund.trim(), ...(art === 'zins' ? { kapest_info: kapest.trim() } : {}) }
    : null
  const schluessel = eingabe ? JSON.stringify([art, eingabe]) : null
  const vorschauFn = { eingang: mietKautionApi.eingangVorschau, zins: mietKautionApi.zinsVorschau, rueckzahlung: mietKautionApi.rueckzahlungVorschau }[art]
  const buchenFn = { eingang: mietKautionApi.eingang, zins: mietKautionApi.zins, rueckzahlung: mietKautionApi.rueckzahlung }[art]

  const fluss = useVorschauFluss({
    schluessel,
    holeVorschau: () => vorschauFn(kaution.id, eingabe!),
    buche: (v) => buchenFn(kaution.id, { ...eingabe!, vorschau_hash: v.vorschau_hash }),
    onErfolg: () => { invalidiereKaution(qc); onClose() },
    buchenFehler: text.fehler,
  })

  return (
    <DialogRahmen
      titel={text.titel} onClose={onClose} breit
      footer={<VorschauFuss fluss={fluss} buchenText={text.button} onClose={onClose} kautionAktiv={kaution.kaution_aktiv} />}
    >
      <KopfZeile k={kaution} />
      {!kaution.kaution_aktiv && <SchalterAusHinweis />}
      <p className="text-xs text-gray-600 bg-blue-50 border border-blue-200 rounded px-3 py-2">{text.hinweis}</p>
      <div className="grid grid-cols-2 gap-3">
        <div>
          <label htmlFor="kb-bank" className={labelCls}>Bank-Sachkonto (18xxx/Kasse) *</label>
          <select id="kb-bank" className={inputCls} value={bank} onChange={e => setBankId(e.target.value)}>
            <option value="">— Konto wählen —</option>
            {geldkonten.map(k => <option key={k.id} value={k.id}>{k.kontonummer} — {k.kontoname}</option>)}
          </select>
        </div>
        <div>
          <label htmlFor="kb-datum" className={labelCls}>Datum *</label>
          <input id="kb-datum" type="date" className={inputCls} value={datum} onChange={e => setDatum(e.target.value)} />
        </div>
        <div>
          <label htmlFor="kb-betrag" className={labelCls}>Betrag (EUR) *</label>
          <input
            id="kb-betrag" type="text" inputMode="decimal" className={inputCls} placeholder="0,00"
            value={betrag} onChange={e => setBetrag(e.target.value)}
          />
        </div>
        {art === 'zins' && (
          <div>
            <label htmlFor="kb-kapest" className={labelCls}>Hinweis Kapitalertragsteuer (Freitext)</label>
            <input
              id="kb-kapest" type="text" maxLength={200} className={inputCls}
              value={kapest} onChange={e => setKapest(e.target.value)}
            />
          </div>
        )}
      </div>
      <div>
        <label htmlFor="kb-grund" className={labelCls}>Begründung / Beleg (ohne Kontoumsatz Pflicht) *</label>
        <textarea id="kb-grund" rows={2} className={inputCls} value={grund} onChange={e => setGrund(e.target.value)} />
      </div>
      {fehlend.length > 0 && (betrag || grund) && (
        <ul className="text-xs text-gray-500 list-disc ml-5" data-testid="kaution-eingabefehler">
          {fehlend.map(f => <li key={f}>{f}</li>)}
        </ul>
      )}
      {fluss.vorschau && <KautionVorschauAnzeige v={fluss.vorschau} />}
      {fluss.veraltet && (
        <p className="text-xs text-amber-700" data-testid="kaution-vorschau-veraltet">
          Die Eingaben wurden geändert – bitte die Vorschau erneut erstellen.
        </p>
      )}
      {fluss.fehler && <FehlerText text={fluss.fehler} />}
    </DialogRahmen>
  )
}

// ---------------------------------------------------------------------------
// Altbestand übernehmen (Eröffnungsbestand)
// ---------------------------------------------------------------------------

export function KautionEroeffnungDialog({ kaution, onClose }: { kaution: MietKautionDetail; onClose: () => void }) {
  const qc = useQueryClient()
  const [betrag, setBetrag] = useState(() => (Number(kaution.offen) > 0 ? betragZuEingabe(kaution.offen) : ''))
  const [stichtag, setStichtag] = useState('')
  const betragNorm = kautionBetragEingabe(betrag)
  const eingabe = betragNorm !== null && stichtag ? { betrag: betragNorm, stichtag } : null
  const fluss = useVorschauFluss({
    schluessel: eingabe ? JSON.stringify(eingabe) : null,
    holeVorschau: () => mietKautionApi.eroeffnungVorschau(kaution.id, eingabe!),
    buche: (v, bestaetigt) => mietKautionApi.eroeffnung(kaution.id, { ...eingabe!, vorschau_hash: v.vorschau_hash, bestaetigt }),
    onErfolg: () => { invalidiereKaution(qc); onClose() },
    buchenFehler: 'Der Eröffnungsbestand konnte nicht gebucht werden.',
  })

  return (
    <DialogRahmen
      titel="Altbestand übernehmen (Eröffnungsbestand)" onClose={onClose} breit
      footer={<VorschauFuss fluss={fluss} buchenText="Eröffnungsbestand buchen" onClose={onClose} kautionAktiv={kaution.kaution_aktiv} />}
    >
      <KopfZeile k={kaution} />
      {!kaution.kaution_aktiv && <SchalterAusHinweis />}
      <div className="rounded border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-900 space-y-1">
        <p>
          Übernimmt einen Kautionsbestand aus dem Altsystem: Soll 90000 (Saldenvorträge) / Haben 1650. Es wird kein Geldeingang gebucht.
          Höchstens ein Eröffnungsbestand je Kaution; eine Korrektur ist nur per Storno und Neuanlage möglich.
        </p>
        <p className="font-medium">Vor der Übernahme den Betrag mit Altsystem und Bank abgleichen.</p>
      </div>
      <div className="grid grid-cols-2 gap-3">
        <div>
          <label htmlFor="ke-betrag" className={labelCls}>Bestand laut Altsystem (EUR) *</label>
          <input
            id="ke-betrag" type="text" inputMode="decimal" className={inputCls} placeholder="0,00"
            value={betrag} onChange={e => setBetrag(e.target.value)}
          />
        </div>
        <div>
          <label htmlFor="ke-stichtag" className={labelCls}>Stichtag (nicht in der Zukunft) *</label>
          <input id="ke-stichtag" type="date" className={inputCls} value={stichtag} onChange={e => setStichtag(e.target.value)} />
        </div>
      </div>
      {fluss.vorschau && <KautionVorschauAnzeige v={fluss.vorschau} />}
      {fluss.vorschau?.bestaetigung_text && (
        <BestaetigungsBox text={fluss.vorschau.bestaetigung_text} checked={fluss.bestaetigt} onChange={fluss.setBestaetigt} />
      )}
      {fluss.veraltet && (
        <p className="text-xs text-amber-700" data-testid="kaution-vorschau-veraltet">
          Die Eingaben wurden geändert – bitte die Vorschau erneut erstellen.
        </p>
      )}
      {fluss.fehler && <FehlerText text={fluss.fehler} />}
    </DialogRahmen>
  )
}

// ---------------------------------------------------------------------------
// Verrechnung / Einbehalt gegen fällige Miet-Posten
// ---------------------------------------------------------------------------

export function KautionVerrechnungDialog({
  kaution, personenkontoId, steuerpflichtig, onClose,
}: { kaution: MietKautionDetail; personenkontoId: string; steuerpflichtig: boolean; onClose: () => void }) {
  const qc = useQueryClient()
  const [betrag, setBetrag] = useState(() => (Number(kaution.bestand) > 0 ? betragZuEingabe(kaution.bestand) : ''))
  const [datum, setDatum] = useState(heuteIso())
  const [gewaehlt, setGewaehlt] = useState<string[]>([])

  const posten = useQuery({
    queryKey: ['miet-sollstellungen', 'offen', personenkontoId],
    queryFn: () => mietSollstellungApi.sollstellungen({ personenkonto: personenkontoId }),
    select: (liste: MietSollstellung[]) => liste.filter(s => (s.status === 'offen' || s.status === 'teilbezahlt') && !s.storniert_am),
  })
  const betragNorm = kautionBetragEingabe(betrag)
  const eingabe = betragNorm !== null && datum
    ? { betrag: betragNorm, datum, sollstellungs_ids: [...gewaehlt].sort() }
    : null
  const sperreUst = steuerpflichtig && !kaution.verrechnung_ust_aktiv
  const fluss = useVorschauFluss({
    schluessel: eingabe ? JSON.stringify(eingabe) : null,
    holeVorschau: () => mietKautionApi.verrechnungVorschau(kaution.id, eingabe!),
    buche: (v, bestaetigt) => mietKautionApi.verrechnung(kaution.id, { ...eingabe!, vorschau_hash: v.vorschau_hash, bestaetigt }),
    onErfolg: () => { invalidiereKaution(qc); onClose() },
    buchenFehler: 'Die Verrechnung konnte nicht gebucht werden.',
  })
  const toggle = (id: string) => setGewaehlt(g => (g.includes(id) ? g.filter(x => x !== id) : [...g, id]))

  return (
    <DialogRahmen
      titel="Kaution verrechnen (Einbehalt)" onClose={onClose} breit
      footer={<VorschauFuss fluss={fluss} buchenText="Verrechnung buchen" onClose={onClose} kautionAktiv={kaution.kaution_aktiv} extraGesperrt={sperreUst} />}
    >
      <KopfZeile k={kaution} />
      {!kaution.kaution_aktiv && <SchalterAusHinweis />}
      {sperreUst && <SchalterAusHinweis text={UST_VERRECHNUNG_HINWEIS} />}
      <div className="rounded border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-900" data-testid="kaution-verrechnung-hinweis">
        {VERRECHNUNG_HINWEIS}
      </div>
      <div className="grid grid-cols-2 gap-3">
        <div>
          <label htmlFor="kv-betrag" className={labelCls}>Verrechnungsbetrag (EUR) *</label>
          <input
            id="kv-betrag" type="text" inputMode="decimal" className={inputCls} placeholder="0,00"
            value={betrag} onChange={e => setBetrag(e.target.value)}
          />
        </div>
        <div>
          <label htmlFor="kv-datum" className={labelCls}>Verrechnungsdatum *</label>
          <input id="kv-datum" type="date" className={inputCls} value={datum} onChange={e => setDatum(e.target.value)} />
        </div>
      </div>
      <div>
        <p className={labelCls}>Zielposten (optional; ohne Auswahl: alle fälligen offenen Posten, älteste zuerst)</p>
        {(posten.data ?? []).length === 0 ? (
          <p className="text-xs text-gray-400">Keine offenen Miet-Posten.</p>
        ) : (
          <div className="border rounded max-h-40 overflow-y-auto divide-y" data-testid="kaution-zielposten">
            {(posten.data ?? []).map(s => (
              <label key={s.id} className="flex items-center gap-2 px-2 py-1.5 text-xs cursor-pointer hover:bg-gray-50">
                <input type="checkbox" checked={gewaehlt.includes(s.id)} onChange={() => toggle(s.id)} aria-label={`Posten ${s.opos_nr}`} />
                <span className="font-mono">{s.opos_nr}</span>
                <span>{SOLLSTELLUNG_TYP_LABEL[s.typ] ?? s.typ}</span>
                <span className="text-gray-500">fällig {kautionDatum(s.faellig_am)}</span>
                <span className="ml-auto tabular-nums">{kautionEuro(Number(s.summe_brutto) - Number(s.ist_betrag))}</span>
              </label>
            ))}
          </div>
        )}
      </div>
      {fluss.vorschau && <KautionVorschauAnzeige v={fluss.vorschau} />}
      {fluss.vorschau?.bestaetigung_text && (
        <BestaetigungsBox text={fluss.vorschau.bestaetigung_text} checked={fluss.bestaetigt} onChange={fluss.setBestaetigt} />
      )}
      {fluss.veraltet && (
        <p className="text-xs text-amber-700" data-testid="kaution-vorschau-veraltet">
          Die Eingaben wurden geändert – bitte die Vorschau erneut erstellen.
        </p>
      )}
      {fluss.fehler && <FehlerText text={fluss.fehler} />}
    </DialogRahmen>
  )
}

// ---------------------------------------------------------------------------
// Phase wechseln (keine Buchung, keine Vorschau im Backend: Bestätigung mit Hinweisen)
// ---------------------------------------------------------------------------

export function KautionPhaseDialog({ kaution, ziel, onClose }: { kaution: MietKautionDetail; ziel: KautionPhase; onClose: () => void }) {
  const qc = useQueryClient()
  const [fehler, setFehler] = useState<string | null>(null)
  const mut = useMutation({
    mutationFn: () => mietKautionApi.phase(kaution.id, ziel),
    onSuccess: () => { invalidiereKaution(qc); onClose() },
    onError: (e: unknown) => setFehler(kautionFehlertext(apiFehler(e, 'Die Phase konnte nicht gewechselt werden.'), fehlerStatus(e))),
  })
  return (
    <DialogRahmen
      titel={`Phase wechseln: ${PHASE_LABEL[ziel]}`} onClose={onClose}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>Abbrechen</Button>
          <Button disabled={!kaution.kaution_aktiv || mut.isPending} onClick={() => { setFehler(null); mut.mutate() }}>
            {mut.isPending ? 'Wechsle…' : 'Phase wechseln'}
          </Button>
        </>
      }
    >
      <KopfZeile k={kaution} />
      {!kaution.kaution_aktiv && <SchalterAusHinweis />}
      <p className="text-sm text-gray-800" data-testid="kaution-phase-wechsel">
        {PHASE_LABEL[kaution.phase]} → <span className="font-semibold">{PHASE_LABEL[ziel]}</span>. Der Wechsel erzeugt keine Buchung.
      </p>
      <p className="text-xs text-gray-600">{PHASE_HINWEIS_VERRECHNUNG}</p>
      {ziel === 'abgeschlossen' && (
        <p className="text-xs text-red-700">Der Abschluss ist endgültig und nur bei Bestand 0 möglich.</p>
      )}
      {(kaution.phasen_hinweise ?? []).map(h => <p key={h.code} className="text-xs text-amber-800">{h.text}</p>)}
      {fehler && <FehlerText text={fehler} />}
    </DialogRahmen>
  )
}

// ---------------------------------------------------------------------------
// Stornieren
// ---------------------------------------------------------------------------

function stornoZusatz(b: KautionBewegung): string | null {
  if (b.typ === 'verrechnung') return 'Die Verrechnung wird atomar mit der zugehörigen Mietzahlung storniert: die getilgten Miet-Posten sind danach wieder offen.'
  if (b.typ === 'eingang' && b.split_miet_zahlung_id) return 'Dieser Eingang stammt aus einer aufgeteilten Überweisung: Kautionsanteil und Mietanteil werden nur gemeinsam storniert.'
  if (b.typ === 'zins' && b.kontoumsatz_id) return 'Gehört der Zins zu einer Sammelverteilung, werden alle Anteile dieses Kontoumsatzes gemeinsam storniert.'
  if (b.kontoumsatz_id) return 'Der verknüpfte Kontoumsatz wird wieder zur Buchung freigegeben.'
  return null
}

export function KautionStornoDialog({
  kaution, bewegung, onClose,
}: { kaution: MietKautionDetail; bewegung: KautionBewegung; onClose: () => void }) {
  const qc = useQueryClient()
  const [grund, setGrund] = useState('')
  const [fehler, setFehler] = useState<string | null>(null)
  const zusatz = stornoZusatz(bewegung)
  const mut = useMutation({
    mutationFn: () => mietKautionApi.stornieren(kaution.id, bewegung.id, grund.trim()),
    onSuccess: () => { invalidiereKaution(qc); onClose() },
    onError: (e: unknown) => setFehler(kautionFehlertext(apiFehler(e, 'Die Bewegung konnte nicht storniert werden.'), fehlerStatus(e))),
  })
  return (
    <DialogRahmen
      titel="Kautionsbewegung stornieren" onClose={onClose}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>Abbrechen</Button>
          <Button
            variant="danger" disabled={!grund.trim() || !kaution.kaution_aktiv || mut.isPending}
            onClick={() => { setFehler(null); mut.mutate() }}
          >
            {mut.isPending ? 'Storniere…' : 'Stornieren'}
          </Button>
        </>
      }
    >
      <KopfZeile k={kaution} />
      {!kaution.kaution_aktiv && <SchalterAusHinweis />}
      <p className="text-sm text-gray-800" data-testid="kaution-storno-bewegung">
        {BEWEGUNG_TYP_LABEL[bewegung.typ]} vom {kautionDatum(bewegung.datum)} über{' '}
        <span className="font-semibold">{bewegungsBetragText(bewegung.betrag)}</span>
      </p>
      <p className="text-xs text-amber-900 bg-amber-50 border border-amber-300 rounded px-3 py-2" data-testid="kaution-storno-hinweis">{STORNO_HINWEIS}</p>
      {zusatz && <p className="text-xs text-gray-600">{zusatz}</p>}
      <div>
        <label htmlFor="ks-grund" className={labelCls}>Begründung (Pflichtfeld)</label>
        <textarea id="ks-grund" rows={3} className={inputCls} value={grund} onChange={e => setGrund(e.target.value)} />
      </div>
      {fehler && <FehlerText text={fehler} />}
    </DialogRahmen>
  )
}
