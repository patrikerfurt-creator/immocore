import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { buchhaltungApi } from '../../../api/buchhaltung'
import {
  mietGuthabenAuszahlungApi, type AuszahlungEingabe, type AuszahlungVorschau, type MietGuthabenAuszahlung,
} from '../../../api/mietGuthabenAuszahlung'
import { Button } from '../../../components/ui/Button'
import { DialogRahmen, FehlerText } from '../../../components/DialogRahmen'
import type { BankBuchung, PersonenkontoSaldo } from '../../../types'
import { useKautionsGeldkonten } from '../MietKautionBausteine'
import { istMieterkonto, neueUuid } from '../mieterkonto'
import { betragZuEingabe, heuteIso, kautionDatum, kautionEuro } from '../mietKaution'
import {
  AuszahlungVorschauAnzeige, GA_QUERY, SchalterSperrBanner, gaInputCls as inputCls, gaLabelCls as labelCls, invalidiereGuthabenAuszahlung,
  useOffeneKontoumsaetze,
} from './GuthabenAuszahlungBausteine'
import {
  DOKUMENTATION_HINWEIS, MIN_BEGRUENDUNG, OHNE_KONTOUMSATZ_HINWEIS, UST_VERTRAG_HINWEIS, auszahlungFehlertext, ausgangsKandidaten,
  baueAuszahlungEingabe, bestaetigungText, istVeraltet, schalterFrei, vorschauBuchbar, zeigeAbweichenderEmpfaenger, zeigeTrotzOffenePosten,
  type AuszahlungFormular,
} from './guthabenAuszahlung'

/** Konto, das im Auszahlungsdialog nie als Quelle dient (Treuhand-Kautionskonto; das Backend sperrt es ebenfalls). */
const KAUTIONSKONTO = '18100'

interface Props {
  objektId: string
  /** Einstieg vom Mieterkonto: Konto steht fest, der Kontoumsatz wird gewählt (oder „ohne Kontoumsatz“). */
  konto?: PersonenkontoSaldo
  /** Einstieg aus dem E-Banking: der ausgehende Kontoumsatz steht fest, das Mieterkonto wird gewählt (Kandidaten mit IBAN-Treffer). */
  kontoumsatz?: BankBuchung
  /** Guthaben des Mieterkontos laut Kontoauszug (Vorbelegung und Obergrenze ohne Kontoumsatz). */
  guthaben?: number | null
  onClose: () => void
  onErfolg?: (auszahlung: MietGuthabenAuszahlung) => void
}

/**
 * Guthaben auszahlen: Beleg (ausgehender Kontoumsatz oder ohne Kontoumsatz mit Pflichtbegründung), Betrag, Datum, Pflicht-Vorschau
 * mit Hash, Bestätigung, Buchen. Ist die Auszahlung auf diesem System nicht freigegeben (`schalter.frei` false), zeigt der Dialog nur
 * das Sperrbanner mit dem Grund: Vorschau geht, Buchen nicht — es gibt keine Umgehung. Ein veralteter Hash (409) lädt die Vorschau neu.
 */
