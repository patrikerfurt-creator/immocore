import { FormEvent, useEffect, useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { Link, Navigate, useNavigate } from 'react-router-dom'
import {
  abmelden,
  einwilligungLaden,
  einwilligungSpeichern,
  getPortalToken,
  WerbeArt,
  ZusatzkopieWert,
} from '../../api/portal'
import { Button } from '../../components/ui/Button'

/**
 * Seite bei der ersten Anmeldung (Spec Portal-Einwilligung, Kap. 3).
 *
 * Alle Texte kommen vom Backend, damit der gespeicherte Text genau der
 * angezeigte ist. Ohne Pflicht-Haken wird nichts gespeichert.
 */
const FEHLER_ID = 'zustellung-fehler'

function Abschnitt({ titel, kennzeichen, children }: {
  titel: string
  kennzeichen: string
  children: React.ReactNode
}) {
  return (
    <section className="bg-white rounded-xl border border-portal-line shadow-sm px-5 py-4">
      <h2 className="text-base font-semibold text-portal-brand mb-3">
        {titel}{' '}
        <span className="ml-1 text-xs font-medium text-portal-soft border border-portal-line rounded px-1.5 py-0.5">
          {kennzeichen}
        </span>
      </h2>
      {children}
    </section>
  )
}

export function PortalWillkommen() {
  const navigate = useNavigate()
  const angemeldet = Boolean(getPortalToken())
  const [zustellung, setZustellung] = useState(false)
  const [zusatzkopie, setZusatzkopie] = useState<ZusatzkopieWert>('keine')
  const [werbung, setWerbung] = useState<Record<WerbeArt, boolean>>({
    werbung_demme: false, werbung_maurer: false,
  })
  const [zeigeFehler, setZeigeFehler] = useState(false)
  const [serverFehler, setServerFehler] = useState('')

  const { data, isLoading, isError } = useQuery({
    queryKey: ['portal', 'einwilligung'],
    queryFn: einwilligungLaden,
    enabled: angemeldet,
  })

  useEffect(() => {
    if (data) setZusatzkopie(data.texte.zusatzkopie.vorgabe)
  }, [data])

  const speichern = useMutation({
    mutationFn: einwilligungSpeichern,
    onSuccess: () => navigate('/portal/einheiten', { replace: true }),
    onError: (e) => setServerFehler(
      (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail
        ?? 'Ihre Angaben konnten nicht gespeichert werden.',
    ),
  })

  if (!angemeldet) return <Navigate to="/portal/login" replace />

  function handleSubmit(e: FormEvent) {
    e.preventDefault()
    setServerFehler('')
    if (!zustellung) {
      setZeigeFehler(true)
      return
    }
    setZeigeFehler(false)
    speichern.mutate({ zustellung, zusatzkopie, ...werbung })
  }

  async function handleAbmelden() {
    try { await abmelden() } catch { /* Token ist in abmelden() bereits entfernt */ }
    navigate('/portal/login', { replace: true })
  }

  const kopf = (
    <div className="flex items-center gap-2.5 pt-[22px] pb-[18px] border-b border-portal-line">
      <div className="w-[30px] h-[30px] rounded-lg bg-portal-brand text-white text-sm font-bold flex items-center justify-center">
        IC
      </div>
      <div className="font-bold tracking-[0.2px]">IMMOCORE Portal</div>
    </div>
  )

  let inhalt: React.ReactNode
  if (isLoading) {
    inhalt = <p className="text-sm text-portal-soft">Wird geladen…</p>
  } else if (isError || !data) {
    inhalt = <p className="text-sm text-portal-debit">Die Seite konnte nicht geladen werden.</p>
  } else {
    const { texte } = data
    const anrede = [data.anrede, data.name].filter(Boolean).join(' ')
    inhalt = (
      <form onSubmit={handleSubmit} noValidate className="flex flex-col gap-5">
        <div>
          <h1 className="text-xl font-bold text-portal-brand">
            Willkommen im Eigentümer-Portal, {anrede}
          </h1>
          <p className="text-sm text-portal-soft mt-2">
            Bevor Sie das Portal nutzen, legen Sie bitte fest, wie Sie Ihre Unterlagen erhalten.
            Sie können das später jederzeit unter „Meine Daten“ ändern.
          </p>
          {data.rolle === 'bevollmaechtigter' && (data.vertretene?.length ?? 0) > 0 && (
            <p className="text-sm text-portal-ink mt-2" data-testid="willkommen-vertretene">
              Sie nutzen das Portal als Zustellungsbevollmächtigter für:{' '}
              <strong>{data.vertretene?.map(v => v.name).join(', ')}</strong>
            </p>
          )}
        </div>

        <Abschnitt titel={texte.zustellung.ueberschrift} kennzeichen="Pflicht">
          <div className="flex items-start gap-3">
            <input
              id="zustellung" type="checkbox" className="mt-1 h-4 w-4"
              checked={zustellung}
              onChange={e => { setZustellung(e.target.checked); if (e.target.checked) setZeigeFehler(false) }}
              aria-required="true"
              aria-invalid={zeigeFehler}
              aria-describedby={zeigeFehler ? `${FEHLER_ID} zustellung-erl` : 'zustellung-erl'}
            />
            <label htmlFor="zustellung" className="text-sm font-medium text-portal-ink">
              {texte.zustellung.haken}
            </label>
          </div>
          <p id="zustellung-erl" className="text-sm text-portal-soft mt-2 ml-7 whitespace-pre-line">
            {texte.zustellung.erlaeuterung}
          </p>
          {zeigeFehler && (
            <p id={FEHLER_ID} role="alert" className="text-sm text-portal-debit mt-2 ml-7">
              {texte.zustellung.hinweis_ohne_zustimmung}
            </p>
          )}
        </Abschnitt>

        <Abschnitt titel={texte.zusatzkopie.ueberschrift} kennzeichen="Auswahl">
          <fieldset className="flex flex-col gap-3">
            <legend className="sr-only">{texte.zusatzkopie.ueberschrift}</legend>
            {texte.zusatzkopie.optionen.map(o => (
              <div key={o.wert} className="flex items-start gap-3">
                <input
                  id={`kopie-${o.wert}`} type="radio" name="zusatzkopie" className="mt-1 h-4 w-4"
                  checked={zusatzkopie === o.wert}
                  onChange={() => setZusatzkopie(o.wert)}
                  aria-describedby={`kopie-${o.wert}-beschr`}
                />
                <div>
                  <label htmlFor={`kopie-${o.wert}`} className="text-sm font-medium text-portal-ink">
                    {o.bezeichnung} — {o.preis}
                  </label>
                  <p id={`kopie-${o.wert}-beschr`} className="text-sm text-portal-soft">{o.beschreibung}</p>
                </div>
              </div>
            ))}
          </fieldset>
          <p className="text-sm text-portal-soft mt-3">{texte.zusatzkopie.hinweis}</p>
        </Abschnitt>

        <Abschnitt titel={texte.werbung.ueberschrift} kennzeichen="freiwillig">
          <div className="flex flex-col gap-3">
            {texte.werbung.optionen.map(o => (
              <div key={o.art} className="flex items-start gap-3">
                <input
                  id={o.art} type="checkbox" className="mt-1 h-4 w-4"
                  checked={werbung[o.art]}
                  onChange={e => setWerbung(w => ({ ...w, [o.art]: e.target.checked }))}
                />
                <label htmlFor={o.art} className="text-sm text-portal-ink">
                  <span className="font-medium">{o.firma}:</span> {o.text}
                </label>
              </div>
            ))}
          </div>
          <p className="text-sm text-portal-soft mt-3">{texte.werbung.hinweis}</p>
        </Abschnitt>

        <p className="text-sm text-portal-soft">
          Wie wir Ihre Daten verarbeiten, lesen Sie in den{' '}
          <Link to="/portal/datenschutz" target="_blank" className="text-portal-brand underline">
            Datenschutzhinweisen zum Portal
          </Link>.
        </p>

        {serverFehler && <p role="alert" className="text-sm text-portal-debit">{serverFehler}</p>}

        <div className="flex items-center gap-5">
          <Button type="submit" variant="portal" disabled={speichern.isPending}>
            {speichern.isPending ? 'Wird gespeichert…' : 'Speichern und Portal öffnen'}
          </Button>
          <button
            type="button" onClick={handleAbmelden}
            className="text-[13px] text-portal-soft hover:text-portal-ink underline"
          >
            Abmelden
          </button>
        </div>
      </form>
    )
  }

  return (
    <div className="min-h-screen bg-portal-paper text-portal-ink">
      <div className="max-w-[760px] mx-auto px-5">
        {kopf}
        <main className="py-6 pb-[60px]">{inhalt}</main>
      </div>
    </div>
  )
}
