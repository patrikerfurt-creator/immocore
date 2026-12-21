import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Navigate, NavLink, Outlet, useNavigate } from 'react-router-dom'
import { abmelden, getPortalToken, meineDokumente, portalKontext, sepaMandatStatus } from '../../api/portal'
import { Button } from '../../components/ui/Button'
import { SepaMandatDialog } from './SepaMandatDialog'
import { baueKontextWert, PortalKontextContext } from './PortalKontextContext'

/**
 * Rahmen des Eigentümer-Portals.
 *
 * Bewusst ohne die interne Sidebar: das Portal ist eine eigene Anwendung
 * für Eigentümer, nicht ein weiterer Menüpunkt der Verwaltungsoberfläche.
 *
 * Kopfzeile und Farben folgen dem abgenommenen Mockup
 * (docs/immocore_portal_mockup.html); die Navigation "Meine Einheiten /
 * Meine Daten" bleibt erhalten — das Mockup zeigt nur die Einheiten-Ansicht,
 * die Eigene-Daten-Seite aus Spec 1a darf dadurch nicht wegfallen.
 */
export function PortalLayout() {
  const navigate = useNavigate()
  const [dialogOffen, setDialogOffen] = useState(false)
  const angemeldet = Boolean(getPortalToken())

  const [auswahl, setAuswahl] = useState<string | null>(null)

  const kontextQuery = useQuery({
    queryKey: ['portal', 'kontext'],
    queryFn: portalKontext,
    enabled: angemeldet,
  })
  const kontextWert = baueKontextWert(kontextQuery.data, auswahl, setAuswahl)
  const { istBevollmaechtigter, vertretene, wirksamerEigentuemerId } = kontextWert

  // Nur mit Sitzung abfragen; ohne Token leitet das Layout ohnehin zur Anmeldung um.
  // Der Bevollmächtigte braucht dafür einen eindeutigen Eigentümer (sonst 400).
  const sepaMoeglich = angemeldet && (!istBevollmaechtigter || wirksamerEigentuemerId !== null)
  const sepaStatus = useQuery({
    queryKey: ['portal', 'sepa-mandat', wirksamerEigentuemerId],
    queryFn: () => sepaMandatStatus(istBevollmaechtigter ? wirksamerEigentuemerId : null),
    enabled: sepaMoeglich,
  })

  // Zähler neuer Dokumente für die Navigation; Fehler (z. B. fehlende Einwilligung) bleiben still.
  const neueDokumente = useQuery({
    queryKey: ['portal', 'dokumente', 'neu', kontextWert.eigentuemerId],
    queryFn: () => meineDokumente({ eigentuemerId: kontextWert.eigentuemerId, ungelesen: true }),
    enabled: angemeldet,
  })
  const anzahlNeu = Array.isArray(neueDokumente.data) ? neueDokumente.data.length : 0

  if (!angemeldet) {
    return <Navigate to="/portal/login" replace />
  }

  async function handleAbmelden() {
    await abmelden()
    navigate('/portal/login', { replace: true })
  }

  const linkClass = ({ isActive }: { isActive: boolean }) =>
    `px-3 py-2 text-[13.5px] font-semibold rounded-lg transition-colors ${
      isActive
        ? 'bg-portal-brand-soft text-portal-brand'
        : 'text-portal-soft hover:text-portal-ink'
    }`

  // Während des Ladens und bei Fehlern bleibt der Button mit neutralem Label stehen.
  const sepaLabel =
    sepaStatus.data?.kopfzeile_aktion === 'aendern'
      ? 'SEPA-Lastschriftmandat ändern'
      : 'SEPA-Lastschriftmandat'

  function handleSepaKlick() {
    if (!sepaStatus.data) sepaStatus.refetch()
    setDialogOffen(true)
  }

  return (
    <div className="min-h-screen bg-portal-paper text-portal-ink">
      <div className="max-w-[960px] mx-auto px-5">
        <header className="flex items-center justify-between gap-4 pt-[22px] pb-[18px] border-b border-portal-line">
          <div className="flex items-center gap-2.5">
            <div className="w-[30px] h-[30px] rounded-lg bg-portal-brand text-white text-sm font-bold flex items-center justify-center">
              IC
            </div>
            <div>
              <div className="font-bold tracking-[0.2px] leading-tight">IMMOCORE Portal</div>
              <div className="text-xs text-portal-soft">Demme Immobilien Verwaltung GmbH</div>
            </div>
          </div>
          <div className="flex items-center gap-4">
            <nav className="flex gap-1">
              <NavLink to="/portal/einheiten" className={linkClass}>Meine Einheiten</NavLink>
              <NavLink to="/portal/dokumente" className={linkClass}>
                Dokumente
                {anzahlNeu > 0 && (
                  <span
                    data-testid="neue-dokumente-zaehler"
                    aria-label={`${anzahlNeu} neue Dokumente`}
                    className="ml-1.5 px-1.5 py-0.5 rounded-full bg-portal-brand text-white text-[11px]"
                  >
                    {anzahlNeu}
                  </span>
                )}
              </NavLink>
              <NavLink to="/portal/daten" className={linkClass}>Meine Daten</NavLink>
            </nav>
            {sepaMoeglich && (
              <Button type="button" variant="portal-secondary" size="sm" onClick={handleSepaKlick}>
                {sepaLabel}
              </Button>
            )}
            <button
              onClick={handleAbmelden}
              className="text-[13px] text-portal-soft hover:text-portal-ink underline"
            >
              Abmelden
            </button>
          </div>
        </header>

        {istBevollmaechtigter && (
          <div className="py-3 border-b border-portal-line text-sm flex flex-wrap items-center gap-x-4 gap-y-2">
            <span data-testid="bevollmaechtigter-kopf" className="text-portal-ink">
              Zugang als Zustellungsbevollmächtigter für:{' '}
              <strong>{vertretene.map(v => v.name).join(', ') || '—'}</strong>
            </span>
            {vertretene.length > 1 && (
              <label className="flex items-center gap-2 text-portal-soft">
                Eigentümer
                <select
                  aria-label="Eigentümer"
                  value={kontextWert.auswahl ?? ''}
                  onChange={e => setAuswahl(e.target.value || null)}
                  className="rounded border border-portal-line px-2 py-1 text-sm text-portal-ink bg-white"
                >
                  <option value="">Alle</option>
                  {vertretene.map(v => (
                    <option key={v.id} value={v.id}>{v.name}</option>
                  ))}
                </select>
              </label>
            )}
          </div>
        )}

        <main className="pb-[60px]">
          <PortalKontextContext.Provider value={kontextWert}>
            <Outlet />
          </PortalKontextContext.Provider>
        </main>
      </div>

      {dialogOffen && sepaStatus.data && (
        <SepaMandatDialog
          status={sepaStatus.data}
          eigentuemerId={istBevollmaechtigter ? wirksamerEigentuemerId : null}
          onClose={() => setDialogOffen(false)}
        />
      )}
    </div>
  )
}
