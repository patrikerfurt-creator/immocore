import { useState, useEffect } from 'react'
import { NavLink, useLocation } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { useAuthStore } from '../stores/auth'
import { useObjektStore } from '../stores/objekt'
import { objekteApi } from '../api/objekte'
import { mietAutobuchungApi } from '../api/mietAutobuchung'
import { badgeText, zaehlerWert } from '../pages/buchhaltung/mietAutobuchung'

/** `nurMietobjekt`: nur bei ZH/SEV-Objekten (oder noch nicht gewähltem Objekt) im Menü; bei einem gewählten WEG-Objekt ausgeblendet. */
type NavItemDef = {
  to: string; label: string; icon: string; objektAware?: boolean; nurMietobjekt?: boolean
  /** Zähler-Badge am Menüpunkt (Auto-Buchung Mieter: automatisch gebucht, noch nicht geprüft). */
  badge?: 'autobuchung'
}

const stammdatenItems: NavItemDef[] = [
  { to: '/objekte',                        label: 'Objekte',            icon: '🏢' },
  { to: '/personen',                       label: 'Personen',           icon: '👤' },
  { to: '/einheiten',                      label: 'Einheiten',          icon: '🏠' },
  { to: '/vertragsmanagement',             label: 'Vertragsmanagement', icon: '📋' },
  { to: '/stammdaten/abrechnungsarten',    label: 'Abrechnungsarten',   icon: '📊', objektAware: true },
  { to: '/stammdaten/verteilerschluessel', label: 'Verteilerschlüssel', icon: '🔑', objektAware: true },
  { to: '/stammdaten/kontenplan',          label: 'Kontenplan',         icon: '📈', objektAware: true },
  { to: '/stammdaten/porto-staffel',       label: 'Porto-Staffel',      icon: '✉️' },
]

export const buchhaltungItems: NavItemDef[] = [
  { to: '/kreditoren',                 label: 'Kreditoren',        icon: '🏭' },
  { to: '/buchhaltung/debitoren',      label: 'Debitoren',         icon: '👥', objektAware: true },
  { to: '/buchhaltung/dialog',         label: 'Dialogbuchhaltung', icon: '✏️', objektAware: true },
  { to: '/buchhaltung/sollstellungen', label: 'Sollstellung',      icon: '📬', objektAware: true },
  { to: '/buchhaltung/mietlauf',       label: 'Mietlauf',          icon: '🏘️', objektAware: true },
  { to: '/buchhaltung/mieter-offene-posten', label: 'Mieter-Offene-Posten', icon: '🧮', objektAware: true },
  { to: '/buchhaltung/mahnwesen-mieter', label: 'Mahnwesen Mieter', icon: '⚖️', objektAware: true },
  { to: '/buchhaltung/basiszinssaetze', label: 'Basiszinssätze',    icon: '📉' },
  { to: '/buchhaltung/ust-voranmeldung', label: 'USt-Voranmeldung', icon: '🏛️', objektAware: true },
  { to: '/buchhaltung/vorsteuer-aufteilung', label: 'Vorsteuer-Aufteilung', icon: '➗', objektAware: true },
  { to: '/buchhaltung/mietkautionen', label: 'Mietkautionen', icon: '🔐', objektAware: true, nurMietobjekt: true },
  { to: '/buchhaltung/auto-buchung-mieter', label: 'Auto-Buchung Mieter', icon: '🤖', objektAware: true, nurMietobjekt: true, badge: 'autobuchung' },
  { to: '/buchhaltung/auto-pipeline', label: 'Auto-Pipeline',     icon: '🤖' },
  { to: '/buchhaltung/kontoauszug',    label: 'Kontoauszug',       icon: '📋', objektAware: true },
  { to: '/buchhaltung/ebanking',       label: 'E-Banking',         icon: '🏦', objektAware: true },
  { to: '/buchhaltung/wkz-vorlagen',   label: 'WKZ',               icon: '🔁', objektAware: true },
  { to: '/rechnungen/inbox',                  label: 'Rechnungseingang',  icon: '📨' },
  { to: '/rechnungen/freigabe',               label: 'Rechnungsfreigabe', icon: '✅' },
  { to: '/rechnungen/kreditor-pruefung',      label: 'Kreditor-Prüfung',  icon: '🔍' },
  { to: '/rechnungen',                        label: 'Rechnungen',        icon: '🧾', objektAware: true },
  { to: '/admin/rechnungen/match-regeln',     label: 'Match-Regeln',      icon: '🔗' },
  { to: '/buchhaltung',                       label: 'Buchungsjournal',   icon: '📒', objektAware: true },
]

