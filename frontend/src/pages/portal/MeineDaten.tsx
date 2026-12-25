import { FormEvent, useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router-dom'
import {
  bankverbindungSpeichern,
  clearPortalToken,
  eigentuemerDaten,
  eigentuemerKontaktSpeichern,
  einwilligungLaden,
  emailAendern,
  ibanPruefen,
  kontaktSpeichern,
  KontaktWerte,
  meineDaten,
  PortalEigentuemerDaten,
  PortalMeineDaten,
  PortalVertretener,
  sepaMandatStatus,
  WerbeArt,
  zustellungAendern,
  zustellungWiderrufen,
  ZusatzkopieWert,
} from '../../api/portal'
import { Button } from '../../components/ui/Button'
import { IbanInput } from '../../components/ui/IbanInput'
import { Input } from '../../components/ui/Input'
import { usePortalKontext } from './PortalKontextContext'
import { SepaMandatDialog } from './SepaMandatDialog'

/**
 * Eigene-Daten-Ansicht (Spec 1a, Kap. 6.2).
 *
 * Drei getrennte Sektionen mit eigenem Speichern-Button: ein Fehler in der
 * Bankverbindung darf das Speichern der Adresse nicht blockieren.
 *
 * Adresse ist ein mehrzeiliges Feld — ``Person.adresse`` ist im
 * Datenmodell ein einzelnes Textfeld, nicht Straße/PLZ/Ort getrennt.
 */
function fehlertext(fehler: unknown, ersatz: string): string {
  const detail = (fehler as { response?: { data?: { detail?: string; iban?: string[] } } })
    ?.response?.data
  return detail?.detail ?? detail?.iban?.[0] ?? ersatz
}

function Sektion({ titel, children }: { titel: string; children: React.ReactNode }) {
  return (
    <section className="bg-white rounded-xl border border-portal-line shadow-sm">
      <header className="px-5 py-3 border-b border-portal-line">
        <h2 className="text-base font-semibold text-portal-brand">{titel}</h2>
      </header>
      <div className="px-5 py-4">{children}</div>
    </section>
  )
}

type KontaktDaten = Pick<PortalMeineDaten, 'strasse' | 'hausnummer' | 'plz' | 'ort' | 'telefon'>

/**
 * Adresse und Telefon — für die eigene Person oder (Bevollmächtigter) für
 * einen vertretenen Eigentümer; `speichern` und `cacheKey` unterscheiden beides.
 */
function KontaktSektion({
  daten, titel = 'Adresse und Telefon', speichern = kontaktSpeichern, cacheKey = ['portal', 'meine-daten'],
}: {
  daten: KontaktDaten
  titel?: string
  speichern?: (werte: KontaktWerte) => Promise<unknown>
  cacheKey?: string[]
}) {
  const queryClient = useQueryClient()
  const [strasse, setStrasse] = useState(daten.strasse)
  const [hausnummer, setHausnummer] = useState(daten.hausnummer)
  const [plz, setPlz] = useState(daten.plz)
  const [ort, setOrt] = useState(daten.ort)
  const [telefon, setTelefon] = useState(daten.telefon)
  const [meldung, setMeldung] = useState('')
  const [fehler, setFehler] = useState('')

  // Nach dem Speichern liefert der Server die maßgebliche Fassung zurück —
  // die Felder folgen ihr, statt einen lokalen Stand weiterzuführen.
  useEffect(() => {
    setStrasse(daten.strasse)
    setHausnummer(daten.hausnummer)
    setPlz(daten.plz)
    setOrt(daten.ort)
    setTelefon(daten.telefon)
  }, [daten.strasse, daten.hausnummer, daten.plz, daten.ort, daten.telefon])

  const mutation = useMutation({
    mutationFn: speichern,
    onSuccess: (neu) => {
      queryClient.setQueryData(cacheKey, neu)
      setMeldung('Gespeichert.')
      setFehler('')
    },
    onError: (e) => {
      setFehler(fehlertext(e, 'Die Änderung konnte nicht gespeichert werden.'))
      setMeldung('')
    },
  })

  const plzUngueltig = plz.trim() !== '' && !/^\d{4,5}$/.test(plz.trim())

  function handleSubmit(e: FormEvent) {
    e.preventDefault()
    setMeldung('')
    setFehler('')
    mutation.mutate({ strasse, hausnummer, plz, ort, telefon })
  }

  const unveraendert =
    strasse === daten.strasse && hausnummer === daten.hausnummer &&
    plz === daten.plz && ort === daten.ort && telefon === daten.telefon

  return (
    <Sektion titel={titel}>
      <form onSubmit={handleSubmit} className="flex flex-col gap-4">
        {/* Straße breit, Hausnummer schmal — die übliche Aufteilung, damit
            das Formular nicht nach vier gleich wichtigen Feldern aussieht. */}
        <div className="grid grid-cols-1 sm:grid-cols-4 gap-4">
          <div className="sm:col-span-3">
            <Input label="Straße" value={strasse} onChange={e => setStrasse(e.target.value)} />
          </div>
          <Input
            label="Hausnummer"
            value={hausnummer}
            onChange={e => setHausnummer(e.target.value)}
          />
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-4 gap-4">
          <Input
            label="PLZ"
            value={plz}
            onChange={e => setPlz(e.target.value)}
            inputMode="numeric"
            error={plzUngueltig ? 'Bitte 4 oder 5 Ziffern.' : undefined}
          />
          <div className="sm:col-span-3">
            <Input label="Ort" value={ort} onChange={e => setOrt(e.target.value)} />
          </div>
        </div>
        <Input
          label="Telefon"
          value={telefon}
          onChange={e => setTelefon(e.target.value)}
        />
        {meldung && <p className="text-sm text-portal-credit">{meldung}</p>}
        {fehler && <p className="text-sm text-portal-debit">{fehler}</p>}
        <div>
          <Button type="submit" variant="portal" disabled={mutation.isPending || unveraendert || plzUngueltig}>
            {mutation.isPending ? 'Wird gespeichert…' : 'Adresse und Telefon speichern'}
          </Button>
        </div>
      </form>
    </Sektion>
  )
}

type BankDaten = Pick<PortalMeineDaten, 'iban' | 'bic' | 'hat_aktives_mandat' | 'mandatsreferenz'>

const HINWEIS_PRUEFUNG = 'Änderungen an Bankdaten und Lastschriftmandat werden von der Verwaltung geprüft.'

/** Mit `eigentuemerId` ändert ein Bevollmächtigter die Bankverbindung dieses Eigentümers. */
function BankverbindungSektion({
  daten, eigentuemerId, titel = 'Bankverbindung',
}: { daten: BankDaten; eigentuemerId?: string; titel?: string }) {
  const queryClient = useQueryClient()
  const [iban, setIban] = useState(daten.iban)
  const [bic, setBic] = useState(daten.bic)
  const [meldung, setMeldung] = useState('')
  const [fehler, setFehler] = useState('')

  useEffect(() => {
    setIban(daten.iban)
    setBic(daten.bic)
  }, [daten.iban, daten.bic])

  const mutation = useMutation({
    mutationFn: (werte: { iban?: string; bic?: string }) =>
      bankverbindungSpeichern(eigentuemerId ? { ...werte, eigentuemer_id: eigentuemerId } : werte),
    onSuccess: (neu) => {
      if (eigentuemerId) {
        queryClient.invalidateQueries({ queryKey: ['portal', 'eigentuemer', eigentuemerId] })
      } else {
        queryClient.setQueryData(['portal', 'meine-daten'], neu)
      }
      // Seit K2 ändert die Bankverbindung das Mandat nicht mehr; ein Hinweis
      // des Servers erklärt den Weg über den Kopfzeilen-Button.
      setMeldung(neu.hinweis ? `Gespeichert. ${neu.hinweis}` : 'Gespeichert.')
      setFehler('')
    },
    onError: (e) => {
      setFehler(fehlertext(e, 'Die Bankverbindung konnte nicht gespeichert werden.'))
      setMeldung('')
    },
  })

  function handleSubmit(e: FormEvent) {
    e.preventDefault()
    setMeldung('')
    setFehler('')
    mutation.mutate({ iban, bic })
  }

  const unveraendert = iban === daten.iban && bic === daten.bic

  return (
    <Sektion titel={titel}>
      <form onSubmit={handleSubmit} className="flex flex-col gap-4">
        {/* Das Mandat wird nicht mehr über diese Sektion geändert (K2). */}
        {daten.hat_aktives_mandat && (
          <p className="text-sm text-portal-soft bg-portal-brand-soft border border-portal-line rounded p-3">
            {eigentuemerId ? 'Für diesen Eigentümer besteht' : 'Für Sie besteht'} ein SEPA-Lastschriftmandat
            {daten.mandatsreferenz ? ` (${daten.mandatsreferenz})` : ''}.
            {eigentuemerId
              ? ' Das Lastschriftmandat erteilen oder ändern Sie über die Schaltfläche „SEPA-Lastschriftmandat“ in diesem Bereich.'
              : ' Ihr SEPA-Lastschriftmandat erteilen oder ändern Sie über „SEPA-Lastschriftmandat“ in der Kopfzeile.'}
          </p>
        )}
        <div className="flex flex-col gap-1">
          <label className="text-sm font-medium text-portal-ink">IBAN</label>
          {/* Prüft die Prüfsumme sofort im Browser und schlägt danach über
              den Portal-Endpunkt die Bank nach; die BIC wird dabei
              automatisch übernommen. Verbindlich geprüft wird beim
              Speichern erneut serverseitig. */}
          <IbanInput
            value={iban}
            onChange={setIban}
            pruefe={ibanPruefen}
            onBicFound={(gefundeneBic) => {
              if (daten.hat_aktives_mandat && !bic) setBic(gefundeneBic)
            }}
          />
        </div>
        <Input
          label="BIC (optional)"
          value={bic}
          onChange={e => setBic(e.target.value.toUpperCase())}
          disabled={!daten.hat_aktives_mandat}
        />
        {!daten.hat_aktives_mandat && (
          <p className="text-xs text-portal-soft -mt-2">
            Die BIC wird nur zusammen mit einem bestehenden Lastschriftmandat gespeichert.
          </p>
        )}
        {eigentuemerId && <p className="text-xs text-portal-soft">{HINWEIS_PRUEFUNG}</p>}
        {meldung && <p className="text-sm text-portal-credit">{meldung}</p>}
        {fehler && <p className="text-sm text-portal-debit">{fehler}</p>}
        <div>
          <Button type="submit" variant="portal" disabled={mutation.isPending || unveraendert}>
            {mutation.isPending ? 'Wird gespeichert…' : 'Bankverbindung speichern'}
          </Button>
        </div>
      </form>
    </Sektion>
  )
}

function EmailSektion({ daten }: { daten: PortalMeineDaten }) {
  const queryClient = useQueryClient()
  const [neueEmail, setNeueEmail] = useState('')
  const [meldung, setMeldung] = useState('')
  const [fehler, setFehler] = useState('')

  const mutation = useMutation({
    mutationFn: emailAendern,
    onSuccess: (antwort) => {
      setMeldung(antwort.detail)
      setFehler('')
      setNeueEmail('')
      queryClient.invalidateQueries({ queryKey: ['portal', 'meine-daten'] })
    },
    onError: (e) => {
      setFehler(fehlertext(e, 'Die E-Mail-Adresse konnte nicht geändert werden.'))
      setMeldung('')
    },
  })

  function handleSubmit(e: FormEvent) {
    e.preventDefault()
    setMeldung('')
    setFehler('')
    mutation.mutate(neueEmail)
  }

  return (
    <Sektion titel="E-Mail-Adresse">
      <div className="flex justify-between gap-4 pb-4 border-b border-portal-line">
        <span className="text-sm text-portal-soft">Aktuell</span>
        <span className="text-sm font-medium text-portal-ink">{daten.email || '—'}</span>
      </div>

      {daten.email_pending && (
        <p className="text-sm text-amber-800 bg-amber-50 border border-amber-200 rounded p-3 mt-4">
          Für <strong>{daten.email_pending}</strong> steht noch die Bestätigung aus.
          Bitte öffnen Sie den Link in dem an diese Adresse gesendeten Schreiben.
          Bis dahin melden Sie sich weiterhin mit Ihrer bisherigen Adresse an.
        </p>
      )}

      <form onSubmit={handleSubmit} className="flex flex-col gap-4 mt-4">
        <Input
          label="Neue E-Mail-Adresse"
          type="email"
          value={neueEmail}
          onChange={e => setNeueEmail(e.target.value)}
          required
        />
        <p className="text-xs text-portal-soft -mt-2">
          Sie erhalten einen Bestätigungslink an die neue Adresse. Die Änderung wird
          erst danach wirksam — Ihre Anmeldung bleibt bis dahin unverändert möglich.
        </p>
        {meldung && <p className="text-sm text-portal-credit">{meldung}</p>}
        {fehler && <p className="text-sm text-portal-debit">{fehler}</p>}
        <div>
          <Button type="submit" variant="portal-secondary" disabled={mutation.isPending || !neueEmail}>
            {mutation.isPending ? 'Wird gesendet…' : 'E-Mail-Adresse ändern'}
          </Button>
        </div>
      </form>
    </Sektion>
  )
}

function ZustellungSektion() {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [meldung, setMeldung] = useState('')
  const [fehler, setFehler] = useState('')
  const [dialogOffen, setDialogOffen] = useState(false)

  const { data, isLoading, isError } = useQuery({
    queryKey: ['portal', 'einwilligung'],
    queryFn: einwilligungLaden,
  })

  const aendern = useMutation({
    mutationFn: zustellungAendern,
    onSuccess: (antwort) => {
      queryClient.setQueryData(['portal', 'einwilligung'], (alt: typeof data) =>
        alt ? { ...alt, ...antwort } : alt)
      setMeldung('Ihre Änderung wurde gespeichert.')
      setFehler('')
    },
    onError: (e) => {
      setFehler(fehlertext(e, 'Die Änderung konnte nicht gespeichert werden.'))
      setMeldung('')
    },
  })

  const widerrufen = useMutation({
    mutationFn: zustellungWiderrufen,
    onSuccess: () => {
      clearPortalToken()
      navigate('/portal/login', { replace: true })
    },
    onError: (e) => {
      setDialogOffen(false)
      setFehler(fehlertext(e, 'Der Widerruf konnte nicht gespeichert werden.'))
    },
  })

  if (isLoading) return <Sektion titel="Zustellung und Benachrichtigungen"><p className="text-sm text-portal-soft">Wird geladen…</p></Sektion>
  if (isError || !data) {
    return (
      <Sektion titel="Zustellung und Benachrichtigungen">
        <p className="text-sm text-portal-debit">Die Angaben konnten nicht geladen werden.</p>
      </Sektion>
    )
  }

  const { texte, stand } = data
  const zustimmung = stand.portal_zustellung
  const kopieAktuell = (stand.zusatzkopie?.wert as ZusatzkopieWert | undefined) ?? texte.zusatzkopie.vorgabe
  const datum = (z: string) => new Date(z).toLocaleString('de-DE')

  function setzeWerbung(art: WerbeArt, an: boolean) {
    setMeldung('')
    aendern.mutate({ [art]: an })
  }

  return (
    <Sektion titel="Zustellung und Benachrichtigungen">
      <div className="flex flex-col gap-5">
        <div>
          <h3 className="text-sm font-semibold text-portal-ink">{texte.zustellung.ueberschrift}</h3>
          {zustimmung ? (
            <>
              <p className="text-sm text-portal-soft mt-1">
                {zustimmung.wert === 'erteilt'
                  ? `Zugestimmt am ${datum(zustimmung.zeitpunkt)} (Textfassung ${zustimmung.text_version}).`
                  : `Widerrufen am ${datum(zustimmung.zeitpunkt)}.`}
              </p>
              <details className="mt-2">
                <summary className="text-sm text-portal-brand cursor-pointer">Erteilten Text ansehen</summary>
                <p className="text-sm text-portal-soft mt-2 whitespace-pre-line">{zustimmung.text}</p>
              </details>
            </>
          ) : (
            <p className="text-sm text-portal-soft mt-1">Es liegt noch keine Zustimmung vor.</p>
          )}
          {zustimmung?.wert === 'erteilt' && (
            <div className="mt-3">
              <Button type="button" variant="portal-secondary" size="sm" onClick={() => setDialogOffen(true)}>
                Zustellung über das Portal widerrufen
              </Button>
            </div>
          )}
        </div>

        <fieldset className="flex flex-col gap-3" disabled={aendern.isPending}>
          <legend className="text-sm font-semibold text-portal-ink mb-1">{texte.zusatzkopie.ueberschrift}</legend>
          {texte.zusatzkopie.optionen.map(o => (
            <div key={o.wert} className="flex items-start gap-3">
              <input
                id={`md-kopie-${o.wert}`} type="radio" name="md-zusatzkopie" className="mt-1 h-4 w-4"
                checked={kopieAktuell === o.wert}
                onChange={() => { setMeldung(''); aendern.mutate({ zusatzkopie: o.wert }) }}
                aria-describedby={`md-kopie-${o.wert}-beschr`}
              />
              <div>
                <label htmlFor={`md-kopie-${o.wert}`} className="text-sm font-medium text-portal-ink">
                  {o.bezeichnung} — {o.preis}
                </label>
                <p id={`md-kopie-${o.wert}-beschr`} className="text-sm text-portal-soft">{o.beschreibung}</p>
              </div>
            </div>
          ))}
        </fieldset>

        <fieldset className="flex flex-col gap-3" disabled={aendern.isPending}>
          <legend className="text-sm font-semibold text-portal-ink mb-1">{texte.werbung.ueberschrift}</legend>
          {texte.werbung.optionen.map(o => {
            const zeile = stand[o.art]
            return (
              <div key={o.art} className="flex items-start gap-3">
                <input
                  id={`md-${o.art}`} type="checkbox" className="mt-1 h-4 w-4"
                  checked={zeile?.wert === 'erteilt'}
                  onChange={e => setzeWerbung(o.art, e.target.checked)}
                />
                <label htmlFor={`md-${o.art}`} className="text-sm text-portal-ink">
                  <span className="font-medium">{o.firma}:</span> {o.text}
                  {zeile && (
                    <span className="block text-xs text-portal-soft">
                      {zeile.wert === 'erteilt' ? 'Erteilt' : 'Widerrufen'} am {datum(zeile.zeitpunkt)}
                    </span>
                  )}
                </label>
              </div>
            )
          })}
          <p className="text-sm text-portal-soft">{texte.werbung.hinweis}</p>
        </fieldset>

        <a href="/portal/datenschutz" target="_blank" rel="noreferrer" className="text-sm text-portal-brand underline">
          Datenschutzhinweise zum Portal
        </a>

        <div aria-live="polite">
          {meldung && <p className="text-sm text-portal-credit">{meldung}</p>}
          {fehler && <p className="text-sm text-portal-debit">{fehler}</p>}
        </div>
      </div>

      {dialogOffen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 px-4">
          <div
            role="dialog" aria-modal="true" aria-labelledby="widerruf-titel" aria-describedby="widerruf-text"
            className="bg-white rounded-xl shadow-xl p-6 max-w-md w-full"
          >
            <h3 id="widerruf-titel" className="text-base font-semibold text-portal-brand mb-2">
              Zustellung über das Portal widerrufen?
            </h3>
            <p id="widerruf-text" className="text-sm text-portal-ink mb-5">
              Damit endet Ihr Zugang zum Portal.
            </p>
            <div className="flex justify-end gap-2">
              <Button type="button" variant="portal-secondary" onClick={() => setDialogOffen(false)}>
                Abbrechen
              </Button>
              <Button type="button" variant="portal" disabled={widerrufen.isPending} onClick={() => widerrufen.mutate()}>
                {widerrufen.isPending ? 'Wird widerrufen…' : 'Widerrufen und abmelden'}
              </Button>
            </div>
          </div>
        </div>
      )}
    </Sektion>
  )
}

