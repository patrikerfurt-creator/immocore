import { useRef, useState } from 'react'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { mietRuecklastschriftHinweiseApi } from '../../api/mietRuecklastschriftHinweise'
import type {
  MietRlBestaetigenAntwort, MietRlBestaetigenBody, MietRlBestaetigenVorschau, MietRlHinweis, MietRlKontoRef,
} from '../../api/mietRuecklastschriftHinweise'
import { apiFehler } from '../../api/fehler'
import { Button } from '../../components/ui/Button'
import { DialogRahmen, FehlerText } from '../../components/DialogRahmen'
import { betragAlsString } from './mieterkonto'
import { RLG_GRUENDE, invalidiereMietZahlung } from './MietZahlungDialoge'

/** Fester Warntext vor dem Buchen: kein Undo. */
export const BESTAETIGEN_BUCHEN_TEXT =
  'Diese Buchung kann nicht rückgängig gemacht werden. Die Rücklastschrift wird erst mit „Rücklastschrift buchen“ gebucht.'
/** Fester Text beim reinen Verknüpfen. */
export const BESTAETIGEN_VERKNUEPFEN_TEXT =
  'Die Rücklastschrift wurde bereits manuell gebucht. Es wird nichts gebucht: Der Hinweis wird nur mit der Zahlung verknüpft und als übernommen markiert.'
export const GEBUEHR_OHNE_UST_TEXT = 'Die Gebühr wird ohne Umsatzsteuer weiterbelastet (nicht steuerbarer Schadensersatz).'

const EUR = (v: string | number) => Number(v).toLocaleString('de-DE', { style: 'currency', currency: 'EUR' })
const DATUM = (s: string | null) =>
  s ? new Date(`${s.slice(0, 10)}T00:00:00`).toLocaleDateString('de-DE', { day: '2-digit', month: '2-digit', year: 'numeric' }) : '—'
const cents = (v: string) => Math.round(Number(v) * 100)
const kontoText = (k: MietRlKontoRef) => (k.kontonummer ? `${k.kontonummer} ${k.bezeichnung}` : k.bezeichnung)
const grundLabel = (code: string) => RLG_GRUENDE.find(g => g.code === code)?.label ?? code

const inputCls = 'w-full text-sm border border-gray-300 rounded px-2.5 py-1.5 focus:outline-none focus:ring-1 focus:ring-primary-400'
const labelCls = 'block text-xs font-medium text-gray-600 mb-1'

/** Auswahl des Kontoumsatzes: ein konkreter Umsatz oder bewusst „ohne Kontoumsatz“; null = noch nichts angefasst. */
type KuWahl = { art: 'ku'; id: string } | { art: 'ohne' } | null

function statusVon(e: unknown): number | undefined {
  return (e as { response?: { status?: number } })?.response?.status
}