export const zahlungsverkehrItems: NavItemDef[] = [
  { to: '/zahlungsverkehr/lastschrift', label: 'Lastschrift',    icon: '🔄', objektAware: true },
  { to: '/zahlungsverkehr/mieter-lastschrift', label: 'Mieter-Lastschrift', icon: '🏘️', objektAware: true },
  { to: '/zahlungsverkehr/zahlungen',   label: 'Zahlungen',      icon: '💸', objektAware: true },
]

export const abrechnungWpItems: NavItemDef[] = [
  { to: '/abrechnung-wp/wirtschaftsplan', label: 'Wirtschaftsplan', icon: '📋', objektAware: true },
  { to: '/abrechnung-wp/jahresabrechnung', label: 'Jahresabrechnung', icon: '🧾', objektAware: true },
  { to: '/abrechnung-wp/sonderumlage', label: 'Sonderumlage', icon: '💶', objektAware: true },
  { to: '/abrechnung-wp/bk-mieter', label: 'BK-Abrechnung Mieter', icon: '🧮', objektAware: true, nurMietobjekt: true },
]

const korrespondenzItems: NavItemDef[] = [
  { to: '/korrespondenz/postausgang', label: 'Postausgang',      icon: '📤' },
  { to: '/korrespondenz/druckstapel',  label: 'Druckstapel',      icon: '🖨️' },
  { to: '/korrespondenz/serienbrief',  label: 'Serienbrief',      icon: '📑' },
  { to: '/korrespondenz/postkopien',     label: 'Postkopien Einzelschreiben', icon: '📬' },
  { to: '/korrespondenz/werbe-einwilligungen', label: 'Werbe-Einwilligungen', icon: '📣' },
  { to: '/korrespondenz/vorlagen',     label: 'Vorlagen & Briefe', icon: '✉️' },
  { to: '/korrespondenz/briefboegen',  label: 'Briefbögen (Admin)', icon: '🖋️' },
]

const katalogeItems: NavItemDef[] = [
  { to: '/kataloge/versammlungsorte', label: 'Versammlungsorte', icon: '📍' },
]

// Dokumentenmanagement — eigene aufklappbare Gruppe "DMS".
const dmsItems: NavItemDef[] = [
  { to: '/dokumente',                 label: 'Dokumente',      icon: '📁', objektAware: true },
  { to: '/dokumente/hausakte',        label: 'Hausakte',       icon: '🗂️', objektAware: true },
  { to: '/dokumente/wohnungsakte',    label: 'Wohnungsakte',   icon: '🏠', objektAware: true },
  { to: '/dokumente/eigentuemerakte', label: 'Eigentümerakte', icon: '👤' },
  { to: '/dokumente/kreditorenakte',  label: 'Kreditorenakte', icon: '🧾' },
]

const otherItems: NavItemDef[] = [
  { to: '/prozesse',        label: 'Prozesse',    icon: '⚙️' },
  { to: '/vorgaenge',       label: 'Vorgänge',    icon: '🗒️', objektAware: true },
  { to: '/vorgaenge/posteingang', label: 'Mail-Posteingang', icon: '📬' },
  { to: '/handwerker/auftraege', label: 'Handwerkeraufträge', icon: '🔧' },
  { to: '/versammlungen',   label: 'Versammlungen', icon: '🗳️', objektAware: true },
  { to: '/versammlungen/beschluesse', label: 'Beschluss-Sammlung', icon: '📜', objektAware: true },
  { to: '/massenimport/weg', label: 'Massenimport', icon: '📥' },
  { to: '/mitarbeiter',     label: 'Mitarbeiter', icon: '👥' },
  { to: '/admin/vorgang-typen', label: 'Vorgangs-Typen (Admin)', icon: '🛠️' },
  { to: '/admin/gewerke',       label: 'Gewerke (Admin)', icon: '🛠️' },
]