/** Ein vertretener Eigentümer: Anschrift/Telefon, Bankverbindung und SEPA-Mandat. */
function EigentuemerBereich({ vertretener, mehrere }: { vertretener: PortalVertretener; mehrere: boolean }) {
  const [sepaAngefordert, setSepaAngefordert] = useState(false)
  const [dialogOffen, setDialogOffen] = useState(false)

  const { data, isLoading, isError } = useQuery({
    queryKey: ['portal', 'eigentuemer', vertretener.id],
    queryFn: () => eigentuemerDaten(vertretener.id),
  })
  const sepa = useQuery({
    queryKey: ['portal', 'sepa-mandat', vertretener.id],
    queryFn: () => sepaMandatStatus(vertretener.id),
    enabled: sepaAngefordert,
  })

  const kopf = `Eigentümer: ${vertretener.name}${vertretener.personennummer ? ` (${vertretener.personennummer})` : ''}`

  if (isLoading) return <Sektion titel={kopf}><p className="text-sm text-portal-soft">Wird geladen…</p></Sektion>
  if (isError || !data) {
    return (
      <Sektion titel={kopf}>
        <p className="text-sm text-portal-debit">Die Daten dieses Eigentümers konnten nicht geladen werden.</p>
      </Sektion>
    )
  }
  const eigentuemer: PortalEigentuemerDaten = data

  return (
    <div className="flex flex-col gap-5" data-testid={`eigentuemer-${vertretener.id}`}>
      <h2 className="text-lg font-bold text-portal-ink mt-2">{kopf}</h2>
      <KontaktSektion
        key={`kontakt-${eigentuemer.id}`}
        daten={eigentuemer}
        titel="Adresse und Telefon des Eigentümers"
        speichern={(werte) => eigentuemerKontaktSpeichern(eigentuemer.id, werte)}
        cacheKey={['portal', 'eigentuemer', eigentuemer.id]}
      />
      <BankverbindungSektion
        key={`bank-${eigentuemer.id}`}
        daten={eigentuemer}
        eigentuemerId={eigentuemer.id}
        titel="Bankverbindung des Eigentümers"
      />
      <Sektion titel="SEPA-Lastschriftmandat des Eigentümers">
        <p className="text-sm text-portal-soft mb-3">
          {HINWEIS_PRUEFUNG}
          {mehrere && ' Eine neue SEPA-Anfrage für einen anderen Eigentümer verwirft eine noch offene Anfrage.'}
        </p>
        <Button
          type="button" variant="portal-secondary" size="sm"
          onClick={() => { setSepaAngefordert(true); setDialogOffen(true) }}
        >
          {eigentuemer.hat_aktives_mandat ? 'SEPA-Lastschriftmandat ändern' : 'SEPA-Lastschriftmandat'}
        </Button>
        {sepa.isError && dialogOffen && (
          <p className="text-sm text-portal-debit mt-2">Der SEPA-Status konnte nicht geladen werden.</p>
        )}
      </Sektion>
      {dialogOffen && sepa.data && (
        <SepaMandatDialog
          status={sepa.data}
          eigentuemerId={eigentuemer.id}
          onClose={() => setDialogOffen(false)}
        />
      )}
    </div>
  )
}

