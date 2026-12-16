import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { vorsteuerSchluesselApi } from '../../api/vorsteuerSchluessel'
import type {
  SchluesselArt, SchluesselBerechnung, SchluesselEinheit, SchluesselMethode, VorsteuerSchluessel,
} from '../../api/vorsteuerSchluessel'
import { apiFehler } from '../../api/fehler'
import { Badge } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { DialogRahmen, FehlerText } from '../../components/DialogRahmen'
import { formatQuote } from '../rechnungen/vorsteuerHilfen'
import { datumDe } from './ustVoranmeldungHilfen'
import {
  ART_LABEL, BANNER_FLAG_AUS, ENDGUELTIG_NICHT_MOEGLICH_TEXT, ERSETZEN_HINWEIS, FLAG_AUS_FORMULAR_HINWEIS, HERKUNFT_LABEL,
  METHODEN_MANUELL, METHODE_LABEL, MIN_BEGRUENDUNG, MODUS_LABEL, SCHLUESSEL_STATUS_LABEL, SCHLUESSEL_STORNO_HINWEIS, VST_QUERY,
  begruendungAusreichend, begruendungLaenge, formatZahl, jahrAbgelaufen, methodeLabel, normalisiereQuote,
} from './vorsteuerAufteilungHilfen'
import { Erfolg, HindernisBox, HinweisBox, inputCls, labelCls, statusVon, th, thR, vonAm } from './VorsteuerAufteilungBausteine'

// ---------------------------------------------------------------------------
// Abfragen (die Seite nutzt die Vorschau auch für das Freischaltungs-Banner)
// ---------------------------------------------------------------------------

export function useSchluesselVorschau(objektId: string, jahr: number, art: SchluesselArt, enabled = true) {
  return useQuery({
    queryKey: [VST_QUERY, 'schluessel-vorschau', objektId, jahr, art],
    queryFn: () => vorsteuerSchluesselApi.vorschau({ objekt: objektId, jahr, art }),
    enabled,
    retry: false,
    staleTime: 0,
  })
}

function useSchluesselListe(objektId: string, jahr: number) {
  return useQuery({
    queryKey: [VST_QUERY, 'schluessel-liste', objektId, jahr],
    queryFn: () => vorsteuerSchluesselApi.liste({ objekt: objektId, jahr }),
    retry: false,
  })
}

// ---------------------------------------------------------------------------
// Berechnungsgrundlage
// ---------------------------------------------------------------------------

