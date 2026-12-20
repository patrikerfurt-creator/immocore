import { useState, useRef, useEffect } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { buchhaltungApi } from '../../api/buchhaltung'
import { objekteApi } from '../../api/objekte'
import { apiFehler } from '../../api/fehler'
import { Badge } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { useObjektStore } from '../../stores/objekt'
import type {
  BankBuchung, Konto, HausgeldSollstellung, KreditorOP,
  EBankingObjektZeile, ObjektList, PersonenkontoSaldo,
} from '../../types'
import { istMieterkonto } from './mieterkonto'
import { invalidiereMietZahlung } from './MietZahlungDialoge'
import { MieterVorschlagBox } from './MieterVorschlagBox'
import { EBankingMietKaution } from './EBankingMietKaution'
import { EBankingGuthabenAuszahlung } from './miet/GuthabenAuszahlungEBanking'
import type { EBankingKautionBody } from './mietKaution'
import { MietRuecklastschriftHinweise } from './MietRuecklastschriftHinweise'
import { AutobuchungUmsatzHinweis, AutobuchungZaehlerBanner } from './EBankingAutobuchung'
import { hatMieterVorschlag, vorgewaehltesMieterkonto } from './mieterVorschlag'
import { UStFinanzamtAuswahl } from './UStFinanzamtAuswahl'
import { EBANKING_GESPERRTE_KONTEN } from './kontoSperren'
import { istZhSev } from './ustVoranmeldungHilfen'

const EUR   = (v: string | number) => Number(v).toLocaleString('de-DE', { style: 'currency', currency: 'EUR' })
const DATUM = (s: string) => new Date(s).toLocaleDateString('de-DE')

const STATUS_LABELS: Record<string, string> = {
  erkannt:   'Erkannt',
  vorschlag: 'Vorschlag',
  unklar:    'Unklar',
  verbucht:  'Verbucht',
  storniert: 'Storniert',
  importiert: 'Importiert',
  manuell:   'Manuell',
  gebucht:   'Gebucht',
  ignoriert:  'Ignoriert',
  unbekannt: 'Unbekannt',
}

const QUELLE_LABELS: Record<string, string> = {
  e2e_id:          'End-to-End-ID',
  iban_ev:         'IBAN/Eigentümer',
  bank_match_regel:'Lernregel',
  iban_kreditor:   'Kreditor-IBAN',
  ki:              'KI-Vorschlag',
  keine:           'Keine',
  // Mieter-Erkennung (Stufe 4b): immer nur Vorschlag, nie automatische Buchung
  miet_referenz:   'Mieter: Referenz',
  miet_iban:       'Mieter: IBAN',
  miet_mehrdeutig: 'Mieter: mehrdeutig',
  miet_ls_einzel:  'Mieter-Lastschrift (Einzelgutschrift)',
  miet_kaution:    'Mietkaution (nur Vorschlag)',
  // bisher ohne Label
  iban_ev_abweichend: 'Eigentümer-IBAN (Betrag weicht ab)',
  sammellastschrift:  'Sammellastschrift',
  sammelueberweisung: 'Sammelüberweisung',
  wkz_bankabgang:     'WKZ-Lastschrift-Bankabgang',
  kreditor_op_nr:     'Kreditor-Rechnungsnummer',
  zahllauf_clearing:  'Zahllauf-Clearing',
}

type BuchungsTyp = 'sachkonto' | 'debitor' | 'kreditor' | 'ust_finanzamt' | 'mietkaution'

const BUCHUNGSTYP_LABELS: Record<BuchungsTyp, string> = {
  sachkonto: 'Sachkontobuchung',
  debitor:   'Debitorisch',
  kreditor:  'Kreditorisch',
  // nur ZH/SEV (Stufe 5a-4)
  ust_finanzamt: 'USt-Zahlung/Erstattung Finanzamt',
  // nur ZH/SEV (Stufe 4f-8c)
  mietkaution: 'Mietkaution',
}

// ---------------------------------------------------------------------------
// Detail Slide-Over (Rechts-Panel)
// ---------------------------------------------------------------------------

