/**
 * Datenschutzhinweise zum Eigentümer-Portal (Art. 13 DSGVO), ohne Anmeldung lesbar.
 *
 * ENTWURF bleibt true, bis der Text fachlich geprüft und freigegeben ist.
 * Der Text beschreibt, was das Portal tatsächlich speichert: Ändern sich
 * gespeicherte Daten oder Empfänger, muss er mitgezogen werden.
 */
const ENTWURF = true

const ABSCHNITTE: { titel: string; absaetze?: string[]; punkte?: string[] }[] = [
  {
    titel: '1. Verantwortlich',
    absaetze: [
      'Demme Immobilien Verwaltung GmbH, Coventrystraße 32, 65934 Frankfurt am Main, '
      + 'Telefon 069 96752090, E-Mail info@demme-immobilien.de',
    ],
  },
  {
    titel: '2. Welche Daten wir im Portal verarbeiten',
    punkte: [
      'Stammdaten: Name, Anschrift, E-Mail-Adresse und Telefonnummer',
      'Daten zu Ihrem Eigentum: Einheiten, Konto- und Zahlungsdaten, Bankverbindung und SEPA-Mandat',
      'Dokumente und Schreiben der Verwaltung sowie Ihre Anliegen und Nachrichten',
      'Ihre Zustimmungen und Widerrufe mit Text, Zeitpunkt, IP-Adresse und Browserkennung',
      'Nutzung: Anmeldungen sowie Zeitpunkt, IP-Adresse und Browserkennung, wenn Sie ein Dokument öffnen',
    ],
  },
  {
    titel: '3. Wofür und auf welcher Grundlage',
    punkte: [
      'Verwaltung Ihres Eigentums und Betrieb des Portals: Vertrag und gesetzliche Pflichten der Verwaltung (Art. 6 Abs. 1 Buchst. b und c DSGVO)',
      'Zustellung Ihrer Schreiben über das Portal: Ihre Zustimmung (Art. 6 Abs. 1 Buchst. a DSGVO)',
      'Nachweis von Bereitstellung und Abruf, Sicherheit des Portals: berechtigtes Interesse an einer nachvollziehbaren Zustellung und an der Abwehr von Missbrauch (Art. 6 Abs. 1 Buchst. f DSGVO)',
      'Informationen und Angebote per E-Mail: Ihre freiwillige Einwilligung (Art. 6 Abs. 1 Buchst. a DSGVO)',
    ],
  },
  {
    titel: '4. Wer Ihre Daten erhält',
    punkte: [
      'Mitarbeiter der Verwaltung, die sie für ihre Aufgaben brauchen',
      'Dienstleister für den Versand von E-Mails (Microsoft) und Briefen (Deutsche Post) sowie für den technischen Betrieb',
      'Ihr Zustellungsbevollmächtigter, wenn Sie einen benannt haben',
      'Maurer Immobilien Service, nur wenn Sie eingewilligt haben: Name, Anrede, Anschrift und E-Mail-Adresse sowie Zeitpunkt und Textfassung Ihrer Einwilligung, für Verkaufsangebote per E-Mail. Für diese Angebote ist Maurer Immobilien Service selbst verantwortlich. Einen Widerruf geben wir dorthin weiter.',
    ],
  },
  {
    titel: '5. Wie lange wir Daten speichern',
    absaetze: [
      'Wir speichern Ihre Daten, solange wir Ihr Eigentum verwalten, und danach so lange, wie gesetzliche '
      + 'Aufbewahrungspflichten bestehen oder wir die Daten als Nachweis brauchen.',
    ],
  },
  {
    titel: '6. Anmeldung und Cookies',
    absaetze: [
      'Sie melden sich mit einem Link an, den wir Ihnen per E-Mail schicken. Damit Sie angemeldet bleiben, '
      + 'speichert das Portal einen technischen Schlüssel in Ihrem Browser. Beim Abmelden wird er gelöscht. '
      + 'Das Portal verwendet keine Werbe- oder Analyse-Cookies.',
    ],
  },
  {
    titel: '7. Zustimmungen widerrufen',
    absaetze: [
      'Sie können jede Zustimmung jederzeit für die Zukunft widerrufen, im Portal unter „Meine Daten“ oder '
      + 'bei der Verwaltung. Widerrufen Sie die Zustellung über das Portal, können Sie das Portal nicht mehr '
      + 'nutzen und erhalten Ihre Schreiben wieder per E-Mail oder Post.',
    ],
  },
  {
    titel: '8. Ihre Rechte',
    absaetze: [
      'Sie haben das Recht auf Auskunft, Berichtigung, Löschung, Einschränkung der Verarbeitung und '
      + 'Datenübertragbarkeit. Einer Verarbeitung aufgrund berechtigter Interessen können Sie widersprechen. '
      + 'Schreiben Sie uns dazu an info@demme-immobilien.de.',
      'Sie können sich außerdem bei einer Datenschutz-Aufsichtsbehörde beschweren, zum Beispiel beim '
      + 'Hessischen Beauftragten für Datenschutz und Informationsfreiheit in Wiesbaden.',
    ],
  },
]

export function PortalDatenschutz() {
  return (
    <div className="min-h-screen bg-portal-paper text-portal-ink">
      <main className="max-w-[760px] mx-auto px-5 py-8 pb-[60px]">
        <h1 className="text-xl font-bold text-portal-brand">Datenschutzhinweise zum Eigentümer-Portal</h1>
        {ENTWURF && (
          <p role="note" className="mt-3 text-sm font-medium text-portal-debit border border-portal-line bg-white rounded-lg px-4 py-2">
            Entwurf, noch nicht geprüft und freigegeben
          </p>
        )}
        <div className="flex flex-col gap-5 mt-5">
          {ABSCHNITTE.map(a => (
            <section key={a.titel} className="bg-white rounded-xl border border-portal-line shadow-sm px-5 py-4">
              <h2 className="text-base font-semibold text-portal-brand mb-2">{a.titel}</h2>
              {a.absaetze?.map(t => <p key={t} className="text-sm mb-2 last:mb-0">{t}</p>)}
              {a.punkte && (
                <ul className="list-disc pl-5 text-sm flex flex-col gap-1.5">
                  {a.punkte.map(t => <li key={t}>{t}</li>)}
                </ul>
              )}
            </section>
          ))}
        </div>
      </main>
    </div>
  )
}