/** Menüpunkt sichtbar? `nurMietobjekt`-Punkte entfallen, sobald ein Objekt gewählt ist, das nicht ZH/SEV ist. */
export function menuepunktSichtbar(item: NavItemDef, objektTyp: string | null): boolean {
  return !item.nurMietobjekt || !objektTyp || objektTyp === 'ZH' || objektTyp === 'SEV'
}

const stammdatenPaths = stammdatenItems.map(i => i.to)
const buchhaltungPaths = [...buchhaltungItems.map(i => i.to), '/rechnungen', '/buchhaltung/wkz-ops']
const zahlungsverkehrPaths = zahlungsverkehrItems.map(i => i.to)
const abrechnungWpPaths = abrechnungWpItems.map(i => i.to)
const katalogePaths = katalogeItems.map(i => i.to)
const korrespondenzPaths = ['/korrespondenz']
const dmsPaths = dmsItems.map(i => i.to)

function resolvedTo(item: NavItemDef, selectedId: string | null) {
  if (item.objektAware && selectedId) {
    return { pathname: item.to, search: `?objekt=${selectedId}` }
  }
  return item.to
}

/** Zähler „automatisch gebucht, noch nicht geprüft“ (gewähltes Objekt, sonst alle); nichts bei 0 oder unbrauchbarer Antwort. */
function AutobuchungBadge({ objektId }: { objektId: string | null }) {
  const { data } = useQuery({
    queryKey: ['miet-autobuchung', 'zaehler', objektId || 'alle'],
    queryFn: () => mietAutobuchungApi.zaehler(objektId || undefined),
    staleTime: 30_000,
    refetchInterval: 120_000,
    retry: false,
  })
  const text = badgeText(zaehlerWert(data))
  if (!text) return null
  return (
    <span
      className="ml-auto inline-flex items-center justify-center min-w-[1.25rem] px-1.5 rounded-full bg-amber-500 text-white text-xs"
      data-testid="autobuchung-badge" title="Automatisch gebuchte Zahlungen warten auf Prüfung"
    >
      {text}
    </span>
  )
}

function SidebarLink({ item, selectedId, indent = false }: { item: NavItemDef; selectedId: string | null; indent?: boolean }) {
  const isEnd = item.to === '/' || item.to === '/buchhaltung'
  return (
    <NavLink
      to={resolvedTo(item, selectedId)}
      end={isEnd}
      className={({ isActive }) =>
        `flex items-center gap-3 ${indent ? 'pl-9 pr-5' : 'px-5'} py-2.5 text-sm transition-colors ${
          isActive
            ? 'bg-primary-700 text-white font-medium'
            : 'text-primary-200 hover:bg-primary-800 hover:text-white'
        }`
      }
    >
      <span className="text-base">{item.icon}</span>
      {item.label}
      {item.badge === 'autobuchung' && <AutobuchungBadge objektId={selectedId} />}
    </NavLink>
  )
}

function ObjektSelector() {
  const { selectedId, setSelected, clearSelected } = useObjektStore()
  const { data: objekte } = useQuery({
    queryKey: ['objekte-sidebar'],
    queryFn: objekteApi.list,
  })

  return (
    <div className="px-3 py-2 border-b border-primary-800">
      <div className="text-xs text-primary-500 mb-1 px-1">Objekt</div>
      <div className="flex items-center gap-1">
        <select
          value={selectedId ?? ''}
          onChange={(e) => {
            const obj = objekte?.find(o => o.id === e.target.value)
            if (obj) setSelected(obj.id, obj.bezeichnung, obj.objektnummer, obj.objekt_typ)
            else clearSelected()
          }}
          className="flex-1 min-w-0 bg-primary-800 text-primary-100 text-xs rounded px-2 py-1.5 border border-primary-700 cursor-pointer hover:bg-primary-700 focus:outline-none focus:border-primary-500"
        >
          <option value="">— wählen —</option>
          {objekte?.map(o => (
            <option key={o.id} value={o.id}>{o.objektnummer} {o.bezeichnung}</option>
          ))}
        </select>
        {selectedId && (
          <button
            onClick={clearSelected}
            className="text-primary-500 hover:text-white text-xs flex-shrink-0 px-1"
            title="Auswahl aufheben"
          >
            ✕
          </button>
        )}
      </div>
    </div>
  )
}