export function MeineDaten() {
  const { vertretene, auswahl, istBevollmaechtigter: ausKontext } = usePortalKontext()
  const { data, isLoading, isError } = useQuery({
    queryKey: ['portal', 'meine-daten'],
    queryFn: meineDaten,
  })

  if (isLoading) return <p className="text-sm text-portal-soft">Wird geladen…</p>
  if (isError || !data) {
    return <p className="text-sm text-portal-debit">Die Daten konnten nicht geladen werden.</p>
  }

  const istBevollmaechtigter = data.rolle === 'bevollmaechtigter' || ausKontext
  // Rolle und Vertretene stehen auch in meine-daten; der Kontext ist die Quelle der Auswahl.
  const alleVertretene = vertretene.length ? vertretene : data.vertretene ?? []
  const sichtbar = auswahl ? alleVertretene.filter(v => v.id === auswahl) : alleVertretene

  return (
    <div className="flex flex-col gap-5">
      <section className="bg-white rounded-xl border border-portal-line shadow-sm px-5 py-4">
        <h2 className="text-base font-semibold text-portal-brand mb-3">
          {istBevollmaechtigter ? 'Meine Stammdaten (Zustellungsbevollmächtigter)' : 'Stammdaten'}
        </h2>
        <dl className="divide-y divide-gray-100">
          <div className="flex justify-between gap-4 py-2">
            <dt className="text-sm text-portal-soft">Name</dt>
            <dd className="text-sm font-medium text-portal-ink">{data.name}</dd>
          </div>
          {data.personennummer && (
            <div className="flex justify-between gap-4 py-2">
              <dt className="text-sm text-portal-soft">Kundennummer</dt>
              <dd className="text-sm font-medium text-portal-ink">{data.personennummer}</dd>
            </div>
          )}
        </dl>
        <p className="text-xs text-portal-soft mt-3">
          Name und Kundennummer werden von der Hausverwaltung gepflegt. Wenden Sie sich
          bei einer Namensänderung bitte direkt an uns.
        </p>
      </section>

      <KontaktSektion daten={data} />
      <EmailSektion daten={data} />
      {!istBevollmaechtigter && <BankverbindungSektion daten={data} />}
      <ZustellungSektion />

      {istBevollmaechtigter && sichtbar.map(v => (
        <EigentuemerBereich key={v.id} vertretener={v} mehrere={alleVertretene.length > 1} />
      ))}
    </div>
  )
}