export function DetailSlideOver({
  buchung,
  objektId,
  objektTyp: objektTypProp,
  onClose,
  onSaved,
}: {
  buchung: BankBuchung
  objektId: string
  /** Typ des Objekts (ZH/SEV/WEG); ohne Angabe der Typ des in der Seitenleiste gewählten Objekts. */
  objektTyp?: string | null
  onClose: () => void
  onSaved: (updated: BankBuchung) => void
}) {
  const objektTypStore = useObjektStore(s => s.selectedTyp)
  // USt-Zahlung/Erstattung Finanzamt gibt es nur für ZH/SEV; bei unbekanntem Typ wird sie nicht angeboten.
  const istMietobjekt = istZhSev(objektTypProp ?? objektTypStore)
  const istZugang      = Number(buchung.betrag) > 0
  const kannBearbeiten = !['verbucht', 'storniert'].includes(buchung.status)
  const kannStornieren = buchung.status === 'verbucht'
  // Regel: Eingänge nur bei Lastschrift gegen 13650. Sonst direkt aufs Personenkonto (Debitor).
  // miet_ls_einzel: Lastschrift ist schon verbucht, die Bank liefert die Einzelgutschrift -> wie Sammellastschrift (13650).
  const istLastschriftEingang = istZugang
    && ['sammellastschrift', 'miet_ls_einzel'].includes(buchung.erkennungs_quelle)
  const gegenkontoIst13650    = buchung.erkannt_gegenkonto_detail?.kontonummer === '13650'
  const zeigeErkanntesGegenkonto = !!buchung.erkannt_gegenkonto_detail
    && !(istZugang && gegenkontoIst13650 && !istLastschriftEingang)

  const [buchungsTyp,   setBuchungsTyp]   = useState<BuchungsTyp>(
    istLastschriftEingang ? 'sachkonto' : istZugang ? 'debitor' : 'sachkonto'
  )
  const [gegenkontoId,  setGegenkontoId]  = useState(buchung.erkannt_gegenkonto ?? '')
  const [selectedPKId,  setSelectedPKId]  = useState('')
  const [finanzamtZeitraum, setFinanzamtZeitraum] = useState('')
  // Mietkaution: Body (erst mit aktueller Vorschau gesetzt) und der im Mieter-Vorschlag ausdrücklich gewählte Vertrag
  const [kautionBody, setKautionBody] = useState<EBankingKautionBody | null>(null)
  const [kautionVertrag, setKautionVertrag] = useState('')
  const [kreditorOPId,  setKreditorOPId]  = useState('')
  const [notiz,         setNotiz]         = useState(buchung.notiz ?? '')
  const [optOutLernen,  setOptOutLernen]  = useState(false)
  const [stornoGrund,   setStornoGrund]   = useState('')
  const [showStorno,    setShowStorno]    = useState(false)
  const vorselektionErledigt = useRef(false)
  const qc = useQueryClient()

  const { data: konten } = useQuery({
    queryKey: ['konten', objektId],
    queryFn: () => buchhaltungApi.konten(objektId),
    enabled: !!objektId && kannBearbeiten,
  })

  const { data: hgSollstellungen } = useQuery({
    queryKey: ['hg-sollstellungen-ebanking', objektId],
    queryFn: () => buchhaltungApi.hausgeldSollstellungen({ objekt: objektId, status: 'offen' }),
    enabled: !!objektId && kannBearbeiten && buchungsTyp === 'debitor',
  })

  // Mieterkonten (ZH/SEV): ebenfalls als Debitor wählbar — Zahlung wird per Tilgungsreihenfolge verrechnet.
  const { data: mieterKonten } = useQuery({
    queryKey: ['personenkonten-saldo', objektId, 'ebanking-mieter'],
    queryFn: () => buchhaltungApi.personenkontenMitSaldo(objektId, { debitor_typ: 'mieter' }),
    enabled: !!objektId && kannBearbeiten && buchungsTyp === 'debitor',
    select: (liste: PersonenkontoSaldo[]) => liste.filter(k => k.status === 'aktiv' && istMieterkonto(k)),
  })

  // Vorselektion des Mieterkontos: nur bei eindeutigem Vorschlag (Referenz/IBAN) und nur, wenn das Konto
  // in der geladenen Mieterkonten-Liste vorkommt. Einmalig, damit eine spaetere Abwahl bestehen bleibt.
  const mieterKontoIds = mieterKonten?.map(k => k.id)
  const mieterKontoIdsKey = mieterKontoIds?.join(',')
  useEffect(() => {
    if (vorselektionErledigt.current || !mieterKontoIds) return
    vorselektionErledigt.current = true
    const vorwahl = vorgewaehltesMieterkonto(buchung, mieterKontoIds)
    if (vorwahl) setSelectedPKId(vorwahl)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mieterKontoIdsKey])

  const { data: kreditorOPs } = useQuery({
    queryKey: ['kreditor-ops', objektId],
    queryFn: () => buchhaltungApi.eBankingKreditorOPs({ objekt: objektId }),
    enabled: !!objektId && kannBearbeiten && buchungsTyp === 'kreditor',
  })

  // Buchbar ist alles ausser Summierungskonten (50299 etc.) — deckt sich mit der
  // Backend-Regel in ebanking_buchungs_service.verbuche(). ARGE-Unterkonten wie
  // 50320 Gas/Oel/Waerme gehoeren dazu.
  // In ZH/SEV sind 1776/1576/1780 (nur Voranmeldung bzw. Finanzamt-Zahlung) und 1650 (nur Mietkaution) gesperrt: nicht anbieten.
  const nichtGesperrt = (k: Konto) => !(istMietobjekt && EBANKING_GESPERRTE_KONTEN.includes(k.kontonummer))
  const buchbareKonten = (konten ?? []).filter((k: Konto) => k.kontoart !== 'summierung' && k.aktiv && nichtGesperrt(k))
  const alleKonten     = (konten ?? []).filter((k: Konto) => k.aktiv && nichtGesperrt(k))
  // Ein erkanntes (vorbelegtes) Gegenkonto, das gesperrt ist, gilt als nicht gewählt.
  const gegenkontoGesperrt = (konten ?? []).some((k: Konto) => k.id === gegenkontoId && !nichtGesperrt(k))
  const gegenkontoWahl = gegenkontoGesperrt ? '' : gegenkontoId

  function invalidate() {
    qc.invalidateQueries({ queryKey: ['e-banking-buchungen'] })
    // Mietzahlungen (Verbuchen/Storno) ändern Kontoauszug, Salden, Posten und Zahlungen der Mieterkonten.
    invalidiereMietZahlung(qc)
    qc.invalidateQueries({ queryKey: ['miet-kaution'] })
  }

  const verbuchenMut = useMutation({
    mutationFn: () => {
      if (buchungsTyp === 'mietkaution') {
        return buchhaltungApi.eBankingVerbuchen(buchung.id, { ...kautionBody!, notiz: notiz || undefined })
      }
      if (buchungsTyp === 'ust_finanzamt') {
        return buchhaltungApi.eBankingVerbuchen(buchung.id, {
          buchungs_typ: 'ust_finanzamt',
          zeitraum_von: finanzamtZeitraum,
          objekt: objektId,
          notiz: notiz || undefined,
        })
      }
      if (buchungsTyp === 'debitor') {
        return buchhaltungApi.eBankingVerbuchen(buchung.id, {
          buchungs_typ: 'debitor',
          personenkonto_id: selectedPKId || undefined,
          notiz: notiz || undefined,
        })
      }
      if (buchungsTyp === 'kreditor') {
        return buchhaltungApi.eBankingVerbuchen(buchung.id, {
          buchungs_typ: 'kreditor',
          gegenkonto_id:  gegenkontoWahl || undefined,
          kreditor_op_id: kreditorOPId || undefined,
          notiz:          notiz || undefined,
          opt_out_lernen: optOutLernen,
        })
      }
      return buchhaltungApi.eBankingVerbuchen(buchung.id, {
        buchungs_typ:   'sachkonto',
        gegenkonto_id:  gegenkontoWahl || undefined,
        notiz:          notiz || undefined,
        opt_out_lernen: optOutLernen,
      })
    },
    onSuccess: (updated) => { invalidate(); onSaved(updated) },
  })

  const speichernMut = useMutation({
    mutationFn: () =>
      buchhaltungApi.eBankingSpeichern(buchung.id, {
        gegenkonto_id: gegenkontoWahl || null,
        notiz,
      }),
    onSuccess: (updated) => { invalidate(); onSaved(updated) },
  })

  const erkennungNeuMut = useMutation({
    mutationFn: () => buchhaltungApi.eBankingErkennungNeu(buchung.id),
    onSuccess: (updated) => { invalidate(); onSaved(updated) },
  })

  const stornoMut = useMutation({
    mutationFn: () => buchhaltungApi.eBankingStorno(buchung.id, stornoGrund),
    onSuccess: (updated) => { invalidate(); onSaved(updated) },
  })

  const kannVerbuchen =
    buchungsTyp === 'debitor' ? !!selectedPKId
    : buchungsTyp === 'ust_finanzamt' ? !!finanzamtZeitraum
    : buchungsTyp === 'mietkaution' ? !!kautionBody
    : !!gegenkontoWahl

  const isPending = verbuchenMut.isPending || speichernMut.isPending || stornoMut.isPending || erkennungNeuMut.isPending

  function errorOf(m: { isError: boolean; error: unknown }): string | null {
    if (!m.isError) return null
    return apiFehler(m.error, 'Unbekannter Fehler')
  }

  const anzeigeFehler = errorOf(verbuchenMut) ?? errorOf(speichernMut) ?? errorOf(stornoMut)

  return (
    <div className="fixed inset-0 z-50 flex justify-end">
      <div className="absolute inset-0 bg-black/30" onClick={onClose} />
      <div className="relative flex flex-col w-full max-w-lg h-full bg-white shadow-2xl overflow-y-auto">
        {/* Header */}
        <div className="sticky top-0 bg-white border-b px-5 py-3 flex justify-between items-center z-10">
          <div className="flex items-center gap-3">
            <Badge value={buchung.status} label={STATUS_LABELS[buchung.status] ?? buchung.status} />
            <span className={`text-lg font-bold tabular-nums ${istZugang ? 'text-green-700' : 'text-red-700'}`}>
              {EUR(buchung.betrag)}
            </span>
          </div>
          <button onClick={onClose} className="text-gray-400 hover:text-gray-600 text-xl leading-none px-2">✕</button>
        </div>

        <div className="flex-1 px-5 py-4 space-y-5">
          {/* Transaktionsdetails */}
          <section>
            <h3 className="text-xs font-semibold text-gray-400 uppercase tracking-wide mb-2">Transaktion</h3>
            <div className={`rounded-lg p-3 space-y-1.5 text-sm ${istZugang ? 'bg-green-50' : 'bg-red-50'}`}>
              {(
                [
                  ['Datum', DATUM(buchung.buchungsdatum)],
                  ['Kontrahent', buchung.auftraggeber_name || '—'],
                  buchung.auftraggeber_iban ? ['IBAN', buchung.auftraggeber_iban] : null,
                  buchung.verwendungszweck ? ['Verwendungszweck', buchung.verwendungszweck] : null,
                  buchung.end_to_end_id ? ['End-to-End-ID', buchung.end_to_end_id] : null,
                ] as (string[] | null)[]
              ).filter((x): x is string[] => x !== null).map(([label, val]) => (
                <div key={label} className="flex justify-between gap-4">
                  <span className="text-gray-500 flex-shrink-0">{label}</span>
                  <span className="text-right font-mono text-xs break-all">{val}</span>
                </div>
              ))}
            </div>
          </section>

          {/* Erkennung */}
          {buchung.erkennungs_quelle && buchung.erkennungs_quelle !== 'keine' && (
            <section>
              <h3 className="text-xs font-semibold text-gray-400 uppercase tracking-wide mb-2">Erkennung</h3>
              <div className="bg-blue-50 rounded-lg p-3 space-y-1.5 text-sm">
                <div className="flex justify-between">
                  <span className="text-gray-500">Quelle</span>
                  <span>{QUELLE_LABELS[buchung.erkennungs_quelle] ?? buchung.erkennungs_quelle}</span>
                </div>
                {buchung.erkennungs_konfidenz != null && (
                  <div className="flex justify-between items-center gap-3">
                    <span className="text-gray-500 flex-shrink-0">Konfidenz</span>
                    <div className="flex items-center gap-2 flex-1 justify-end">
                      <div className="w-24 bg-gray-200 rounded-full h-1.5">
                        <div
                          className="bg-blue-500 h-1.5 rounded-full"
                          style={{ width: `${Math.round(Number(buchung.erkennungs_konfidenz) * 100)}%` }}
                        />
                      </div>
                      <span className="text-xs tabular-nums">
                        {Math.round(Number(buchung.erkennungs_konfidenz) * 100)} %
                      </span>
                    </div>
                  </div>
                )}
                {buchung.erkennungs_begruendung && (
                  <div className="flex justify-between gap-4">
                    <span className="text-gray-500 flex-shrink-0">Begründung</span>
                    <span className="text-right text-xs">{buchung.erkennungs_begruendung}</span>
                  </div>
                )}
                {hatMieterVorschlag(buchung) && (
                  <MieterVorschlagBox
                    buchung={buchung}
                    selectedPKId={selectedPKId}
                    waehlbareKontoIds={mieterKontoIds}
                    onWaehle={(id) => { setBuchungsTyp('debitor'); setSelectedPKId(id) }}
                    onWaehleKaution={istMietobjekt ? (mietvertragId) => { setBuchungsTyp('mietkaution'); setKautionVertrag(mietvertragId) } : undefined}
                  />
                )}
              </div>
            </section>
          )}

          {/* Auto-Buchung Mieter (Stufe 4f-9c): Entscheid zum Umsatz, nur bei Miet-Objekten und Zugängen */}
          {istMietobjekt && istZugang && <AutobuchungUmsatzHinweis kontoumsatzId={buchung.id} objektId={objektId} />}

          {/* Erkanntes Gegenkonto (read-only) — bei Eingängen 13650 nur für Lastschriften zeigen */}
          {zeigeErkanntesGegenkonto && (
            <section>
              <h3 className="text-xs font-semibold text-gray-400 uppercase tracking-wide mb-2">Erkanntes Gegenkonto</h3>
              <div className="text-sm bg-gray-50 rounded-lg p-3">
                {buchung.erkannt_gegenkonto_detail?.kontonummer} — {buchung.erkannt_gegenkonto_detail?.kontoname}
              </div>
            </section>
          )}

          {/* Buchung */}
          {kannBearbeiten && (
            <section>
              <h3 className="text-xs font-semibold text-gray-400 uppercase tracking-wide mb-3">Buchung</h3>

              {/* Buchungstyp-Selektor */}
              <div className="flex gap-1 p-1 bg-gray-100 rounded-lg mb-4">
                {(Object.keys(BUCHUNGSTYP_LABELS) as BuchungsTyp[])
                  .filter(typ => (typ !== 'ust_finanzamt' && typ !== 'mietkaution') || istMietobjekt)
                  .map(typ => (
                  <button
                    key={typ}
                    onClick={() => setBuchungsTyp(typ)}
                    className={`flex-1 py-1.5 text-xs font-medium rounded-md transition-colors ${
                      buchungsTyp === typ
                        ? 'bg-white text-blue-700 shadow-sm'
                        : 'text-gray-500 hover:text-gray-700'
                    }`}
                  >
                    {BUCHUNGSTYP_LABELS[typ]}
                  </button>
                ))}
              </div>

              {/* Sachkonto: Gegenkonto-Auswahl */}
              {buchungsTyp === 'sachkonto' && (
                <div className="mb-3">
                  <label className="block text-sm font-medium text-gray-700 mb-1">
                    Gegenkonto <span className="text-red-500">*</span>
                  </label>
                  <select
                    value={gegenkontoWahl}
                    onChange={e => setGegenkontoId(e.target.value)}
                    className="border rounded px-3 py-2 text-sm w-full"
                  >
                    <option value="">— Konto wählen —</option>
                    {buchbareKonten.map((k: Konto) => (
                      <option key={k.id} value={k.id}>
                        {k.kontonummer} — {k.kontoname}
                      </option>
                    ))}
                  </select>
                </div>
              )}

              {/* USt-Zahlung/Erstattung Finanzamt (nur ZH/SEV): Voranmeldungszeitraum wählen */}
              {buchungsTyp === 'ust_finanzamt' && istMietobjekt && (
                <UStFinanzamtAuswahl
                  objektId={objektId}
                  umsatzBetrag={buchung.betrag}
                  zeitraumVon={finanzamtZeitraum}
                  onWaehle={setFinanzamtZeitraum}
                />
              )}

              {/* Mietkaution (nur ZH/SEV): Art, Vertragsauswahl, Pflicht-Vorschau */}
              {buchungsTyp === 'mietkaution' && istMietobjekt && (
                <EBankingMietKaution
                  buchung={buchung}
                  objektId={objektId}
                  vorschlagVertragId={kautionVertrag || undefined}
                  onBody={setKautionBody}
                />
              )}

              {/* Debitor: Hausgeld-Sollstellungen auswählen */}
              {buchungsTyp === 'debitor' && (
                <div className="mb-3">
                  <p className="text-xs text-gray-500 mb-2">Personenkonto auswählen</p>
                  <div className="border rounded overflow-hidden max-h-56 overflow-y-auto">
                    <table className="w-full text-xs">
                      <thead className="bg-gray-50 sticky top-0">
                        <tr>
                          <th className="px-2 py-1.5 w-7" />
                          <th className="text-left px-2 py-1.5 text-gray-600">Eigentümer / PK</th>
                          <th className="text-left px-2 py-1.5 text-gray-600">Einheit</th>
                          <th className="text-left px-2 py-1.5 text-gray-600">Periode</th>
                          <th className="text-right px-2 py-1.5 text-gray-600">Offen</th>
                        </tr>
                      </thead>
                      <tbody>
                        {(hgSollstellungen as HausgeldSollstellung[] | undefined ?? []).length === 0 ? (
                          <tr>
                            <td colSpan={5} className="px-2 py-6 text-center text-gray-400">
                              Keine offenen Sollstellungen
                            </td>
                          </tr>
                        ) : (hgSollstellungen as HausgeldSollstellung[]).map((hg) => {
                          const isSelected = !!selectedPKId && selectedPKId === hg.personenkonto_id
                          const offen = Number(hg.soll_betrag) - Number(hg.ist_betrag)
                          const periode = hg.periode
                            ? new Date(hg.periode).toLocaleDateString('de-DE', { month: '2-digit', year: 'numeric' })
                            : '—'
                          return (
                            <tr
                              key={hg.id}
                              onClick={() => hg.personenkonto_id && setSelectedPKId(
                                selectedPKId === hg.personenkonto_id ? '' : hg.personenkonto_id
                              )}
                              className={`border-t cursor-pointer transition-colors ${isSelected ? 'bg-blue-50' : 'hover:bg-gray-50'}`}
                            >
                              <td className="px-2 py-2 text-center">
                                <input type="radio" checked={isSelected} readOnly className="pointer-events-none" />
                              </td>
                              <td className="px-2 py-2">
                                <span>{hg.ev_person_name || '—'}</span>
                                {hg.personenkonto_nr && (
                                  <span className="ml-1 text-gray-400">PK {hg.personenkonto_nr}</span>
                                )}
                              </td>
                              <td className="px-2 py-2 text-gray-500">{hg.ev_einheit_nr || '—'}</td>
                              <td className="px-2 py-2 text-gray-500">{periode}</td>
                              <td className="px-2 py-2 text-right tabular-nums">{EUR(offen)}</td>
                            </tr>
                          )
                        })}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}

              {/* Debitor: Mieterkonten (ZH/SEV) */}
              {buchungsTyp === 'debitor' && (mieterKonten ?? []).length > 0 && (
                <div className="mb-3">
                  <p className="text-xs text-gray-500 mb-2">Oder Mieterkonto auswählen</p>
                  <div className="border rounded overflow-hidden max-h-56 overflow-y-auto">
                    <table className="w-full text-xs" aria-label="Mieterkonten">
                      <thead className="bg-gray-50 sticky top-0">
                        <tr>
                          <th className="px-2 py-1.5 w-7" />
                          <th className="text-left px-2 py-1.5 text-gray-600">Mieter / PK</th>
                          <th className="text-left px-2 py-1.5 text-gray-600">Einheit</th>
                          <th className="text-right px-2 py-1.5 text-gray-600">Saldo</th>
                        </tr>
                      </thead>
                      <tbody>
                        {(mieterKonten ?? []).map(k => {
                          const isSelected = selectedPKId === k.id
                          return (
                            <tr
                              key={k.id}
                              onClick={() => setSelectedPKId(isSelected ? '' : k.id)}
                              className={`border-t cursor-pointer transition-colors ${isSelected ? 'bg-blue-50' : 'hover:bg-gray-50'}`}
                            >
                              <td className="px-2 py-2 text-center">
                                <input type="radio" checked={isSelected} readOnly className="pointer-events-none" aria-label={`Mieterkonto ${k.kontonummer}`} />
                              </td>
                              <td className="px-2 py-2">
                                <span>{k.eigentuemer_name || '—'}</span>
                                <span className="ml-1 text-gray-400">PK {k.kontonummer}</span>
                                {k.umsatzsteuer_option && (
                                  <span className="ml-1 px-1 py-0.5 rounded text-[10px] bg-amber-100 text-amber-700">USt</span>
                                )}
                              </td>
                              <td className="px-2 py-2 text-gray-500">{k.einheit_nr || '—'}</td>
                              <td className={`px-2 py-2 text-right tabular-nums ${k.saldo_offen < 0 ? 'text-red-600' : ''}`}>{EUR(k.saldo_offen)}</td>
                            </tr>
                          )
                        })}
                      </tbody>
                    </table>
                  </div>
                  <p className="text-xs text-gray-400 mt-1">
                    Mieterzahlung: Tilgung in der gesetzlichen Reihenfolge; ein Überschuss wird als Guthaben geführt.
                  </p>
                </div>
              )}

              {/* Kreditor: Gegenkonto + optionale Rechnungszuordnung */}
              {buchungsTyp === 'kreditor' && (
                <div className="mb-3 space-y-3">
                  <div>
                    <label className="block text-sm font-medium text-gray-700 mb-1">
                      Gegenkonto <span className="text-red-500">*</span>
                    </label>
                    <select
                      value={gegenkontoWahl}
                      onChange={e => setGegenkontoId(e.target.value)}
                      className="border rounded px-3 py-2 text-sm w-full"
                    >
                      <option value="">— Konto wählen —</option>
                      {alleKonten.map((k: Konto) => (
                        <option key={k.id} value={k.id}>
                          {k.kontonummer} — {k.kontoname}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <label className="block text-sm font-medium text-gray-700 mb-1">
                      Rechnung zuordnen <span className="text-gray-400 font-normal">(optional)</span>
                    </label>
                    <div className="border rounded overflow-hidden max-h-48 overflow-y-auto">
                      <table className="w-full text-xs">
                        <thead className="bg-gray-50 sticky top-0">
                          <tr>
                            <th className="px-2 py-1.5 w-7" />
                            <th className="text-left px-2 py-1.5 text-gray-600">Kreditor</th>
                            <th className="text-left px-2 py-1.5 text-gray-600">Re-Nr.</th>
                            <th className="text-right px-2 py-1.5 text-gray-600">Offen</th>
                            <th className="text-right px-2 py-1.5 text-gray-600">Fällig</th>
                          </tr>
                        </thead>
                        <tbody>
                          {(kreditorOPs ?? []).length === 0 ? (
                            <tr>
                              <td colSpan={5} className="px-2 py-5 text-center text-gray-400">
                                Keine offenen Rechnungen
                              </td>
                            </tr>
                          ) : (kreditorOPs ?? []).map((op: KreditorOP) => (
                            <tr
                              key={op.id}
                              onClick={() => setKreditorOPId(kreditorOPId === op.id ? '' : op.id)}
                              className={`border-t cursor-pointer transition-colors ${
                                kreditorOPId === op.id ? 'bg-blue-50' : 'hover:bg-gray-50'
                              }`}
                            >
                              <td className="px-2 py-2 text-center">
                                <input type="radio" checked={kreditorOPId === op.id} readOnly className="pointer-events-none" />
                              </td>
                              <td className="px-2 py-2 max-w-[100px] truncate">{op.kreditor_name}</td>
                              <td className="px-2 py-2 font-mono text-gray-500">{op.rechnung_nr}</td>
                              <td className="px-2 py-2 text-right tabular-nums">{EUR(op.betrag_offen)}</td>
                              <td className="px-2 py-2 text-right text-gray-500">{DATUM(op.faellig_ab)}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                </div>
              )}

              {/* Notiz */}
              <div className="mb-3">
                <label className="block text-sm font-medium text-gray-700 mb-1">Notiz (optional)</label>
                <input
                  type="text"
                  value={notiz}
                  onChange={e => setNotiz(e.target.value)}
                  className="border rounded px-3 py-2 text-sm w-full"
                  placeholder="Interne Notiz…"
                />
              </div>

              {buchungsTyp !== 'debitor' && buchungsTyp !== 'ust_finanzamt' && buchungsTyp !== 'mietkaution' && (
                <label className="flex items-center gap-2 text-sm cursor-pointer">
                  <input
                    type="checkbox"
                    checked={optOutLernen}
                    onChange={e => setOptOutLernen(e.target.checked)}
                    className="rounded"
                  />
                  <span className="text-gray-700">Einzelfall — keine Regel speichern</span>
                </label>
              )}
            </section>
          )}

          {/* Guthaben-Auszahlung an Mieter (nur ZH/SEV, nur Ausgänge): eigener Weg mit eigenem Endpunkt */}
          {kannBearbeiten && istMietobjekt && !istZugang && (
            <EBankingGuthabenAuszahlung buchung={buchung} objektId={objektId} onSaved={onSaved} />
          )}

          {/* Verbucht-Info */}
          {buchung.status === 'verbucht' && (
            <section>
              <h3 className="text-xs font-semibold text-gray-400 uppercase tracking-wide mb-2">Verbuchung</h3>
              <div className="text-sm bg-green-50 rounded-lg p-3 space-y-1">
                {buchung.verbucht_am && <div>Am: {DATUM(buchung.verbucht_am)}</div>}
                {buchung.verbucht_von_username && <div>Von: {buchung.verbucht_von_username}</div>}
                {buchung.verbucht_personenkonto_detail
                  ? <div>Konto: {buchung.verbucht_personenkonto_detail.nummer} — {buchung.verbucht_personenkonto_detail.name} ({buchung.verbucht_personenkonto_detail.einheit_nr})</div>
                  : buchung.erkannt_gegenkonto_detail && (
                    <div>Konto: {buchung.erkannt_gegenkonto_detail.kontonummer} — {buchung.erkannt_gegenkonto_detail.kontoname}</div>
                  )}
              </div>
            </section>
          )}

          {/* Storno-Dialog */}
          {kannStornieren && showStorno && (
            <section>
              <h3 className="text-xs font-semibold text-red-500 uppercase tracking-wide mb-2">Storno</h3>
              <div className="space-y-2">
                <p className="text-xs text-gray-500">Bei Mietzahlungen wird die gesamte Zahlung storniert.</p>
                <input
                  type="text"
                  value={stornoGrund}
                  onChange={e => setStornoGrund(e.target.value)}
                  className="border border-red-300 rounded px-3 py-2 text-sm w-full"
                  placeholder="Begründung für Storno (Pflicht)"
                />
                <div className="flex gap-2">
                  <Button
                    variant="secondary"
                    onClick={() => { setShowStorno(false); setStornoGrund('') }}
                  >Abbrechen</Button>
                  <button
                    onClick={() => stornoMut.mutate()}
                    disabled={!stornoGrund || stornoMut.isPending}
                    className="px-3 py-1.5 text-sm bg-red-600 text-white rounded hover:bg-red-700 disabled:opacity-50"
                  >
                    {stornoMut.isPending ? 'Storniere…' : 'Storno bestätigen'}
                  </button>
                </div>
              </div>
            </section>
          )}

          {/* Fehler */}
          {anzeigeFehler && (
            <div role="alert" className="text-sm text-red-600 bg-red-50 rounded px-3 py-2 whitespace-pre-line">{anzeigeFehler}</div>
          )}
        </div>

        {/* Footer-Buttons */}
        <div className="sticky bottom-0 bg-gray-50 border-t px-5 py-3 flex flex-col gap-2">
          {kannBearbeiten && (
            <>
              <Button
                onClick={() => verbuchenMut.mutate()}
                disabled={!kannVerbuchen || isPending}
                className="w-full justify-center"
              >
                {verbuchenMut.isPending ? 'Verbuche…' : 'Bestätigen & Verbuchen'}
              </Button>
              <div className="flex gap-2">
                <Button
                  variant="secondary"
                  onClick={() => speichernMut.mutate()}
                  disabled={isPending}
                  className="flex-1 justify-center"
                >
                  {speichernMut.isPending ? 'Speichere…' : 'Speichern'}
                </Button>
                <button
                  onClick={() => erkennungNeuMut.mutate()}
                  disabled={isPending}
                  className="px-3 py-1.5 text-xs text-gray-600 hover:text-gray-800 border rounded hover:bg-gray-100 disabled:opacity-50"
                  title="Erkennung erneut ausführen"
                >
                  ↺ Erkennung
                </button>
              </div>
            </>
          )}
          {kannStornieren && !showStorno && (
            <button
              onClick={() => setShowStorno(true)}
              className="text-sm text-red-600 hover:text-red-800 border border-red-200 rounded px-3 py-1.5 hover:bg-red-50"
            >
              Storno
            </button>
          )}
          <Button variant="secondary" onClick={onClose} className="w-full justify-center">Schließen</Button>
        </div>
      </div>
    </div>
  )
}

// ---------------------------------------------------------------------------
// Tabelle
// ---------------------------------------------------------------------------

function BuchungRow({
  bu,
  onClick,
}: {
  bu: BankBuchung
  onClick: () => void
}) {
  const istZugang = Number(bu.betrag) > 0
  return (
    <tr
      onClick={onClick}
      className="border-t hover:bg-blue-50 cursor-pointer transition-colors"
    >
      <td className="px-3 py-2.5">
        <Badge value={bu.status} label={STATUS_LABELS[bu.status] ?? bu.status} />
      </td>
      <td className="px-3 py-2.5 text-gray-500 whitespace-nowrap text-sm">{DATUM(bu.buchungsdatum)}</td>
      <td className="px-3 py-2.5">
        <div className="text-sm">{bu.auftraggeber_name || '—'}</div>
        <div className="text-xs text-gray-400 font-mono">{bu.auftraggeber_iban}</div>
      </td>
      <td className="px-3 py-2.5 text-sm text-gray-600 max-w-[200px] truncate" title={bu.verwendungszweck}>
        {bu.verwendungszweck}
      </td>
      <td className={`px-3 py-2.5 text-right font-medium tabular-nums whitespace-nowrap text-sm ${istZugang ? 'text-green-700' : 'text-red-700'}`}>
        {EUR(bu.betrag)}
      </td>
      <td className="px-3 py-2.5 text-sm text-gray-600">
        {bu.verbucht_personenkonto_detail
          ? `${bu.verbucht_personenkonto_detail.nummer} ${bu.verbucht_personenkonto_detail.name}`
          : bu.erkannt_gegenkonto_detail
            ? `${bu.erkannt_gegenkonto_detail.kontonummer} ${bu.erkannt_gegenkonto_detail.kontoname}`
            : <span className="text-gray-300">—</span>}
      </td>
      <td className="px-3 py-2.5">
        {bu.erkennungs_konfidenz != null
          ? (
            <div className="flex items-center gap-1">
              <div className="w-16 bg-gray-200 rounded-full h-1.5">
                <div
                  className="bg-blue-400 h-1.5 rounded-full"
                  style={{ width: `${Math.round(Number(bu.erkennungs_konfidenz) * 100)}%` }}
                />
              </div>
              <span className="text-xs text-gray-500 tabular-nums">
                {Math.round(Number(bu.erkennungs_konfidenz) * 100)} %
              </span>
            </div>
          )
          : <span className="text-gray-300 text-xs">—</span>}
      </td>
    </tr>
  )
}

// ---------------------------------------------------------------------------
// Objekt-Uebersicht: wo liegen noch unverbuchte Umsaetze?
// ---------------------------------------------------------------------------

function ObjektUebersicht({ onObjektWahl }: { onObjektWahl: (zeile: EBankingObjektZeile) => void }) {
  const { data, isLoading } = useQuery({
    queryKey: ['e-banking-objekt-uebersicht'],
    queryFn: () => buchhaltungApi.eBankingObjektUebersicht(),
  })

  if (isLoading) return <div className="text-gray-400 text-sm">Lade…</div>

  const zeilen = data?.objekte ?? []

  if (zeilen.length === 0) {
    return (
      <div className="bg-white rounded-lg border p-10 text-center text-gray-500">
        Keine unverbuchten Umsätze — alle Objekte sind abgearbeitet.
      </div>
    )
  }

  return (
    <>
      <div className="mb-3 text-sm text-gray-600">
        <span className="font-medium text-gray-900">{data?.summe_offen ?? 0}</span> unverbuchte Umsätze
        in <span className="font-medium text-gray-900">{data?.objekte_mit_offenen ?? 0}</span> Objekten
      </div>
      <div className="bg-white rounded-lg border overflow-hidden">
        <table className="w-full text-sm">
          <thead className="bg-gray-50 border-b">
            <tr>
              <th className="text-left  px-3 py-3 text-gray-600 font-medium">Objekt</th>
              <th className="text-right px-3 py-3 text-gray-600 font-medium w-20">Offen</th>
              <th className="text-right px-3 py-3 text-gray-600 font-medium w-24">Erkannt</th>
              <th className="text-right px-3 py-3 text-gray-600 font-medium w-24">Vorschlag</th>
              <th className="text-right px-3 py-3 text-gray-600 font-medium w-24">Unklar</th>
              <th className="text-right px-3 py-3 text-gray-600 font-medium w-32">Eingänge</th>
              <th className="text-right px-3 py-3 text-gray-600 font-medium w-32">Ausgänge</th>
              <th className="text-left  px-3 py-3 text-gray-600 font-medium w-40">Zeitraum</th>
            </tr>
          </thead>
          <tbody>
            {zeilen.map((z) => {
              const klickbar = !!z.objekt_id
              return (
                <tr
                  key={z.objekt_id ?? 'ohne-objekt'}
                  onClick={() => klickbar && onObjektWahl(z)}
                  className={`border-t ${klickbar ? 'hover:bg-blue-50 cursor-pointer' : 'bg-amber-50'}`}
                  title={klickbar ? 'Zu den Buchungen dieses Objekts' : 'Umsätze ohne Objektzuordnung'}
                >
                  <td className="px-3 py-2.5">
                    <div className="font-medium text-gray-900">{z.bezeichnung}</div>
                    <div className="text-xs text-gray-400">{z.objektnummer || 'keine Objektnummer'}</div>
                  </td>
                  <td className="px-3 py-2.5 text-right font-semibold tabular-nums">{z.anzahl_gesamt}</td>
                  <td className="px-3 py-2.5 text-right tabular-nums text-gray-600">
                    {z.anzahl_erkannt || <span className="text-gray-300">—</span>}
                  </td>
                  <td className="px-3 py-2.5 text-right tabular-nums text-gray-600">
                    {z.anzahl_vorschlag || <span className="text-gray-300">—</span>}
                  </td>
                  <td className="px-3 py-2.5 text-right tabular-nums">
                    {z.anzahl_unklar + z.anzahl_importiert
                      ? <span className="text-amber-700 font-medium">{z.anzahl_unklar + z.anzahl_importiert}</span>
                      : <span className="text-gray-300">—</span>}
                  </td>
                  <td className="px-3 py-2.5 text-right tabular-nums text-green-700 whitespace-nowrap">
                    {Number(z.summe_eingang) ? EUR(z.summe_eingang) : <span className="text-gray-300">—</span>}
                  </td>
                  <td className="px-3 py-2.5 text-right tabular-nums text-red-700 whitespace-nowrap">
                    {Number(z.summe_ausgang) ? EUR(z.summe_ausgang) : <span className="text-gray-300">—</span>}
                  </td>
                  <td className="px-3 py-2.5 text-xs text-gray-500 whitespace-nowrap">
                    {z.aeltestes_datum ? DATUM(z.aeltestes_datum) : '—'}
                    {' – '}
                    {z.neuestes_datum ? DATUM(z.neuestes_datum) : '—'}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </>
  )
}

// ---------------------------------------------------------------------------
// Hauptkomponente
// ---------------------------------------------------------------------------

type TabKey = 'uebersicht' | 'buchungen' | 'verbucht' | 'camt054'

export function EBanking() {
  const objektId    = useObjektStore(s => s.selectedId)
  const objektTyp   = useObjektStore(s => s.selectedTyp)
  const setObjekt   = useObjektStore(s => s.setSelected)
  const [tab, setTab] = useState<TabKey>(objektId ? 'buchungen' : 'uebersicht')
  const [selected, setSelected] = useState<BankBuchung | null>(null)
  const [suche, setSuche] = useState('')
  const [datumVon, setDatumVon] = useState('')
  const [datumBis, setDatumBis] = useState('')
  const [nurMieterVorschlaege, setNurMieterVorschlaege] = useState(false)
  const fileInputRef = useRef<HTMLInputElement>(null)
  const qc = useQueryClient()

  function buildParams(extra: Record<string, string> = {}) {
    const p: Record<string, string> = {}
    if (objektId) p.objekt = objektId
    if (suche)    p.suche = suche
    if (datumVon) p.datum_von = datumVon
    if (datumBis) p.datum_bis = datumBis
    return { ...p, ...extra }
  }

  const { data: buchungen, isLoading: loadingBuchungen } = useQuery({
    queryKey: ['e-banking-buchungen', 'aktiv', objektId, suche, datumVon, datumBis, nurMieterVorschlaege],
    queryFn: () => buchhaltungApi.eBankingBuchungen(buildParams({
      status: 'erkannt,vorschlag,unklar,importiert',
      ...(nurMieterVorschlaege ? { mieter_vorschlag: '1' } : {}),
    })),
    enabled: !!objektId && tab === 'buchungen',
  })

  const { data: verbucht, isLoading: loadingVerbucht } = useQuery({
    queryKey: ['e-banking-buchungen', 'verbucht', objektId, suche, datumVon, datumBis],
    queryFn: () => buchhaltungApi.eBankingBuchungen(buildParams({ status: 'verbucht,storniert' })),
    enabled: !!objektId && tab === 'verbucht',
  })

  // Cache der Sidebar - liefert objekt_typ fuer den Wechsel aus der Uebersicht
  const { data: objekteListe } = useQuery({
    queryKey: ['objekte-sidebar'],
    queryFn: objekteApi.list,
    enabled: tab === 'uebersicht',
  })

  function objektAusUebersichtWaehlen(zeile: EBankingObjektZeile) {
    if (!zeile.objekt_id) return
    const obj = (objekteListe as ObjektList[] | undefined)?.find(o => o.id === zeile.objekt_id)
    setObjekt(
      zeile.objekt_id,
      obj?.bezeichnung   ?? zeile.bezeichnung,
      obj?.objektnummer  ?? zeile.objektnummer,
      obj?.objekt_typ    ?? '',
    )
    setTab('buchungen')
  }

  const { data: camt054Liste } = useQuery({
    queryKey: ['camt054-liste'],
    queryFn: () => buchhaltungApi.eBankingCamt054Liste(),
    enabled: tab === 'camt054',
  })

  // Upload-Scan Trigger: camt.053 → camt-vorschau + camt-upload; camt.054 → camt054-upload (Hinweise, bucht nichts)
  const [camt054Meldung, setCamt054Meldung] = useState<string | null>(null)
  const scanMut = useMutation({
    mutationFn: async (file: File) => {
      const vorschau = await buchhaltungApi.camtVorschauUpload(objektId!, file)
      if (vorschau.camt_typ === 'camt054') {
        // Dieselbe Datei erneut senden; KEIN Kontoumsatz-Import (camt-upload) fuer camt.054.
        const res = await buchhaltungApi.camt054Upload(file)
        return { camt054: res.miet_hinweise ?? { neu: 0, duplikate: 0 } }
      }
      return buchhaltungApi.camtDirektImport(objektId!, {
        transaktionen: vorschau.transaktionen,
        import_datei: vorschau.import_datei,
      })
    },
    onMutate: () => setCamt054Meldung(null),
    onSuccess: (result: {
      importiert?: number; duplikate?: number; erkannt?: number; hinweis?: string
      camt054?: { neu: number; duplikate: number }
    }) => {
      qc.invalidateQueries({ queryKey: ['e-banking-buchungen'] })
      if (fileInputRef.current) fileInputRef.current.value = ''
      if (result.camt054) {
        const { neu, duplikate } = result.camt054
        setCamt054Meldung(
          neu === 0 && duplikate === 0
            ? 'camt.054 gespeichert; keine Mieter-Rücklastschriften erkannt (WEG-Einträge bleiben zurückgestellt, wie bisher).'
            : `camt.054 gespeichert: ${neu} Mieter-Rücklastschrift-Hinweise neu, ${duplikate} bereits vorhanden. Es wurde nichts gebucht.`,
        )
        qc.invalidateQueries({ queryKey: ['miet-ruecklastschrift-hinweise'] })
        qc.invalidateQueries({ queryKey: ['camt054-liste'] })
        setTab('camt054')
        return
      }
      if (result.hinweis) {
        alert(`Hinweis: ${result.hinweis}`)
      } else {
        alert(
          `Import abgeschlossen:\n${result.importiert ?? 0} importiert, ` +
          `${result.duplikate ?? 0} Duplikate, ${result.erkannt ?? 0} erkannt`
        )
      }
    },
  })

  function handleFileChange(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0]
    if (file) scanMut.mutate(file)
  }

  const rows = tab === 'buchungen' ? (buchungen ?? []) : (verbucht ?? [])
  const loading = tab === 'buchungen' ? loadingBuchungen : tab === 'verbucht' ? loadingVerbucht : false

  return (
    <div>
      {selected && objektId && (
        <DetailSlideOver
          buchung={selected}
          objektId={objektId}
          onClose={() => setSelected(null)}
          onSaved={(updated) => setSelected(updated)}
        />
      )}

      {/* Header */}
      <div className="flex justify-between items-center mb-4">
        <h1 className="text-2xl font-bold text-gray-900">E-Banking</h1>
        <div className="flex gap-2">
          <Link
            to="/buchhaltung/ebanking/regeln"
            className="text-sm text-gray-500 hover:text-gray-700 border border-gray-200 rounded px-3 py-1.5"
          >
            Lernregeln
          </Link>
          <input
            ref={fileInputRef}
            type="file"
            accept=".xml,.camt"
            className="hidden"
            onChange={handleFileChange}
          />
          <Button
            variant="secondary"
            onClick={() => fileInputRef.current?.click()}
            disabled={scanMut.isPending || !objektId}
            title={objektId ? undefined : 'Bitte zuerst ein Objekt wählen'}
          >
            {scanMut.isPending ? 'Importiere…' : 'CAMT importieren'}
          </Button>
        </div>
      </div>

      {camt054Meldung && (
        <div
          role="status"
          data-testid="camt054-meldung"
          className="mb-3 p-3 bg-blue-50 border border-blue-200 rounded text-sm text-blue-800 flex justify-between gap-3"
        >
          <span>{camt054Meldung}</span>
          <button type="button" className="text-blue-600 hover:underline" onClick={() => setCamt054Meldung(null)}>
            Schließen
          </button>
        </div>
      )}

      {/* Auto-Buchung Mieter: wartende Prüfungen (nur Miet-Objekte) */}
      {objektId && istZhSev(objektTyp) && (tab === 'buchungen' || tab === 'verbucht') && <AutobuchungZaehlerBanner objektId={objektId} />}

      {scanMut.isError && (
        <div className="mb-3 p-3 bg-red-50 border border-red-200 rounded text-sm text-red-700">
          Import-Fehler: {(scanMut.error as { response?: { data?: { error?: string } } })?.response?.data?.error ?? 'Unbekannter Fehler'}
        </div>
      )}

      {/* Tabs */}
      <div className="flex gap-1 border-b mb-4">
        {([['uebersicht', 'Übersicht (alle Objekte)'], ['buchungen', 'Buchungen'], ['verbucht', 'Verbucht'], ['camt054', 'camt.054']] as [TabKey, string][]).map(([key, label]) => (
          <button
            key={key}
            onClick={() => setTab(key)}
            className={`px-4 py-2 text-sm font-medium border-b-2 -mb-px transition-colors ${
              tab === key
                ? 'border-blue-600 text-blue-700'
                : 'border-transparent text-gray-500 hover:text-gray-700 hover:border-gray-300'
            }`}
          >
            {label}
          </button>
        ))}
      </div>

      {/* Objekt-Übersicht */}
      {tab === 'uebersicht' && (
        <ObjektUebersicht onObjektWahl={objektAusUebersichtWaehlen} />
      )}

      {/* Filter (Buchungen + Verbucht) */}
      {(tab === 'buchungen' || tab === 'verbucht') && (
        <div className="flex gap-3 mb-4 flex-wrap">
          <input
            type="text"
            placeholder="Kontrahent / Verwendungszweck…"
            value={suche}
            onChange={e => setSuche(e.target.value)}
            className="border rounded px-3 py-2 text-sm w-64"
          />
          <input
            type="date"
            value={datumVon}
            onChange={e => setDatumVon(e.target.value)}
            className="border rounded px-3 py-2 text-sm"
            title="Datum von"
          />
          <input
            type="date"
            value={datumBis}
            onChange={e => setDatumBis(e.target.value)}
            className="border rounded px-3 py-2 text-sm"
            title="Datum bis"
          />
          {tab === 'buchungen' && (
            <label className="flex items-center gap-2 text-sm text-gray-700 cursor-pointer">
              <input
                type="checkbox"
                checked={nurMieterVorschlaege}
                onChange={e => setNurMieterVorschlaege(e.target.checked)}
                className="rounded"
              />
              Mieter-Vorschläge
            </label>
          )}
          {(suche || datumVon || datumBis || (tab === 'buchungen' && nurMieterVorschlaege)) && (
            <button
              onClick={() => { setSuche(''); setDatumVon(''); setDatumBis(''); setNurMieterVorschlaege(false) }}
              className="text-sm text-gray-400 hover:text-gray-600 px-2"
            >
              Filter zurücksetzen
            </button>
          )}
        </div>
      )}

      {/* Buchungen-Tabelle */}
      {(tab === 'buchungen' || tab === 'verbucht') && (
        !objektId ? (
          <div className="bg-white rounded-lg border p-10 text-center text-gray-500">
            Bitte zuerst ein Objekt in der Seitenleiste auswählen — oder oben in der Übersicht anklicken.
          </div>
        ) :
        loading ? (
          <div className="text-gray-400 text-sm">Lade…</div>
        ) : (
          <div className="bg-white rounded-lg border overflow-hidden">
            <table className="w-full text-sm table-fixed">
              <thead className="bg-gray-50 border-b">
                <tr>
                  <th className="text-left px-3 py-3 text-gray-600 font-medium w-28">Status</th>
                  <th className="text-left px-3 py-3 text-gray-600 font-medium w-28">Datum</th>
                  <th className="text-left px-3 py-3 text-gray-600 font-medium w-52">Kontrahent</th>
                  <th className="text-left px-3 py-3 text-gray-600 font-medium">Verwendungszweck</th>
                  <th className="text-right px-3 py-3 text-gray-600 font-medium w-28">Betrag</th>
                  <th className="text-left px-3 py-3 text-gray-600 font-medium w-48">Gegenkonto</th>
                  <th className="text-left px-3 py-3 text-gray-600 font-medium w-32">Konfidenz</th>
                </tr>
              </thead>
              <tbody>
                {rows.length === 0 ? (
                  <tr>
                    <td colSpan={7} className="text-center py-10 text-gray-400">Keine Einträge</td>
                  </tr>
                ) : rows.map((bu: BankBuchung) => (
                  <BuchungRow key={bu.id} bu={bu} onClick={() => setSelected(bu)} />
                ))}
              </tbody>
            </table>
          </div>
        )
      )}

      {/* camt.054-Tab */}
      {tab === 'camt054' && (
        <MietRuecklastschriftHinweise objektId={objektId} />
      )}
      {tab === 'camt054' && (
        <div className="bg-white rounded-lg border overflow-hidden">
          <table className="w-full text-sm">
            <thead className="bg-gray-50 border-b">
              <tr>
                <th className="text-left px-4 py-3 text-gray-600">Zeitpunkt</th>
                <th className="text-left px-4 py-3 text-gray-600">Datei / Ordner</th>
                <th className="text-left px-4 py-3 text-gray-600">Status</th>
                <th className="text-left px-4 py-3 text-gray-600">Notiz</th>
              </tr>
            </thead>
            <tbody>
              {!camt054Liste || (camt054Liste as unknown[]).length === 0 ? (
                <tr>
                  <td colSpan={4} className="text-center py-10 text-gray-400">
                    Keine camt.054-Importe vorhanden
                  </td>
                </tr>
              ) : (camt054Liste as Record<string, string>[]).map((log) => (
                <tr key={log.id} className="border-t hover:bg-gray-50">
                  <td className="px-4 py-3 text-gray-500 whitespace-nowrap">{DATUM(log.zeitpunkt)}</td>
                  <td className="px-4 py-3 text-gray-600 text-xs font-mono truncate max-w-xs">{log.import_ordner || '—'}</td>
                  <td className="px-4 py-3">
                    <Badge value={log.status ?? 'pending_mahnwesen_spec'} label="Geparkt" />
                  </td>
                  <td className="px-4 py-3 text-gray-500 text-xs">{log.notiz}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
