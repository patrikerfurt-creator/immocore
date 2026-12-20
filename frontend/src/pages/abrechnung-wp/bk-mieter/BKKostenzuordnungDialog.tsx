import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { mietBkStammdatenApi, type BKKostenzuordnung, type BKKostenzuordnungEingabe, type BKSchluesselArt } from '../../../api/mietBkStammdaten'
import { buchhaltungApi } from '../../../api/buchhaltung'
import { objekteApi } from '../../../api/objekte'
import { wirtschaftsjahreApi } from '../../../api/wirtschaftsjahre'
import { apiFehler } from '../../../api/fehler'
import { Button } from '../../../components/ui/Button'
import { DialogRahmen, FehlerText } from '../../../components/DialogRahmen'
import { fehlerTexte } from '../../mietvertraege/mietvertragFormular'
import type { Konto, Verteilerschluessel, Wirtschaftsjahr } from '../../../types'
import { SCHLUESSEL_ARTEN, SCHLUESSEL_LABEL } from './bkMieter'
import { bkInputCls, bkLabelCls, invalidiereBK } from './BKBausteine'

/** Kostenkonten, die einer Kostenart zugeordnet werden dürfen (Backend: 50000 bis 55999). */
export const ZUORDNUNG_KONTO_VON = 50000
export const ZUORDNUNG_KONTO_BIS = 55999
/** Ab diesem Konto (Verwaltung/Instandhaltung) sind nur Gewerbe-Zusatzarten zulässig. */
export const VERWALTUNG_KONTO_VON = 55000

/** Schlüsselarten, bei denen ein Verteilerschlüssel des Objekts Pflicht ist; bei einheiten/personen/extern entfällt er. */
export const SCHLUESSELARTEN_MIT_VS: readonly BKSchluesselArt[] = ['flaeche', 'mea', 'direkt']
/** Schlüsselart -> erforderlicher Typ des Verteilerschlüssels (spiegelt `ART_ZU_VS_TYP` im Backend; das Backend entscheidet). */
export const ART_ZU_VS_TYP: Partial<Record<BKSchluesselArt, string>> = { flaeche: 'flaeche', mea: 'mea', direkt: 'direkt', verbrauch: 'verbrauch' }

export const istZuordnungsKonto = (k: Pick<Konto, 'kontonummer' | 'aktiv' | 'kontoart'>) => {
  const n = Number(k.kontonummer)
  return k.aktiv && k.kontoart !== 'summierung' && Number.isInteger(n) && n >= ZUORDNUNG_KONTO_VON && n <= ZUORDNUNG_KONTO_BIS
}

/** Verteilerschlüssel des Objekts, die zur Schlüsselart passen (aktiv, passender `vs_typ`); Arten ohne Typ-Bindung: alle aktiven. */
export function schluesselFuerArt(liste: Verteilerschluessel[], art: BKSchluesselArt): Verteilerschluessel[] {
  const typ = ART_ZU_VS_TYP[art]
  return liste.filter(v => v.aktiv && (!typ || v.vs_typ === typ))
}

const FELDER = ['objekt', 'kontonummer', 'kostenart', 'verteilerschluessel', 'schluessel_art', 'gueltig_ab', 'umlegen', 'bemerkung'] as const

function FeldFehler({ texte, testid }: { texte: string[]; testid: string }) {
  if (texte.length === 0) return null
  return <ul role="alert" className="text-xs text-red-600 mt-0.5" data-testid={testid}>{texte.map((t, i) => <li key={i}>{t}</li>)}</ul>
}

/** Konten des offenen Wirtschaftsjahres (sonst des neuesten), gefiltert auf zuordenbare Kostenkonten. */
function useZuordnungsKonten(objektId: string) {
  const wjs = useQuery({
    queryKey: ['wirtschaftsjahre', objektId],
    queryFn: () => wirtschaftsjahreApi.list({ objekt: objektId }),
    select: (l: Wirtschaftsjahr[]) => [...l].sort((a, b) => b.jahr - a.jahr),
  })
  const wj = wjs.data?.find(w => w.status === 'offen') ?? wjs.data?.[0]
  return useQuery({
    queryKey: ['konten', objektId, wj?.id, 'bk-zuordnung'],
    queryFn: () => buchhaltungApi.konten(objektId, wj ? { wirtschaftsjahr: wj.id } : undefined),
    enabled: !!wjs.data,
    select: (l: Konto[]) => l.filter(istZuordnungsKonto).sort((a, b) => a.kontonummer.localeCompare(b.kontonummer)),
  })
}