export function EinheitenTabelle({ einheiten }: { einheiten: SchluesselEinheit[] }) {
  if (einheiten.length === 0) return <p className="text-xs text-gray-500">Keine Einheiten in der Berechnung.</p>
  return (
    <div className="border rounded overflow-x-auto">
      <table className="w-full text-xs" aria-label="Einheiten der Flächenquote">
        <thead className="bg-gray-50">
          <tr>
            <th className={th}>Einheit</th>
            <th className={th}>Flächen-Nr.</th>
            <th className={thR}>Fläche</th>
            <th className={th}>Quelle</th>
            <th className={thR}>steuerpflichtige Tage</th>
            <th className={thR}>Tage im Jahr</th>
            <th className={thR}>ohne Steuerpflicht (steuerfrei/Leerstand)</th>
          </tr>
        </thead>
        <tbody>
          {einheiten.map(e => (
            <tr key={e.einheit_id} className="border-t" data-testid="vst-einheit">
              <td className="px-2 py-1">{e.einheit_nr}</td>
              <td className="px-2 py-1">{e.flaechennummer || '—'}</td>
              <td className="px-2 py-1 text-right tabular-nums">{formatZahl(e.flaeche, 4)}</td>
              <td className="px-2 py-1">{e.flaeche_quelle === 'jahr' ? 'Wert des Jahres' : e.flaeche_quelle === 'zeitlos' ? 'zeitloser Wert' : e.flaeche_quelle}</td>
              <td className="px-2 py-1 text-right tabular-nums">{e.steuerpflichtige_tage}</td>
              <td className="px-2 py-1 text-right tabular-nums">{e.tage}</td>
              <td className="px-2 py-1 text-right tabular-nums">{e.tage - e.steuerpflichtige_tage}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function BerechnungAnzeige({ b }: { b: SchluesselBerechnung }) {
  return (
    <div className="space-y-2" data-testid="vst-berechnung">
      <dl className="grid grid-cols-2 md:grid-cols-4 gap-x-6 gap-y-2 text-sm">
        <div>
          <dt className="text-xs text-gray-500">Gesamtquote</dt>
          <dd className="font-semibold tabular-nums" data-testid="vst-berechnung-quote">{b.quote == null ? 'nicht berechenbar' : formatQuote(b.quote)}</dd>
        </div>
        <div>
          <dt className="text-xs text-gray-500">Modus</dt>
          <dd>{MODUS_LABEL[b.modus] ?? b.modus}{b.stichtag ? `, Stichtag ${datumDe(b.stichtag)}` : ''}</dd>
        </div>
        <div>
          <dt className="text-xs text-gray-500">Σ Fläche × steuerpflichtige Tage</dt>
          <dd className="tabular-nums">{formatZahl(b.flaeche_steuerpflichtig_tage)}</dd>
        </div>
        <div>
          <dt className="text-xs text-gray-500">Σ Fläche × Tage (gesamt)</dt>
          <dd className="tabular-nums">{formatZahl(b.flaeche_gesamt_tage)}</dd>
        </div>
      </dl>
      {b.flaechenschluessel && (
        <p className="text-xs text-gray-600">
          Flächenschlüssel: {b.flaechenschluessel.schluessel} {b.flaechenschluessel.bezeichnung}
        </p>
      )}
      <EinheitenTabelle einheiten={b.einheiten} />
    </div>
  )
}

// ---------------------------------------------------------------------------
// Feststellen
// ---------------------------------------------------------------------------

type Modus = 'auto' | 'manuell'

function FeststellenDialog({
  objektId, jahr, startArt, aktive, onClose, onErfolg,
}: {
  objektId: string; jahr: number; startArt: SchluesselArt
  aktive: Record<SchluesselArt, VorsteuerSchluessel | undefined>
  onClose: () => void; onErfolg: (s: VorsteuerSchluessel) => void
}) {
  const qc = useQueryClient()
  const endgueltigErlaubt = jahrAbgelaufen(jahr)
  const [art, setArt] = useState<SchluesselArt>(startArt === 'endgueltig' && !endgueltigErlaubt ? 'vorlaeufig' : startArt)
  const [modus, setModus] = useState<Modus>('auto')
  const [manuelleMethode, setManuelleMethode] = useState<SchluesselMethode>('flaeche_manuell')
  const [quote, setQuote] = useState('')
  const [begruendung, setBegruendung] = useState('')
  const [fehler, setFehler] = useState<string | null>(null)
  const vorschauQ = useSchluesselVorschau(objektId, jahr, art)
  const v = vorschauQ.data

  const mut = useMutation({
    mutationFn: () => vorsteuerSchluesselApi.feststellen(
      modus === 'auto'
        // Automatisch: KEINE Quote senden — der Server berechnet neu.
        ? { objekt: objektId, jahr, art, methode: 'flaeche' }
        : {
          objekt: objektId, jahr, art, methode: manuelleMethode,
          quote: normalisiereQuote(quote) ?? quote, begruendung: begruendung.trim(),
        },
    ),
    onSuccess: s => { qc.invalidateQueries({ queryKey: [VST_QUERY] }); onErfolg(s) },
    onError: (e: unknown) => {
      setFehler(apiFehler(e, 'Der Schlüssel konnte nicht festgestellt werden.'))
      // Zustandskonflikt: die Anzeige neu laden (Text bleibt unverändert stehen).
      if (statusVon(e) === 409) qc.invalidateQueries({ queryKey: [VST_QUERY] })
    },
  })

  const quoteText = normalisiereQuote(quote)
  const vorhanden = aktive[art]
  const blockiert = v ? v.feststellung_hindernisse : []
  const autoMoeglich = !!v && v.berechnung.berechenbar
  const eingabeOk = modus === 'auto'
    ? autoMoeglich
    : quoteText !== null && begruendungAusreichend(begruendung)
  const kannSenden = eingabeOk && blockiert.length === 0 && !mut.isPending

  return (
    <DialogRahmen
      titel="Schlüssel feststellen"
      onClose={onClose}
      breit
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>Abbrechen</Button>
          <Button disabled={!kannSenden} onClick={() => { setFehler(null); mut.mutate() }}>
            {mut.isPending ? 'Stelle fest…' : 'Schlüssel feststellen'}
          </Button>
        </>
      }
    >
      <p className="text-sm text-gray-700">Jahr <span className="font-semibold">{jahr}</span></p>

      <div>
        <label htmlFor="vst-art" className={labelCls}>Art</label>
        <select
          id="vst-art" className={inputCls} value={art}
          onChange={e => { setArt(e.target.value as SchluesselArt); setFehler(null) }}
        >
          <option value="vorlaeufig">{ART_LABEL.vorlaeufig} (Prognose, für die Freigabe im Jahr)</option>
          <option value="endgueltig" disabled={!endgueltigErlaubt}>
            {ART_LABEL.endgueltig} (Ist, Grundlage des Jahresausgleichs){endgueltigErlaubt ? '' : ' — noch nicht möglich'}
          </option>
        </select>
        {!endgueltigErlaubt && <p className="text-xs text-gray-500 mt-1" data-testid="vst-endgueltig-hinweis">{ENDGUELTIG_NICHT_MOEGLICH_TEXT}</p>}
      </div>

      <fieldset className="space-y-1">
        <legend className={labelCls}>Methode</legend>
        <label className="flex items-center gap-2 text-sm text-gray-800">
          <input type="radio" name="vst-modus" checked={modus === 'auto'} onChange={() => { setModus('auto'); setFehler(null) }} />
          Automatisch (Flächenquote; der Server berechnet beim Feststellen neu)
        </label>
        <label className="flex items-center gap-2 text-sm text-gray-800">
          <input type="radio" name="vst-modus" checked={modus === 'manuell'} onChange={() => { setModus('manuell'); setFehler(null) }} />
          Manuell (eigene Quote mit Begründung)
        </label>
      </fieldset>

      {vorschauQ.isLoading && <p className="text-sm text-gray-500">Lade Berechnung…</p>}
      {vorschauQ.isError && <FehlerText text={apiFehler(vorschauQ.error, 'Die Berechnung konnte nicht geladen werden.')} />}

      {v && !v.anteilig_freigeschaltet && (
        <div className="rounded border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-900" data-testid="vst-flag-aus-formular">
          <p className="font-semibold">{BANNER_FLAG_AUS}</p>
          <p>{FLAG_AUS_FORMULAR_HINWEIS}</p>
        </div>
      )}
      <HindernisBox titel="Feststellen nicht möglich" hindernisse={blockiert} testid="vst-feststellen-hindernisse" />

      {modus === 'auto' && v && (
        <div className="border rounded px-3 py-2 space-y-1" data-testid="vst-auto-vorschau">
          {autoMoeglich ? (
            <p className="text-sm">
              Berechnete Quote: <span className="font-semibold tabular-nums" data-testid="vst-auto-quote">{formatQuote(v.berechnung.quote)}</span>
              <span className="text-xs text-gray-500"> — wird beim Feststellen vom Server neu berechnet und übernommen.</span>
            </p>
          ) : (
            <HindernisBox titel="Keine automatische Quote möglich" hindernisse={v.berechnung.hindernisse} testid="vst-auto-hindernisse" />
          )}
          <HinweisBox titel="Hinweise zur Berechnung" hinweise={v.berechnung.hinweise} testid="vst-auto-hinweise" />
        </div>
      )}

      {modus === 'manuell' && (
        <div className="space-y-3">
          <div className="flex flex-wrap gap-4">
            <div>
              <label htmlFor="vst-methode" className={labelCls}>Schlüsselart</label>
              <select id="vst-methode" className={inputCls} value={manuelleMethode} onChange={e => setManuelleMethode(e.target.value as SchluesselMethode)}>
                {METHODEN_MANUELL.map(m => <option key={m} value={m}>{METHODE_LABEL[m]}</option>)}
              </select>
            </div>
            <div>
              <label htmlFor="vst-quote" className={labelCls}>Quote in % (0–100, zwei Nachkommastellen)</label>
              <input
                id="vst-quote" inputMode="decimal" className={`${inputCls} w-32 text-right`} value={quote}
                onChange={e => setQuote(e.target.value)} placeholder="z. B. 40,00"
              />
              {quote.trim() !== '' && quoteText === null && (
                <p className="text-xs text-red-600 mt-1" data-testid="vst-quote-ungueltig">Bitte eine Quote zwischen 0 und 100 mit höchstens zwei Nachkommastellen eingeben.</p>
              )}
            </div>
          </div>
          <div>
            <label htmlFor="vst-begruendung" className={labelCls}>Begründung (Pflichtfeld, mindestens {MIN_BEGRUENDUNG} Zeichen)</label>
            <textarea
              id="vst-begruendung" rows={3} className={`${inputCls} w-full`} value={begruendung}
              onChange={e => setBegruendung(e.target.value)}
            />
            <p
              className={`text-xs mt-0.5 ${begruendungAusreichend(begruendung) ? 'text-gray-500' : 'text-red-600'}`}
              data-testid="vst-begruendung-zaehler"
            >
              {begruendungLaenge(begruendung)} / {MIN_BEGRUENDUNG} Zeichen
            </p>
          </div>
        </div>
      )}

      {vorhanden && (
        <p className="text-xs text-amber-800 bg-amber-50 border border-amber-200 rounded px-3 py-2" data-testid="vst-ersetzen-hinweis">
          Aktiv ist bereits ein {ART_LABEL[art].toLowerCase()}er Schlüssel mit {formatQuote(vorhanden.quote)}. {ERSETZEN_HINWEIS}
        </p>
      )}
      {fehler && <FehlerText text={fehler} />}
    </DialogRahmen>
  )
}

// ---------------------------------------------------------------------------
// Storno
// ---------------------------------------------------------------------------

function SchluesselStornoDialog({ schluessel, onClose, onErfolg }: {
  schluessel: VorsteuerSchluessel; onClose: () => void; onErfolg: () => void
}) {
  const qc = useQueryClient()
  const [grund, setGrund] = useState('')
  const [fehler, setFehler] = useState<string | null>(null)
  const mut = useMutation({
    mutationFn: () => vorsteuerSchluesselApi.stornieren(schluessel.id, grund.trim()),
    onSuccess: () => { qc.invalidateQueries({ queryKey: [VST_QUERY] }); onErfolg() },
    onError: (e: unknown) => {
      setFehler(apiFehler(e, 'Der Schlüssel konnte nicht storniert werden.'))
      if (statusVon(e) === 409) qc.invalidateQueries({ queryKey: [VST_QUERY] })
    },
  })
  return (
    <DialogRahmen
      titel="Schlüssel stornieren"
      onClose={onClose}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>Abbrechen</Button>
          <Button variant="danger" disabled={grund.trim().length === 0 || mut.isPending} onClick={() => { setFehler(null); mut.mutate() }}>
            {mut.isPending ? 'Storniere…' : 'Schlüssel stornieren'}
          </Button>
        </>
      }
    >
      <p className="text-sm text-gray-700">
        {ART_LABEL[schluessel.art]}er Schlüssel {schluessel.jahr}: <span className="font-semibold">{formatQuote(schluessel.quote)}</span>
      </p>
      <p className="text-xs text-gray-500">{SCHLUESSEL_STORNO_HINWEIS}</p>
      <div>
        <label htmlFor="vst-storno-grund" className={labelCls}>Begründung (Pflichtfeld)</label>
        <textarea id="vst-storno-grund" rows={3} className={`${inputCls} w-full`} value={grund} onChange={e => setGrund(e.target.value)} />
      </div>
      {fehler && <FehlerText text={fehler} />}
    </DialogRahmen>
  )
}

// ---------------------------------------------------------------------------
// Anzeige der Schlüssel
// ---------------------------------------------------------------------------

function SchluesselKarte({ art, schluessel, onFeststellen, onStorno }: {
  art: SchluesselArt; schluessel: VorsteuerSchluessel | undefined; onFeststellen: () => void; onStorno: () => void
}) {
  return (
    <div className="bg-white border rounded-lg p-4 space-y-2" data-testid={`vst-schluessel-${art}`}>
      <div className="flex items-start justify-between gap-2">
        <h3 className="text-sm font-semibold text-gray-800">{ART_LABEL[art]}er Schlüssel</h3>
        {schluessel && <Badge value={schluessel.status} label={SCHLUESSEL_STATUS_LABEL[schluessel.status]} />}
      </div>
      {!schluessel ? (
        <p className="text-sm text-gray-500" data-testid={`vst-schluessel-${art}-leer`}>Noch nicht festgestellt.</p>
      ) : (
        <div className="space-y-1">
          <p className="text-2xl font-bold tabular-nums text-gray-900" data-testid={`vst-schluessel-${art}-quote`}>{formatQuote(schluessel.quote)}</p>
          <p className="text-xs text-gray-600">
            Herkunft: {HERKUNFT_LABEL[schluessel.herkunft]} · Methode: {methodeLabel(schluessel.methode)}
          </p>
          {schluessel.flaeche_gesamt_tage != null && (
            <p className="text-xs text-gray-600">
              Σ Fläche × steuerpflichtige Tage {formatZahl(schluessel.flaeche_steuerpflichtig_tage)} von {formatZahl(schluessel.flaeche_gesamt_tage)}
            </p>
          )}
          {schluessel.begruendung && <p className="text-xs text-gray-700 whitespace-pre-line">Begründung: {schluessel.begruendung}</p>}
          <p className="text-xs text-gray-500">
            Festgestellt {datumDe(schluessel.festgestellt_am)}, erfasst {vonAm(schluessel.erstellt_von_name, schluessel.erstellt_am)}
          </p>
          {(schluessel.grundlage.einheiten?.length ?? 0) > 0 && (
            <details className="text-xs">
              <summary className="cursor-pointer text-gray-600">Berechnungsgrundlage zum Zeitpunkt der Feststellung</summary>
              <div className="mt-1"><EinheitenTabelle einheiten={schluessel.grundlage.einheiten ?? []} /></div>
            </details>
          )}
        </div>
      )}
      <div className="flex gap-2 pt-1">
        <Button size="sm" variant="secondary" onClick={onFeststellen}>
          {schluessel ? 'Neu feststellen (ersetzen)' : `${ART_LABEL[art]}en Schlüssel feststellen`}
        </Button>
        {schluessel && <Button size="sm" variant="danger" onClick={onStorno}>Schlüssel stornieren</Button>}
      </div>
    </div>
  )
}

function Versionshistorie({ eintraege }: { eintraege: VorsteuerSchluessel[] }) {
  const [offen, setOffen] = useState(false)
  return (
    <section data-testid="vst-historie">
      <button
        type="button" className="text-sm font-semibold text-gray-800 flex items-center gap-1" aria-expanded={offen}
        onClick={() => setOffen(o => !o)}
      >
        <span aria-hidden>{offen ? '▾' : '▸'}</span> Versionshistorie ({eintraege.length})
      </button>
      {offen && (eintraege.length === 0 ? (
        <p className="text-xs text-gray-500 mt-1">Keine ersetzten oder stornierten Schlüssel.</p>
      ) : (
        <div className="border rounded overflow-x-auto mt-2 bg-white">
          <table className="w-full text-xs" aria-label="Versionshistorie der Schlüssel">
            <thead className="bg-gray-50">
              <tr>
                <th className={th}>Art</th>
                <th className={thR}>Quote</th>
                <th className={th}>Herkunft / Methode</th>
                <th className={th}>Status</th>
                <th className={th}>Erfasst</th>
                <th className={th}>Begründung / Storno</th>
              </tr>
            </thead>
            <tbody>
              {eintraege.map(s => (
                <tr key={s.id} className="border-t align-top" data-testid="vst-historie-zeile" data-status={s.status}>
                  <td className="px-2 py-1">{ART_LABEL[s.art]}</td>
                  <td className="px-2 py-1 text-right tabular-nums">{formatQuote(s.quote)}</td>
                  <td className="px-2 py-1">{HERKUNFT_LABEL[s.herkunft]} · {methodeLabel(s.methode)}</td>
                  <td className="px-2 py-1"><Badge value={s.status} label={SCHLUESSEL_STATUS_LABEL[s.status]} /></td>
                  <td className="px-2 py-1">{datumDe(s.festgestellt_am)} {vonAm(s.erstellt_von_name, s.erstellt_am)}</td>
                  <td className="px-2 py-1 whitespace-pre-line">
                    {s.begruendung}
                    {s.status === 'storniert' && (
                      <span className="block text-red-700" data-testid="vst-historie-storno">
                        Storniert {vonAm(s.storniert_von_name, s.storniert_am)}: {s.storno_grund}
                      </span>
                    )}
                    {s.status === 'ersetzt' && <span className="block text-gray-500">durch einen neueren Schlüssel ersetzt</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ))}
    </section>
  )
}

// ---------------------------------------------------------------------------
// Abschnitt
// ---------------------------------------------------------------------------

export function SchluesselBereich({ objektId, jahr }: { objektId: string; jahr: number }) {
  const listeQ = useSchluesselListe(objektId, jahr)
  const [grundlageArt, setGrundlageArt] = useState<SchluesselArt>('vorlaeufig')
  const grundlageQ = useSchluesselVorschau(objektId, jahr, grundlageArt)
  const [dialogArt, setDialogArt] = useState<SchluesselArt | null>(null)
  const [storno, setStorno] = useState<VorsteuerSchluessel | null>(null)
  const [meldung, setMeldung] = useState<string | null>(null)

  const liste = listeQ.data ?? []
  const aktive: Record<SchluesselArt, VorsteuerSchluessel | undefined> = {
    vorlaeufig: liste.find(s => s.art === 'vorlaeufig' && s.status === 'aktiv'),
    endgueltig: liste.find(s => s.art === 'endgueltig' && s.status === 'aktiv'),
  }
  const historie = liste.filter(s => s.status !== 'aktiv')
  const g = grundlageQ.data

  return (
    <div className="space-y-4" data-testid="vst-schluessel-bereich">
      <div className="flex items-center gap-2">
        <p className="text-sm text-gray-600">
          Der Vorsteuerschlüssel legt fest, welcher Anteil der Vorsteuer aus Gemeinkosten gemischt genutzter Objekte abziehbar ist
          (§ 15 Abs. 4 UStG). Er hat keine Buchungswirkung; die endgültige Quote ist die Grundlage des Jahresausgleichs.
        </p>
        <Button className="ml-auto shrink-0" onClick={() => { setMeldung(null); setDialogArt('vorlaeufig') }}>Schlüssel feststellen</Button>
      </div>

      {meldung && <Erfolg testid="vst-schluessel-meldung">{meldung}</Erfolg>}
      {listeQ.isLoading && <p className="text-sm text-gray-500">Lade Schlüssel…</p>}
      {listeQ.isError && <FehlerText text={apiFehler(listeQ.error, 'Die Schlüssel konnten nicht geladen werden.')} />}

      {listeQ.data && (
        <div className="grid md:grid-cols-2 gap-4">
          {(['vorlaeufig', 'endgueltig'] as SchluesselArt[]).map(art => (
            <SchluesselKarte
              key={art} art={art} schluessel={aktive[art]}
              onFeststellen={() => { setMeldung(null); setDialogArt(art) }}
              onStorno={() => { setMeldung(null); setStorno(aktive[art]!) }}
            />
          ))}
        </div>
      )}

      {listeQ.data && <Versionshistorie eintraege={historie} />}

      <section className="space-y-2 border rounded-lg bg-white p-4" data-testid="vst-grundlage">
        <div className="flex items-end gap-3">
          <h3 className="text-sm font-semibold text-gray-800">Berechnungsgrundlage {jahr}</h3>
          <div className="ml-auto">
            <label htmlFor="vst-grundlage-art" className={labelCls}>Berechnung für</label>
            <select id="vst-grundlage-art" className={inputCls} value={grundlageArt} onChange={e => setGrundlageArt(e.target.value as SchluesselArt)}>
              <option value="vorlaeufig">Vorläufiger Schlüssel (Prognose)</option>
              <option value="endgueltig">Endgültiger Schlüssel (Ist)</option>
            </select>
          </div>
        </div>
        {grundlageQ.isLoading && <p className="text-sm text-gray-500">Lade Berechnung…</p>}
        {grundlageQ.isError && <FehlerText text={apiFehler(grundlageQ.error, 'Die Berechnung konnte nicht geladen werden.')} />}
        {g && (
          <>
            <BerechnungAnzeige b={g.berechnung} />
            <HindernisBox titel="Keine automatische Quote möglich" hindernisse={g.berechnung.hindernisse} testid="vst-berechnung-hindernisse" />
            <HindernisBox titel="Feststellen derzeit nicht möglich" hindernisse={g.feststellung_hindernisse} testid="vst-grundlage-feststellung-hindernisse" />
            <HinweisBox titel="Hinweise zur Berechnung" hinweise={g.berechnung.hinweise} testid="vst-berechnung-hinweise" />
            {grundlageArt === 'vorlaeufig' && (
              <p className="text-xs text-gray-600" data-testid="vst-vorschlag">
                Vorschlag für die vorläufige Quote (konservatives Minimum): <span className="font-semibold">{formatQuote(g.vorschlag.vorschlag)}</span>
                {' '}— Prognose {formatQuote(g.vorschlag.prognose_quote)}, Endquote Vorjahr {formatQuote(g.vorschlag.vorjahr_endquote)}.
              </p>
            )}
          </>
        )}
      </section>

      {dialogArt && (
        <FeststellenDialog
          objektId={objektId} jahr={jahr} startArt={dialogArt} aktive={aktive}
          onClose={() => setDialogArt(null)}
          onErfolg={s => {
            setDialogArt(null)
            setMeldung(`${ART_LABEL[s.art]}er Schlüssel ${s.jahr} mit ${formatQuote(s.quote)} festgestellt.`)
          }}
        />
      )}
      {storno && (
        <SchluesselStornoDialog
          schluessel={storno} onClose={() => setStorno(null)}
          onErfolg={() => { setMeldung(`${ART_LABEL[storno.art]}er Schlüssel ${storno.jahr} storniert.`); setStorno(null) }}
        />
      )}
    </div>
  )
}
