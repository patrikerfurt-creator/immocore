import { useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { buchhaltungApi } from '../../api/buchhaltung'
import { rechnungenApi } from '../../api/rechnungen'
import { wirtschaftsjahreApi } from '../../api/wirtschaftsjahre'
import { useObjektStore } from '../../stores/objekt'
import { Button } from '../../components/ui/Button'
import { ManuelleSollstellungDialog } from './ManuelleSollstellungDialog'
import { SAVO_MIETER_HINWEIS, istMieterkonto } from './mieterkonto'
import { MANUELL_GESPERRT_HINWEIS, istManuellGesperrt, ohneGesperrteKonten } from './kontoSperren'
import { istZhSev } from './ustVoranmeldungHilfen'
import { apiFehler } from '../../api/fehler'
import type {
  Konto, Buchungsart, PersonenkontoSaldo, Kreditor, KreditorOP, Wirtschaftsjahr,
} from '../../types'

// Sentinel-Wert für die synthetische Dropdown-Option „Manuelle Sollstellung".
const MANUELL_BA = '__MANUELL__'

interface HausgeldSollstellung {
  id: string
  periode: string | null
  buchungsart_kuerzel: string | null
  sollstellungs_typ?: string | null
  soll_betrag: number | string
  ist_betrag: number | string
}

const EUR = (v: number | string) =>
  Number(v).toLocaleString('de-DE', { style: 'currency', currency: 'EUR' })
const DATUM = (s: string) => new Date(s).toLocaleDateString('de-DE')

function today() {
  return new Date().toISOString().slice(0, 10)
}

type KontoTyp = 'sachkonto' | 'personenkonto' | 'kreditorenkonto'

interface FormState {
  buchungsart: string
  buchungsdatum: string
  belegnr: string
  buchungstext: string
  betrag: string
  // Soll-Seite
  soll_typ: KontoTyp
  soll_konto: string
  soll_personenkonto: string
  soll_kreditor: string
  // Haben-Seite
  haben_typ: KontoTyp
  haben_konto: string
  haben_personenkonto: string
  haben_kreditor: string
}

interface ZeFormState {
  personenkonto_id: string
  bank_sachkonto_id: string
  betrag: string
  buchungsdatum: string
  buchungstext: string
  buchungsart: string
  selectedSsIds: string[]
}

const EMPTY: FormState = {
  buchungsart: '',
  buchungsdatum: today(),
  belegnr: '',
  buchungstext: '',
  betrag: '',
  soll_typ: 'sachkonto',
  soll_konto: '',
  soll_personenkonto: '',
  soll_kreditor: '',
  haben_typ: 'sachkonto',
  haben_konto: '',
  haben_personenkonto: '',
  haben_kreditor: '',
}

const ZE_EMPTY: ZeFormState = {
  personenkonto_id: '',
  bank_sachkonto_id: '',
  betrag: '',
  buchungsdatum: today(),
  buchungstext: '',
  buchungsart: '',
  selectedSsIds: [],
}

// ── Konto-Dropdown ───────────────────────────────────────────────────────────
interface KontoDropdownProps {
  seite: 'soll' | 'haben'
  typ: KontoTyp
  value: string
  onChange: (e: React.ChangeEvent<HTMLSelectElement>) => void
  aktiveKonten: Konto[]
  personenkonten: PersonenkontoSaldo[]
  kreditoren: Kreditor[]
}

function KontoDropdown({
  seite, typ, value, onChange,
  aktiveKonten, personenkonten, kreditoren,
}: KontoDropdownProps) {
  const ringClass = seite === 'soll' ? 'focus:ring-blue-500' : 'focus:ring-gray-500'
  const base = `border rounded-lg px-3 py-2 text-sm w-full bg-white focus:outline-none focus:ring-2 ${ringClass}`

  if (typ === 'sachkonto') {
    return (
      <select value={value} onChange={onChange} className={base}>
        <option value="">— Sachkonto wählen —</option>
        {aktiveKonten.map(k => (
          <option key={k.id} value={k.id}>{k.kontonummer} — {k.kontoname}</option>
        ))}
      </select>
    )
  }

  if (typ === 'personenkonto') {
    return (
      <select value={value} onChange={onChange} className={base}>
        <option value="">— Personenkonto wählen —</option>
        {personenkonten.map(p => (
          <option key={p.id} value={p.id}>{p.kontonummer} — {p.eigentuemer_name}</option>
        ))}
      </select>
    )
  }

  // kreditorenkonto
  return (
    <select value={value} onChange={onChange} className={base}>
      <option value="">— Kreditor wählen —</option>
      {kreditoren.map(k => (
        <option key={k.id} value={k.id}>{k.kreditorennummer} — {k.name}</option>
      ))}
    </select>
  )
}

// ── Hauptkomponente ──────────────────────────────────────────────────────────
export function Dialogbuchhaltung() {
  const objektId = useObjektStore(s => s.selectedId)
  const istMietobjekt = istZhSev(useObjektStore(s => s.selectedTyp))
  const qc = useQueryClient()
  const [modus, setModus] = useState<'sachkonto' | 'personenkonto' | 'kreditor'>('sachkonto')
  const [form, setForm] = useState<FormState>(EMPTY)
  const [zeForm, setZeForm] = useState<ZeFormState>(ZE_EMPTY)
  const [success, setSuccess] = useState(false)
  const [zeSuccess, setZeSuccess] = useState(false)
  const [aktuellerStapelId, setAktuellerStapelId] = useState<string | null>(null)
  const [editingId, setEditingId] = useState<string | null>(null)
  const [selectedWjId, setSelectedWjId] = useState<string | null>(null)
  const [savoRichtung, setSavoRichtung] = useState<'soll' | 'haben'>('soll')
  const [savoZeilen, setSavoZeilen] = useState<{ ba_nr: string; betrag: string }[]>([{ ba_nr: '900', betrag: '' }])
  // Sachkonto-Saldovortrag (z.B. Bank 18000 gegen 90000)
  const [savoSkKontoId, setSavoSkKontoId] = useState('')
  const [savoSkRichtung, setSavoSkRichtung] = useState<'soll' | 'haben'>('soll')
  // Ausbuchung offener Kreditor-Posten (BA 056)
  const [ausbuchungKreditorId, setAusbuchungKreditorId] = useState('')
  const [ausbuchungGegenkontoId, setAusbuchungGegenkontoId] = useState('')
  const [ausbuchungOpNummern, setAusbuchungOpNummern] = useState<number[]>([])
  const [ausbuchungMeldung, setAusbuchungMeldung] = useState<string | null>(null)
  // Beim Bearbeiten übernommenes, inzwischen gesperrtes Konto (1576/1780 in ZH/SEV): wird nicht angeboten, die Wahl bleibt leer.
  const [gesperrtHinweis, setGesperrtHinweis] = useState<string | null>(null)

  const { data: offeneStapel } = useQuery({
    queryKey: ['buchungsstapel', objektId, 'offen'],
    queryFn: () => buchhaltungApi.stapelListe({ objekt: objektId!, status: 'offen' }),
    enabled: !!objektId,
    select: (data: { id: string; bezeichnung: string; anzahl_buchungen: number; gesamt_summe: number }[]) => data,
  })

  const aktuellerStapel = offeneStapel?.find((s: { id: string }) => s.id === aktuellerStapelId)
    ?? (aktuellerStapelId ? null : offeneStapel?.[0] ?? null)

  const stapelAnlegenMut = useMutation({
    mutationFn: () => buchhaltungApi.stapelAnlegen(objektId!),
    onSuccess: (stapel: { id: string }) => {
      setAktuellerStapelId(stapel.id)
      qc.invalidateQueries({ queryKey: ['buchungsstapel', objektId] })
    },
  })

  const ausbuchenMut = useMutation({
    mutationFn: (stapelId: string) => buchhaltungApi.stapelAusbuchen(stapelId),
    onSuccess: () => {
      setAktuellerStapelId(null)
      invalidateAll()
      qc.invalidateQueries({ queryKey: ['buchungen'] })
    },
  })

  const { data: buchungsarten } = useQuery({
    queryKey: ['buchungsarten-manuell', modus],
    queryFn: () => buchhaltungApi.buchungsartenManuell(modus),
    enabled: !!objektId,
  })

  // Alle Buchungsarten — für die Abrechnungsart-Auswahl beim Saldovortrag
  const { data: alleBuchungsarten } = useQuery({
    queryKey: ['buchungsarten-alle'],
    queryFn: () => buchhaltungApi.buchungsarten(),
    enabled: !!objektId,
  })

  const { data: wirtschaftsjahre } = useQuery({
    queryKey: ['wirtschaftsjahre', objektId],
    queryFn: () => wirtschaftsjahreApi.list({ objekt: objektId! }),
    enabled: !!objektId,
    select: (wjs: Wirtschaftsjahr[]) => [...wjs].sort((a, b) => b.jahr - a.jahr),
  })

  // Aktives WJ: zuerst selectedWjId, dann das neueste offene, dann das neueste gesamt
  const aktivesWj: Wirtschaftsjahr | undefined = (() => {
    if (!wirtschaftsjahre?.length) return undefined
    if (selectedWjId) return wirtschaftsjahre.find(w => w.id === selectedWjId)
    return (
      wirtschaftsjahre.find(w => w.status === 'offen') ??
      wirtschaftsjahre[0]
    )
  })()

  const { data: konten } = useQuery({
    queryKey: ['konten', objektId, aktivesWj?.id],
    queryFn: () =>
      buchhaltungApi.konten(objektId!, aktivesWj ? { wirtschaftsjahr: aktivesWj.id } : undefined),
    enabled: !!objektId,
  })

  const { data: personenkonten } = useQuery({
    queryKey: ['personenkonten-saldo', objektId],
    queryFn: () => buchhaltungApi.personenkontenMitSaldo(objektId!),
    enabled: !!objektId,
    // Mieterkonten: Zahlungseingang läuft über das Mieterkonto (Debitoren) bzw. E-Banking; Abgang/Saldovortrag/Dialogbuchung bleiben gesperrt -> hier nicht wählbar.
    select: (data: PersonenkontoSaldo[]) => data.filter(p => p.status === 'aktiv' && !istMieterkonto(p)),
  })

  const { data: kreditoren } = useQuery({
    queryKey: ['kreditoren-dialog'],
    queryFn: () => rechnungenApi.kreditoren(),
    enabled: !!objektId,
    select: (data: Kreditor[]) => data.filter(k => k.aktiv),
  })

  const { data: letzteZehn } = useQuery({
    queryKey: ['buchungen-dialog', objektId],
    queryFn: () =>
      buchhaltungApi.buchungen(
        objektId ? { objekt: objektId, limit: '10' } : {}
      ),
    enabled: !!objektId,
  })

  // Richtung aus gewählter Buchungsart ableiten
  const selectedBa = (buchungsarten ?? []).find((ba: Buchungsart) => String(ba.id) === String(zeForm.buchungsart))
  const zeRichtung: 'eingang' | 'abgang' | null = (selectedBa as (Buchungsart & { richtung?: string }))?.richtung as 'eingang' | 'abgang' | null ?? null
  // Saldovortrag: BA 99 → gegen 90080 statt Bank, Soll/Haben-Wahl
  const istSavo = selectedBa?.nr === '99'
  // Manuelle Sollstellung: synthetische Dropdown-Option, öffnet den Dialog.
  const istManuell = zeForm.buchungsart === MANUELL_BA
  const abrechnungsarten = (alleBuchungsarten ?? []).filter((ba: Buchungsart) => !['70', '71', '72', '99'].includes(ba.nr))
  const savoSumme = savoZeilen.reduce((s, z) => s + (Number(z.betrag) || 0), 0)
  // Sachkonto-Saldovortrag: BA 99 im Sachkonto-Tab → Gegenkonto 90000 fest
  const selectedFormBa = (buchungsarten ?? []).find((ba: Buchungsart) => String(ba.id) === String(form.buchungsart))
  const istSachkontoSavo = modus === 'sachkonto' && selectedFormBa?.nr === '99'

  // Kreditorische Zahlung: Richtung der BA und gewählter Kreditor
  const kreditorRichtung: 'eingang' | 'abgang' | null = modus === 'kreditor'
    ? ((selectedFormBa as (Buchungsart & { richtung?: string }) | undefined)
        ?.richtung as 'eingang' | 'abgang' | null ?? null)
    : null
  // BA 056 — Ausbuchung offener Posten: eigene Maske, keine Soll/Haben-Eingabe.
  // Die Seite hängt nicht an der BA, sondern je Posten an Forderung/Verbindlichkeit.
  const istKreditorAusbuchung = modus === 'kreditor' && selectedFormBa?.nr === '056'
  const gewaehlterKreditorId = istKreditorAusbuchung
    ? ausbuchungKreditorId
    : (form.soll_typ === 'kreditorenkonto' ? form.soll_kreditor : '') ||
      (form.haben_typ === 'kreditorenkonto' ? form.haben_kreditor : '')

  // Offene Posten des Kreditors — bei Zahlungseingang, Zahlungsausgang und Ausbuchung
  const { data: offeneKreditorOPs } = useQuery({
    queryKey: ['kreditor-ops-dialog', gewaehlterKreditorId, objektId],
    queryFn: () => buchhaltungApi.eBankingKreditorOPs({
      objekt: objektId!,
      kreditor: gewaehlterKreditorId,
    }),
    enabled: (!!kreditorRichtung || istKreditorAusbuchung)
      && !!gewaehlterKreditorId && !!objektId,
  })

  const ausbuchungOPs = istKreditorAusbuchung ? (offeneKreditorOPs ?? []) : []
  const ausbuchungAlleGewaehlt =
    ausbuchungOPs.length > 0 && ausbuchungOpNummern.length === ausbuchungOPs.length
  const ausbuchungGewaehlt = ausbuchungOPs.filter(
    op => ausbuchungOpNummern.includes(op.op_nummer))
  const ausbuchungSumme = ausbuchungGewaehlt.reduce(
    (s, op) => s + Number(op.betrag_offen), 0)
  const kannAusbuchen =
    !!objektId && !!ausbuchungKreditorId && !!ausbuchungGegenkontoId &&
    ausbuchungOpNummern.length > 0 && !!form.buchungsdatum

  const opAusbuchenMut = useMutation({
    mutationFn: () => buchhaltungApi.kreditorOPsAusbuchen({
      objekt: objektId!,
      op_nummern: ausbuchungOpNummern,
      gegenkonto: ausbuchungGegenkontoId,
      buchungsdatum: form.buchungsdatum,
      buchungstext: form.buchungstext || undefined,
    }),
    onSuccess: res => {
      invalidateAll()
      qc.invalidateQueries({ queryKey: ['kreditor-ops-dialog'] })
      setAusbuchungOpNummern([])
      setAusbuchungMeldung(
        `${res.anzahl} offene(r) Posten über ${EUR(res.summe)} gegen ` +
        `${res.gegenkonto} ausgebucht (Verbindlichkeiten ` +
        `${EUR(res.summe_verbindlichkeiten)}, Forderungen ` +
        `${EUR(res.summe_forderungen)}).`
      )
    },
  })

  // Offene Sollstellungen für ausgewähltes Personenkonto (nur bei Eingang + Betrag)
  const { data: offeneSollstellungen } = useQuery({
    queryKey: ['ze-sollstellungen', zeForm.personenkonto_id, objektId],
    queryFn: () => buchhaltungApi.hausgeldSollstellungen({
      personenkonto: zeForm.personenkonto_id,
      objekt: objektId!,
      status: 'offen',
    }),
    enabled: modus === 'personenkonto' && zeRichtung === 'eingang' && !!zeForm.personenkonto_id && !!objektId,
  })

  const invalidateAll = () => {
    qc.invalidateQueries({ queryKey: ['buchungen-dialog', objektId] })
    qc.invalidateQueries({ queryKey: ['buchungen'] })
    qc.invalidateQueries({ queryKey: ['buchungsstapel', objektId] })
    qc.invalidateQueries({ queryKey: ['personenkonten-saldo', objektId] })
    // offene Posten (eBanking-Debitor + Zahlungseingang) nach Savo/Buchung aktualisieren
    qc.invalidateQueries({ queryKey: ['hg-sollstellungen-ebanking', objektId] })
    qc.invalidateQueries({ queryKey: ['ze-sollstellungen'] })
    qc.invalidateQueries({ queryKey: ['hausgeld-sollstellungen'] })
  }

  function buildPayload(f: FormState) {
    return {
      objekt: objektId!,
      buchungsart: f.buchungsart || undefined,
      buchungsdatum: f.buchungsdatum,
      belegnr: f.belegnr,
      buchungstext: f.buchungstext,
      betrag: f.betrag as unknown as number,
      soll_konto: f.soll_typ === 'sachkonto' ? f.soll_konto || undefined : undefined,
      haben_konto: f.haben_typ === 'sachkonto' ? f.haben_konto || undefined : undefined,
      personenkonto: f.soll_typ === 'personenkonto'
        ? f.soll_personenkonto || undefined
        : f.haben_typ === 'personenkonto'
          ? f.haben_personenkonto || undefined
          : undefined,
      kreditor: f.soll_typ === 'kreditorenkonto'
        ? f.soll_kreditor || undefined
        : f.haben_typ === 'kreditorenkonto'
          ? f.haben_kreditor || undefined
          : undefined,
    }
  }

  const buchenMut = useMutation({
    mutationFn: async () => {
      let stapelId = aktuellerStapel?.id ?? null
      if (!stapelId) {
        const neuerStapel = await buchhaltungApi.stapelAnlegen(objektId!) as { id: string }
        stapelId = neuerStapel.id
        setAktuellerStapelId(stapelId)
      }
      return buchhaltungApi.createBuchung({
        ...buildPayload(form),
        wirtschaftsjahr: aktivesWj?.id ?? undefined,
        stapel: stapelId,
      } as never)
    },
    onSuccess: () => {
      invalidateAll()
      setForm({ ...EMPTY, buchungsdatum: form.buchungsdatum })
      setSuccess(true)
      setTimeout(() => setSuccess(false), 3000)
    },
  })

  const aktualisierenMut = useMutation({
    mutationFn: () =>
      buchhaltungApi.updateBuchung(editingId!, buildPayload(form) as never),
    onSuccess: () => {
      invalidateAll()
      setEditingId(null)
      setGesperrtHinweis(null)
      setForm(EMPTY)
      setSuccess(true)
      setTimeout(() => setSuccess(false), 3000)
    },
  })

  const zeMut = useMutation({
    mutationFn: () => {
      if (zeRichtung === 'abgang') {
        return buchhaltungApi.abgang(zeForm.personenkonto_id, {
          bank_sachkonto_id: zeForm.bank_sachkonto_id,
          betrag: Number(zeForm.betrag),
          buchungsdatum: zeForm.buchungsdatum,
          buchungstext: zeForm.buchungstext || undefined,
          buchungsart_id: zeForm.buchungsart || undefined,
        })
      }
      return buchhaltungApi.zahlungseingang(zeForm.personenkonto_id, {
        bank_sachkonto_id: zeForm.bank_sachkonto_id,
        betrag: Number(zeForm.betrag),
        buchungsdatum: zeForm.buchungsdatum,
        buchungstext: zeForm.buchungstext || undefined,
        buchungsart_id: zeForm.buchungsart || undefined,
        wirtschaftsjahr_id: aktivesWj?.id,
        sollstellungs_ids: zeForm.selectedSsIds.length > 0 ? zeForm.selectedSsIds : undefined,
      })
    },
    onSuccess: () => {
      invalidateAll()
      setZeForm({ ...ZE_EMPTY, buchungsdatum: zeForm.buchungsdatum })
      setZeSuccess(true)
      setTimeout(() => setZeSuccess(false), 4000)
    },
  })

  const setZe = (field: keyof ZeFormState) => (
    e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>
  ) => setZeForm(prev => ({ ...prev, [field]: e.target.value }))

  const kannZeBuchen =
    !!zeForm.personenkonto_id &&
    !!zeForm.bank_sachkonto_id &&
    !!zeForm.betrag &&
    Number(zeForm.betrag) > 0 &&
    !!zeForm.buchungsdatum

  const savoMut = useMutation({
    mutationFn: () => buchhaltungApi.saldovortrag(zeForm.personenkonto_id, {
      richtung: savoRichtung,
      buchungsdatum: zeForm.buchungsdatum,
      buchungstext: zeForm.buchungstext || undefined,
      wirtschaftsjahr_id: aktivesWj?.id,
      zeilen: savoZeilen
        .filter(z => z.ba_nr && Number(z.betrag) > 0)
        .map(z => ({ ba_nr: z.ba_nr, betrag: Number(z.betrag) })),
    }),
    onSuccess: () => {
      invalidateAll()
      setSavoZeilen([{ ba_nr: '900', betrag: '' }])
      setZeForm(prev => ({ ...ZE_EMPTY, buchungsart: prev.buchungsart, buchungsdatum: prev.buchungsdatum }))
      setZeSuccess(true)
      setTimeout(() => setZeSuccess(false), 4000)
    },
  })

  const kannSavoBuchen =
    !!zeForm.personenkonto_id &&
    !!zeForm.buchungsdatum &&
    savoZeilen.some(z => z.ba_nr && Number(z.betrag) > 0)

  function handleEditClick(buchungId: string) {
    buchhaltungApi.getBuchung(buchungId).then((b) => {
      const gesperrt = (id: string | null | undefined) =>
        !!id && (konten ?? []).some((k: Konto) => k.id === id && istManuellGesperrt(k.kontonummer, istMietobjekt))
      const sollGesperrt = gesperrt(b.soll_konto)
      const habenGesperrt = gesperrt(b.haben_konto)
      setGesperrtHinweis(sollGesperrt || habenGesperrt
        ? `${sollGesperrt ? 'Soll' : 'Haben'}-Konto ist gesperrt: ${MANUELL_GESPERRT_HINWEIS} Bitte ein anderes Konto wählen.`
        : null)
      setEditingId(buchungId)
      setForm({
        buchungsart: b.buchungsart ?? '',
        buchungsdatum: b.buchungsdatum ?? today(),
        belegnr: b.belegnr ?? '',
        buchungstext: b.buchungstext ?? '',
        betrag: String(b.betrag ?? ''),
        soll_typ: 'sachkonto',
        soll_konto: sollGesperrt ? '' : b.soll_konto ?? '',
        soll_personenkonto: '',
        soll_kreditor: '',
        haben_typ: 'sachkonto',
        haben_konto: habenGesperrt ? '' : b.haben_konto ?? '',
        haben_personenkonto: '',
        haben_kreditor: '',
      })
    })
  }

  function handleEditAbbrechen() {
    setGesperrtHinweis(null)
    setEditingId(null)
    setForm(EMPTY)
  }

  const set = (field: keyof FormState) => (
    e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>
  ) => setForm(prev => ({ ...prev, [field]: e.target.value }))

  // Buchungsart wählen — im Kreditorenmodus bestimmt die Richtung der BA, auf
  // welcher Seite das Kreditorkonto steht. Ein Zahlungsausgang baut die
  // Verbindlichkeit ab: Kreditor im Soll, Bank im Haben. Ein Zahlungseingang
  // (Rueckzahlung/Erstattung) umgekehrt. Eine bereits getroffene Auswahl wird
  // beim Umschalten auf die andere Seite mitgenommen.
  const setBuchungsartMitRichtung = (
    e: React.ChangeEvent<HTMLSelectElement>
  ) => {
    const id = e.target.value
    const ba = (buchungsarten ?? []).find(
      (b: Buchungsart) => String(b.id) === String(id)
    ) as (Buchungsart & { richtung?: 'eingang' | 'abgang' | null }) | undefined

    setForm(prev => {
      const next = { ...prev, buchungsart: id }
      if (modus !== 'kreditor' || !ba?.richtung) return next
      const kreditorImSoll = ba.richtung === 'abgang'
      return {
        ...next,
        soll_typ:  kreditorImSoll ? 'kreditorenkonto' : 'sachkonto',
        haben_typ: kreditorImSoll ? 'sachkonto' : 'kreditorenkonto',
        soll_kreditor:  kreditorImSoll ? (prev.soll_kreditor || prev.haben_kreditor) : '',
        haben_kreditor: kreditorImSoll ? '' : (prev.haben_kreditor || prev.soll_kreditor),
        soll_konto:  kreditorImSoll ? '' : (prev.soll_konto || prev.haben_konto),
        haben_konto: kreditorImSoll ? (prev.haben_konto || prev.soll_konto) : '',
      }
    })
  }

  // Buchbar ist alles ausser Summierungskonten (50299 etc.) — deckt sich mit der
  // Backend-Regel in ebanking_buchungs_service.verbuche(). ARGE-Unterkonten wie
  // 50320 Gas/Oel/Waerme gehoeren dazu.
  // In ZH/SEV sind 1576/1780 für die freie Kontowahl gesperrt (nur Rechnungsfreigabe/Voranmeldung/Finanzamt-Zahlung): nicht anbieten.
  const aktiveKonten = ohneGesperrteKonten(
    (konten ?? []).filter((k: Konto) => k.aktiv && k.kontoart !== 'summierung'),
    istMietobjekt,
  )
  const aktivePersonenkonten = personenkonten ?? []
  const aktiveKreditoren = kreditoren ?? []

  // Anzeige-Hilfsfunktionen
  function kontoNummer(seite: 'soll' | 'haben'): string {
    const typ = seite === 'soll' ? form.soll_typ : form.haben_typ
    if (typ === 'sachkonto') {
      const id = seite === 'soll' ? form.soll_konto : form.haben_konto
      return aktiveKonten.find(k => k.id === id)?.kontonummer ?? ''
    }
    if (typ === 'personenkonto') {
      const id = seite === 'soll' ? form.soll_personenkonto : form.haben_personenkonto
      return aktivePersonenkonten.find(p => p.id === id)?.kontonummer ?? ''
    }
    const id = seite === 'soll' ? form.soll_kreditor : form.haben_kreditor
    return aktiveKreditoren.find(k => k.id === id)?.kreditorennummer ?? ''
  }

  const sollGesetzt =
    (form.soll_typ === 'sachkonto' && !!form.soll_konto) ||
    (form.soll_typ === 'personenkonto' && !!form.soll_personenkonto) ||
    (form.soll_typ === 'kreditorenkonto' && !!form.soll_kreditor)

  const habenGesetzt =
    (form.haben_typ === 'sachkonto' && !!form.haben_konto) ||
    (form.haben_typ === 'personenkonto' && !!form.haben_personenkonto) ||
    (form.haben_typ === 'kreditorenkonto' && !!form.haben_kreditor)

  const bankKonten = aktiveKonten.filter((k: Konto) => k.kontonummer.startsWith('18'))

  const kannBuchen =
    !!objektId &&
    !!aktivesWj &&
    aktivesWj.status !== 'abgeschlossen' &&
    !!form.buchungsdatum &&
    sollGesetzt &&
    habenGesetzt &&
    !!form.betrag &&
    Number(form.betrag) > 0

  const isPending = buchenMut.isPending || aktualisierenMut.isPending

  // ── Sachkonto-Saldovortrag (Bank etc. gegen 90000) ──
  const gegen90000 = aktiveKonten.find((k: Konto) => k.kontonummer === '90000')
  const kannBankSavoBuchen =
    !!objektId &&
    !!aktivesWj &&
    aktivesWj.status !== 'abgeschlossen' &&
    !!form.buchungsdatum &&
    !!savoSkKontoId &&
    !!gegen90000 &&
    !!form.betrag &&
    Number(form.betrag) > 0

  const bankSavoMut = useMutation({
    mutationFn: async () => {
      let stapelId = aktuellerStapel?.id ?? null
      if (!stapelId) {
        const neu = await buchhaltungApi.stapelAnlegen(objektId!) as { id: string }
        stapelId = neu.id
        setAktuellerStapelId(stapelId)
      }
      const kontoId = savoSkKontoId
      const gegenId = gegen90000?.id
      return buchhaltungApi.createBuchung({
        objekt: objektId!,
        buchungsart: form.buchungsart || undefined,
        buchungsdatum: form.buchungsdatum,
        belegnr: form.belegnr,
        buchungstext: form.buchungstext || `Saldovortrag ${aktivesWj?.jahr ?? ''}`.trim(),
        betrag: Number(form.betrag),
        soll_konto: savoSkRichtung === 'soll' ? kontoId : gegenId,
        haben_konto: savoSkRichtung === 'soll' ? gegenId : kontoId,
        wirtschaftsjahr: aktivesWj?.id ?? undefined,
        stapel: stapelId,
      } as never)
    },
    onSuccess: () => {
      invalidateAll()
      setForm(prev => ({ ...EMPTY, buchungsdatum: prev.buchungsdatum, buchungsart: prev.buchungsart }))
      setSavoSkKontoId('')
      setSuccess(true)
      setTimeout(() => setSuccess(false), 3000)
    },
  })

  if (!objektId) {
    return <div className="p-6 text-gray-500">Bitte zuerst ein Objekt auswählen.</div>
  }

  return (
    <div className="max-w-3xl">
      <div className="flex items-center justify-between mb-6">
        <h1 className="text-2xl font-bold text-gray-900">Dialogbuchhaltung</h1>

        {/* ── Wirtschaftsjahr-Selektor ── */}
        <div className="flex items-center gap-2">
          <span className="text-sm text-gray-500 font-medium">Wirtschaftsjahr:</span>
          {wirtschaftsjahre && wirtschaftsjahre.length > 0 ? (
            <select
              value={aktivesWj?.id ?? ''}
              onChange={e => setSelectedWjId(e.target.value || null)}
              className="rounded-lg border border-gray-300 px-3 py-1.5 text-sm focus:outline-none focus:ring-2 focus:ring-blue-500"
            >
              {wirtschaftsjahre.map(wj => (
                <option key={wj.id} value={wj.id}>
                  {wj.jahr}
                  {wj.status === 'abgeschlossen' ? ' (abgeschlossen)' : ''}
                </option>
              ))}
            </select>
          ) : (
            <span className="text-sm text-red-600">
              Kein Wirtschaftsjahr vorhanden —{' '}
              <a href="/objekte" className="underline">in Objektliste eröffnen</a>
            </span>
          )}
        </div>
      </div>

      {aktivesWj?.status === 'abgeschlossen' && (
        <div className="mb-4 px-4 py-3 bg-amber-50 border border-amber-300 rounded-lg text-sm text-amber-800">
          WJ {aktivesWj.jahr} ist abgeschlossen. Buchungen sind in diesem Jahr nicht mehr möglich.
        </div>
      )}

      {/* ── Stapel-Anzeige ── */}
      <div className="mb-4">
        {ausbuchenMut.isSuccess && (
          <div className="px-4 py-3 bg-green-50 border border-green-200 rounded-lg text-sm text-green-700 mb-2">
            Stapel ausgebucht — alle Buchungen sind festgeschrieben.
          </div>
        )}
        {aktuellerStapel ? (
          <div className="flex items-center gap-3 px-4 py-3 bg-blue-50 border border-blue-200 rounded-lg text-sm">
            <span className="text-blue-600 font-semibold">Aktueller Stapel:</span>
            <span className="text-blue-800">
              {aktuellerStapel.anzahl_buchungen} {aktuellerStapel.anzahl_buchungen === 1 ? 'Buchung' : 'Buchungen'}
              {' · '}
              {EUR(aktuellerStapel.gesamt_summe)}
            </span>
            <div className="ml-auto flex gap-2 items-center">
              <Button
                size="sm"
                onClick={() => ausbuchenMut.mutate(aktuellerStapel.id)}
                disabled={aktuellerStapel.anzahl_buchungen === 0 || ausbuchenMut.isPending}
              >
                {ausbuchenMut.isPending ? 'Ausbuche…' : 'Ausbuchen'}
              </Button>
              <button
                onClick={() => stapelAnlegenMut.mutate()}
                className="text-xs text-blue-500 hover:text-blue-700 underline"
              >
                Neuer Stapel
              </button>
            </div>
          </div>
        ) : (
          <div className="flex items-center gap-3 px-4 py-3 bg-gray-50 border border-gray-200 rounded-lg text-sm text-gray-500">
            Kein offener Stapel — wird beim ersten Buchen automatisch angelegt.
          </div>
        )}
      </div>

      {/* ── Modus-Tabs ── */}
      <div className="flex gap-1 mb-4 bg-gray-100 rounded-lg p-1 w-fit">
        {([
          { key: 'sachkonto',     label: 'Sachkontenbuchung' },
          { key: 'personenkonto', label: 'Personenkontobuchung' },
          { key: 'kreditor',      label: 'Kreditorenbuchung' },
        ] as const).map(({ key, label }) => (
          <button
            key={key}
            onClick={() => {
              setModus(key)
              setZeForm(ZE_EMPTY)
              setSavoZeilen([{ ba_nr: '900', betrag: '' }])
              setSavoRichtung('soll')
              setSavoSkKontoId('')
              setSavoSkRichtung('soll')
              setForm({
                ...EMPTY,
                soll_typ: 'sachkonto',
                haben_typ: key === 'kreditor' ? 'kreditorenkonto' : 'sachkonto',
              })
            }}
            className={`px-4 py-1.5 rounded-md text-sm font-medium transition-colors ${modus === key ? 'bg-white shadow text-gray-900' : 'text-gray-500 hover:text-gray-700'}`}
          >
            {label}
          </button>
        ))}
      </div>

      {/* ── Personenkonto-Maske ── */}
      {modus === 'personenkonto' && (
        <div className="bg-white rounded-xl border shadow-sm p-6 mb-6">

          {/* Buchungsart */}
          <div className="mb-5">
            <label className="block text-xs font-medium text-gray-500 uppercase tracking-wide mb-1">Buchungsart</label>
            <select
              value={zeForm.buchungsart}
              onChange={setZe('buchungsart')}
              className="border rounded-lg px-3 py-2 text-sm w-full focus:outline-none focus:ring-2 focus:ring-blue-500"
            >
              <option value="">— wählen —</option>
              {(buchungsarten ?? []).map((ba: Buchungsart) => (
                <option key={ba.id} value={ba.id}>{ba.nr} {ba.kuerzel} — {ba.bezeichnung}</option>
              ))}
              <option value={MANUELL_BA}>Manuelle Sollstellung (Forderung / Guthaben)</option>
            </select>
          </div>

          {/* ── Manuelle Sollstellung — öffnet den Dialog (Split auf 9xx-Forderungsarten) ── */}
          {istManuell && objektId && (
            <ManuelleSollstellungDialog
              objektId={objektId}
              onClose={() => setZeForm(prev => ({ ...prev, buchungsart: '' }))}
            />
          )}

          {/* ── Saldovortrag (BA 99) — gegen 90080, Soll/Haben-Wahl, mehrere Abrechnungsarten ── */}
          {istSavo && (
            <div>
              <p className="mb-4 rounded border border-blue-200 bg-blue-50 px-3 py-2 text-xs text-blue-900" data-testid="savo-mieter-hinweis">
                {SAVO_MIETER_HINWEIS}
              </p>
              {/* Personenkonto */}
              <div className="mb-5">
                <label className="block text-xs font-medium text-gray-500 uppercase tracking-wide mb-1">Personenkonto *</label>
                <select
                  value={zeForm.personenkonto_id}
                  onChange={e => setZeForm(prev => ({ ...prev, personenkonto_id: e.target.value }))}
                  className="border rounded-lg px-3 py-2 text-sm w-full focus:outline-none focus:ring-2 focus:ring-blue-500"
                >
                  <option value="">— Eigentümer wählen —</option>
                  {(personenkonten ?? []).map((pk: { id: string; eigentuemer_name: string; einheit_nr: string }) => (
                    <option key={pk.id} value={pk.id}>{pk.eigentuemer_name} — {pk.einheit_nr}</option>
                  ))}
                </select>
              </div>

              {/* Richtung + Gegenkonto */}
              <div className="grid grid-cols-2 gap-4 mb-5">
                <div>
                  <label className="block text-xs font-medium text-gray-500 uppercase tracking-wide mb-1">Betrag aufs Personenkonto *</label>
                  <div className="flex gap-2">
                    <button type="button" onClick={() => setSavoRichtung('soll')}
                      className={`flex-1 px-3 py-2 rounded-lg text-sm font-medium border transition-colors ${savoRichtung === 'soll' ? 'bg-blue-600 text-white border-blue-600' : 'bg-white text-gray-600 border-gray-300 hover:bg-gray-50'}`}>
                      Soll (Nachforderung)
                    </button>
                    <button type="button" onClick={() => setSavoRichtung('haben')}
                      className={`flex-1 px-3 py-2 rounded-lg text-sm font-medium border transition-colors ${savoRichtung === 'haben' ? 'bg-blue-600 text-white border-blue-600' : 'bg-white text-gray-600 border-gray-300 hover:bg-gray-50'}`}>
                      Haben (Guthaben)
                    </button>
                  </div>
                </div>
                <div>
                  <label className="block text-xs font-medium text-gray-500 uppercase tracking-wide mb-1">Gegenkonto</label>
                  <input readOnly value="90080 — Saldenvorträge Debitoren"
                    className="border rounded-lg px-3 py-2 text-sm w-full bg-gray-50 text-gray-500" />
                </div>
              </div>

              {/* Buchungsdatum */}
              <div className="grid grid-cols-2 gap-4 mb-5">
                <div>
                  <label className="block text-xs font-medium text-gray-500 uppercase tracking-wide mb-1">Buchungsdatum (Stichtag) *</label>
                  <input type="date" value={zeForm.buchungsdatum} onChange={setZe('buchungsdatum')}
                    className="border rounded-lg px-3 py-2 text-sm w-full focus:outline-none focus:ring-2 focus:ring-blue-500" />
                </div>
              </div>

              {/* Abrechnungsart-Zeilen */}
              <div className="mb-5">
                <label className="block text-xs font-medium text-gray-500 uppercase tracking-wide mb-2">Abrechnungsarten *</label>
                {savoZeilen.map((z, i) => (
                  <div key={i} className="flex gap-2 mb-2">
                    <select
                      value={z.ba_nr}
                      onChange={e => setSavoZeilen(rows => rows.map((r, ri) => ri === i ? { ...r, ba_nr: e.target.value } : r))}
                      className="border rounded-lg px-3 py-2 text-sm flex-1 focus:outline-none focus:ring-2 focus:ring-blue-500"
                    >
                      <option value="">— Abrechnungsart —</option>
                      {abrechnungsarten.map((ba: Buchungsart) => (
                        <option key={ba.id} value={ba.nr}>{ba.nr} {ba.kuerzel} — {ba.bezeichnung}</option>
                      ))}
                    </select>
                    <input type="number" step="0.01" min="0" value={z.betrag} placeholder="0,00"
                      onChange={e => setSavoZeilen(rows => rows.map((r, ri) => ri === i ? { ...r, betrag: e.target.value } : r))}
                      className="border rounded-lg px-3 py-2 text-sm w-32 text-right tabular-nums focus:outline-none focus:ring-2 focus:ring-blue-500" />
                    <button type="button" onClick={() => setSavoZeilen(rows => rows.filter((_, ri) => ri !== i))}
                      disabled={savoZeilen.length === 1}
                      className="px-3 text-gray-400 hover:text-red-600 disabled:opacity-30 disabled:hover:text-gray-400">✕</button>
                  </div>
                ))}
                <button type="button" onClick={() => setSavoZeilen(rows => [...rows, { ba_nr: '', betrag: '' }])}
                  className="text-sm text-blue-600 hover:underline">+ Abrechnungsart hinzufügen</button>
              </div>

              {/* Buchungstext */}
              <div className="mb-5">
                <label className="block text-xs font-medium text-gray-500 uppercase tracking-wide mb-1">Buchungstext</label>
                <input type="text" value={zeForm.buchungstext} onChange={setZe('buchungstext')}
                  placeholder="z.B. Saldovortrag 2025"
                  className="border rounded-lg px-3 py-2 text-sm w-full focus:outline-none focus:ring-2 focus:ring-blue-500" />
              </div>

              {/* Vorschau */}
              {savoSumme > 0 && zeForm.personenkonto_id && (
                <div className="mb-4 px-4 py-3 bg-blue-50 rounded-lg text-sm text-blue-800 border border-blue-100">
                  {savoRichtung === 'soll' ? (
                    <>Soll <span className="font-mono font-semibold">PK</span> / Haben <span className="font-mono font-semibold">90080</span></>
                  ) : (
                    <>Soll <span className="font-mono font-semibold">90080</span> / Haben <span className="font-mono font-semibold">PK</span></>
                  )}
                  {' '}— <span className="font-semibold tabular-nums">{EUR(savoSumme)}</span>
                  <span className="ml-2 text-xs text-blue-600">+ offener Posten (BA 99)</span>
                </div>
              )}

              {savoMut.isError && (
                <div className="mb-4 text-sm text-red-600 bg-red-50 rounded-lg px-4 py-2 border border-red-200">
                  {(savoMut.error as { response?: { data?: { error?: string } } })?.response?.data?.error ?? 'Fehler beim Buchen.'}
                </div>
              )}
              {zeSuccess && (
                <div className="mb-4 text-sm text-green-700 bg-green-50 rounded-lg px-4 py-2 border border-green-200">
                  Saldovortrag erfolgreich gebucht.
                </div>
              )}

              <div className="flex justify-between items-center">
                <button type="button"
                  onClick={() => { setSavoZeilen([{ ba_nr: '900', betrag: '' }]); setZeForm(prev => ({ ...ZE_EMPTY, buchungsart: prev.buchungsart, buchungsdatum: prev.buchungsdatum })) }}
                  className="text-sm text-gray-400 hover:text-gray-600 transition-colors">
                  Felder leeren
                </button>
                <Button onClick={() => savoMut.mutate()} disabled={!kannSavoBuchen || savoMut.isPending}>
                  {savoMut.isPending ? 'Buche…' : 'Saldovortrag buchen'}
                </Button>
              </div>
            </div>
          )}

          {!istSavo && !istManuell && (<>
          {/* Personenkonto + Bankkonto */}
          <div className="grid grid-cols-2 gap-4 mb-5">
            <div>
              <label className="block text-xs font-medium text-gray-500 uppercase tracking-wide mb-1">
                {zeRichtung === 'abgang' ? 'Soll — Personenkonto *' : 'Haben — Personenkonto *'}
              </label>
              <select
                value={zeForm.personenkonto_id}
                onChange={e => setZeForm(prev => ({ ...prev, personenkonto_id: e.target.value, selectedSsIds: [] })) }
                className="border rounded-lg px-3 py-2 text-sm w-full focus:outline-none focus:ring-2 focus:ring-blue-500"
              >
                <option value="">— Eigentümer wählen —</option>
                {(personenkonten ?? []).map((pk: { id: string; eigentuemer_name: string; einheit_nr: string; saldo_offen: number }) => (
                  <option key={pk.id} value={pk.id}>
                    {pk.eigentuemer_name} — {pk.einheit_nr} (Saldo: {pk.saldo_offen.toLocaleString('de-DE', { style: 'currency', currency: 'EUR' })})
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="block text-xs font-medium text-gray-500 uppercase tracking-wide mb-1">
                {zeRichtung === 'abgang' ? 'Haben — Bankkonto (18xxx) *' : 'Soll — Bankkonto (18xxx) *'}
              </label>
              <select
                value={zeForm.bank_sachkonto_id}
                onChange={setZe('bank_sachkonto_id')}
                className="border rounded-lg px-3 py-2 text-sm w-full focus:outline-none focus:ring-2 focus:ring-blue-500"
              >
                <option value="">— Bankkonto wählen —</option>
                {bankKonten.map((k: Konto) => (
                  <option key={k.id} value={k.id}>{k.kontonummer} — {k.kontoname}</option>
                ))}
              </select>
            </div>
          </div>

          {/* Betrag + Datum */}
          <div className="grid grid-cols-2 gap-4 mb-5">
            <div>
              <label className="block text-xs font-medium text-gray-500 uppercase tracking-wide mb-1">Buchungsdatum *</label>
              <input type="date" value={zeForm.buchungsdatum} onChange={setZe('buchungsdatum')}
                className="border rounded-lg px-3 py-2 text-sm w-full focus:outline-none focus:ring-2 focus:ring-blue-500" />
            </div>
            <div>
              <label className="block text-xs font-medium text-gray-500 uppercase tracking-wide mb-1">Betrag (EUR) *</label>
              <input type="number" step="0.01" min="0" value={zeForm.betrag}
                onChange={setZe('betrag')} placeholder="0,00"
                className="border rounded-lg px-3 py-2 text-sm w-full text-right tabular-nums focus:outline-none focus:ring-2 focus:ring-blue-500" />
            </div>
          </div>

          {/* Offene Posten (nur Eingang) */}
          {zeRichtung === 'eingang' && zeForm.personenkonto_id && Number(zeForm.betrag) > 0 && (
            <div className="mb-5">
              <label className="block text-xs font-medium text-gray-500 uppercase tracking-wide mb-2">
                Offene Posten
                <span className="ml-2 font-normal text-gray-400 normal-case">
                  {zeForm.selectedSsIds.length === 0
                    ? '— keine Auswahl → wird auf BA 900 (Hausgeld) gebucht'
                    : `${zeForm.selectedSsIds.length} ausgewählt`}
                </span>
              </label>
              {(offeneSollstellungen as HausgeldSollstellung[] | undefined ?? []).length === 0 ? (
                <div className="text-xs text-amber-600 bg-amber-50 rounded-lg px-3 py-2 border border-amber-100">
                  Keine offenen Sollstellungen — Buchung erfolgt gegen BA 900 (Hausgeld).
                </div>
              ) : (
                <div className="border rounded-lg overflow-hidden max-h-52 overflow-y-auto">
                  <table className="w-full text-xs">
                    <thead className="bg-gray-50 sticky top-0">
                      <tr>
                        <th className="px-2 py-1.5 w-7" />
                        <th className="text-left px-2 py-1.5 text-gray-600">Periode</th>
                        <th className="text-left px-2 py-1.5 text-gray-600">Typ</th>
                        <th className="text-right px-2 py-1.5 text-gray-600">Soll</th>
                        <th className="text-right px-2 py-1.5 text-gray-600">Offen</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(offeneSollstellungen as HausgeldSollstellung[]).map(ss => {
                        const isSelected = zeForm.selectedSsIds.includes(ss.id)
                        const offen = Number(ss.soll_betrag) - Number(ss.ist_betrag)
                        const periode = ss.periode
                          ? new Date(ss.periode).toLocaleDateString('de-DE', { month: '2-digit', year: 'numeric' })
                          : '—'
                        return (
                          <tr
                            key={ss.id}
                            onClick={() => setZeForm(prev => ({
                              ...prev,
                              selectedSsIds: isSelected
                                ? prev.selectedSsIds.filter(id => id !== ss.id)
                                : [...prev.selectedSsIds, ss.id],
                            }))}
                            className={`border-t cursor-pointer transition-colors ${isSelected ? 'bg-blue-50' : 'hover:bg-gray-50'}`}
                          >
                            <td className="px-2 py-2 text-center">
                              <input type="checkbox" checked={isSelected} readOnly className="pointer-events-none" />
                            </td>
                            <td className="px-2 py-2">{periode}</td>
                            <td className="px-2 py-2 text-gray-500">{ss.sollstellungs_typ}</td>
                            <td className="px-2 py-2 text-right tabular-nums">{EUR(ss.soll_betrag)}</td>
                            <td className={`px-2 py-2 text-right tabular-nums font-medium ${offen > 0 ? 'text-red-600' : 'text-green-600'}`}>
                              {EUR(offen)}
                            </td>
                          </tr>
                        )
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          )}

          {/* Buchungstext */}
          <div className="mb-5">
            <label className="block text-xs font-medium text-gray-500 uppercase tracking-wide mb-1">Buchungstext</label>
            <input type="text" value={zeForm.buchungstext} onChange={setZe('buchungstext')}
              placeholder={zeRichtung === 'abgang' ? 'z.B. Erstattung Guthaben' : 'z.B. Überweisung Hausgeld Januar'}
              className="border rounded-lg px-3 py-2 text-sm w-full focus:outline-none focus:ring-2 focus:ring-blue-500" />
          </div>

          {/* Buchungssatz-Vorschau */}
          {zeForm.personenkonto_id && zeForm.bank_sachkonto_id && zeForm.betrag && (
            <div className="mb-4 px-4 py-3 bg-blue-50 rounded-lg text-sm text-blue-800 border border-blue-100">
              {zeRichtung !== 'abgang' ? (
                <>Soll <span className="font-mono font-semibold">{bankKonten.find((k: Konto) => k.id === zeForm.bank_sachkonto_id)?.kontonummer}</span>
                {' '}/ Haben <span className="font-mono font-semibold">PK</span> — <span className="font-semibold tabular-nums">{EUR(zeForm.betrag)}</span>
                {zeForm.selectedSsIds.length === 0 && <span className="text-blue-600 ml-2 text-xs">→ BA 900</span>}</>
              ) : (
                <>Soll <span className="font-mono font-semibold">PK</span>
                {' '}/ Haben <span className="font-mono font-semibold">{bankKonten.find((k: Konto) => k.id === zeForm.bank_sachkonto_id)?.kontonummer}</span>
                {' '}— <span className="font-semibold tabular-nums">{EUR(zeForm.betrag)}</span></>
              )}
            </div>
          )}

          {zeMut.isError && (
            <div className="mb-4 text-sm text-red-600 bg-red-50 rounded-lg px-4 py-2 border border-red-200">
              {(zeMut.error as { response?: { data?: { error?: string } } })?.response?.data?.error ?? 'Fehler beim Buchen.'}
            </div>
          )}

          {zeSuccess && (
            <div className="mb-4 text-sm text-green-700 bg-green-50 rounded-lg px-4 py-2 border border-green-200">
              {zeRichtung === 'abgang' ? 'Abgang' : 'Zahlungseingang'} erfolgreich gebucht.
            </div>
          )}

          <div className="flex justify-between items-center">
            <button type="button" onClick={() => setZeForm(ZE_EMPTY)}
              className="text-sm text-gray-400 hover:text-gray-600 transition-colors">
              Felder leeren
            </button>
            <Button onClick={() => zeMut.mutate()} disabled={!kannZeBuchen || zeMut.isPending}>
              {zeMut.isPending ? 'Buche…' : zeRichtung === 'abgang' ? 'Abgang buchen' : 'Eingang buchen'}
            </Button>
          </div>
          </>)}
        </div>
      )}

      {/* ── Buchungsmaske (Sachkonto + Kreditor) ── */}
      {(modus === 'sachkonto' || modus === 'kreditor') && (
      <div className={`bg-white rounded-xl border shadow-sm p-6 mb-6 ${editingId ? 'border-amber-300 ring-1 ring-amber-200' : ''}`}>

        {editingId && (
          <div className="mb-4 px-3 py-2 bg-amber-50 border border-amber-200 rounded-lg text-xs text-amber-700 font-medium">
            Buchung wird bearbeitet — Änderungen werden als Entwurf gespeichert.
          </div>
        )}

        {/* Zeile 1: Buchungsart / Datum / Belegnummer */}
        <div className="grid grid-cols-3 gap-4 mb-5">
          <div className="col-span-1">
            <label className="block text-xs font-medium text-gray-500 uppercase tracking-wide mb-1">
              Buchungsart
            </label>
            <select
              value={form.buchungsart}
              onChange={setBuchungsartMitRichtung}
              className="border rounded-lg px-3 py-2 text-sm w-full focus:outline-none focus:ring-2 focus:ring-blue-500"
            >
              <option value="">— wählen —</option>
              {(buchungsarten ?? []).map((ba: Buchungsart) => (
                <option key={ba.id} value={ba.id}>
                  {ba.nr} {ba.kuerzel} — {ba.bezeichnung}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="block text-xs font-medium text-gray-500 uppercase tracking-wide mb-1">
              Buchungsdatum *
            </label>
            <input
              type="date"
              value={form.buchungsdatum}
              onChange={set('buchungsdatum')}
              className="border rounded-lg px-3 py-2 text-sm w-full focus:outline-none focus:ring-2 focus:ring-blue-500"
            />
          </div>
          <div>
            <label className="block text-xs font-medium text-gray-500 uppercase tracking-wide mb-1">
              Belegnummer
            </label>
            <input
              type="text"
              value={form.belegnr}
              onChange={set('belegnr')}
              placeholder="z.B. RE-2026-001"
              className="border rounded-lg px-3 py-2 text-sm w-full focus:outline-none focus:ring-2 focus:ring-blue-500"
            />
          </div>
        </div>

        {!istSachkontoSavo && !istKreditorAusbuchung && (<>
        {istMietobjekt && (
          <p className="mb-3 text-xs text-gray-500" data-testid="konto-gesperrt-hinweis">{MANUELL_GESPERRT_HINWEIS}</p>
        )}
        {gesperrtHinweis && (
          <p role="alert" className="mb-3 text-xs text-orange-700 bg-orange-50 border border-orange-200 rounded px-3 py-2" data-testid="konto-gesperrt-edit">
            {gesperrtHinweis}
          </p>
        )}
        {/* Zeile 2: Soll / Betrag / Haben — T-Konten-Layout */}
        <div className="grid grid-cols-[1fr_auto_1fr] gap-3 items-start mb-5">

          {/* SOLL */}
          <div className="bg-blue-50 rounded-lg p-4 border border-blue-100">
            <label className="block text-xs font-semibold text-blue-700 uppercase tracking-wide mb-2">
              Soll *
            </label>
            <KontoDropdown
              seite="soll"
              typ={form.soll_typ}
              value={
                form.soll_typ === 'sachkonto' ? form.soll_konto
                  : form.soll_typ === 'personenkonto' ? form.soll_personenkonto
                  : form.soll_kreditor
              }
              onChange={
                form.soll_typ === 'sachkonto' ? set('soll_konto')
                  : form.soll_typ === 'personenkonto' ? set('soll_personenkonto')
                  : set('soll_kreditor')
              }
              aktiveKonten={aktiveKonten}
              personenkonten={aktivePersonenkonten}
              kreditoren={aktiveKreditoren}
            />
            {sollGesetzt && (
              <div className="mt-2 text-xs text-blue-600 font-mono">
                {kontoNummer('soll')}
              </div>
            )}
          </div>

          {/* Betrag (mittig) */}
          <div className="flex flex-col items-center gap-1 pt-8">
            <label className="block text-xs font-medium text-gray-500 uppercase tracking-wide">
              Betrag *
            </label>
            <input
              type="number"
              step="0.01"
              min="0"
              value={form.betrag}
              onChange={set('betrag')}
              placeholder="0,00"
              className="border rounded-lg px-3 py-2 text-sm w-32 text-right tabular-nums focus:outline-none focus:ring-2 focus:ring-blue-500"
            />
            <span className="text-xs text-gray-400">EUR</span>
          </div>

          {/* HABEN */}
          <div className="bg-gray-50 rounded-lg p-4 border border-gray-200">
            <label className="block text-xs font-semibold text-gray-600 uppercase tracking-wide mb-2">
              Haben *
            </label>
            <KontoDropdown
              seite="haben"
              typ={form.haben_typ}
              value={
                form.haben_typ === 'sachkonto' ? form.haben_konto
                  : form.haben_typ === 'personenkonto' ? form.haben_personenkonto
                  : form.haben_kreditor
              }
              onChange={
                form.haben_typ === 'sachkonto' ? set('haben_konto')
                  : form.haben_typ === 'personenkonto' ? set('haben_personenkonto')
                  : set('haben_kreditor')
              }
              aktiveKonten={aktiveKonten}
              personenkonten={aktivePersonenkonten}
              kreditoren={aktiveKreditoren}
            />
            {habenGesetzt && (
              <div className="mt-2 text-xs text-gray-500 font-mono">
                {kontoNummer('haben')}
              </div>
            )}
          </div>
        </div>
        </>)}

        {/* ── Saldovortrag Sachkonto (BA 99) — gegen 90000, Soll/Haben, reine Bestandsbuchung ── */}
        {istSachkontoSavo && (
          <div className="mb-5">
            <div className="mb-3 px-3 py-2 bg-amber-50 border border-amber-200 rounded-lg text-xs text-amber-800">
              Saldovortrag (BA 99): reine Bestandsbuchung gegen <span className="font-mono font-semibold">90000</span> — kein offener Posten.
            </div>
            <div className="grid grid-cols-2 gap-4 mb-4">
              <div>
                <label className="block text-xs font-medium text-gray-500 uppercase tracking-wide mb-1">Konto (Vortrag) *</label>
                <select value={savoSkKontoId} onChange={e => setSavoSkKontoId(e.target.value)}
                  className="border rounded-lg px-3 py-2 text-sm w-full focus:outline-none focus:ring-2 focus:ring-blue-500">
                  <option value="">— Sachkonto wählen (z.B. 18000) —</option>
                  {aktiveKonten.filter((k: Konto) => k.kontonummer !== '90000').map((k: Konto) => (
                    <option key={k.id} value={k.id}>{k.kontonummer} — {k.kontoname}</option>
                  ))}
                </select>
              </div>
              <div>
                <label className="block text-xs font-medium text-gray-500 uppercase tracking-wide mb-1">Gegenkonto</label>
                <input readOnly value={gegen90000 ? `90000 — ${gegen90000.kontoname}` : '90000 — fehlt im WJ'}
                  className={`border rounded-lg px-3 py-2 text-sm w-full bg-gray-50 ${gegen90000 ? 'text-gray-500' : 'text-red-600'}`} />
              </div>
            </div>
            <div className="grid grid-cols-2 gap-4 mb-4">
              <div>
                <label className="block text-xs font-medium text-gray-500 uppercase tracking-wide mb-1">Betrag aufs Konto *</label>
                <div className="flex gap-2">
                  <button type="button" onClick={() => setSavoSkRichtung('soll')}
                    className={`flex-1 px-3 py-2 rounded-lg text-sm font-medium border transition-colors ${savoSkRichtung === 'soll' ? 'bg-blue-600 text-white border-blue-600' : 'bg-white text-gray-600 border-gray-300 hover:bg-gray-50'}`}>Soll</button>
                  <button type="button" onClick={() => setSavoSkRichtung('haben')}
                    className={`flex-1 px-3 py-2 rounded-lg text-sm font-medium border transition-colors ${savoSkRichtung === 'haben' ? 'bg-blue-600 text-white border-blue-600' : 'bg-white text-gray-600 border-gray-300 hover:bg-gray-50'}`}>Haben</button>
                </div>
              </div>
              <div>
                <label className="block text-xs font-medium text-gray-500 uppercase tracking-wide mb-1">Betrag (EUR) *</label>
                <input type="number" step="0.01" min="0" value={form.betrag} onChange={set('betrag')} placeholder="0,00"
                  className="border rounded-lg px-3 py-2 text-sm w-full text-right tabular-nums focus:outline-none focus:ring-2 focus:ring-blue-500" />
              </div>
            </div>
            {savoSkKontoId && gegen90000 && Number(form.betrag) > 0 && (
              <div className="px-4 py-3 bg-blue-50 rounded-lg text-sm text-blue-800 border border-blue-100">
                {savoSkRichtung === 'soll' ? (
                  <>Soll <span className="font-mono font-semibold">{aktiveKonten.find((k: Konto) => k.id === savoSkKontoId)?.kontonummer}</span> / Haben <span className="font-mono font-semibold">90000</span></>
                ) : (
                  <>Soll <span className="font-mono font-semibold">90000</span> / Haben <span className="font-mono font-semibold">{aktiveKonten.find((k: Konto) => k.id === savoSkKontoId)?.kontonummer}</span></>
                )}
                {' — '}<span className="font-semibold tabular-nums">{EUR(form.betrag)}</span>
              </div>
            )}
            {bankSavoMut.isError && (
              <div className="mt-3 text-sm text-red-600 bg-red-50 rounded-lg px-4 py-2 border border-red-200">
                {(bankSavoMut.error as { response?: { data?: { error?: string } } })?.response?.data?.error ?? 'Fehler beim Buchen des Saldovortrags.'}
              </div>
            )}
          </div>
        )}

        {/* ── Ausbuchung offener Kreditor-Posten (BA 056) ── */}
        {istKreditorAusbuchung && (
          <div className="mb-5 space-y-4">
            <div className="px-3 py-2 bg-amber-50 border border-amber-200 rounded-lg text-xs text-amber-800">
              Posten ausbuchen, bei denen kein Ausgleich mehr zu erwarten ist.
              Die Buchungsseite ergibt sich je Posten: eine <b>Verbindlichkeit</b> wird
              im Soll des Kreditorkontos aufgelöst (Ertrag auf dem Gegenkonto), eine{' '}
              <b>Forderung</b> im Haben (Aufwand auf dem Gegenkonto). Die Buchungen
              werden sofort festgeschrieben.
            </div>

            <div className="grid grid-cols-2 gap-4">
              <div>
                <label className="block text-xs font-medium text-gray-500 uppercase tracking-wide mb-1">
                  Kreditor *
                </label>
                <select
                  value={ausbuchungKreditorId}
                  onChange={e => {
                    setAusbuchungKreditorId(e.target.value)
                    setAusbuchungOpNummern([])
                    setAusbuchungMeldung(null)
                  }}
                  className="border rounded-lg px-3 py-2 text-sm w-full focus:outline-none focus:ring-2 focus:ring-blue-500"
                >
                  <option value="">— Kreditor wählen —</option>
                  {aktiveKreditoren.map(k => (
                    <option key={k.id} value={k.id}>
                      {k.kreditorennummer} — {k.name}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="block text-xs font-medium text-gray-500 uppercase tracking-wide mb-1">
                  Gegenkonto *
                </label>
                <select
                  value={ausbuchungGegenkontoId}
                  onChange={e => setAusbuchungGegenkontoId(e.target.value)}
                  className="border rounded-lg px-3 py-2 text-sm w-full focus:outline-none focus:ring-2 focus:ring-blue-500"
                >
                  <option value="">— Gegenkonto wählen —</option>
                  {aktiveKonten.map((k: Konto) => (
                    <option key={k.id} value={k.id}>
                      {k.kontonummer} — {k.kontoname}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            {!ausbuchungKreditorId ? (
              <p className="text-xs text-gray-500">
                Bitte zuerst einen Kreditor wählen.
              </p>
            ) : ausbuchungOPs.length === 0 ? (
              <div className="text-xs text-gray-500 bg-gray-50 rounded-lg px-3 py-2 border border-gray-200">
                Keine offenen Posten für diesen Kreditor.
              </div>
            ) : (
              <div className="border rounded-lg overflow-hidden max-h-64 overflow-y-auto">
                <table className="w-full text-xs">
                  <thead className="bg-gray-50 sticky top-0">
                    <tr>
                      <th className="px-2 py-1.5 w-7">
                        <input
                          type="checkbox"
                          checked={ausbuchungAlleGewaehlt}
                          onChange={() => setAusbuchungOpNummern(
                            ausbuchungAlleGewaehlt
                              ? []
                              : ausbuchungOPs.map(op => op.op_nummer))}
                          aria-label="Alle offenen Posten auswählen"
                        />
                      </th>
                      <th className="text-left px-2 py-1.5 text-gray-600">OP-Nr</th>
                      <th className="text-left px-2 py-1.5 text-gray-600">Rechnung</th>
                      <th className="text-left px-2 py-1.5 text-gray-600">Fällig</th>
                      <th className="text-left px-2 py-1.5 text-gray-600">Art</th>
                      <th className="text-left px-2 py-1.5 text-gray-600">Buchung</th>
                      <th className="text-right px-2 py-1.5 text-gray-600">Offen</th>
                    </tr>
                  </thead>
                  <tbody>
                    {ausbuchungOPs.map((op: KreditorOP) => {
                      const gewaehlt = ausbuchungOpNummern.includes(op.op_nummer)
                      const forderung = op.art === 'forderung'
                      return (
                        <tr
                          key={op.id}
                          onClick={() => setAusbuchungOpNummern(v =>
                            v.includes(op.op_nummer)
                              ? v.filter(n => n !== op.op_nummer)
                              : [...v, op.op_nummer])}
                          className={`border-t cursor-pointer hover:bg-blue-50 ${gewaehlt ? 'bg-blue-50' : ''}`}
                        >
                          <td className="px-2 py-1.5">
                            <input
                              type="checkbox" checked={gewaehlt} readOnly
                              aria-label={`OP-${op.op_nummer} auswählen`}
                            />
                          </td>
                          <td className="px-2 py-1.5 tabular-nums">{op.op_nummer}</td>
                          <td className="px-2 py-1.5">{op.rechnung_nr || '—'}</td>
                          <td className="px-2 py-1.5">{DATUM(op.faellig_ab)}</td>
                          <td className="px-2 py-1.5">
                            {forderung ? 'Forderung' : 'Verbindlichkeit'}
                          </td>
                          <td className="px-2 py-1.5 text-gray-500">
                            {forderung ? 'Kreditor im Haben' : 'Kreditor im Soll'}
                          </td>
                          <td className="px-2 py-1.5 text-right tabular-nums font-medium">
                            {EUR(op.betrag_offen)}
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                  <tfoot className="bg-gray-50 border-t">
                    <tr>
                      <td colSpan={6} className="px-2 py-1.5 text-right text-gray-600">
                        {ausbuchungOpNummern.length} ausgewählt
                      </td>
                      <td className="px-2 py-1.5 text-right tabular-nums font-semibold">
                        {EUR(ausbuchungSumme)}
                      </td>
                    </tr>
                  </tfoot>
                </table>
              </div>
            )}

            {ausbuchungMeldung && (
              <div className="px-3 py-2 bg-green-50 border border-green-200 rounded-lg text-xs text-green-800">
                {ausbuchungMeldung}
              </div>
            )}
            {opAusbuchenMut.isError && (
              <div className="px-3 py-2 bg-red-50 border border-red-200 rounded-lg text-xs text-red-700">
                {(opAusbuchenMut.error as { response?: { data?: { error?: string } } })
                  ?.response?.data?.error ?? 'Ausbuchung fehlgeschlagen.'}
              </div>
            )}
          </div>
        )}

        {/* ── Offene Posten des Kreditors — bei Zahlungseingang und Zahlungsausgang ── */}
        {kreditorRichtung && gewaehlterKreditorId && (
          <div className="mb-5">
            <label className="block text-xs font-medium text-gray-500 uppercase tracking-wide mb-2">
              Offene Posten des Kreditors
              <span className="ml-2 font-normal text-gray-400 normal-case">
                Zeile anklicken übernimmt den offenen Betrag
              </span>
            </label>
            {(offeneKreditorOPs ?? []).length === 0 ? (
              <div className="text-xs text-gray-500 bg-gray-50 rounded-lg px-3 py-2 border border-gray-200">
                Keine offenen Posten für diesen Kreditor.
              </div>
            ) : (
              <>
                <div className="border rounded-lg overflow-hidden max-h-52 overflow-y-auto">
                  <table className="w-full text-xs">
                    <thead className="bg-gray-50 sticky top-0">
                      <tr>
                        <th className="text-left px-2 py-1.5 text-gray-600">OP-Nr</th>
                        <th className="text-left px-2 py-1.5 text-gray-600">Rechnung</th>
                        <th className="text-left px-2 py-1.5 text-gray-600">Betreff</th>
                        <th className="text-left px-2 py-1.5 text-gray-600">Fällig</th>
                        <th className="text-right px-2 py-1.5 text-gray-600">Ursprung</th>
                        <th className="text-right px-2 py-1.5 text-gray-600">Offen</th>
                        <th className="text-left px-2 py-1.5 text-gray-600">Status</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(offeneKreditorOPs ?? []).map((op: KreditorOP) => {
                        const ueberfaellig = new Date(op.faellig_ab) < new Date()
                        return (
                          <tr
                            key={op.id}
                            onClick={() => setForm(prev => ({ ...prev, betrag: op.betrag_offen }))}
                            className="border-t cursor-pointer hover:bg-blue-50"
                            title={`Offenen Betrag ${op.betrag_offen} € übernehmen`}
                          >
                            <td className="px-2 py-1.5 tabular-nums">{op.op_nummer}</td>
                            <td className="px-2 py-1.5">{op.rechnung_nr || '—'}</td>
                            <td className="px-2 py-1.5 max-w-[14rem] truncate">{op.betreff || '—'}</td>
                            <td className={`px-2 py-1.5 ${ueberfaellig ? 'text-red-600 font-medium' : ''}`}>
                              {new Date(op.faellig_ab).toLocaleDateString('de-DE')}
                            </td>
                            <td className="px-2 py-1.5 text-right tabular-nums text-gray-500">
                              {Number(op.betrag_ursprung).toLocaleString('de-DE', { minimumFractionDigits: 2 })}
                            </td>
                            <td className="px-2 py-1.5 text-right tabular-nums font-medium">
                              {Number(op.betrag_offen).toLocaleString('de-DE', { minimumFractionDigits: 2 })}
                            </td>
                            <td className="px-2 py-1.5">{op.status}</td>
                          </tr>
                        )
                      })}
                    </tbody>
                    <tfoot className="bg-gray-50 border-t">
                      <tr>
                        <td colSpan={5} className="px-2 py-1.5 text-right text-gray-600">
                          Summe offen
                        </td>
                        <td className="px-2 py-1.5 text-right tabular-nums font-semibold">
                          {(offeneKreditorOPs ?? [])
                            .reduce((s: number, op: KreditorOP) => s + Number(op.betrag_offen), 0)
                            .toLocaleString('de-DE', { minimumFractionDigits: 2 })}
                        </td>
                        <td />
                      </tr>
                    </tfoot>
                  </table>
                </div>
                <p className="mt-1.5 text-xs text-gray-400">
                  Anzeige zur Orientierung — die Buchung gleicht den offenen Posten nicht
                  automatisch aus. Der OP-Ausgleich läuft über E-Banking bzw. den Zahllauf.
                </p>
              </>
            )}
          </div>
        )}

        {/* Buchungstext */}
        <div className="mb-5">
          <label className="block text-xs font-medium text-gray-500 uppercase tracking-wide mb-1">
            Buchungstext
          </label>
          <textarea
            value={form.buchungstext}
            onChange={set('buchungstext')}
            rows={2}
            placeholder="Beschreibung der Buchung…"
            className="border rounded-lg px-3 py-2 text-sm w-full resize-none focus:outline-none focus:ring-2 focus:ring-blue-500"
          />
        </div>

        {/* Vorschau */}
        {sollGesetzt && habenGesetzt && form.betrag && (
          <div className="mb-4 px-4 py-3 bg-gray-50 rounded-lg text-sm text-gray-600 border">
            <span className="font-mono font-semibold text-blue-700">
              {kontoNummer('soll')}
            </span>
            {' '}an{' '}
            <span className="font-mono font-semibold text-gray-700">
              {kontoNummer('haben')}
            </span>
            {' — '}
            <span className="font-semibold tabular-nums">{EUR(form.betrag)}</span>
            {form.buchungstext && <span className="text-gray-400"> | {form.buchungstext}</span>}
          </div>
        )}

        {(buchenMut.isError || aktualisierenMut.isError) && (
          <div className="mb-4 text-sm text-red-600 bg-red-50 rounded-lg px-4 py-2 border border-red-200">
            {(() => {
              const err = buchenMut.error ?? aktualisierenMut.error
              const mitText = !!(err as { response?: { data?: unknown } } | null)?.response?.data
              return mitText ? apiFehler(err, 'Fehler beim Speichern der Buchung.') : 'Fehler beim Speichern der Buchung.'
            })()}
          </div>
        )}

        {success && (
          <div className="mb-4 text-sm text-green-700 bg-green-50 rounded-lg px-4 py-2 border border-green-200">
            {editingId ? 'Buchung aktualisiert.' : 'Buchung erfolgreich gespeichert.'}
          </div>
        )}

        <div className="flex justify-between items-center">
          <button
            type="button"
            onClick={editingId ? handleEditAbbrechen : () => { setForm(EMPTY); setSavoSkKontoId(''); setSavoSkRichtung('soll') }}
            className="text-sm text-gray-400 hover:text-gray-600 transition-colors"
          >
            {editingId ? 'Abbrechen' : 'Felder leeren'}
          </button>
          <div className="flex gap-2">
            {istKreditorAusbuchung ? (
              <Button
                onClick={() => { setAusbuchungMeldung(null); opAusbuchenMut.mutate() }}
                disabled={!kannAusbuchen || opAusbuchenMut.isPending}
              >
                {opAusbuchenMut.isPending
                  ? 'Buche…'
                  : `${ausbuchungOpNummern.length || ''} Posten ausbuchen`.trim()}
              </Button>
            ) : istSachkontoSavo ? (
              <Button
                onClick={() => bankSavoMut.mutate()}
                disabled={!kannBankSavoBuchen || bankSavoMut.isPending}
              >
                {bankSavoMut.isPending ? 'Buche…' : 'Saldovortrag buchen'}
              </Button>
            ) : editingId ? (
              <Button
                onClick={() => aktualisierenMut.mutate()}
                disabled={!kannBuchen || isPending}
              >
                {aktualisierenMut.isPending ? 'Speichere…' : 'Änderung speichern'}
              </Button>
            ) : (
              <Button
                onClick={() => buchenMut.mutate()}
                disabled={!kannBuchen || isPending}
              >
                {buchenMut.isPending ? 'Speichere…' : 'Buchen'}
              </Button>
            )}
          </div>
        </div>
      </div>
      )}

      {/* ── Letzte Buchungen ── */}
      <div className="bg-white rounded-xl border shadow-sm overflow-hidden">
        <div className="px-5 py-3 border-b bg-gray-50">
          <span className="text-sm font-semibold text-gray-700">Letzte Buchungen</span>
        </div>
        <table className="w-full text-sm">
          <thead className="bg-gray-50 border-b">
            <tr>
              <th className="text-left px-4 py-2.5 text-gray-500 font-medium w-28">Datum</th>
              <th className="text-left px-4 py-2.5 text-gray-500 font-medium w-16">BA</th>
              <th className="text-left px-4 py-2.5 text-gray-500 font-medium">Soll</th>
              <th className="text-left px-4 py-2.5 text-gray-500 font-medium">Haben</th>
              <th className="text-left px-4 py-2.5 text-gray-500 font-medium">Text</th>
              <th className="text-right px-4 py-2.5 text-gray-500 font-medium w-28">Betrag</th>
              <th className="text-left px-4 py-2.5 text-gray-500 font-medium w-24">Status</th>
              <th className="w-10"></th>
            </tr>
          </thead>
          <tbody>
            {(letzteZehn ?? []).length === 0 ? (
              <tr>
                <td colSpan={8} className="text-center py-8 text-gray-400">
                  Noch keine Buchungen vorhanden
                </td>
              </tr>
            ) : (letzteZehn ?? []).map(b => {
              const bExt = b as typeof b & {
                personenkonto_nr?: string
                kreditor_name?: string
              }
              const sollAnzeige = b.soll_konto_nr || bExt.personenkonto_nr || '—'
              const habenAnzeige = b.haben_konto_nr || bExt.kreditor_name || '—'
              return (
                <tr
                  key={b.id}
                  className={`border-t hover:bg-gray-50 ${editingId === b.id ? 'bg-amber-50' : ''}`}
                >
                  <td className="px-4 py-2.5 text-gray-500 whitespace-nowrap">{DATUM(b.buchungsdatum)}</td>
                  <td className="px-4 py-2.5 text-gray-400 text-xs">{b.buchungsart_kuerzel || '—'}</td>
                  <td className="px-4 py-2.5 font-mono text-xs text-blue-700">{sollAnzeige}</td>
                  <td className="px-4 py-2.5 font-mono text-xs text-gray-600">{habenAnzeige}</td>
                  <td className="px-4 py-2.5 text-gray-700 truncate max-w-[12rem]">{b.buchungstext || '—'}</td>
                  <td className="px-4 py-2.5 text-right tabular-nums font-medium">{EUR(b.betrag)}</td>
                  <td className="px-4 py-2.5">
                    <span className={`text-xs px-2 py-0.5 rounded-full font-medium ${
                      b.status === 'festgeschrieben'
                        ? 'bg-green-100 text-green-700'
                        : b.status === 'storniert'
                        ? 'bg-red-100 text-red-600'
                        : 'bg-yellow-100 text-yellow-700'
                    }`}>
                      {b.status}
                    </span>
                  </td>
                  <td className="px-2 py-2.5 text-center">
                    {b.status === 'entwurf' && editingId !== b.id && (
                      <button
                        onClick={() => handleEditClick(b.id)}
                        title="Buchung bearbeiten"
                        className="text-gray-400 hover:text-blue-600 transition-colors"
                      >
                        ✏️
                      </button>
                    )}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </div>
  )
}