export function Sidebar() {
  const { username, logout, istFrontoffice, ladeGruppen } = useAuthStore()
  const location = useLocation()

  useEffect(() => { ladeGruppen() }, [])

  const isInStammdaten = stammdatenPaths.some(p => location.pathname.startsWith(p))
  const isInBuchhaltung = buchhaltungPaths.some(p => location.pathname.startsWith(p))
  const isInZahlungsverkehr = zahlungsverkehrPaths.some(p => location.pathname.startsWith(p))
  const isInAbrechnungWp = abrechnungWpPaths.some(p => location.pathname.startsWith(p))
  const isInKataloge = katalogePaths.some(p => location.pathname.startsWith(p))
  const isInKorrespondenz = korrespondenzPaths.some(p => location.pathname.startsWith(p))
  const isInDms = dmsPaths.some(p => location.pathname.startsWith(p))

  const [stammdatenOpen, setStammdatenOpen] = useState(isInStammdaten)
  const [buchhaltungOpen, setBuchhaltungOpen] = useState(isInBuchhaltung)
  const [zahlungsverkehrOpen, setZahlungsverkehrOpen] = useState(isInZahlungsverkehr)
  const [abrechnungWpOpen, setAbrechnungWpOpen] = useState(isInAbrechnungWp)
  const [katalogeOpen, setKatalogeOpen] = useState(isInKataloge)
  const [korrespondenzOpen, setKorrespondenzOpen] = useState(isInKorrespondenz)
  const [dmsOpen, setDmsOpen] = useState(isInDms)

  const { selectedId, selectedTyp } = useObjektStore()

  return (
    <aside className="flex flex-col w-56 h-screen sticky top-0 bg-primary-900 text-white">
      <div className="px-5 py-4 border-b border-primary-700 flex-shrink-0">
        <span className="text-lg font-bold tracking-wide">IMMOCORE</span>
      </div>

      <nav className="flex-1 py-3 overflow-y-auto">
        <SidebarLink item={{ to: '/', label: 'Dashboard', icon: '⊞' }} selectedId={selectedId} />

        <ObjektSelector />

        <div>
          <button
            onClick={() => setStammdatenOpen(o => !o)}
            className={`w-full flex items-center justify-between px-5 py-2.5 text-sm transition-colors ${
              isInStammdaten
                ? 'text-white font-medium'
                : 'text-primary-200 hover:bg-primary-800 hover:text-white'
            }`}
          >
            <span className="flex items-center gap-3">
              <span className="text-base">🗂️</span>
              Stammdaten
            </span>
            <span className="text-xs text-primary-400">{stammdatenOpen ? '▲' : '▼'}</span>
          </button>

          {stammdatenOpen && (
            <div>
              {stammdatenItems.map(item => (
                <SidebarLink key={item.to} item={item} selectedId={selectedId} indent />
              ))}
            </div>
          )}
        </div>

        <div>
          <button
            onClick={() => setBuchhaltungOpen(o => !o)}
            className={`w-full flex items-center justify-between px-5 py-2.5 text-sm transition-colors ${
              isInBuchhaltung
                ? 'text-white font-medium'
                : 'text-primary-200 hover:bg-primary-800 hover:text-white'
            }`}
          >
            <span className="flex items-center gap-3">
              <span className="text-base">💰</span>
              Buchhaltung
            </span>
            <span className="text-xs text-primary-400">{buchhaltungOpen ? '▲' : '▼'}</span>
          </button>

          {buchhaltungOpen && (
            <div>
              {buchhaltungItems.filter(item => menuepunktSichtbar(item, selectedTyp)).map(item => (
                <SidebarLink key={item.to} item={item} selectedId={selectedId} indent />
              ))}
              {istFrontoffice && (
                <SidebarLink
                  item={{ to: '/rechnungen/frontoffice', label: 'Frontoffice-Inbox', icon: '📥' }}
                  selectedId={selectedId}
                  indent
                />
              )}
            </div>
          )}
        </div>

        <div>
          <button
            onClick={() => setZahlungsverkehrOpen(o => !o)}
            className={`w-full flex items-center justify-between px-5 py-2.5 text-sm transition-colors ${
              isInZahlungsverkehr
                ? 'text-white font-medium'
                : 'text-primary-200 hover:bg-primary-800 hover:text-white'
            }`}
          >
            <span className="flex items-center gap-3">
              <span className="text-base">🏧</span>
              Zahlungsverkehr
            </span>
            <span className="text-xs text-primary-400">{zahlungsverkehrOpen ? '▲' : '▼'}</span>
          </button>

          {zahlungsverkehrOpen && (
            <div>
              {zahlungsverkehrItems.map(item => (
                <SidebarLink key={item.to} item={item} selectedId={selectedId} indent />
              ))}
            </div>
          )}
        </div>

        <div>
          <button
            onClick={() => setAbrechnungWpOpen(o => !o)}
            className={`w-full flex items-center justify-between px-5 py-2.5 text-sm transition-colors ${
              isInAbrechnungWp
                ? 'text-white font-medium'
                : 'text-primary-200 hover:bg-primary-800 hover:text-white'
            }`}
          >
            <span className="flex items-center gap-3">
              <span className="text-base">📊</span>
              Abrechnung & WP
            </span>
            <span className="text-xs text-primary-400">{abrechnungWpOpen ? '▲' : '▼'}</span>
          </button>
          {abrechnungWpOpen && (
            <div>
              {abrechnungWpItems.filter(item => menuepunktSichtbar(item, selectedTyp)).map(item => (
                <SidebarLink key={item.to} item={item} selectedId={selectedId} indent />
              ))}
            </div>
          )}
        </div>

        <div>
          <button
            onClick={() => setKorrespondenzOpen(o => !o)}
            className={`w-full flex items-center justify-between px-5 py-2.5 text-sm transition-colors ${
              isInKorrespondenz
                ? 'text-white font-medium'
                : 'text-primary-200 hover:bg-primary-800 hover:text-white'
            }`}
          >
            <span className="flex items-center gap-3">
              <span className="text-base">✉️</span>
              Korrespondenz
            </span>
            <span className="text-xs text-primary-400">{korrespondenzOpen ? '▲' : '▼'}</span>
          </button>
          {korrespondenzOpen && (
            <div>
              {korrespondenzItems.map(item => (
                <SidebarLink key={item.to} item={item} selectedId={selectedId} indent />
              ))}
            </div>
          )}
        </div>

        <div>
          <button
            onClick={() => setDmsOpen(o => !o)}
            className={`w-full flex items-center justify-between px-5 py-2.5 text-sm transition-colors ${
              isInDms
                ? 'text-white font-medium'
                : 'text-primary-200 hover:bg-primary-800 hover:text-white'
            }`}
          >
            <span className="flex items-center gap-3">
              <span className="text-base">📁</span>
              DMS
            </span>
            <span className="text-xs text-primary-400">{dmsOpen ? '▲' : '▼'}</span>
          </button>
          {dmsOpen && (
            <div>
              {dmsItems.map(item => (
                <SidebarLink key={item.to} item={item} selectedId={selectedId} indent />
              ))}
            </div>
          )}
        </div>

        {otherItems.map(item => (
          <SidebarLink key={item.to} item={item} selectedId={selectedId} />
        ))}

        <div>
          <button
            onClick={() => setKatalogeOpen(o => !o)}
            className={`w-full flex items-center justify-between px-5 py-2.5 text-sm transition-colors ${
              isInKataloge
                ? 'text-white font-medium'
                : 'text-primary-200 hover:bg-primary-800 hover:text-white'
            }`}
          >
            <span className="flex items-center gap-3">
              <span className="text-base">📚</span>
              Kataloge
            </span>
            <span className="text-xs text-primary-400">{katalogeOpen ? '▲' : '▼'}</span>
          </button>
          {katalogeOpen && (
            <div>
              {katalogeItems.map(item => (
                <SidebarLink key={item.to} item={item} selectedId={selectedId} indent />
              ))}
            </div>
          )}
        </div>
      </nav>

      <div className="px-5 py-4 border-t border-primary-700 text-xs text-primary-300 flex-shrink-0">
        <p className="mb-2 truncate">{username}</p>
        <div className="flex flex-col gap-1.5">
          <NavLink
            to="/einstellungen"
            className={({ isActive }) =>
              `transition-colors ${isActive ? 'text-white font-medium' : 'text-primary-300 hover:text-white'}`
            }
          >
            ⚙ Einstellungen
          </NavLink>
          <button
            onClick={logout}
            className="text-left text-primary-300 hover:text-white transition-colors"
          >
            Abmelden
          </button>
        </div>
      </div>
    </aside>
  )
}
