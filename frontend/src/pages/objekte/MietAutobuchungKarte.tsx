import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { mietAutobuchungApi, type AutobuchungModus } from '../../api/mietAutobuchung'
import { apiFehler } from '../../api/fehler'
import { Button } from '../../components/ui/Button'
import { FehlerText } from '../../components/DialogRahmen'
import { fehlerAus, invalidiereAutobuchung } from '../buchhaltung/MietAutobuchungBausteine'
import {
  AUTOBUCHUNG_PFAD, BANNER_KLASSE, MODUS_LABEL, autoZeitpunkt, laufMeldung, moeglicheWechsel, quoteZeilen, statusBanner, steuerSchalterText,
  type Wechsel,
} from '../buchhaltung/mietAutobuchung'
import { ProbelaufEinschaltenDialog, ScharfDialog } from './MietAutobuchungModusDialoge'

const MODUS_KLASSE: Record<AutobuchungModus, string> = {
  aus: 'bg-gray-100 text-gray-700',
  probelauf: 'bg-blue-100 text-blue-800',
  scharf: 'bg-green-100 text-green-800',
}

/**
 * Karte „Auto-Buchung Mieter“ in den Objekt-Einstellungen (nur ZH/SEV; der Aufrufer blendet sie bei WEG aus): Statusbanner,
 * Modus mit Wechsel (scharf nur über den Dialog mit Checkliste), „Lauf jetzt“, Probelauf-Quote, Link zur Prüfliste und das
 * Einstellungsprotokoll. Alle Regeln liegen im Backend; die Karte spiegelt sie nur.
 */