export function GuthabenAuszahlungDialog({ objektId, konto, kontoumsatz, guthaben = null, onClose, onErfolg }: Props) {
  const qc = useQueryClient()
  // Ein Schlüssel je Dialogöffnung: erneutes Absenden (Doppelklick/Wiederholung nach Fehler) bucht nicht doppelt.
  const [idempotenz] = useState(() => neueUuid())
  const festerUmsatz = !!kontoumsatz
  const [f, setF] = useState<AuszahlungFormular>({
    personenkontoId: konto?.id ?? '',
    modus: 'kontoumsatz',
    kontoumsatzId: kontoumsatz?.id ?? '',
    bankSachkontoId: '',
    grund: '',
    betrag: guthaben && guthaben > 0 ? betragZuEingabe(guthaben.toFixed(2)) : '',
    datum: heuteIso(),
    trotzOffenePosten: false,
    abweichendeBegruendung: '',
  })
  const [anderesKonto, setAnderesKonto] = useState(false)
  const [vorschau, setVorschau] = useState<{ schluessel: string; daten: AuszahlungVorschau } | null>(null)
  const [letzte, setLetzte] = useState<AuszahlungVorschau | null>(null)
  const [bestaetigtFuer, setBestaetigtFuer] = useState<string | null>(null)
  const [fehler, setFehler] = useState<string | null>(null)
  const [info, setInfo] = useState<string | null>(null)
  const upd = (p: Partial<AuszahlungFormular>) => setF(s => ({ ...s, ...p }))

  // --- Daten
  const geldkonten = useKautionsGeldkonten(objektId).filter(k => k.kontonummer !== KAUTIONSKONTO)
  const bankEffektiv = f.bankSachkontoId || (geldkonten.length === 1 ? geldkonten[0].id : '')
  const ausgaenge = useOffeneKontoumsaetze(objektId, !festerUmsatz && f.modus === 'kontoumsatz')
  const kandidatenQ = useQuery({
    queryKey: [GA_QUERY, 'kandidaten', kontoumsatz?.id],
    queryFn: () => mietGuthabenAuszahlungApi.kandidaten(kontoumsatz!.id),
    enabled: festerUmsatz,
  })
  const listeQ = useQuery({
    queryKey: [GA_QUERY, 'liste', f.personenkontoId],
    queryFn: () => mietGuthabenAuszahlungApi.liste({ personenkonto: f.personenkontoId }),
    enabled: !!f.personenkontoId,
  })
  const mieterkonten = useQuery({
    queryKey: ['personenkonten-saldo', objektId, 'ga-mieter'],
    queryFn: () => buchhaltungApi.personenkontenMitSaldo(objektId, { debitor_typ: 'mieter' }),
    enabled: festerUmsatz && anderesKonto,
    select: (liste: PersonenkontoSaldo[]) => liste.filter(k => k.status === 'aktiv' && istMieterkonto(k)),
  })
  const kandidaten = kandidatenQ.data?.kandidaten ?? []
  // Genau ein Kandidat mit IBAN-Treffer und ausreichendem Guthaben: vorbelegt (gebucht wird erst nach Vorschau und Bestätigung).
  const einzigerKandidat = festerUmsatz && !anderesKonto && kandidaten.length === 1 ? kandidaten[0].personenkonto_id : ''
  const personenkontoId = f.personenkontoId || einzigerKandidat

  // --- Eingabe, Schlüssel
  const formular: AuszahlungFormular = { ...f, personenkontoId, bankSachkontoId: bankEffektiv }
  const { eingabe, fehlend } = baueAuszahlungEingabe(formular, { guthaben })
  const schluessel = eingabe ? JSON.stringify(eingabe) : null

  const aktuell = vorschau && schluessel !== null && vorschau.schluessel === schluessel ? vorschau.daten : null
  const eingabeGeaendert = !!vorschau && !aktuell
  const bestaetigt = bestaetigtFuer !== null && bestaetigtFuer === schluessel
  const schalter = aktuell?.schalter ?? letzte?.schalter ?? kandidatenQ.data?.schalter ?? listeQ.data?.schalter ?? null
  const ohneKu = f.modus === 'ohne' && !festerUmsatz

  const vorschauMut = useMutation({
    mutationFn: (arg: { eingabe: AuszahlungEingabe; key: string }) => mietGuthabenAuszahlungApi.vorschau(arg.eingabe),
    onSuccess: (daten, arg) => {
      setVorschau({ schluessel: arg.key, daten }); setLetzte(daten); setBestaetigtFuer(null); setFehler(null)
    },
    onError: (e: unknown) => {
      setVorschau(null); setBestaetigtFuer(null)
      setFehler(auszahlungFehlertext(e, 'Die Vorschau ist fehlgeschlagen.'))
    },
  })

  const ladeVorschau = (e: AuszahlungEingabe | null, hinweis: string | null = null) => {
    if (!e || vorschauMut.isPending) return
    setFehler(null); setInfo(hinweis)
    vorschauMut.mutate({ eingabe: e, key: JSON.stringify(e) })
  }

  const buchenMut = useMutation({
    mutationFn: (v: AuszahlungVorschau) =>
      mietGuthabenAuszahlungApi.anlegen({ ...eingabe!, vorschau_hash: v.vorschau_hash, idempotenz_schluessel: idempotenz }),
    onSuccess: (a) => { invalidiereGuthabenAuszahlung(qc); onErfolg?.(a); onClose() },
    onError: (e: unknown) => {
      setBestaetigtFuer(null)
      if (istVeraltet(e)) {
        // Veraltet: Vorschau neu laden; gebucht wird erst nach erneuter Bestätigung.
        setVorschau(null)
        ladeVorschau(eingabe, 'Die Vorschau war veraltet und wurde neu geladen. Bitte die neue Vorschau prüfen und erneut bestätigen.')
        return
      }
      if ((e as { response?: { status?: number } })?.response?.status === 409) setVorschau(null)
      setFehler(auszahlungFehlertext(e, 'Die Guthaben-Auszahlung konnte nicht gebucht werden.'))
    },
  })

  const kannBuchen = vorschauBuchbar(aktuell) && schalterFrei(aktuell?.schalter) && bestaetigt && !buchenMut.isPending
  const buchen = () => {
    if (!aktuell || !kannBuchen) return
    setFehler(null); setInfo(null)
    buchenMut.mutate(aktuell)
  }

  // Wird die Bestätigung offener Posten gesetzt, gilt die alte Vorschau nicht mehr: automatisch neu laden.
  const setzeTrotz = (b: boolean) => {
    upd({ trotzOffenePosten: b })
    ladeVorschau(baueAuszahlungEingabe({ ...formular, trotzOffenePosten: b }, { guthaben }).eingabe)
  }

  const ausgangListe = ausgangsKandidaten(ausgaenge.data ?? [], konto)
  const zeigeTrotz = zeigeTrotzOffenePosten(letzte) || f.trotzOffenePosten
  const zeigeAbweichend = zeigeAbweichenderEmpfaenger(letzte) || !!f.abweichendeBegruendung

  const grundKopf = konto
    ? `Mieterkonto ${konto.kontonummer} — ${konto.eigentuemer_name}${konto.einheit_nr ? ` (Einheit ${konto.einheit_nr})` : ''}`
    : null

  return (
    <DialogRahmen
      titel="Guthaben auszahlen" onClose={onClose} breit
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>Abbrechen</Button>
          <Button variant="secondary" disabled={!eingabe || vorschauMut.isPending} onClick={() => ladeVorschau(eingabe)}>
            {vorschauMut.isPending ? 'Prüfe…' : 'Vorschau'}
          </Button>
          <Button
            disabled={!kannBuchen}
            title={
              !schalterFrei(schalter) ? 'Noch nicht freigegeben'
                : !aktuell ? 'Zuerst eine aktuelle Vorschau erstellen'
                  : !aktuell.ausfuehrbar ? 'Die Vorschau meldet Hindernisse'
                    : !bestaetigt ? 'Zuerst die Bestätigung setzen' : undefined
            }
            onClick={buchen}
          >
            {buchenMut.isPending ? 'Buche…' : 'Auszahlung buchen'}
          </Button>
        </>
      }
    >
      {grundKopf && (
        <p className="text-sm text-gray-700" data-testid="ga-kopf">
          {grundKopf}
          {guthaben != null && guthaben > 0 && <> · Guthaben <span className="font-semibold">{kautionEuro(guthaben)}</span></>}
        </p>
      )}
      <p className="text-xs text-gray-600 bg-blue-50 border border-blue-200 rounded px-3 py-2">{DOKUMENTATION_HINWEIS}</p>
      <SchalterSperrBanner schalter={schalter} />
      {konto?.umsatzsteuer_option && (
        <p className="text-xs text-amber-900 bg-amber-50 border border-amber-300 rounded px-3 py-2" data-testid="ga-ust-vertrag">
          {UST_VERTRAG_HINWEIS}
          {schalter && !schalter.ust_aktiv && ' Auf diesem System ist die Auszahlung von Überzahlungen steuerpflichtiger Verträge nicht freigeschaltet.'}
        </p>
      )}

      {festerUmsatz && kontoumsatz && (
        <section className="border rounded px-3 py-2 text-sm bg-gray-50" data-testid="ga-umsatz">
          <p className="text-xs text-gray-500 mb-1">Ausgehender Kontoumsatz</p>
          <p>
            {kautionDatum(kontoumsatz.buchungsdatum)} · <span className="font-semibold">{kautionEuro(kontoumsatz.betrag)}</span>
            {' '}· {kontoumsatz.auftraggeber_name || '—'}
            {kontoumsatz.auftraggeber_iban ? <span className="font-mono text-xs"> · {kontoumsatz.auftraggeber_iban}</span> : null}
          </p>
          {kontoumsatz.verwendungszweck && <p className="text-xs text-gray-600">{kontoumsatz.verwendungszweck}</p>}
          <p className="text-xs text-gray-500 mt-1">Betrag und Datum gelten wie im Kontoumsatz.</p>
        </section>
      )}

      {festerUmsatz && (
        <section className="space-y-2" data-testid="ga-mieterwahl">
          <p className="text-xs font-medium text-gray-600">Mieterkonto (IBAN-Treffer mit ausreichendem Guthaben)</p>
          {kandidatenQ.isLoading ? (
            <p className="text-xs text-gray-400">Lade Kandidaten…</p>
          ) : kandidaten.length === 0 ? (
            <p className="text-xs text-gray-500" data-testid="ga-keine-kandidaten">
              Kein Mieterkonto mit passender IBAN und ausreichendem Guthaben gefunden. Sie können ein anderes Mieterkonto wählen (die IBAN-Abweichung ist dann zu begründen).
            </p>
          ) : (
            <div className="border rounded divide-y max-h-40 overflow-y-auto">
              {kandidaten.map(k => (
                <label key={k.personenkonto_id} className="flex items-center gap-2 px-2 py-1.5 text-sm cursor-pointer hover:bg-gray-50" data-testid="ga-kandidat">
                  <input
                    type="radio" name="ga-kandidat" checked={personenkontoId === k.personenkonto_id && !anderesKonto}
                    onChange={() => { setAnderesKonto(false); upd({ personenkontoId: k.personenkonto_id }) }}
                  />
                  <span className="font-mono text-xs text-blue-700">{k.kontonummer}</span>
                  <span>{k.mieter_name}</span>
                  <span className="text-gray-400 text-xs">Vertrag {k.vertragsnummer}</span>
                  <span className="ml-auto tabular-nums">Guthaben {kautionEuro(k.guthaben)}</span>
                </label>
              ))}
            </div>
          )}
          <label className="flex items-center gap-2 text-xs text-gray-700 cursor-pointer">
            <input
              type="checkbox" checked={anderesKonto}
              onChange={e => { setAnderesKonto(e.target.checked); upd({ personenkontoId: '' }) }}
            />
            Anderes Mieterkonto des Objekts wählen
          </label>
          {anderesKonto && (
            <select
              aria-label="Anderes Mieterkonto" className={inputCls} value={f.personenkontoId}
              onChange={e => upd({ personenkontoId: e.target.value })}
            >
              <option value="">— Mieterkonto wählen —</option>
              {(mieterkonten.data ?? []).map(k => (
                <option key={k.id} value={k.id}>{k.kontonummer} — {k.eigentuemer_name}{k.einheit_nr ? ` (Einheit ${k.einheit_nr})` : ''}</option>
              ))}
            </select>
          )}
        </section>
      )}

      {!festerUmsatz && (
        <fieldset className="space-y-2">
          <legend className="text-xs font-medium text-gray-600 mb-1">Beleg der Überweisung</legend>
          <div className="flex gap-4 text-sm">
            <label className="flex items-center gap-1.5 cursor-pointer">
              <input type="radio" name="ga-modus" checked={f.modus === 'kontoumsatz'} onChange={() => upd({ modus: 'kontoumsatz' })} />
              Kontoumsatz (ausgehende Überweisung)
            </label>
            <label className="flex items-center gap-1.5 cursor-pointer">
              <input type="radio" name="ga-modus" checked={f.modus === 'ohne'} onChange={() => upd({ modus: 'ohne' })} />
              ohne Kontoumsatz
            </label>
          </div>
        </fieldset>
      )}

      {!festerUmsatz && f.modus === 'kontoumsatz' && (
        <div className="border rounded overflow-hidden max-h-52 overflow-y-auto">
          <table className="w-full text-xs" aria-label="Offene Ausgänge des Objekts">
            <thead className="bg-gray-50 sticky top-0">
              <tr>
                <th className="px-2 py-1.5 w-7" />
                <th className="text-left px-2 py-1.5 text-gray-600">Datum</th>
                <th className="text-left px-2 py-1.5 text-gray-600">Empfänger / IBAN</th>
                <th className="text-left px-2 py-1.5 text-gray-600">Verwendungszweck</th>
                <th className="text-right px-2 py-1.5 text-gray-600">Betrag</th>
              </tr>
            </thead>
            <tbody>
              {ausgaenge.isLoading ? (
                <tr><td colSpan={5} className="px-2 py-4 text-center text-gray-400">Lade Kontoumsätze…</td></tr>
              ) : ausgangListe.length === 0 ? (
                <tr><td colSpan={5} className="px-2 py-4 text-center text-gray-400" data-testid="ga-keine-ausgaenge">Keine offenen Ausgänge im Objekt.</td></tr>
              ) : ausgangListe.map(({ buchung: b, treffer }) => (
                <tr
                  key={b.id} data-testid="ga-ausgang"
                  onClick={() => upd({ kontoumsatzId: f.kontoumsatzId === b.id ? '' : b.id })}
                  className={`border-t cursor-pointer ${f.kontoumsatzId === b.id ? 'bg-blue-50' : 'hover:bg-gray-50'}`}
                >
                  <td className="px-2 py-2 text-center">
                    <input type="radio" checked={f.kontoumsatzId === b.id} readOnly className="pointer-events-none" aria-label={`Kontoumsatz ${kautionDatum(b.buchungsdatum)} ${b.auftraggeber_name}`} />
                  </td>
                  <td className="px-2 py-2 whitespace-nowrap">{kautionDatum(b.buchungsdatum)}</td>
                  <td className="px-2 py-2">
                    {b.auftraggeber_name || '—'}
                    {b.auftraggeber_iban && <span className="block font-mono text-[10px] text-gray-500">{b.auftraggeber_iban}</span>}
                    {treffer && <span className="ml-1 px-1 py-0.5 rounded text-[10px] bg-blue-100 text-blue-700">IBAN-Treffer</span>}
                  </td>
                  <td className="px-2 py-2 text-gray-600">{b.verwendungszweck}</td>
                  <td className="px-2 py-2 text-right tabular-nums">{kautionEuro(b.betrag)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {ohneKu && (
        <section className="space-y-3" data-testid="ga-ohne-umsatz">
          <p className="text-xs text-amber-900 bg-amber-50 border border-amber-300 rounded px-3 py-2" data-testid="ga-ohne-hinweis">{OHNE_KONTOUMSATZ_HINWEIS}</p>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label htmlFor="ga-bank" className={labelCls}>Bank-Sachkonto (18xxx/Kasse) *</label>
              <select id="ga-bank" className={inputCls} value={bankEffektiv} onChange={e => upd({ bankSachkontoId: e.target.value })}>
                <option value="">— Konto wählen —</option>
                {geldkonten.map(k => <option key={k.id} value={k.id}>{k.kontonummer} — {k.kontoname}</option>)}
              </select>
            </div>
            <div>
              <label htmlFor="ga-datum" className={labelCls}>Datum der Überweisung *</label>
              <input id="ga-datum" type="date" max={heuteIso()} className={inputCls} value={f.datum} onChange={e => upd({ datum: e.target.value })} />
            </div>
            <div>
              <label htmlFor="ga-betrag" className={labelCls}>Betrag (EUR) *</label>
              <input
                id="ga-betrag" type="text" inputMode="decimal" className={inputCls} placeholder="0,00"
                value={f.betrag} onChange={e => upd({ betrag: e.target.value })}
              />
            </div>
          </div>
          <div>
            <label htmlFor="ga-grund" className={labelCls}>Begründung / Beleg (mindestens {MIN_BEGRUENDUNG} Zeichen) *</label>
            <textarea id="ga-grund" rows={2} className={inputCls} value={f.grund} onChange={e => upd({ grund: e.target.value })} />
          </div>
        </section>
      )}

      {zeigeTrotz && (
        <label className="flex items-start gap-2 text-sm text-gray-800 cursor-pointer border border-amber-300 bg-amber-50 rounded px-3 py-2" data-testid="ga-trotz">
          <input type="checkbox" className="mt-0.5" checked={f.trotzOffenePosten} onChange={e => setzeTrotz(e.target.checked)} />
          <span>
            Trotz fälliger offener Posten auszahlen: Das Guthaben wurde nicht verrechnet, eine Aufrechnung ist geprüft und der Mieter soll das Geld erhalten.
          </span>
        </label>
      )}
      {zeigeAbweichend && (
        <div data-testid="ga-abweichend">
          <label htmlFor="ga-abweichend" className={labelCls}>
            Begründung für abweichende Empfänger-IBAN (mindestens {MIN_BEGRUENDUNG} Zeichen)
          </label>
          <textarea
            id="ga-abweichend" rows={2} className={inputCls} value={f.abweichendeBegruendung}
            onChange={e => upd({ abweichendeBegruendung: e.target.value })}
          />
          <p className="text-xs text-gray-500 mt-0.5">Nach der Eingabe die Vorschau erneut erstellen.</p>
        </div>
      )}

      {fehlend.length > 0 && (f.grund || f.betrag || f.kontoumsatzId || personenkontoId) && (
        <ul className="text-xs text-gray-500 list-disc ml-5" data-testid="ga-fehlend">
          {fehlend.map(t => <li key={t}>{t}</li>)}
        </ul>
      )}

      {aktuell && <AuszahlungVorschauAnzeige v={aktuell} />}
      {eingabeGeaendert && (
        <p className="text-xs text-amber-700" data-testid="ga-vorschau-veraltet">Die Eingaben wurden geändert – bitte die Vorschau erneut erstellen.</p>
      )}
      {info && <p className="text-xs text-blue-800 bg-blue-50 border border-blue-200 rounded px-3 py-2" data-testid="ga-info">{info}</p>}

      {vorschauBuchbar(aktuell) && (
        <label className="flex items-start gap-2 text-sm text-gray-800 cursor-pointer border rounded px-3 py-2" data-testid="ga-bestaetigung">
          <input
            type="checkbox" className="mt-0.5" checked={bestaetigt}
            onChange={e => setBestaetigtFuer(e.target.checked ? schluessel : null)}
          />
          <span>{bestaetigungText(ohneKu)}</span>
        </label>
      )}
      {fehler && <FehlerText text={fehler} />}
    </DialogRahmen>
  )
}
