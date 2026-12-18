import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, within, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { MietAutobuchungKarte } from './MietAutobuchungKarte'
import { mietAutobuchungApi } from '../../api/mietAutobuchung'
import { apiFehlerMit, autoStatus, quote, voraussetzungen } from '../buchhaltung/mietAutobuchung.testdaten'

vi.mock('../../api/mietAutobuchung', () => ({
  mietAutobuchungApi: { status: vi.fn(), setzeModus: vi.fn(), lauf: vi.fn() },
}))
vi.mock('../../api/buchhaltung', () => ({ buchhaltungApi: {} }))

const api = vi.mocked(mietAutobuchungApi)

function rendere() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}><MemoryRouter><MietAutobuchungKarte objektId="o1" /></MemoryRouter></QueryClientProvider>)
}

const zustand = async () => (await screen.findByTestId('autobuchung-banner')).getAttribute('data-zustand')

beforeEach(() => {
  vi.clearAllMocks()
  api.status.mockResolvedValue(autoStatus())
})

describe('Karte „Auto-Buchung Mieter“: Statusbanner', () => {
  it('globaler Schalter aus: deutlicher Hinweis „auf dieser Instanz deaktiviert“, Lauf jetzt und Probelauf gesperrt', async () => {
    api.status.mockResolvedValue(autoStatus({ global_aktiv: false, modus: 'aus' }))
    rendere()
    const banner = await screen.findByTestId('autobuchung-banner')
    expect(banner).toHaveAttribute('data-zustand', 'global_aus')
    expect(banner).toHaveAttribute('role', 'alert')
    expect(banner).toHaveTextContent('Auf dieser Instanz deaktiviert')
    expect(banner).toHaveTextContent('MIET_AUTOBUCHUNG_AKTIV')
    expect(screen.getByTestId('autobuchung-lauf-jetzt')).toBeDisabled()
    expect(screen.getByTestId('autobuchung-wechsel-probelauf')).toBeDisabled()
    expect(screen.getByTestId('autobuchung-wechsel-gruende')).toHaveTextContent(/deaktiviert/)
  })

  it('Modus aus, Probelauf und scharf mit je eigenem Zustand und Modus-Anzeige', async () => {
    api.status.mockResolvedValue(autoStatus({ modus: 'aus', seit: null }))
    const a = rendere()
    expect(await zustand()).toBe('modus_aus')
    expect(screen.getByTestId('autobuchung-modus')).toHaveTextContent('Aus')
    expect(screen.getByTestId('autobuchung-seit')).toHaveTextContent('—')
    a.unmount()
    api.status.mockResolvedValue(autoStatus({ modus: 'probelauf' }))
    const b = rendere()
    expect(await zustand()).toBe('probelauf')
    expect(screen.getByTestId('autobuchung-banner')).toHaveTextContent('Es wird nichts gebucht')
    b.unmount()
    api.status.mockResolvedValue(autoStatus({ modus: 'scharf' }))
    rendere()
    expect(await zustand()).toBe('scharf')
    expect(screen.getByTestId('autobuchung-modus')).toHaveTextContent('Scharf')
  })

  it('Steuer-Schalter: Status je Zustand sichtbar', async () => {
    const a = rendere()
    expect(await screen.findByTestId('autobuchung-steuer-schalter')).toHaveAttribute('data-aktiv', 'nein')
    expect(screen.getByTestId('autobuchung-steuer-schalter')).toHaveTextContent(/nie automatisch gebucht/)
    a.unmount()
    api.status.mockResolvedValue(autoStatus({ ust_aktiv: true }))
    rendere()
    await waitFor(() => expect(screen.getByTestId('autobuchung-steuer-schalter')).toHaveAttribute('data-aktiv', 'ja'))
  })

  it('zeigt Prüflisten-Link mit Objekt, Zähler, Quote, letzten Lauf und Einstellungsprotokoll', async () => {
    api.status.mockResolvedValue(autoStatus({
      ungeprueft: 4,
      letzter_lauf: { id: 'l1', gestartet_am: '2027-03-02T07:00:00Z', ausloeser: 'import', modus: 'probelauf', anzahl_geprueft: 6, anzahl_wuerde_buchen: 4, anzahl_abgelehnt: 2, anzahl_fehler: 0, abgebrochen: false },
      protokoll: [{ modus_alt: 'aus', modus_neu: 'probelauf', geaendert_am: '2027-01-02T08:00:00Z', geaendert_von: 'admin', begruendung: 'Start Probelauf' }],
    }))
    rendere()
    expect(await screen.findByTestId('autobuchung-link-pruefliste')).toHaveAttribute('href', '/buchhaltung/auto-buchung-mieter?objekt=o1')
    expect(screen.getByTestId('autobuchung-ungeprueft')).toHaveTextContent('4')
    expect(screen.getByTestId('autobuchung-quote-prozent')).toHaveTextContent('100,0 %')
    expect(screen.getByTestId('autobuchung-quote-verglichen')).toHaveTextContent('12 (gleich: 12, Abweichungen: 0)')
    expect(screen.getByTestId('autobuchung-letzter-lauf')).toHaveTextContent(/6 geprüft, 4 würden gebucht, 2 abgelehnt, 0 Fehler/)
    const zeile = screen.getByTestId('autobuchung-protokoll-zeile')
    expect(zeile).toHaveTextContent('admin')
    expect(zeile).toHaveTextContent('Aus → Probelauf')
    expect(zeile).toHaveTextContent('Start Probelauf')
  })

  it('ohne Protokolleinträge ein Hinweis; Ladefehler lesbar', async () => {
    const a = rendere()
    expect(await screen.findByTestId('autobuchung-protokoll-leer')).toBeInTheDocument()
    a.unmount()
    api.status.mockRejectedValue(apiFehlerMit(404, { error: 'Objekt nicht gefunden.' }))
    rendere()
    expect(await screen.findByText('Objekt nicht gefunden.')).toBeInTheDocument()
  })
})