/** Bestätigen-Dialog: Vorschau laden, Angaben prüfen, auf expliziten Klick buchen bzw. verknüpfen. */
export function MietRuecklastschriftBestaetigenDialog({
  hinweis, onClose,
}: { hinweis: MietRlHinweis; onClose: () => void }) {
  const qc = useQueryClient()
  const [zahlungId, setZahlungId] = useState<string | null>(null)
  const [kuWahl, setKuWahl] = useState<KuWahl>(null)
  const [ohneGrund, setOhneGrund] = useState('')
  const [grundEingabe, setGrundEingabe] = useState<string | null>(null)
  const [datumEingabe, setDatumEingabe] = useState('')
  const [gebuehrAktiv, setGebuehrAktiv] = useState(false)
  const [betragEingabe, setBetragEingabe] = useState<string | null>(null)
  const [codeEingabe, setCodeEingabe] = useState<string | null>(null)
  const [belegEingabe, setBelegEingabe] = useState<string | null>(null)
  const [fehler, setFehler] = useState<string | null>(null)
  const [konflikt, setKonflikt] = useState(false)
  const [erfolg, setErfolg] = useState<MietRlBestaetigenAntwort | null>(null)
  const sendet = useRef(false)

  const kuParam = kuWahl?.art === 'ku' ? kuWahl.id : null
  const vorschauQ = useQuery({
    queryKey: ['miet-rl-bestaetigen-vorschau', hinweis.id, zahlungId, kuParam],
    queryFn: () => mietRuecklastschriftHinweiseApi.bestaetigenVorschau(hinweis.id, {
      ...(zahlungId ? { zahlung_id: zahlungId } : {}),
      ...(kuParam ? { kontoumsatz_id: kuParam } : {}),
    }),
    placeholderData: keepPreviousData,
    refetchOnWindowFocus: false,
    gcTime: 0,
  })
  const v: MietRlBestaetigenVorschau | undefined = vorschauQ.data
  // Platzhalterdaten (alte Auswahl) dürfen nie gebucht werden.
  const veraltet = vorschauQ.isFetching

  const mut = useMutation({
    mutationFn: (body: MietRlBestaetigenBody) => mietRuecklastschriftHinweiseApi.bestaetigen(hinweis.id, body),
    onSuccess: antwort => {
      setErfolg(antwort)
      qc.invalidateQueries({ queryKey: ['miet-ruecklastschrift-hinweise'] })
      invalidiereMietZahlung(qc)
      for (const key of ['e-banking-buchungen', 'kontoumsaetze', 'mietvertraege']) {
        qc.invalidateQueries({ queryKey: [key] })
      }
    },
    onError: (e: unknown) => {
      setFehler(apiFehler(e, 'Die Bestätigung ist fehlgeschlagen.'))
      if (statusVon(e) === 409) {
        setKonflikt(true)
        qc.invalidateQueries({ queryKey: ['miet-ruecklastschrift-hinweise'] })
      }
    },
    onSettled: () => { sendet.current = false },
  })

  const modus = v?.modus_moeglich.includes('buchen') ? 'buchen'
    : v?.modus_moeglich.includes('nur_verknuepfen') ? 'nur_verknuepfen' : null

  // Abgeleitete (effektive) Werte: Vorbelegung aus der Vorschau, solange der Benutzer nichts geändert hat.
  const kuEff: KuWahl = kuWahl ?? (v?.kontoumsatz_vorgewaehlt ? { art: 'ku', id: v.kontoumsatz_vorgewaehlt } : null)
  const grund = grundEingabe ?? v?.grund_vorschlag ?? ''
  const gebuehrErlaubt = v?.gebuehr.erlaubt ?? false
  const gebuehrNutzen = gebuehrAktiv && gebuehrErlaubt
  const obergrenze = v?.gebuehr.obergrenze ?? null
  const betragText = betragEingabe ?? obergrenze ?? ''
  const betragStr = betragAlsString(betragText)
  const gebuehrCode = codeEingabe ?? v?.gebuehr.grund_code_vorbelegt ?? ''
  const gebuehrBeleg = belegEingabe ?? v?.gebuehr.beleg_hinweis_vorschlag ?? ''
  const betragZuHoch = gebuehrNutzen && !!betragStr && obergrenze != null && cents(betragStr) > cents(obergrenze)

  const datumNoetig = modus === 'buchen' && v?.datum_quelle === 'eingabe_noetig'

  function fehlendeAngaben(): string[] {
    if (!v || !modus) return []
    if (modus === 'nur_verknuepfen') return []
    const f: string[] = []
    if (datumNoetig && !datumEingabe) f.push('Bitte das Rücklastschriftdatum angeben.')
    if (!kuEff) f.push('Bitte den Kontoumsatz der Rückbuchung wählen oder „ohne Kontoumsatz“ begründen.')
    if (kuEff?.art === 'ohne' && !ohneGrund.trim()) f.push('Bitte die Begründung für „ohne Kontoumsatz“ angeben.')
    if (!grund.trim()) f.push('Bitte einen Grund angeben.')
    if (gebuehrNutzen) {
      if (!betragStr) f.push('Bitte einen gültigen Gebührenbetrag größer 0 angeben.')
      if (betragZuHoch) f.push('Der Gebührenbetrag darf die Bankgebühr nicht übersteigen.')
      if (!gebuehrCode) f.push('Bitte den Grund der Gebühr wählen.')
      if (v.gebuehr.beleg_hinweis_pflicht && !gebuehrBeleg.trim()) f.push('Bitte einen Beleg-Hinweis zur Bankgebühr angeben.')
    }
    return f
  }

  const fehlend = fehlendeAngaben()
  const bereit = !!v && !!modus && v.kann_bestaetigen && !v.zahlung_auswahl_erforderlich
    && fehlend.length === 0 && !veraltet && !konflikt && !mut.isPending

  function baueBody(): MietRlBestaetigenBody {
    const body: MietRlBestaetigenBody = { modus: modus! }
    if (zahlungId) body.zahlung_id = zahlungId
    if (modus === 'nur_verknuepfen') return body
    if (kuEff?.art === 'ku') body.kontoumsatz_id = kuEff.id
    else body.ohne_kontoumsatz_grund = ohneGrund.trim()
    body.grund = grund.trim()
    if (datumNoetig) body.datum = datumEingabe
    if (gebuehrNutzen) {
      body.gebuehr = { betrag: betragStr!, grund_code: gebuehrCode, beleg_hinweis: gebuehrBeleg.trim() }
    }
    return body
  }

  function absenden() {
    if (sendet.current || !bereit) return
    sendet.current = true
    setFehler(null)
    mut.mutate(baueBody())
  }

  function waehleZahlung(id: string) {
    setZahlungId(id)
    setKuWahl(null)     // Kandidaten und Vorwahl gehören zur Zahlung
    setFehler(null)
  }

  // --- Erfolg ---------------------------------------------------------------------------------------
  if (erfolg) {
    return (
      <DialogRahmen
        titel="Rücklastschrift bestätigt"
        onClose={onClose}
        footer={<Button onClick={onClose}>Schließen</Button>}
      >
        <p role="status" className="text-sm text-green-800 bg-green-50 border border-green-200 rounded px-3 py-2" data-testid="rl-erfolg">
          {erfolg.modus === 'buchen' ? 'Die Rücklastschrift wurde gebucht.' : 'Der Hinweis wurde mit der bereits gebuchten Rücklastschrift verknüpft (es wurde nichts gebucht).'}
          {erfolg.mandat_gesperrt && (
            <span className="block mt-1 font-medium">Mandat gesperrt{erfolg.mandat_referenz ? `: ${erfolg.mandat_referenz}` : ''}.</span>
          )}
        </p>
      </DialogRahmen>
    )
  }

  // --- Laden / Fehler -------------------------------------------------------------------------------
  const titel = modus === 'nur_verknuepfen' || hinweis.ergebnis === 'bereits_zurueckgegeben'
    ? 'Hinweis mit Rücklastschrift verknüpfen' : 'Rücklastschrift bestätigen'

  if (!v) {
    return (
      <DialogRahmen titel={titel} onClose={onClose} footer={<Button variant="secondary" onClick={onClose}>Schließen</Button>}>
        {vorschauQ.isError
          ? <FehlerText text={apiFehler(vorschauQ.error, 'Die Vorschau konnte nicht geladen werden.')} />
          : <p className="text-sm text-gray-500">Lade Vorschau…</p>}
      </DialogRahmen>
    )
  }

  const zahlungsAuswahl = v.zahlung_auswahl_erforderlich || (!hinweis.miet_zahlung && v.zahlung_kandidaten.length > 0)

  return (
    <DialogRahmen
      titel={titel}
      onClose={onClose}
      breit
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>Abbrechen</Button>
          <Button disabled={!bereit} onClick={absenden}>
            {mut.isPending ? 'Buche…' : modus === 'nur_verknuepfen' ? 'Verknüpfen' : 'Rücklastschrift buchen'}
          </Button>
        </>
      }
    >
      <p className="text-sm text-gray-700" data-testid="rl-kopf">
        Rückgabe zu E2E <span className="font-mono">{hinweis.e2e || '—'}</span> · {EUR(hinweis.betrag_original)}
        {' '}· Rückgabegrund <span className="font-mono">{v.r_code || '—'}</span>
        {hinweis.r_code_text && <span className="text-gray-600"> ({hinweis.r_code_text})</span>}
      </p>

      {v.sperrgruende.length > 0 && (
        <div className="rounded border border-red-300 bg-red-50 px-3 py-2 text-sm text-red-700" data-testid="rl-sperrgruende">
          <p className="font-semibold">Bestätigen nicht möglich:</p>
          <ul className="list-disc ml-5">
            {v.sperrgruende.map(g => <li key={g}>{g}</li>)}
          </ul>
        </div>
      )}

      {zahlungsAuswahl && (
        <fieldset className="space-y-1" data-testid="rl-zahlungsauswahl">
          <legend className="text-sm font-medium text-gray-700">
            Der Hinweis ist mehrdeutig – bitte die zurückgegebene Lastschrift-Zahlung wählen
          </legend>
          {v.zahlung_kandidaten.map(k => (
            <label key={k.zahlung_id} className={`flex items-start gap-2 text-sm ${k.in_frage ? 'text-gray-800' : 'text-gray-400'}`}>
              <input
                type="radio" name="rl-zahlung" className="mt-1"
                checked={zahlungId === k.zahlung_id} disabled={!k.in_frage}
                onChange={() => waehleZahlung(k.zahlung_id)}
              />
              <span>
                {k.belegnr ?? '—'} · Vertrag {k.vertragsnummer ?? '—'} · {EUR(k.betrag)} · Einzug {DATUM(k.einzugsdatum)}
                {!k.in_frage && ' (kommt nicht in Frage)'}
              </span>
            </label>
          ))}
          {!zahlungId && <p className="text-xs text-gray-500">Es ist nichts vorausgewählt – die Vorschau erscheint nach der Auswahl.</p>}
        </fieldset>
      )}

      {v.zahlung && (
        <p className="text-sm text-gray-700" data-testid="rl-zahlung">
          Zahlung <span className="font-mono">{v.zahlung.belegnr}</span> · {v.zahlung.mieter_name} · Vertrag {v.zahlung.vertragsnummer}
          {' '}· {EUR(v.zahlung.betrag)} · Einzug {DATUM(v.zahlung.zahlungsdatum)}
        </p>
      )}

      {modus === 'nur_verknuepfen' && (
        <p className="text-sm text-gray-700 bg-gray-50 border border-gray-200 rounded px-3 py-2" data-testid="rl-verknuepfen-text">
          {BESTAETIGEN_VERKNUEPFEN_TEXT}
        </p>
      )}

      {modus === 'buchen' && (
        <>
          <section className="space-y-1" data-testid="rl-buchungsvorschau">
            <h3 className="text-sm font-semibold text-gray-800">Buchungsvorschau</h3>
            {v.datum_quelle === 'eingabe_noetig' ? (
              <p className="text-xs text-gray-600">
                Der Hinweis enthält kein Datum – bitte das Rücklastschriftdatum angeben. Die Buchungszeilen kann das System erst
                beim Buchen bestimmen.
              </p>
            ) : (
              <p className="text-xs text-gray-600">
                Rücklastschriftdatum {DATUM(v.ruecklastschrift_datum)}
                {v.bank_sachkonto && <> · Bank-Sachkonto {v.bank_sachkonto.kontonummer} {v.bank_sachkonto.bezeichnung}</>}
              </p>
            )}
            {v.buchungszeilen.length > 0 && (
              <div className="overflow-x-auto border rounded">
                <table className="w-full text-xs">
                  <thead className="bg-gray-50 border-b">
                    <tr>
                      <th className="text-left px-2 py-1">Beleg</th>
                      <th className="text-left px-2 py-1">Datum</th>
                      <th className="text-left px-2 py-1">WJ</th>
                      <th className="text-left px-2 py-1">Soll</th>
                      <th className="text-left px-2 py-1">Haben</th>
                      <th className="text-right px-2 py-1">Betrag</th>
                    </tr>
                  </thead>
                  <tbody>
                    {v.buchungszeilen.map((z, i) => (
                      <tr key={`${z.belegnr}-${i}`} className="border-t align-top" data-testid="rl-buchungszeile">
                        <td className="px-2 py-1">
                          <span className="font-mono">{z.belegnr}</span>
                          <div className="text-gray-500">{z.art === 'kopf' ? 'Kopfbuchung' : 'Teilbuchung'}</div>
                        </td>
                        <td className="px-2 py-1 whitespace-nowrap">{DATUM(z.buchungsdatum)}</td>
                        <td className="px-2 py-1">{z.wirtschaftsjahr}</td>
                        <td className="px-2 py-1">{kontoText(z.soll)}</td>
                        <td className="px-2 py-1">{kontoText(z.haben)}</td>
                        <td className="px-2 py-1 text-right whitespace-nowrap">
                          {EUR(z.betrag)}
                          {z.steuer_kz && <div className="text-gray-500">{z.steuer_kz}{z.ust_satz ? ` ${z.ust_satz} %` : ''}</div>}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          {v.sollstellungen_wieder_offen.length > 0 && (
            <section className="space-y-1" data-testid="rl-wieder-offen">
              <h3 className="text-sm font-semibold text-gray-800">Wieder offen werdende Sollstellungen</h3>
              <ul className="text-xs text-gray-700 list-disc ml-5">
                {v.sollstellungen_wieder_offen.map(s => (
                  <li key={s.sollstellung_id}>
                    {s.opos_nr} · {s.typ} · Periode {DATUM(s.periode)} · {EUR(s.betrag)}
                  </li>
                ))}
              </ul>
            </section>
          )}

          {datumNoetig && (
            <div>
              <label htmlFor="rl-datum" className={labelCls}>Rücklastschriftdatum *</label>
              <input id="rl-datum" type="date" className={inputCls} value={datumEingabe} onChange={e => setDatumEingabe(e.target.value)} />
            </div>
          )}

          <fieldset className="space-y-1" data-testid="rl-kontoumsatz">
            <legend className="text-sm font-semibold text-gray-800">Kontoumsatz der Rückbuchung (Pflicht)</legend>
            {v.kontoumsatz_kandidaten.length === 0 && (
              <p className="text-xs text-gray-500">Kein passender Kontoumsatz gefunden.</p>
            )}
            {v.kontoumsatz_kandidaten.map(k => (
              <label key={k.id} className={`flex items-start gap-2 text-sm ${k.datum_passt ? 'text-gray-800' : 'text-gray-400'}`}>
                <input
                  type="radio" name="rl-ku" className="mt-1"
                  checked={kuEff?.art === 'ku' && kuEff.id === k.id} disabled={!k.datum_passt}
                  onChange={() => setKuWahl({ art: 'ku', id: k.id })}
                />
                <span>
                  {DATUM(k.buchungsdatum)} · {EUR(k.betrag)} · {k.verwendungszweck || '—'} · {k.bankkonto}
                  {!k.datum_passt && ' – Buchungsdatum weicht vom Rücklastschriftdatum ab, nicht wählbar'}
                </span>
              </label>
            ))}
            <label className="flex items-start gap-2 text-sm text-gray-800">
              <input
                type="radio" name="rl-ku" className="mt-1"
                checked={kuEff?.art === 'ohne'} onChange={() => setKuWahl({ art: 'ohne' })}
              />
              <span>ohne Kontoumsatz buchen (Begründung erforderlich)</span>
            </label>
            {kuEff?.art === 'ohne' && (
              <div>
                <label htmlFor="rl-ohne-grund" className={labelCls}>Begründung für „ohne Kontoumsatz“ *</label>
                <textarea id="rl-ohne-grund" rows={2} className={inputCls} value={ohneGrund} onChange={e => setOhneGrund(e.target.value)} />
                <p className="text-xs text-gray-500 mt-1">
                  Ohne Verknüpfung könnte der Umsatz später im E-Banking ein zweites Mal gegen die Bank gebucht werden.
                </p>
              </div>
            )}
          </fieldset>

          <div>
            <label htmlFor="rl-grund" className={labelCls}>Grund *</label>
            <input id="rl-grund" type="text" className={inputCls} value={grund} onChange={e => setGrundEingabe(e.target.value)} />
          </div>

          <section className="space-y-2 border rounded px-3 py-2" data-testid="rl-gebuehr">
            <label className="flex items-center gap-2 text-sm font-medium text-gray-800">
              <input
                type="checkbox" checked={gebuehrNutzen} disabled={!gebuehrErlaubt}
                onChange={e => setGebuehrAktiv(e.target.checked)}
              />
              Rücklastschriftgebühr weiterbelasten
            </label>
            {!gebuehrErlaubt && <p className="text-xs text-red-700" data-testid="rl-gebuehr-sperre">{v.gebuehr.sperrgrund}</p>}
            {gebuehrErlaubt && gebuehrNutzen && (
              <div className="space-y-2">
                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label htmlFor="rl-gebuehr-betrag" className={labelCls}>Betrag (EUR) *</label>
                    <input
                      id="rl-gebuehr-betrag" type="text" inputMode="decimal" className={inputCls}
                      value={betragText} onChange={e => setBetragEingabe(e.target.value)}
                    />
                    <p className={`text-xs mt-1 ${betragZuHoch ? 'text-red-600' : 'text-gray-500'}`}>
                      {obergrenze != null
                        ? `Höchstens die laut camt.054 belastete Bankgebühr (${EUR(obergrenze)}), ohne Aufschlag.`
                        : 'Die camt.054 nennt keine Gebühr – höchstens die tatsächlich belastete Bankgebühr, ohne Aufschlag.'}
                    </p>
                  </div>
                  <div>
                    <label htmlFor="rl-gebuehr-code" className={labelCls}>Grund der Gebühr *</label>
                    <select
                      id="rl-gebuehr-code" className={inputCls} value={gebuehrCode}
                      onChange={e => setCodeEingabe(e.target.value)}
                    >
                      <option value="">— Grund wählen —</option>
                      {v.gebuehr.grund_codes.map(c => <option key={c} value={c}>{grundLabel(c)}</option>)}
                    </select>
                  </div>
                </div>
                <div>
                  <label htmlFor="rl-gebuehr-beleg" className={labelCls}>
                    Beleg-Hinweis{v.gebuehr.beleg_hinweis_pflicht ? ' *' : ''}
                  </label>
                  <input
                    id="rl-gebuehr-beleg" type="text" className={inputCls}
                    value={gebuehrBeleg} onChange={e => setBelegEingabe(e.target.value)}
                  />
                </div>
                <p className="text-xs text-gray-600">{GEBUEHR_OHNE_UST_TEXT}</p>
              </div>
            )}
          </section>

          {v.mandat.wird_gesperrt && (
            <p
              className="rounded border border-red-400 bg-red-100 px-3 py-2 text-sm font-semibold text-red-800"
              data-testid="rl-mandat-hinweis"
            >
              Mandat {v.mandat.referenz} wird beim Bestätigen automatisch gesperrt (Rücklastschriftgrund {v.r_code}).
            </p>
          )}

          <p className="rounded border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-900" data-testid="rl-festtext">
            {BESTAETIGEN_BUCHEN_TEXT}
          </p>
        </>
      )}

      {fehlend.length > 0 && !konflikt && (
        <ul className="text-xs text-gray-500 list-disc ml-5" data-testid="rl-fehlend">
          {fehlend.map(f => <li key={f}>{f}</li>)}
        </ul>
      )}
      {fehler && <FehlerText text={fehler} />}
    </DialogRahmen>
  )
}