export function MietAutobuchungKarte({ objektId }: { objektId: string }) {
  const qc = useQueryClient()
  const [dialog, setDialog] = useState<'einschalten' | 'scharf' | null>(null)
  const [meldung, setMeldung] = useState<{ text: string; fehler: boolean } | null>(null)
  const [fehler, setFehler] = useState<string | null>(null)

  const status = useQuery({
    queryKey: ['miet-autobuchung', 'status', objektId],
    queryFn: () => mietAutobuchungApi.status(objektId),
  })

  const modusMut = useMutation({
    mutationFn: (modus: AutobuchungModus) => mietAutobuchungApi.setzeModus(objektId, { modus }),
    onSuccess: (neu) => { invalidiereAutobuchung(qc); setFehler(null); setMeldung({ text: `Modus geändert: ${MODUS_LABEL[neu.modus]}.`, fehler: false }) },
    onError: (e: unknown) => { invalidiereAutobuchung(qc); setMeldung(null); setFehler(fehlerAus(e, 'Der Moduswechsel ist fehlgeschlagen.').text) },
  })
  const laufMut = useMutation({
    mutationFn: () => mietAutobuchungApi.lauf(objektId),
    onSuccess: (antwort) => { invalidiereAutobuchung(qc, true); setFehler(null); setMeldung(laufMeldung(antwort, objektId)) },
    onError: (e: unknown) => { setMeldung(null); setFehler(fehlerAus(e, 'Der Lauf ist fehlgeschlagen.').text) },
  })

  function waehle(w: Wechsel) {
    setMeldung(null); setFehler(null)
    if (w.art === 'einschalten') setDialog('einschalten')
    else if (w.art === 'scharf') setDialog('scharf')
    else modusMut.mutate(w.ziel)
  }

  const s = status.data
  const banner = s ? statusBanner(s) : null
  const wechsel = s && s.moeglich ? moeglicheWechsel(s) : []
  const laufErlaubt = !!s && s.moeglich && s.global_aktiv && s.modus !== 'aus'
  const laufGrund = !s ? undefined
    : !s.global_aktiv ? 'Auf dieser Instanz deaktiviert.'
      : s.modus === 'aus' ? 'Die Auto-Buchung ist für dieses Objekt ausgeschaltet.' : undefined
  const q = s?.probelauf_quote

  return (
    <div className="bg-white rounded-lg border border-gray-200 p-5 mb-4" data-testid="autobuchung-karte">
      <h2 className="font-semibold text-gray-700 mb-3">Auto-Buchung Mieter</h2>

      {status.isLoading && <p className="text-sm text-gray-500">Lade Status…</p>}
      {status.isError && <FehlerText text={apiFehler(status.error, 'Der Status der Auto-Buchung konnte nicht geladen werden.')} />}

      {s && banner && (
        <div className="space-y-3">
          <div className={`rounded border px-3 py-2 text-sm ${BANNER_KLASSE[banner.ton]}`} role={banner.zustand === 'global_aus' ? 'alert' : 'status'} data-testid="autobuchung-banner" data-zustand={banner.zustand}>
            <span className="font-semibold">{banner.titel}.</span> {banner.text}
          </div>
          <p className="text-xs text-gray-600" data-testid="autobuchung-steuer-schalter" data-aktiv={s.ust_aktiv ? 'ja' : 'nein'}>{steuerSchalterText(s.ust_aktiv)}</p>

          {s.moeglich && (
            <>
              <div className="flex items-center gap-4 flex-wrap text-sm">
                <div>
                  <span className="text-xs text-gray-400 block">Modus</span>
                  <span className={`inline-flex px-2 py-0.5 rounded text-xs font-medium ${MODUS_KLASSE[s.modus]}`} data-testid="autobuchung-modus">{MODUS_LABEL[s.modus]}</span>
                </div>
                <div>
                  <span className="text-xs text-gray-400 block">Wirksam seit</span>
                  <span data-testid="autobuchung-seit">{s.seit ? autoZeitpunkt(s.seit) : '—'}</span>
                </div>
                <div>
                  <span className="text-xs text-gray-400 block">Warten auf Prüfung</span>
                  <span data-testid="autobuchung-ungeprueft" className={s.ungeprueft > 0 ? 'font-semibold text-amber-700' : ''}>{s.ungeprueft}</span>
                </div>
                <Link to={`${AUTOBUCHUNG_PFAD}?objekt=${objektId}`} className="text-sm text-primary-600 hover:underline" data-testid="autobuchung-link-pruefliste">
                  Zur Prüfliste →
                </Link>
              </div>

              <div className="flex gap-2 flex-wrap" data-testid="autobuchung-wechsel">
                {wechsel.map(w => (
                  <Button
                    key={w.ziel} size="sm" variant={w.ziel === 'scharf' ? 'danger' : 'secondary'} disabled={!w.erlaubt || modusMut.isPending}
                    title={w.grund} onClick={() => waehle(w)} data-testid={`autobuchung-wechsel-${w.ziel}`}
                  >
                    {w.label}
                  </Button>
                ))}
                <Button
                  size="sm" disabled={!laufErlaubt || laufMut.isPending} title={laufGrund} onClick={() => { setMeldung(null); setFehler(null); laufMut.mutate() }}
                  data-testid="autobuchung-lauf-jetzt"
                >
                  {laufMut.isPending ? 'Lauf läuft…' : 'Lauf jetzt'}
                </Button>
              </div>
              {wechsel.some(w => !w.erlaubt && w.grund) && (
                <ul className="text-xs text-gray-500 list-disc pl-4" data-testid="autobuchung-wechsel-gruende">
                  {wechsel.filter(w => !w.erlaubt && w.grund).map(w => <li key={w.ziel}>{w.label.replace('…', '')}: {w.grund}</li>)}
                </ul>
              )}
              {meldung && (
                <p role="status" className={`text-sm rounded border px-3 py-2 ${meldung.fehler ? 'text-amber-900 bg-amber-50 border-amber-300' : 'text-green-800 bg-green-50 border-green-200'}`} data-testid="autobuchung-karte-meldung">
                  {meldung.text}
                </p>
              )}
              {fehler && <FehlerText text={fehler} />}

              {q && (s.modus === 'probelauf' || q.gesamt_wuerde_buchen > 0) && (
                <div data-testid="autobuchung-quote">
                  <h3 className="text-xs font-semibold text-gray-700 mb-1">Probelauf-Quote</h3>
                  <table className="text-sm">
                    <tbody>
                      {quoteZeilen(q).map(z => (
                        <tr key={z.testid}>
                          <td className="pr-6 text-gray-600">{z.label}</td>
                          <td className={`font-semibold tabular-nums ${z.schlecht ? 'text-red-700' : 'text-gray-900'}`} data-testid={z.testid}>{z.wert}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  {q.abweichungen > 0 && q.abweichungen_text && <p className="text-xs text-red-700 mt-1">Abweichungen: {q.abweichungen_text}</p>}
                </div>
              )}

              {s.letzter_lauf && (
                <p className="text-xs text-gray-600" data-testid="autobuchung-letzter-lauf">
                  Letzter Lauf: {autoZeitpunkt(s.letzter_lauf.gestartet_am)} ({s.letzter_lauf.modus}) – {s.letzter_lauf.anzahl_geprueft} geprüft,{' '}
                  {s.letzter_lauf.anzahl_wuerde_buchen} würden gebucht, {s.letzter_lauf.anzahl_abgelehnt} abgelehnt, {s.letzter_lauf.anzahl_fehler} Fehler
                  {s.letzter_lauf.abgebrochen ? ' – abgebrochen (Schutzschalter)' : ''}.
                </p>
              )}
              <p className="text-xs text-gray-400">
                Regel v{s.regel_version}. Limits: {Object.entries(s.limits ?? {}).map(([k, v]) => `${k} ${v}`).join(' · ') || '—'}
              </p>

              {s.protokoll.length > 0 ? (
                <div data-testid="autobuchung-protokoll">
                  <h3 className="text-xs font-semibold text-gray-700 mb-1">Einstellungsprotokoll</h3>
                  <table className="w-full text-xs" aria-label="Einstellungsprotokoll der Auto-Buchung">
                    <thead className="text-gray-500">
                      <tr>
                        <th className="text-left font-medium pr-3">Zeitpunkt</th>
                        <th className="text-left font-medium pr-3">Von</th>
                        <th className="text-left font-medium pr-3">Wechsel</th>
                        <th className="text-left font-medium">Begründung</th>
                      </tr>
                    </thead>
                    <tbody>
                      {s.protokoll.map((p, i) => (
                        <tr key={i} className="border-t align-top" data-testid="autobuchung-protokoll-zeile">
                          <td className="pr-3 whitespace-nowrap">{autoZeitpunkt(p.geaendert_am)}</td>
                          <td className="pr-3">{p.geaendert_von}</td>
                          <td className="pr-3 whitespace-nowrap">
                            {MODUS_LABEL[p.modus_alt]} → {MODUS_LABEL[p.modus_neu]}
                            {p.ausnahme === true && (
                              <span className="ml-2 inline-flex px-1.5 py-0.5 rounded text-xs font-semibold bg-red-100 text-red-800" data-testid="autobuchung-protokoll-ausnahme">Ausnahme</span>
                            )}
                          </td>
                          <td>{p.begruendung || '—'}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <p className="text-xs text-gray-400" data-testid="autobuchung-protokoll-leer">Noch keine Änderung der Einstellung protokolliert.</p>
              )}
            </>
          )}
        </div>
      )}

      {dialog === 'einschalten' && (
        <ProbelaufEinschaltenDialog objektId={objektId} onClose={() => setDialog(null)} onErfolg={t => { setDialog(null); setMeldung({ text: t, fehler: false }) }} />
      )}
      {dialog === 'scharf' && s && (
        <ScharfDialog objektId={objektId} status={s} onClose={() => setDialog(null)} onErfolg={t => { setDialog(null); setMeldung({ text: t, fehler: false }) }} />
      )}
    </div>
  )
}