interface Props { objektId: string; zuordnung?: BKKostenzuordnung | null; onClose: () => void }

/** Anlegen/Ändern einer BK-Kostenzuordnung (Konto -> Kostenart, Schlüsselart, Verteilerschlüssel, gültig ab). */
export function BKKostenzuordnungDialog({ objektId, zuordnung = null, onClose }: Props) {
  const qc = useQueryClient()
  const [konto, setKonto] = useState(zuordnung?.kontonummer ?? '')
  const [kostenart, setKostenart] = useState(zuordnung?.kostenart ?? '')
  const [art, setArt] = useState<BKSchluesselArt>(zuordnung?.schluessel_art ?? 'flaeche')
  const [vs, setVs] = useState(zuordnung?.verteilerschluessel ?? '')
  const [gueltigAb, setGueltigAb] = useState(zuordnung?.gueltig_ab ?? '')
  const [umlegen, setUmlegen] = useState(zuordnung?.umlegen ?? true)
  const [bemerkung, setBemerkung] = useState(zuordnung?.bemerkung ?? '')
  const [feld, setFeld] = useState<Record<string, string[]>>({})
  const [kopf, setKopf] = useState<string | null>(null)

  const konten = useZuordnungsKonten(objektId)
  const kostenarten = useQuery({
    queryKey: ['miet-bk', 'kostenarten'], queryFn: () => mietBkStammdatenApi.kostenarten(true), staleTime: 10 * 60_000,
  })
  const schluessel = useQuery({
    queryKey: ['verteilerschluessel', objektId], queryFn: () => objekteApi.verteilerschluessel({ objekt: objektId }),
  })

  const nurZusatz = Number(konto) >= VERWALTUNG_KONTO_VON
  let artenListe = (kostenarten.data ?? []).filter(k => !nurZusatz || k.gewerbe_zusatz)
  // Beim Ändern bleibt eine (inzwischen inaktive) bisherige Kostenart sichtbar.
  if (zuordnung && !artenListe.some(k => k.id === zuordnung.kostenart)) {
    artenListe = [...artenListe, { id: zuordnung.kostenart, bezeichnung: zuordnung.kostenart_bezeichnung } as (typeof artenListe)[number]]
  }
  const braucht = SCHLUESSELARTEN_MIT_VS.includes(art)
  const zeigeVs = braucht || art === 'verbrauch'
  const vsListe = schluesselFuerArt(schluessel.data ?? [], art)

  const speichern = useMutation({
    mutationFn: (d: BKKostenzuordnungEingabe) =>
      zuordnung ? mietBkStammdatenApi.zuordnungAendern(zuordnung.id, d) : mietBkStammdatenApi.zuordnungAnlegen(d),
    onSuccess: () => { invalidiereBK(qc); onClose() },
    onError: (e: unknown) => {
      const daten = (e as { response?: { data?: unknown } })?.response?.data
      if (daten && typeof daten === 'object' && !Array.isArray(daten)) {
        const d = daten as Record<string, unknown>
        const f: Record<string, string[]> = {}
        for (const k of FELDER) if (d[k] !== undefined) f[k] = fehlerTexte(d[k])
        setFeld(f)
        const rest = Object.fromEntries(Object.entries(d).filter(([k]) => !(FELDER as readonly string[]).includes(k)))
        setKopf(Object.keys(rest).length > 0 ? apiFehler({ response: { data: rest } }) : (Object.keys(f).length > 0 ? null : apiFehler(e)))
      } else {
        setFeld({})
        setKopf(apiFehler(e, 'Die Zuordnung konnte nicht gespeichert werden.'))
      }
    },
  })

  const lokal: Record<string, string[]> = {}
  if (!konto) lokal.kontonummer = ['Bitte ein Konto wählen.']
  if (!kostenart) lokal.kostenart = ['Bitte eine Kostenart wählen.']
  if (braucht && !vs) lokal.verteilerschluessel = ['Für diese Schlüsselart muss ein Verteilerschlüssel gewählt werden.']
  if (!gueltigAb) lokal.gueltig_ab = ['Bitte „gültig ab“ angeben.']
  const unvollstaendig = Object.keys(lokal).length > 0

  const senden = () => {
    setFeld({}); setKopf(null)
    speichern.mutate({
      objekt: objektId, kontonummer: konto, kostenart, schluessel_art: art, verteilerschluessel: zeigeVs && vs ? vs : null,
      gueltig_ab: gueltigAb, umlegen, bemerkung,
    })
  }

  return (
    <DialogRahmen titel={zuordnung ? 'Kostenzuordnung ändern' : 'Neue Kostenzuordnung'} onClose={onClose}
      footer={(
        <>
          <Button variant="secondary" onClick={onClose}>Abbrechen</Button>
          <Button onClick={senden} disabled={unvollstaendig || speichern.isPending} data-testid="bk-zuordnung-speichern">
            {speichern.isPending ? 'Speichere…' : 'Speichern'}
          </Button>
        </>
      )}>
      <div>
        <label htmlFor="bkz-konto" className={bkLabelCls}>Konto *</label>
        <select id="bkz-konto" className={bkInputCls} value={konto} onChange={e => { setKonto(e.target.value); setKostenart('') }}>
          <option value="">— Konto wählen —</option>
          {(konten.data ?? []).map(k => <option key={k.id} value={k.kontonummer}>{k.kontonummer} {k.kontoname}</option>)}
          {zuordnung && !(konten.data ?? []).some(k => k.kontonummer === zuordnung.kontonummer) && (
            <option value={zuordnung.kontonummer}>{zuordnung.kontonummer}</option>
          )}
        </select>
        <FeldFehler texte={feld.kontonummer ?? []} testid="bkz-fehler-konto" />
      </div>
      <div>
        <label htmlFor="bkz-kostenart" className={bkLabelCls}>Kostenart *</label>
        <select id="bkz-kostenart" className={bkInputCls} value={kostenart} onChange={e => setKostenart(e.target.value)}>
          <option value="">— Kostenart wählen —</option>
          {artenListe.map(k => <option key={k.id} value={k.id}>{k.betrkv_nr ? `${k.betrkv_nr}. ` : ''}{k.bezeichnung}</option>)}
        </select>
        {nurZusatz && (
          <p className="text-xs text-gray-500 mt-0.5" data-testid="bkz-hinweis-verwaltung">
            Konten ab 55000 (Verwaltung/Instandhaltung): nur Gewerbe-Zusatzarten.
          </p>
        )}
        <FeldFehler texte={feld.kostenart ?? []} testid="bkz-fehler-kostenart" />
      </div>
      <div>
        <label htmlFor="bkz-art" className={bkLabelCls}>Schlüsselart *</label>
        <select id="bkz-art" className={bkInputCls} value={art}
          onChange={e => { setArt(e.target.value as BKSchluesselArt); setVs('') }}>
          {SCHLUESSEL_ARTEN.map(a => <option key={a} value={a}>{SCHLUESSEL_LABEL[a]}</option>)}
        </select>
        <FeldFehler texte={feld.schluessel_art ?? []} testid="bkz-fehler-art" />
      </div>
      {zeigeVs && (
        <div>
          <label htmlFor="bkz-vs" className={bkLabelCls}>Verteilerschlüssel{braucht ? ' *' : ''}</label>
          <select id="bkz-vs" className={bkInputCls} value={vs} onChange={e => setVs(e.target.value)}>
            <option value="">{braucht ? '— Schlüssel wählen —' : '— keiner —'}</option>
            {vsListe.map(v => <option key={v.id} value={v.id}>{v.bezeichnung}</option>)}
          </select>
          {vsListe.length === 0 && <p className="text-xs text-amber-700 mt-0.5">Für diese Schlüsselart gibt es im Objekt keinen passenden Verteilerschlüssel.</p>}
          <FeldFehler texte={feld.verteilerschluessel ?? []} testid="bkz-fehler-vs" />
        </div>
      )}
      <div>
        <label htmlFor="bkz-ab" className={bkLabelCls}>Gültig ab *</label>
        <input id="bkz-ab" type="date" className={bkInputCls} value={gueltigAb} onChange={e => setGueltigAb(e.target.value)} />
        <FeldFehler texte={feld.gueltig_ab ?? []} testid="bkz-fehler-ab" />
      </div>
      <label className="flex items-center gap-2 text-sm text-gray-800">
        <input type="checkbox" checked={umlegen} onChange={e => setUmlegen(e.target.checked)} />
        Auf Mieter umlegen
      </label>
      <div>
        <label htmlFor="bkz-bem" className={bkLabelCls}>Bemerkung</label>
        <textarea id="bkz-bem" rows={2} className={bkInputCls} value={bemerkung} onChange={e => setBemerkung(e.target.value)} />
      </div>
      {kopf && <FehlerText text={kopf} />}
    </DialogRahmen>
  )
}
