import { useMemo, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { buchhaltungApi } from '../../api/buchhaltung'
import { personenApi } from '../../api/personen'
import { wirtschaftsjahreApi } from '../../api/wirtschaftsjahre'
import { mietSollstellungApi, type MietSollstellung } from '../../api/mietSollstellung'
import { Badge } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { IbanInput } from '../../components/ui/IbanInput'
import { useObjektStore } from '../../stores/objekt'
import { ManuelleSollstellungDialog } from './ManuelleSollstellungDialog'
import { BKErstattungBadge, NebenforderungBadge } from './NebenforderungBadge'
import { MieterMahnhistorie } from './MieterMahnhistorie'
import { SaldovortragAktion, SaldovortragBox, useSaldovortraegeVertrag } from './MietSaldovortrag'
import { MietKautionKarte } from './MietKautionKarte'
import {
  GuthabenVerrechnenDialog, RuecklastschriftDialog, RuecklastschriftGebuehrDialog, ZahlungBegruendungDialog,
  ZahlungErfassenDialog,
  type ZahlungAktion,
} from './MietZahlungDialoge'
import {
  MIETERKONTO_HINWEIS, filtereDebitoren, istMieterkonto, zahlungStornoSperre,
  type DebitorenartFilter, type MieterUstFilter,
} from './mieterkonto'
import { GuthabenAuszahlungDialog } from './miet/GuthabenAuszahlungDialog'
import { GuthabenAuszahlungStornoDialog } from './miet/GuthabenAuszahlungStornoDialog'
import { GuthabenAuszahlungAbstimmung, useGuthabenAuszahlungen } from './miet/GuthabenAuszahlungMieterkonto'
import {
  STORNO_ERST_AUSZAHLUNG, ausgezahltText, istAuszahlungsZeile, kannGuthabenAuszahlen, summeGuthaben,
} from './miet/guthabenAuszahlung'
import type { PersonenkontoSaldo, KontoauszugPosition, SEPAMandat } from '../../types'

const EUR = (v: number | null | undefined) =>
  (v ?? 0).toLocaleString('de-DE', { style: 'currency', currency: 'EUR' })
const DATUM = (s: string) => new Date(s).toLocaleDateString('de-DE')
// Periode einer Sollstellung kompakt: "2025-06-01" -> "06/2025"
const PERIODE = (s: string) => {
  const [jahr, monat] = s.split('-')
  return monat ? `${monat}/${jahr}` : s
}

type View = 'liste' | 'kontoauszug' | 'buchung-detail'

export function Debitoren() {
  const objektId = useObjektStore(s => s.selectedId)
  const [view, setView] = useState<View>('liste')
  const [selectedKonto, setSelectedKonto] = useState<PersonenkontoSaldo | null>(null)
  const [selectedBuchung, setSelectedBuchung] = useState<KontoauszugPosition | null>(null)
  const [wjId, setWjId] = useState('')

  const { data: wirtschaftsjahre } = useQuery({
    queryKey: ['wirtschaftsjahre', objektId],
    queryFn: () => wirtschaftsjahreApi.list({ objekt: objektId! }),
    enabled: !!objektId,
  })

  if (!objektId) {
    return <div className="p-6 text-gray-500">Bitte zuerst ein Objekt auswählen.</div>
  }

  const openKonto = (k: PersonenkontoSaldo) => {
    setSelectedKonto(k)
    setView('kontoauszug')
  }

  const openBuchung = (b: KontoauszugPosition) => {
    if (!b.hat_detail) return
    setSelectedBuchung(b)
    setView('buchung-detail')
  }

  const backToListe = () => { setSelectedKonto(null); setView('liste') }
  const backToKonto = () => { setSelectedBuchung(null); setView('kontoauszug') }

  const wjSelector = (
    <div className="flex items-center gap-2">
      <span className="text-sm text-gray-500">Wirtschaftsjahr:</span>
      <select
        className="rounded border border-gray-300 px-2.5 py-1.5 text-sm focus:outline-none focus:ring-1 focus:ring-primary-400"
        value={wjId}
        onChange={e => setWjId(e.target.value)}
      >
        <option value="">Alle</option>
        {(wirtschaftsjahre ?? []).map(wj => (
          <option key={wj.id} value={wj.id}>{wj.jahr}</option>
        ))}
      </select>
    </div>
  )

  return (
    <div>
      {view === 'liste' && (
        <PersonenkontoListe objektId={objektId} wjId={wjId} wjSelector={wjSelector} onSelect={openKonto} />
      )}
      {view === 'kontoauszug' && selectedKonto && (
        <KontoauszugView
          konto={selectedKonto}
          objektId={objektId!}
          wjId={wjId}
          wjSelector={wjSelector}
          onBack={backToListe}
          onBuchungClick={openBuchung}
        />
      )}
      {view === 'buchung-detail' && selectedKonto && selectedBuchung && (
        selectedBuchung.typ === 'sollstellung' ? (
          <SollstellungDetailView
            personenkontoId={selectedKonto.id}
            buchung={selectedBuchung}
            onBack={backToKonto}
          />
        ) : (
          <BuchungDetailView
            personenkontoId={selectedKonto.id}
            buchung={selectedBuchung}
            onBack={backToKonto}
          />
        )
      )}
    </div>
  )
}

// ---------------------------------------------------------------------------
// Ebene 1: Personenkonten-Liste
// ---------------------------------------------------------------------------
type DebSortKey = 'kontonummer' | 'eigentuemer_name' | 'einheit_nr' | 'saldo_offen' | 'status' | 'sepa'
type DebSortDir = 'asc' | 'desc'
interface DebFilters { kontonummer: string; eigentuemer_name: string; einheit_nr: string; saldo: string; status: string; sepa: string }
const DEB_EMPTY: DebFilters = { kontonummer: '', eigentuemer_name: '', einheit_nr: '', saldo: '', status: '', sepa: '' }

function DebSortIcon({ active, dir }: { active: boolean; dir: DebSortDir }) {
  if (!active) return <span className="ml-1 text-gray-300">↕</span>
  return <span className="ml-1 text-primary-600">{dir === 'asc' ? '↑' : '↓'}</span>
}

export function PersonenkontoListe({
  objektId,
  wjId,
  wjSelector,
  onSelect,
}: {
  objektId: string
  wjId: string
  wjSelector: React.ReactNode
  onSelect: (k: PersonenkontoSaldo) => void
}) {
  const { data: konten, isLoading } = useQuery({
    queryKey: ['personenkonten-saldo', objektId, wjId],
    queryFn: () => buchhaltungApi.personenkontenMitSaldo(objektId, wjId ? { wirtschaftsjahr: wjId } : {}),
  })

  const [sortKey, setSortKey] = useState<DebSortKey>('kontonummer')
  const [sortDir, setSortDir] = useState<DebSortDir>('asc')
  const [filters, setFilters] = useState<DebFilters>(DEB_EMPTY)
  const [debitorenart, setDebitorenart] = useState<DebitorenartFilter>('alle')
  const [mieterUst, setMieterUst] = useState<MieterUstFilter>('alle')

  // Die Debitorenart-Auswahl erscheint nur, wenn das Objekt überhaupt Mieterkonten hat
  // (WEG-Objekte: Ansicht unverändert).
  const hatMieterkonten = (konten ?? []).some(istMieterkonto)
  const nachArt = useMemo(
    () => filtereDebitoren(konten ?? [], debitorenart, mieterUst),
    [konten, debitorenart, mieterUst],
  )

  const gesamtOffen = nachArt.reduce((s, k) => s + k.saldo_offen, 0)

  const filtered = useMemo(() => nachArt.filter(k =>
    k.kontonummer.toLowerCase().includes(filters.kontonummer.toLowerCase()) &&
    k.eigentuemer_name.toLowerCase().includes(filters.eigentuemer_name.toLowerCase()) &&
    (k.einheit_nr ?? '').toLowerCase().includes(filters.einheit_nr.toLowerCase()) &&
    (filters.saldo === '' || EUR(k.saldo_offen).includes(filters.saldo)) &&
    k.status.toLowerCase().includes(filters.status.toLowerCase()) &&
    (filters.sepa === '' || (k.sepa_mandat?.aktiv ? 'ja' : 'nein').includes(filters.sepa.toLowerCase())),
  ), [nachArt, filters])

  const sorted = useMemo(() => [...filtered].sort((a, b) => {
    if (sortKey === 'saldo_offen') {
      const diff = a.saldo_offen - b.saldo_offen
      return sortDir === 'asc' ? diff : -diff
    }
    if (sortKey === 'sepa') {
      const av = a.sepa_mandat?.aktiv ? 1 : 0
      const bv = b.sepa_mandat?.aktiv ? 1 : 0
      return sortDir === 'asc' ? av - bv : bv - av
    }
    const getStr = (k: PersonenkontoSaldo) => {
      if (sortKey === 'kontonummer') return k.kontonummer
      if (sortKey === 'eigentuemer_name') return k.eigentuemer_name
      if (sortKey === 'einheit_nr') return k.einheit_nr ?? ''
      return k.status
    }
    const cmp = getStr(a).toLowerCase().localeCompare(getStr(b).toLowerCase(), 'de', { numeric: true })
    return sortDir === 'asc' ? cmp : -cmp
  }), [filtered, sortKey, sortDir])

  const handleSort = (key: DebSortKey) => {
    if (sortKey === key) setSortDir(d => d === 'asc' ? 'desc' : 'asc')
    else { setSortKey(key); setSortDir('asc') }
  }

  const setFilter = (key: keyof DebFilters, val: string) =>
    setFilters(prev => ({ ...prev, [key]: val }))

  const hasFilters = Object.values(filters).some(v => v !== '') || debitorenart !== 'alle'

  const thClass = 'text-left px-3 py-2 text-gray-600 font-medium whitespace-nowrap cursor-pointer select-none hover:bg-gray-100'

  const fi = (key: keyof DebFilters) => (
    <input
      type="text"
      value={filters[key]}
      onChange={e => setFilter(key, e.target.value)}
      placeholder="Filter…"
      className="w-full px-2 py-1 text-xs border border-gray-200 rounded focus:outline-none focus:ring-1 focus:ring-primary-400"
    />
  )

  return (
    <div className="space-y-4">
      <div className="flex justify-between items-center">
        <h1 className="text-2xl font-bold text-gray-900">Debitoren / Personenkonten</h1>
        <div className="flex items-center gap-4">
          {hatMieterkonten && (
            <div className="flex items-center gap-2">
              <label htmlFor="debitorenart-filter" className="text-sm text-gray-500">Debitorenart:</label>
              <select
                id="debitorenart-filter"
                className="rounded border border-gray-300 px-2.5 py-1.5 text-sm focus:outline-none focus:ring-1 focus:ring-primary-400"
                value={debitorenart}
                onChange={e => {
                  setDebitorenart(e.target.value as DebitorenartFilter)
                  setMieterUst('alle')
                }}
              >
                <option value="alle">Alle</option>
                <option value="eigentuemer">Eigentümer</option>
                <option value="mieter">Mieter</option>
              </select>
              {debitorenart === 'mieter' && (
                <select
                  aria-label="Umsatzsteuer (Mieter)"
                  className="rounded border border-gray-300 px-2.5 py-1.5 text-sm focus:outline-none focus:ring-1 focus:ring-primary-400"
                  value={mieterUst}
                  onChange={e => setMieterUst(e.target.value as MieterUstFilter)}
                >
                  <option value="alle">alle</option>
                  <option value="steuerfrei">steuerfrei</option>
                  <option value="steuerpflichtig">steuerpflichtig</option>
                </select>
              )}
            </div>
          )}
          {wjSelector}
          <div className="text-sm text-gray-500">
            Gesamtsaldo:{' '}
            <span className={`font-semibold ${gesamtOffen < 0 ? 'text-red-600' : 'text-green-600'}`}>{EUR(gesamtOffen)}</span>
          </div>
        </div>
      </div>

      {isLoading ? (
        <div className="text-gray-500 text-sm">Lade Personenkonten…</div>
      ) : (
        <div className="space-y-2">
          <div className="bg-white rounded-lg border overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="bg-gray-50 border-b">
                <tr>
                  <th className={thClass} onClick={() => handleSort('kontonummer')}>
                    Konto-Nr. <DebSortIcon active={sortKey === 'kontonummer'} dir={sortDir} />
                  </th>
                  <th className={thClass} onClick={() => handleSort('eigentuemer_name')}>
                    Kontoinhaber <DebSortIcon active={sortKey === 'eigentuemer_name'} dir={sortDir} />
                  </th>
                  <th className={thClass} onClick={() => handleSort('einheit_nr')}>
                    Einheit <DebSortIcon active={sortKey === 'einheit_nr'} dir={sortDir} />
                  </th>
                  <th className={`${thClass} text-right`} onClick={() => handleSort('saldo_offen')}>
                    Saldo <DebSortIcon active={sortKey === 'saldo_offen'} dir={sortDir} />
                  </th>
                  <th className={thClass} onClick={() => handleSort('status')}>
                    Status <DebSortIcon active={sortKey === 'status'} dir={sortDir} />
                  </th>
                  <th className={`${thClass} text-center`} onClick={() => handleSort('sepa')}>
                    SEPA <DebSortIcon active={sortKey === 'sepa'} dir={sortDir} />
                  </th>
                </tr>
                <tr className="bg-white border-b border-gray-100">
                  <td className="px-3 py-1">{fi('kontonummer')}</td>
                  <td className="px-3 py-1">{fi('eigentuemer_name')}</td>
                  <td className="px-3 py-1">{fi('einheit_nr')}</td>
                  <td className="px-3 py-1">{fi('saldo')}</td>
                  <td className="px-3 py-1">{fi('status')}</td>
                  <td className="px-3 py-1">{fi('sepa')}</td>
                </tr>
              </thead>
              <tbody>
                {sorted.length === 0 ? (
                  <tr>
                    <td colSpan={6} className="text-center py-8 text-gray-400">
                      {hasFilters ? 'Keine Einträge entsprechen den Filterkriterien.' : 'Keine Personenkonten vorhanden'}
                    </td>
                  </tr>
                ) : (
                  sorted.map(k => (
                    <tr
                      key={k.id}
                      className="border-t hover:bg-blue-50 cursor-pointer transition-colors"
                      onClick={() => onSelect(k)}
                    >
                      <td className="px-3 py-2.5 font-mono font-semibold text-blue-700">{k.kontonummer}</td>
                      <td className="px-3 py-2.5 font-medium text-gray-900">
                        {k.eigentuemer_name}
                        {istMieterkonto(k) && (
                          <span className="ml-2 inline-flex gap-1 align-middle">
                            <span className="px-1.5 py-0.5 rounded text-[10px] font-medium bg-indigo-100 text-indigo-700">Mieter</span>
                            {k.umsatzsteuer_option && (
                              <span className="px-1.5 py-0.5 rounded text-[10px] font-medium bg-amber-100 text-amber-700">USt</span>
                            )}
                          </span>
                        )}
                      </td>
                      <td className="px-3 py-2.5 text-gray-500">{k.einheit_nr || '—'}</td>
                      <td className={`px-3 py-2.5 text-right font-semibold tabular-nums ${k.saldo_offen < 0 ? 'text-red-600' : 'text-green-600'}`}>
                        {EUR(k.saldo_offen)}
                      </td>
                      <td className="px-3 py-2.5">
                        <Badge value={k.status} />
                      </td>
                      <td className="px-3 py-2.5 text-center">
                        {k.sepa_mandat?.aktiv
                          ? <span className="text-green-500 text-base">✓</span>
                          : <span className="text-gray-300 text-base">—</span>
                        }
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>

          <div className="flex items-center justify-between px-1">
            <p className="text-xs text-gray-500">
              {hasFilters
                ? <><strong>{sorted.length}</strong> von <strong>{(konten ?? []).length}</strong> Konto{(konten ?? []).length !== 1 ? 'en' : ''} angezeigt</>
                : <><strong>{(konten ?? []).length}</strong> Personenkonto{(konten ?? []).length !== 1 ? 'en' : ''} gesamt</>
              }
            </p>
            {hasFilters && (
              <button type="button" onClick={() => { setFilters(DEB_EMPTY); setDebitorenart('alle'); setMieterUst('alle') }} className="text-xs text-primary-600 hover:text-primary-700 underline">
                Filter zurücksetzen
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  )
}

// ---------------------------------------------------------------------------
// Ebene 2: Kontoauszug (Gesamt-Buchungen)
// ---------------------------------------------------------------------------

const ZAHLUNG_STATUS_LABEL: Record<string, string> = {
  aktiv: 'Aktiv',
  storniert: 'Storniert',
  zurueckgegeben: 'Zurückgegeben',
}

type ZahlungsDialog =
  | { art: 'erfassen' }
  | { art: ZahlungAktion; pos: KontoauszugPosition }
  | { art: 'verrechnen'; pos: KontoauszugPosition }
  | { art: 'ruecklastschrift'; pos: KontoauszugPosition }
  | { art: 'ruecklastschrift-gebuehr'; pos: KontoauszugPosition }
  | { art: 'guthaben-auszahlen' }
  | { art: 'auszahlung-stornieren'; pos: KontoauszugPosition }

/** Grund, warum die Zahlungszeile nicht einzeln storniert werden kann: BK-Gutschrift (nur über die Abrechnung) oder schon ausgezahlt (erst die Auszahlung stornieren). */
function stornoSperre(pos: KontoauszugPosition): string | null {
  return zahlungStornoSperre(pos.quelle) ?? ((pos.betrag_ausgezahlt ?? 0) > 0 ? STORNO_ERST_AUSZAHLUNG : null)
}

/** Zurückgegebene Lastschrift-Zahlung (nur dafür ist die Gebührenweiterbelastung möglich). */
function istRueckgabeLastschrift(pos: KontoauszugPosition): boolean {
  return !!pos.zahlung_id && pos.status === 'zurueckgegeben' && pos.quelle === 'lastschrift'
}

const MIET_METHODE_TITEL = {
  soll: 'Soll-Versteuerung: wird sofort gebucht',
  ist: 'Ist-Versteuerung: nur Nebenbuch',
}

export function KontoauszugView({
  konto,
  objektId,
  wjId,
  wjSelector,
  onBack,
  onBuchungClick,
}: {
  konto: PersonenkontoSaldo
  objektId: string
  wjId: string
  wjSelector: React.ReactNode
  onBack: () => void
  onBuchungClick: (b: KontoauszugPosition) => void
}) {
  const [showManuell, setShowManuell] = useState(false)
  const [zahlungsDialog, setZahlungsDialog] = useState<ZahlungsDialog | null>(null)
  const mieterkonto = istMieterkonto(konto)
  // USt-Angaben steuerpflichtiger Saldovorträge (Label „Saldovortrag (inkl. x % USt)“); gleiche Abfrage wie Aktion/Box.
  const saldovortraege = useSaldovortraegeVertrag(konto).data
  const { data, isLoading } = useQuery({
    queryKey: ['kontoauszug', konto.id, wjId],
    queryFn: () => buchhaltungApi.kontoauszug(konto.id, wjId ? { wirtschaftsjahr: wjId } : {}),
  })

  // Guthaben-Auszahlungen: Liste (für Storno-Dialog und Schalterstand) nur laden, wenn das Konto Auszahlungszeilen hat.
  const hatAuszahlung = (data?.positionen ?? []).some(p => istAuszahlungsZeile(p))
  const auszahlungen = useGuthabenAuszahlungen(konto.id, mieterkonto && hatAuszahlung).data
  const guthabenGesamt = summeGuthaben(data?.positionen)

  // Zurückgegebene Lastschriften: ist die Bankgebühr schon weiterbelastet? (Sollstellung 'ruecklastschriftgebuehr' mit
  // Bezug zur Zahlung.) Nur geladen, wenn es solche Zeilen gibt; ohne Ergebnis bleibt die Aktion sichtbar (das Backend lehnt Dubletten ab).
  const hatRueckgabe = (data?.positionen ?? []).some(p => istRueckgabeLastschrift(p))
  const { data: weiterbelastet } = useQuery({
    queryKey: ['miet-sollstellungen', 'rlg', konto.id],
    queryFn: () => mietSollstellungApi.sollstellungen({ personenkonto: konto.id }),
    enabled: mieterkonto && hatRueckgabe,
    select: (liste: MietSollstellung[]) => new Set(
      liste.filter(s => s.typ === 'ruecklastschriftgebuehr' && !s.storniert_am && s.bezug_zahlung_id)
        .map(s => s.bezug_zahlung_id as string),
    ),
  })

  return (
    <div>
      <div className="flex items-center justify-between mb-4">
        <button onClick={onBack} className="flex items-center gap-2 text-sm text-blue-600 hover:underline">
          ← Zurück zur Übersicht
        </button>
        <div className="flex items-center gap-2">
          {mieterkonto && (
            <Button size="sm" onClick={() => setZahlungsDialog({ art: 'erfassen' })}>
              Zahlung erfassen
            </Button>
          )}
          {mieterkonto && kannGuthabenAuszahlen(data?.positionen) && (
            <Button
              variant="secondary" size="sm" data-testid="guthaben-auszahlen"
              title={`Guthaben ${EUR(guthabenGesamt)} an den Mieter auszahlen (dokumentiert eine bereits ausgeführte Überweisung)`}
              onClick={() => setZahlungsDialog({ art: 'guthaben-auszahlen' })}
            >
              Guthaben auszahlen
            </Button>
          )}
          {mieterkonto && <SaldovortragAktion konto={konto} />}
          <Button
            variant="secondary"
            size="sm"
            onClick={() => setShowManuell(true)}
            disabled={mieterkonto}
            title={mieterkonto ? MIETERKONTO_HINWEIS : undefined}
          >
            Forderung erfassen
          </Button>
          {wjSelector}
        </div>
      </div>

      {mieterkonto && (
        <p className="text-xs text-gray-500 mb-3">{MIETERKONTO_HINWEIS}</p>
      )}

      {showManuell && !mieterkonto && konto.vertrag_id && (
        <ManuelleSollstellungDialog
          objektId={objektId}
          evId={konto.vertrag_id}
          personenkontoLabel={`${konto.kontonummer} — ${konto.eigentuemer_name}${konto.einheit_nr ? ` (Einheit ${konto.einheit_nr})` : ''}`}
          onClose={() => setShowManuell(false)}
        />
      )}

      {mieterkonto && zahlungsDialog?.art === 'erfassen' && (
        <ZahlungErfassenDialog konto={konto} objektId={objektId} onClose={() => setZahlungsDialog(null)} />
      )}
      {mieterkonto && zahlungsDialog && (zahlungsDialog.art === 'stornieren' || zahlungsDialog.art === 'zuordnung-aufheben') && zahlungsDialog.pos.zahlung_id && (
        <ZahlungBegruendungDialog
          aktion={zahlungsDialog.art}
          zahlungId={zahlungsDialog.pos.zahlung_id}
          belegnr={zahlungsDialog.pos.bu_nr}
          onClose={() => setZahlungsDialog(null)}
        />
      )}
      {mieterkonto && zahlungsDialog?.art === 'ruecklastschrift' && zahlungsDialog.pos.zahlung_id && (
        <RuecklastschriftDialog
          zahlungId={zahlungsDialog.pos.zahlung_id}
          belegnr={zahlungsDialog.pos.bu_nr}
          objektId={objektId}
          onClose={() => setZahlungsDialog(null)}
        />
      )}
      {mieterkonto && zahlungsDialog?.art === 'ruecklastschrift-gebuehr' && zahlungsDialog.pos.zahlung_id && (
        <RuecklastschriftGebuehrDialog
          zahlungId={zahlungsDialog.pos.zahlung_id}
          belegnr={zahlungsDialog.pos.bu_nr}
          onClose={() => setZahlungsDialog(null)}
        />
      )}
      {mieterkonto && zahlungsDialog?.art === 'guthaben-auszahlen' && (
        <GuthabenAuszahlungDialog konto={konto} objektId={objektId} guthaben={guthabenGesamt} onClose={() => setZahlungsDialog(null)} />
      )}
      {mieterkonto && zahlungsDialog?.art === 'auszahlung-stornieren' && zahlungsDialog.pos.auszahlung_id && (() => {
        const a = auszahlungen?.auszahlungen.find(x => x.id === zahlungsDialog.pos.auszahlung_id)
        return a ? (
          <GuthabenAuszahlungStornoDialog auszahlung={a} schalter={auszahlungen?.schalter} objektId={objektId} onClose={() => setZahlungsDialog(null)} />
        ) : null
      })()}
      {mieterkonto && zahlungsDialog?.art === 'verrechnen' && zahlungsDialog.pos.zahlung_id && (
        <GuthabenVerrechnenDialog
          zahlungId={zahlungsDialog.pos.zahlung_id}
          belegnr={zahlungsDialog.pos.bu_nr}
          guthaben={zahlungsDialog.pos.guthaben ?? 0}
          personenkontoId={konto.id}
          ustOption={konto.umsatzsteuer_option}
          onClose={() => setZahlungsDialog(null)}
        />
      )}

      <div className="bg-white rounded-lg border p-5 mb-4">
        <div className="flex justify-between items-start">
          <div>
            <div className="text-xs text-gray-400 uppercase tracking-wide mb-1">Personenkonto</div>
            <h2 className="text-xl font-bold text-gray-900">
              <span className="font-mono text-blue-700 mr-3">{konto.kontonummer}</span>
              {konto.eigentuemer_name}
              {mieterkonto && (
                <span className="ml-3 inline-flex gap-1 align-middle">
                  <span className="px-1.5 py-0.5 rounded text-[10px] font-medium bg-indigo-100 text-indigo-700">Mieter</span>
                  {konto.umsatzsteuer_option && (
                    <span className="px-1.5 py-0.5 rounded text-[10px] font-medium bg-amber-100 text-amber-700">USt</span>
                  )}
                </span>
              )}
            </h2>
            {konto.einheit_nr && (
              <div className="text-sm text-gray-500 mt-1">Einheit {konto.einheit_nr}</div>
            )}
          </div>
          <div className="text-right">
            <div className="text-xs text-gray-400 mb-1">Aktueller Saldo</div>
            <div className={`text-2xl font-bold tabular-nums ${
              (data?.saldo_gesamt ?? 0) < 0 ? 'text-red-600' : 'text-green-600'
            }`}>
              {EUR(data?.saldo_gesamt ?? konto.saldo_offen)}
            </div>
          </div>
        </div>
      </div>

      {mieterkonto && <SaldovortragBox konto={konto} />}

      {mieterkonto && <MietKautionKarte konto={konto} />}

      {mieterkonto && <GuthabenAuszahlungAbstimmung objektId={objektId} />}

      {mieterkonto && <MieterMahnhistorie konto={konto} />}

      {/* Lastschriftmandate hängen am Eigentumsverhältnis; Mieterkonten haben keines. */}
      {!mieterkonto && <LastschriftmandatSection konto={konto} objektId={objektId} />}

      {isLoading ? (
        <div className="text-gray-500 text-sm">Lade Kontoauszug…</div>
      ) : (
        <div className="bg-white rounded-lg border overflow-hidden">
          <table className="w-full text-sm">
            <thead className="bg-gray-50 border-b">
              <tr>
                <th className="text-left px-4 py-3 text-gray-600 font-medium w-40">OPOS-Nr.</th>
                <th className="text-left px-4 py-3 text-gray-600 font-medium w-32">Datum</th>
                <th className="text-left px-4 py-3 text-gray-600 font-medium">Text</th>
                {mieterkonto && (
                  <>
                    <th className="text-right px-4 py-3 text-gray-600 font-medium w-28">Netto</th>
                    <th className="text-right px-4 py-3 text-gray-600 font-medium w-24">USt</th>
                    <th className="text-right px-4 py-3 text-gray-600 font-medium w-28">Brutto</th>
                    <th className="text-right px-4 py-3 text-gray-600 font-medium w-28" title="Auf den Posten zugeordnete Zahlungen (Nebenbuch, wirkt nicht auf den Saldo)">OP bezahlt</th>
                  </>
                )}
                <th className="text-right px-4 py-3 text-gray-600 font-medium w-28">Soll</th>
                <th className="text-right px-4 py-3 text-gray-600 font-medium w-28">Haben</th>
                <th className="text-right px-4 py-3 text-gray-600 font-medium w-28">Saldo</th>
                {mieterkonto && <th className="text-left px-4 py-3 text-gray-600 font-medium">Aktionen</th>}
                <th className="w-8"></th>
              </tr>
            </thead>
            <tbody>
              {(data?.positionen ?? []).length === 0 ? (
                <tr>
                  <td colSpan={7 + (mieterkonto ? 5 : 0)} className="text-center py-8 text-gray-400">
                    Keine Buchungen vorhanden
                  </td>
                </tr>
              ) : (data?.positionen ?? []).map(pos => (
                <tr
                  key={pos.id}
                  onClick={() => onBuchungClick(pos)}
                  className={`border-t transition-colors ${
                    pos.storniert
                      ? 'bg-gray-50/60 text-gray-400'
                      : pos.hat_detail
                        ? 'hover:bg-blue-50 cursor-pointer'
                        : 'hover:bg-gray-50'
                  }`}
                >
                  <td className={`px-4 py-2.5 font-mono text-xs ${pos.storniert ? 'text-gray-400 line-through' : 'text-blue-700'}`}>
                    {pos.opos_nr ?? pos.bu_nr ?? '—'}
                  </td>
                  <td className={`px-4 py-2.5 whitespace-nowrap ${pos.storniert ? 'text-gray-400' : 'text-gray-700'}`}>
                    {DATUM(pos.buchungsdatum)}
                  </td>
                  <td className={`px-4 py-2.5 max-w-xs truncate ${pos.storniert ? 'text-gray-400' : 'text-gray-800'}`}>
                    <span className={pos.storniert ? 'line-through' : undefined}>{pos.buchungstext || '—'}</span>
                    {mieterkonto && pos.typ === 'sollstellung' && <NebenforderungBadge typ={pos.sollstellungs_typ} saldovortrag={saldovortraege?.find(v => v.id === pos.id)} />}
                    {mieterkonto && pos.buchungsmethode && (
                      <span
                        className="ml-2 inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-medium bg-slate-100 text-slate-600"
                        title={pos.buchungsmethode === 'soll' ? MIET_METHODE_TITEL.soll : MIET_METHODE_TITEL.ist}
                      >
                        {pos.buchungsmethode === 'soll' ? 'Soll-Vers.' : 'Ist-Vers.'}
                      </span>
                    )}
                    {pos.zahlung_id && (
                      <span className="ml-2 no-underline inline-flex items-center gap-1">
                        <Badge value={pos.status ?? 'aktiv'} label={ZAHLUNG_STATUS_LABEL[pos.status ?? 'aktiv'] ?? pos.status ?? ''} />
                        {mieterkonto && <BKErstattungBadge quelle={pos.quelle} />}
                        {!pos.storniert && (pos.guthaben ?? 0) > 0 && (
                          <span
                            className="inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-medium bg-amber-100 text-amber-700"
                            title="Nicht zugeordneter Betrag (Überzahlung) wird als Guthaben geführt"
                          >
                            Guthaben {EUR(pos.guthaben)}
                          </span>
                        )}
                        {mieterkonto && ausgezahltText(pos) && (
                          <span
                            className="inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-medium bg-sky-100 text-sky-700"
                            title="Bereits an den Mieter ausgezahlt (Guthaben-Auszahlung)" data-testid="ausgezahlt-badge"
                          >
                            {ausgezahltText(pos)}
                          </span>
                        )}
                      </span>
                    )}
                    {mieterkonto && istAuszahlungsZeile(pos) && (
                      <span
                        className="ml-2 inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-medium bg-sky-100 text-sky-700 no-underline"
                        title="Guthaben-Auszahlung an den Mieter (Soll: baut das Guthaben ab)" data-testid="auszahlung-badge"
                      >
                        Guthaben-Auszahlung
                      </span>
                    )}
                    {pos.storniert && !pos.zahlung_id && (
                      <span
                        className="ml-2 inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-medium bg-amber-100 text-amber-700 no-underline"
                        title={pos.storniert_grund || 'Storniert'}
                      >
                        storniert{pos.storniert_am ? ` ${DATUM(pos.storniert_am)}` : ''}
                      </span>
                    )}
                  </td>
                  {mieterkonto && (
                    <>
                      <td className={`px-4 py-2.5 text-right tabular-nums ${pos.storniert ? 'text-gray-400 line-through' : 'text-gray-700'}`}>
                        {pos.netto != null ? EUR(pos.netto) : ''}
                      </td>
                      <td className={`px-4 py-2.5 text-right tabular-nums ${pos.storniert ? 'text-gray-400 line-through' : 'text-gray-700'}`}>
                        {pos.ust != null ? EUR(pos.ust) : ''}
                      </td>
                      <td className={`px-4 py-2.5 text-right tabular-nums ${pos.storniert ? 'text-gray-400 line-through' : 'text-gray-800'}`}>
                        {pos.brutto != null ? EUR(pos.brutto) : ''}
                      </td>
                      <td className={`px-4 py-2.5 text-right tabular-nums ${pos.storniert ? 'text-gray-400 line-through' : 'text-gray-600'}`}>
                        {pos.typ === 'sollstellung' && pos.ist_betrag != null ? EUR(pos.ist_betrag) : ''}
                      </td>
                    </>
                  )}
                  <td className={`px-4 py-2.5 text-right tabular-nums ${pos.storniert ? 'text-gray-400 line-through' : 'text-gray-800'}`}>
                    {pos.soll != null ? EUR(pos.soll) : ''}
                  </td>
                  <td className={`px-4 py-2.5 text-right tabular-nums ${pos.storniert ? 'text-gray-400 line-through' : 'text-green-700'}`}>
                    {pos.haben != null ? EUR(pos.haben) : ''}
                  </td>
                  <td className={`px-4 py-2.5 text-right tabular-nums font-semibold ${
                    pos.storniert
                      ? 'text-gray-400'
                      : pos.saldo < 0 ? 'text-red-600' : pos.saldo > 0 ? 'text-green-600' : 'text-gray-500'
                  }`}>
                    {EUR(pos.saldo)}
                  </td>
                  {mieterkonto && (
                    <td className="px-4 py-2.5 whitespace-nowrap" onClick={e => e.stopPropagation()}>
                      {istAuszahlungsZeile(pos) && !pos.storniert && (
                        <button
                          type="button"
                          className="text-xs text-red-600 hover:underline"
                          onClick={() => setZahlungsDialog({ art: 'auszahlung-stornieren', pos })}
                        >
                          Auszahlung stornieren
                        </button>
                      )}
                      {istRueckgabeLastschrift(pos) && (
                        weiterbelastet?.has(pos.zahlung_id as string) ? (
                          <span
                            className="inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-medium bg-rose-100 text-rose-700"
                            title="Die Bankgebühr dieser Rücklastschrift wurde bereits als Forderung weiterbelastet"
                          >
                            Gebühr weiterbelastet
                          </span>
                        ) : (
                          <button
                            type="button"
                            className="text-xs text-blue-600 hover:underline"
                            onClick={() => setZahlungsDialog({ art: 'ruecklastschrift-gebuehr', pos })}
                          >
                            Rücklastschriftgebühr weiterbelasten
                          </button>
                        )
                      )}
                      {pos.zahlung_id && !pos.storniert && (
                        <span className="inline-flex gap-1">
                          {stornoSperre(pos) ? (
                            <button
                              type="button"
                              className="text-xs text-gray-400 cursor-not-allowed"
                              disabled
                              title={stornoSperre(pos) ?? undefined}
                              data-testid={zahlungStornoSperre(pos.quelle) ? 'storno-gesperrt-bk' : 'storno-gesperrt-auszahlung'}
                            >
                              Stornieren
                            </button>
                          ) : (
                            <button
                              type="button"
                              className="text-xs text-red-600 hover:underline"
                              onClick={() => setZahlungsDialog({ art: 'stornieren', pos })}
                            >
                              Stornieren
                            </button>
                          )}
                          {(pos.betrag_zugeordnet ?? 0) > 0 && (
                            <button
                              type="button"
                              className="text-xs text-blue-600 hover:underline ml-2"
                              onClick={() => setZahlungsDialog({ art: 'zuordnung-aufheben', pos })}
                            >
                              Zuordnung aufheben
                            </button>
                          )}
                          {(pos.guthaben ?? 0) > 0 && (
                            <button
                              type="button"
                              className="text-xs text-blue-600 hover:underline ml-2"
                              onClick={() => setZahlungsDialog({ art: 'verrechnen', pos })}
                            >
                              Guthaben verrechnen
                            </button>
                          )}
                          {pos.status === 'aktiv' && pos.quelle === 'lastschrift' && (
                            <button
                              type="button"
                              className="text-xs text-red-600 hover:underline ml-2"
                              onClick={() => setZahlungsDialog({ art: 'ruecklastschrift', pos })}
                            >
                              Rücklastschrift erfassen
                            </button>
                          )}
                        </span>
                      )}
                    </td>
                  )}
                  <td className="px-2 py-2.5 text-gray-400 text-xs">
                    {pos.hat_detail ? '›' : ''}
                  </td>
                </tr>
              ))}
            </tbody>
            {(data?.positionen ?? []).length > 0 && (
              <tfoot className="bg-gray-50 border-t-2 border-gray-300">
                <tr>
                  <td colSpan={5 + (mieterkonto ? 4 : 0)} className="px-4 py-3 text-right font-semibold text-gray-700">
                    Gesamtsaldo
                  </td>
                  <td className={`px-4 py-3 text-right tabular-nums font-bold text-base ${
                    (data?.saldo_gesamt ?? 0) < 0 ? 'text-red-600' : 'text-green-600'
                  }`}>
                    {EUR(data?.saldo_gesamt ?? 0)}
                  </td>
                  <td colSpan={mieterkonto ? 2 : 1} />
                </tr>
              </tfoot>
            )}
          </table>
          {(data?.positionen ?? []).some(p => p.hat_detail) && (
            <div className="px-4 py-2 text-xs text-gray-400 border-t bg-gray-50">
              Buchungen mit › anklicken für Abrechnungsarten-Detail
            </div>
          )}
        </div>
      )}
    </div>
  )
}

// ---------------------------------------------------------------------------
// Lastschriftmandat-Sektion
// ---------------------------------------------------------------------------

const inputCls = 'w-full text-sm border border-gray-300 rounded px-2.5 py-1.5 focus:outline-none focus:border-blue-500'
const labelCls = 'text-xs text-gray-400 mb-1'

function LastschriftmandatSection({ konto, objektId }: { konto: PersonenkontoSaldo; objektId: string }) {
  const queryClient = useQueryClient()
  const [showForm, setShowForm] = useState(false)
  const [mandat, setMandat] = useState<SEPAMandat | null>(konto.sepa_mandat)
  const [formData, setFormData] = useState({ mandatsreferenz: '', iban: '', bic: '', unterzeichnet_am: '' })
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const heute = new Date().toISOString().split('T')[0]

  const openCreate = () => {
    setFormData({
      mandatsreferenz: `${konto.kontonummer}-${heute.replace(/-/g, '')}`,
      iban: konto.eigentuemer_ibans[0] ?? '',
      bic: '',
      unterzeichnet_am: heute,
    })
    setError(null)
    setShowForm(true)
  }

  const openEdit = () => {
    if (!mandat) return
    setFormData({
      mandatsreferenz: mandat.mandatsreferenz,
      iban: mandat.iban,
      bic: mandat.bic,
      unterzeichnet_am: mandat.unterzeichnet_am,
    })
    setError(null)
    setShowForm(true)
  }

  const handleSave = async () => {
    setSaving(true)
    setError(null)
    try {
      if (mandat) {
        const updated = await personenApi.updateSepaMandat(mandat.id, formData)
        setMandat(updated)
      } else {
        const created = await personenApi.createSepaMandat({ ...formData, aktiv: true })
        await personenApi.linkSepaMandat(konto.eigentuemer_id, created.id)
        setMandat(created)
      }
      setShowForm(false)
      queryClient.invalidateQueries({ queryKey: ['personenkonten-saldo', objektId] })
    } catch {
      setError('Fehler beim Speichern. Bitte Eingaben prüfen.')
    } finally {
      setSaving(false)
    }
  }

  const toggleAktiv = async () => {
    if (!mandat) return
    setSaving(true)
    try {
      const updated = await personenApi.updateSepaMandat(mandat.id, { aktiv: !mandat.aktiv })
      setMandat(updated)
      queryClient.invalidateQueries({ queryKey: ['personenkonten-saldo', objektId] })
    } catch {
      setError('Fehler beim Aktualisieren.')
    } finally {
      setSaving(false)
    }
  }

  const set = (field: keyof typeof formData, value: string) =>
    setFormData(prev => ({ ...prev, [field]: value }))

  return (
    <div className="bg-white rounded-lg border p-5 mb-4">
      <div className="flex items-center justify-between mb-3">
        <h3 className="text-sm font-semibold text-gray-700 uppercase tracking-wide">Lastschriftmandat</h3>
        {!mandat && !showForm && (
          <button onClick={openCreate} className="text-sm text-blue-600 hover:text-blue-700">
            + Mandat anlegen
          </button>
        )}
        {mandat && !showForm && (
          <div className="flex gap-3">
            <button onClick={openEdit} className="text-xs text-gray-500 hover:text-gray-700">Bearbeiten</button>
            <button
              onClick={toggleAktiv}
              disabled={saving}
              className={`text-xs ${mandat.aktiv ? 'text-red-500 hover:text-red-700' : 'text-green-600 hover:text-green-800'}`}
            >
              {mandat.aktiv ? 'Deaktivieren' : 'Aktivieren'}
            </button>
          </div>
        )}
      </div>

      {!mandat && !showForm && (
        <p className="text-sm text-gray-400">Kein Lastschriftmandat hinterlegt.</p>
      )}

      {mandat && !showForm && (
        <dl className="grid grid-cols-2 md:grid-cols-4 gap-3 text-sm">
          <div>
            <dt className="text-xs text-gray-400">Mandatsreferenz</dt>
            <dd className="font-mono text-gray-800">{mandat.mandatsreferenz}</dd>
          </div>
          <div>
            <dt className="text-xs text-gray-400">IBAN</dt>
            <dd className="font-mono text-gray-800">{mandat.iban}</dd>
          </div>
          {mandat.bic && (
            <div>
              <dt className="text-xs text-gray-400">BIC</dt>
              <dd className="font-mono text-gray-800">{mandat.bic}</dd>
            </div>
          )}
          <div>
            <dt className="text-xs text-gray-400">Unterzeichnet am</dt>
            <dd className="text-gray-800">{new Date(mandat.unterzeichnet_am).toLocaleDateString('de-DE')}</dd>
          </div>
          <div>
            <dt className="text-xs text-gray-400">Status</dt>
            <dd>
              {mandat.aktiv
                ? <span className="inline-flex px-2 py-0.5 rounded-full text-xs font-medium bg-green-100 text-green-700">aktiv</span>
                : <span className="inline-flex px-2 py-0.5 rounded-full text-xs font-medium bg-gray-100 text-gray-500">inaktiv</span>
              }
            </dd>
          </div>
        </dl>
      )}

      {showForm && (
        <div className="space-y-3">
          <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
            <div className="flex flex-col md:col-span-2">
              <label className={labelCls}>IBAN *</label>
              <IbanInput
                value={formData.iban}
                onChange={v => set('iban', v)}
                onBicFound={(bic) => { if (!formData.bic) set('bic', bic) }}
              />
              {konto.eigentuemer_ibans.length > 0 && (
                <select
                  className="mt-1 w-full text-xs border border-gray-200 rounded px-2 py-1 text-gray-500"
                  value=""
                  onChange={e => e.target.value && set('iban', e.target.value)}
                >
                  <option value="">Bekannte IBAN übernehmen…</option>
                  {konto.eigentuemer_ibans.map(iban => (
                    <option key={iban} value={iban}>{iban}</option>
                  ))}
                </select>
              )}
            </div>
            <div className="flex flex-col">
              <label className={labelCls}>BIC</label>
              <input className={inputCls + ' font-mono'} value={formData.bic} onChange={e => set('bic', e.target.value)} placeholder="XXXXDEXX" />
            </div>
            <div className="flex flex-col">
              <label className={labelCls}>Unterzeichnet am *</label>
              <input type="date" className={inputCls} value={formData.unterzeichnet_am} onChange={e => set('unterzeichnet_am', e.target.value)} />
            </div>
            <div className="flex flex-col md:col-span-2">
              <label className={labelCls}>Mandatsreferenz *</label>
              <input className={inputCls + ' font-mono'} value={formData.mandatsreferenz} onChange={e => set('mandatsreferenz', e.target.value)} />
            </div>
          </div>
          {error && <p className="text-xs text-red-600">{error}</p>}
          <div className="flex gap-2">
            <button
              onClick={handleSave}
              disabled={saving}
              className="bg-blue-600 text-white px-4 py-1.5 rounded text-sm hover:bg-blue-700 disabled:opacity-50"
            >
              {saving ? 'Speichert…' : 'Speichern'}
            </button>
            <button
              onClick={() => setShowForm(false)}
              className="text-sm text-gray-500 hover:text-gray-700 px-3 py-1.5"
            >
              Abbrechen
            </button>
          </div>
        </div>
      )}
    </div>
  )
}

// ---------------------------------------------------------------------------
// Ebene 3: Buchungs-Detail (Teilbuchungen / Abrechnungsarten)
// ---------------------------------------------------------------------------

function BuchungDetailView({
  personenkontoId,
  buchung,
  onBack,
}: {
  personenkontoId: string
  buchung: KontoauszugPosition
  onBack: () => void
}) {
  const { data, isLoading } = useQuery({
    queryKey: ['buchung-detail', buchung.id],
    queryFn: () => buchhaltungApi.buchungDetail(personenkontoId, buchung.id),
  })

  return (
    <div>
      <button onClick={onBack} className="flex items-center gap-2 text-sm text-blue-600 mb-4 hover:underline">
        ← Zurück zum Kontoauszug
      </button>

      <div className="bg-white rounded-lg border p-5 mb-4">
        <div className="flex justify-between items-start">
          <div>
            <div className="text-xs text-gray-400 uppercase tracking-wide mb-1">Buchungs-Detail</div>
            <h2 className="text-xl font-bold text-gray-900 font-mono">{buchung.bu_nr}</h2>
            <div className="text-sm text-gray-500 mt-1">{DATUM(buchung.buchungsdatum)}</div>
            <div className="text-sm text-gray-700 mt-1">{buchung.buchungstext}</div>
          </div>
          <div className="text-right">
            <div className="text-xs text-gray-400 mb-1">Gesamtbetrag</div>
            <div className="text-2xl font-bold tabular-nums text-gray-800">
              {EUR(buchung.soll ?? buchung.haben)}
            </div>
          </div>
        </div>
      </div>

      {isLoading ? (
        <div className="text-gray-500 text-sm">Lade Detail…</div>
      ) : (
        <div className="bg-white rounded-lg border overflow-hidden">
          <div className="px-4 py-3 bg-gray-50 border-b text-xs font-semibold text-gray-500 uppercase tracking-wide">
            Aufschlüsselung nach Abrechnungsart (Unterkonten)
          </div>
          <table className="w-full text-sm">
            <thead className="bg-gray-50 border-b">
              <tr>
                <th className="text-left px-4 py-3 text-gray-600 font-medium">Soll (Unterkonto)</th>
                <th className="text-left px-4 py-3 text-gray-600 font-medium">Bezeichnung</th>
                <th className="text-left px-4 py-3 text-gray-600 font-medium">Haben (Erlöskonto)</th>
                <th className="text-left px-4 py-3 text-gray-600 font-medium">BA</th>
                <th className="text-left px-4 py-3 text-gray-600 font-medium">tilgt OP</th>
                <th className="text-right px-4 py-3 text-gray-600 font-medium">Betrag</th>
              </tr>
            </thead>
            <tbody>
              {(data?.positionen ?? []).length === 0 ? (
                <tr>
                  <td colSpan={6} className="text-center py-8 text-gray-400">
                    Keine Teilbuchungen vorhanden
                  </td>
                </tr>
              ) : (data?.positionen ?? []).map(p => (
                <tr key={p.id} className="border-t hover:bg-gray-50">
                  <td className="px-4 py-2.5 font-mono font-semibold text-blue-700">
                    {p.soll_unterkonto || '—'}
                  </td>
                  <td className="px-4 py-2.5 text-gray-700">{p.soll_unterkonto_bezeichnung || '—'}</td>
                  <td className="px-4 py-2.5 font-mono text-gray-500">
                    {p.haben_konto}
                    {p.haben_konto_name && (
                      <span className="font-sans text-gray-400"> — {p.haben_konto_name}</span>
                    )}
                  </td>
                  <td className="px-4 py-2.5">
                    <span className="inline-block px-2 py-0.5 text-xs bg-blue-100 text-blue-700 rounded">
                      {p.ba}
                    </span>
                  </td>
                  <td className="px-4 py-2.5 whitespace-nowrap">
                    {p.op_nummer ? (
                      <>
                        <span className="font-mono text-xs text-blue-700">{p.op_nummer}</span>
                        {p.op_periode && (
                          <span className="text-gray-500 text-xs"> · {PERIODE(p.op_periode)}</span>
                        )}
                        {p.op_status === 'teilbezahlt' && (
                          <span className="ml-1 inline-block px-1.5 py-0.5 text-[10px] bg-yellow-100 text-yellow-700 rounded">
                            teilbezahlt
                          </span>
                        )}
                      </>
                    ) : (
                      <span className="text-gray-400">—</span>
                    )}
                  </td>
                  <td className="px-4 py-2.5 text-right tabular-nums font-semibold text-gray-800">
                    {EUR(p.betrag)}
                  </td>
                </tr>
              ))}
            </tbody>
            {(data?.positionen ?? []).length > 0 && (
              <tfoot className="bg-gray-50 border-t-2 border-gray-300">
                <tr>
                  <td colSpan={4} className="px-4 py-3 text-right font-semibold text-gray-700">Gesamt</td>
                  <td className="px-4 py-3 text-right tabular-nums font-bold">
                    {EUR(data?.gesamt_betrag ?? 0)}
                  </td>
                </tr>
              </tfoot>
            )}
          </table>
        </div>
      )}
    </div>
  )
}

// ---------------------------------------------------------------------------
// Ebene 3 (Soll-Seite): Sollstellungs-Detail — Aufteilung nach Abrechnungsart
// ---------------------------------------------------------------------------

function SollstellungDetailView({
  personenkontoId,
  buchung,
  onBack,
}: {
  personenkontoId: string
  buchung: KontoauszugPosition
  onBack: () => void
}) {
  const { data, isLoading } = useQuery({
    queryKey: ['sollstellung-detail', buchung.id],
    queryFn: () => buchhaltungApi.sollstellungDetail(personenkontoId, buchung.id),
  })

  const offen = (data?.soll_betrag ?? 0) - (data?.ist_betrag ?? 0)
  // Miet-Sollstellung (Mieterkonto): Positionen tragen zusätzlich Netto/USt/Brutto.
  const mietPositionen = (data?.positionen ?? []).some(p => p.netto !== undefined)

  return (
    <div>
      <button onClick={onBack} className="flex items-center gap-2 text-sm text-blue-600 mb-4 hover:underline">
        ← Zurück zum Kontoauszug
      </button>

      <div className="bg-white rounded-lg border p-5 mb-4">
        <div className="flex justify-between items-start">
          <div>
            <div className="text-xs text-gray-400 uppercase tracking-wide mb-1">Sollstellungs-Detail</div>
            <h2 className="text-xl font-bold text-gray-900 font-mono">{data?.opos_nr ?? buchung.opos_nr ?? buchung.bu_nr}</h2>
            <div className="text-sm text-gray-700 mt-1">{buchung.buchungstext}</div>
          </div>
          <div className="text-right">
            <div className="text-xs text-gray-400 mb-1">Soll-Betrag</div>
            <div className="text-2xl font-bold tabular-nums text-gray-800">
              {EUR(data?.soll_betrag ?? buchung.soll)}
            </div>
            <div className="text-xs text-gray-400 mt-1">
              davon getilgt {EUR(data?.ist_betrag ?? 0)} · offen {EUR(offen)}
            </div>
          </div>
        </div>
      </div>

      {isLoading ? (
        <div className="text-gray-500 text-sm">Lade Detail…</div>
      ) : (
        <div className="bg-white rounded-lg border overflow-hidden">
          <div className="px-4 py-3 bg-gray-50 border-b text-xs font-semibold text-gray-500 uppercase tracking-wide">
            Aufschlüsselung nach Abrechnungsart
          </div>
          <table className="w-full text-sm">
            <thead className="bg-gray-50 border-b">
              <tr>
                <th className="text-left px-4 py-3 text-gray-600 font-medium w-24">AA</th>
                <th className="text-left px-4 py-3 text-gray-600 font-medium">Bezeichnung</th>
                <th className="text-left px-4 py-3 text-gray-600 font-medium">Erlöskonto</th>
                {mietPositionen && (
                  <>
                    <th className="text-right px-4 py-3 text-gray-600 font-medium w-28">Netto</th>
                    <th className="text-right px-4 py-3 text-gray-600 font-medium w-24">USt</th>
                  </>
                )}
                <th className="text-right px-4 py-3 text-gray-600 font-medium w-28">{mietPositionen ? 'Brutto' : 'Soll'}</th>
                <th className="text-right px-4 py-3 text-gray-600 font-medium w-28">getilgt</th>
              </tr>
            </thead>
            <tbody>
              {(data?.positionen ?? []).length === 0 ? (
                <tr>
                  <td colSpan={5 + (mietPositionen ? 2 : 0)} className="text-center py-8 text-gray-400">
                    Keine Abrechnungsarten-Aufteilung vorhanden
                  </td>
                </tr>
              ) : (data?.positionen ?? []).map(p => (
                <tr key={p.id} className="border-t hover:bg-gray-50">
                  <td className="px-4 py-2.5">
                    <span className="inline-block px-2 py-0.5 text-xs bg-blue-100 text-blue-700 rounded font-mono font-semibold">
                      {p.ba || '—'}
                    </span>
                  </td>
                  <td className="px-4 py-2.5 text-gray-700">{p.ba_bezeichnung || '—'}</td>
                  <td className="px-4 py-2.5 font-mono text-gray-500">
                    {p.erloeskonto || '—'}
                    {p.erloeskonto_name && (
                      <span className="font-sans text-gray-400"> — {p.erloeskonto_name}</span>
                    )}
                  </td>
                  {mietPositionen && (
                    <>
                      <td className="px-4 py-2.5 text-right tabular-nums text-gray-700">{EUR(p.netto ?? 0)}</td>
                      <td className="px-4 py-2.5 text-right tabular-nums text-gray-700">
                        {EUR(p.ust_betrag ?? 0)}
                        {p.ust_satz != null && <span className="text-xs text-gray-400 ml-1">({p.ust_satz} %)</span>}
                      </td>
                    </>
                  )}
                  <td className="px-4 py-2.5 text-right tabular-nums font-semibold text-gray-800">
                    {EUR(p.betrag)}
                  </td>
                  <td className="px-4 py-2.5 text-right tabular-nums text-green-700">
                    {p.ist_betrag_split ? EUR(p.ist_betrag_split) : '—'}
                  </td>
                </tr>
              ))}
            </tbody>
            {(data?.positionen ?? []).length > 0 && (
              <tfoot className="bg-gray-50 border-t-2 border-gray-300">
                <tr>
                  <td colSpan={3} className="px-4 py-3 text-right font-semibold text-gray-700">Gesamt</td>
                  {mietPositionen && (
                    <>
                      <td className="px-4 py-3 text-right tabular-nums font-bold">{EUR(data?.summe_netto ?? 0)}</td>
                      <td className="px-4 py-3 text-right tabular-nums font-bold">{EUR(data?.summe_ust ?? 0)}</td>
                    </>
                  )}
                  <td className="px-4 py-3 text-right tabular-nums font-bold">
                    {EUR((data?.positionen ?? []).reduce((s, p) => s + p.betrag, 0))}
                  </td>
                  <td className="px-4 py-3 text-right tabular-nums font-bold text-green-700">
                    {EUR((data?.positionen ?? []).reduce((s, p) => s + p.ist_betrag_split, 0))}
                  </td>
                </tr>
              </tfoot>
            )}
          </table>
        </div>
      )}
    </div>
  )
}