describe('Karte: Moduswechsel', () => {
  it('Probelauf -> aus: direkt, ohne Bestätigung und ohne Dialog', async () => {
    const user = userEvent.setup()
    api.setzeModus.mockResolvedValue(autoStatus({ modus: 'aus' }))
    rendere()
    await user.click(await screen.findByTestId('autobuchung-wechsel-aus'))
    await waitFor(() => expect(api.setzeModus).toHaveBeenCalledWith('o1', { modus: 'aus' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(await screen.findByTestId('autobuchung-karte-meldung')).toHaveTextContent('Modus geändert: Aus.')
  })

  it('scharf -> Probelauf: direkt, ohne Bestätigung', async () => {
    const user = userEvent.setup()
    api.status.mockResolvedValue(autoStatus({ modus: 'scharf' }))
    api.setzeModus.mockResolvedValue(autoStatus({ modus: 'probelauf' }))
    rendere()
    await user.click(await screen.findByTestId('autobuchung-wechsel-probelauf'))
    await waitFor(() => expect(api.setzeModus).toHaveBeenCalledWith('o1', { modus: 'probelauf' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('aus -> Probelauf: Dialog mit Pflicht-Bestätigung und Pflicht-Begründung (Backend verlangt beides)', async () => {
    const user = userEvent.setup()
    api.status.mockResolvedValue(autoStatus({ modus: 'aus', seit: null }))
    api.setzeModus.mockResolvedValue(autoStatus({ modus: 'probelauf' }))
    rendere()
    await user.click(await screen.findByTestId('autobuchung-wechsel-probelauf'))
    const dialog = await screen.findByRole('dialog', { name: 'Probelauf einschalten' })
    const ok = within(dialog).getByTestId('autobuchung-einschalten-ok')
    expect(ok).toBeDisabled()
    await user.click(within(dialog).getByRole('checkbox'))
    expect(ok).toBeDisabled()                                  // Begründung fehlt noch
    await user.type(within(dialog).getByLabelText('Begründung (Pflicht)'), 'Probelauf starten')
    expect(ok).toBeEnabled()
    await user.click(ok)
    await waitFor(() => expect(api.setzeModus).toHaveBeenCalledWith('o1', { modus: 'probelauf', bestaetigung: true, begruendung: 'Probelauf starten' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })

  it('aus -> scharf ist gesperrt (nur aus dem Probelauf) mit Erklärung', async () => {
    api.status.mockResolvedValue(autoStatus({ modus: 'aus' }))
    rendere()
    const knopf = await screen.findByTestId('autobuchung-wechsel-scharf')
    expect(knopf).toBeDisabled()
    expect(knopf).toHaveAttribute('title', expect.stringMatching(/nur aus dem Probelauf/))
  })

  it('Fehler beim Wechsel (409 Schalter aus) wird erklärt', async () => {
    const user = userEvent.setup()
    api.setzeModus.mockRejectedValue(apiFehlerMit(409, { error: 'Die Auto-Buchung Mieter ist auf diesem System nicht freigeschaltet.' }))
    rendere()
    await user.click(await screen.findByTestId('autobuchung-wechsel-aus'))
    expect(await screen.findByText(/Nicht möglich: Die Auto-Buchung Mieter ist auf diesem System nicht freigeschaltet/)).toBeInTheDocument()
  })
})

describe('Karte: Scharfschaltung (Dialog)', () => {
  async function oeffne(status = autoStatus()) {
    const user = userEvent.setup()
    api.status.mockResolvedValue(status)
    rendere()
    await user.click(await screen.findByTestId('autobuchung-wechsel-scharf'))
    return { user, dialog: await screen.findByRole('dialog', { name: 'Auto-Buchung scharf schalten' }) }
  }

  it('Checkliste zeigt jede Voraussetzung als erfüllt/nicht erfüllt, dazu die Probelauf-Quote', async () => {
    const v = voraussetzungen(true, { probelauf_dauer: false })
    const { dialog } = await oeffne(autoStatus({ scharf_voraussetzungen: v, probelauf_quote: quote({ gleich: 11, abweichungen: 1, bewertet: 12, quote_prozent: '91.7', abweichungen_text: 'Umsatz 12.03.: manuell auf anderes Konto' }) }))
    const liste = within(dialog).getByTestId('autobuchung-checkliste')
    expect(within(liste).getAllByRole('listitem')).toHaveLength(7)
    expect(within(liste).getByTestId('autobuchung-voraussetzung-probelauf_dauer')).toHaveAttribute('data-ok', 'nein')
    expect(within(liste).getByTestId('autobuchung-voraussetzung-probelauf_dauer')).toHaveTextContent('Nicht erfüllt')
    expect(within(liste).getByTestId('autobuchung-voraussetzung-global_aktiv')).toHaveAttribute('data-ok', 'ja')
    expect(within(dialog).getByTestId('autobuchung-quote-prozent')).toHaveTextContent('91,7 %')
    expect(within(dialog).getByTestId('autobuchung-quote-abweichungen')).toHaveTextContent('manuell auf anderes Konto')
  })

  it('fehlende Voraussetzung: Knopf gesperrt mit Erklärung, auch bei Bestätigung und Begründung', async () => {
    const { user, dialog } = await oeffne(autoStatus({ scharf_voraussetzungen: voraussetzungen(true, { probelauf_quote: false }) }))
    await user.click(within(dialog).getByTestId('autobuchung-scharf-bestaetigung'))
    await user.type(within(dialog).getByLabelText('Begründung (Pflicht)'), 'bitte')
    expect(within(dialog).getByTestId('autobuchung-scharf-ok')).toBeDisabled()
    expect(within(dialog).getByTestId('autobuchung-scharf-sperrgrund')).toHaveTextContent(/Eine Voraussetzung ist noch nicht erfüllt/)
  })

  it('Nicht-Superuser: Knopf gesperrt, Erklärung nennt die Superuser-Regel', async () => {
    const { dialog } = await oeffne(autoStatus({ scharf_voraussetzungen: voraussetzungen(true, { superuser: false }) }))
    expect(within(dialog).getByTestId('autobuchung-scharf-ok')).toBeDisabled()
    expect(within(dialog).getByTestId('autobuchung-scharf-sperrgrund')).toHaveTextContent('nur Superusern vorbehalten')
  })

  it('alles erfüllt: Bestätigungstext zu Wirkung/Rückgängig, Begründung Pflicht, dann Schalten', async () => {
    api.setzeModus.mockResolvedValue(autoStatus({ modus: 'scharf' }))
    const { user, dialog } = await oeffne()
    const ok = within(dialog).getByTestId('autobuchung-scharf-ok')
    expect(dialog).toHaveTextContent('bucht die Automatik eindeutige Mieterzahlungen dieses Objekts selbstständig')
    expect(dialog).toHaveTextContent('„Rückgängig“')
    expect(dialog).toHaveTextContent('nie wieder automatisch gebucht')
    expect(ok).toBeDisabled()
    await user.click(within(dialog).getByTestId('autobuchung-scharf-bestaetigung'))
    expect(ok).toBeDisabled()
    await user.type(within(dialog).getByLabelText('Begründung (Pflicht)'), 'Probelauf 100 %')
    expect(ok).toBeEnabled()
    await user.click(ok)
    await waitFor(() => expect(api.setzeModus).toHaveBeenCalledWith('o1', { modus: 'scharf', bestaetigung: true, begruendung: 'Probelauf 100 %' }))
    expect(await screen.findByTestId('autobuchung-karte-meldung')).toHaveTextContent(/scharf geschaltet/)
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('403 vom Backend (kein Superuser) wird sauber gemeldet und der Dialog bleibt offen', async () => {
    api.setzeModus.mockRejectedValue(apiFehlerMit(403, { error: 'Die Scharfschaltung der Auto-Buchung ist nur Superusern vorbehalten.' }))
    const { user, dialog } = await oeffne()
    await user.click(within(dialog).getByTestId('autobuchung-scharf-bestaetigung'))
    await user.type(within(dialog).getByLabelText('Begründung (Pflicht)'), 'x')
    await user.click(within(dialog).getByTestId('autobuchung-scharf-ok'))
    expect(await within(dialog).findByText(/Keine Berechtigung: Die Scharfschaltung der Auto-Buchung ist nur Superusern vorbehalten/)).toBeInTheDocument()
    expect(screen.getByRole('dialog')).toBeInTheDocument()
  })

  it('400 mit allen offenen Gründen bleibt im Dialog lesbar', async () => {
    api.setzeModus.mockRejectedValue(apiFehlerMit(400, { error: 'Scharfschaltung nicht möglich: Der Probelauf läuft erst seit 3 Tag(en) | Quote 91,7 %' }))
    const { user, dialog } = await oeffne()
    await user.click(within(dialog).getByTestId('autobuchung-scharf-bestaetigung'))
    await user.type(within(dialog).getByLabelText('Begründung (Pflicht)'), 'x')
    await user.click(within(dialog).getByTestId('autobuchung-scharf-ok'))
    expect(await within(dialog).findByText(/Scharfschaltung nicht möglich: Der Probelauf läuft erst seit 3 Tag\(en\) \| Quote 91,7 %/)).toBeInTheDocument()
  })
})

describe('Karte: Lauf jetzt', () => {
  it('ruft den Lauf auf und zeigt die Zusammenfassung', async () => {
    const user = userEvent.setup()
    api.lauf.mockResolvedValue({ aktiv: true, objekte: [{ objekt_id: 'o1', status: 'gelaufen', kandidaten: 3, geprueft: 3, wuerde_buchen: 2, gebucht: 0, abgelehnt: 1, fehler: 0, lauf_id: 'l9' }] })
    rendere()
    await user.click(await screen.findByTestId('autobuchung-lauf-jetzt'))
    await waitFor(() => expect(api.lauf).toHaveBeenCalledWith('o1'))
    expect(await screen.findByTestId('autobuchung-karte-meldung')).toHaveTextContent('Lauf beendet: 3 von 3 Umsätzen geprüft – 2 würden gebucht')
  })

  it('bei Modus aus gesperrt; 409 vom Backend wird erklärt', async () => {
    api.status.mockResolvedValue(autoStatus({ modus: 'aus' }))
    const a = rendere()
    const knopf = await screen.findByTestId('autobuchung-lauf-jetzt')
    expect(knopf).toBeDisabled()
    expect(knopf).toHaveAttribute('title', expect.stringMatching(/ausgeschaltet/))
    a.unmount()
    const user = userEvent.setup()
    api.status.mockResolvedValue(autoStatus())
    api.lauf.mockRejectedValue(apiFehlerMit(409, { error: 'Die Auto-Buchung ist für dieses Objekt ausgeschaltet (Modus „aus“).' }))
    rendere()
    await user.click(await screen.findByTestId('autobuchung-lauf-jetzt'))
    expect(await screen.findByText(/Nicht möglich: Die Auto-Buchung ist für dieses Objekt ausgeschaltet/)).toBeInTheDocument()
  })
})
