import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { PortalWillkommen } from './PortalWillkommen'
import { PortalAnmelden } from './PortalAnmelden'
import { MeineDaten } from './MeineDaten'
import {
  einwilligungLaden, einwilligungSpeichern, tokenEinloesen, meineDaten,
  zustellungWiderrufen, abmelden,
} from '../../api/portal'
import type { EinwilligungDaten } from '../../api/portal'

vi.mock('../../api/portal', async () => {
  const echt = await vi.importActual<typeof import('../../api/portal')>('../../api/portal')
  return {
    ...echt,
    einwilligungLaden: vi.fn(), einwilligungSpeichern: vi.fn(), tokenEinloesen: vi.fn(),
    meineDaten: vi.fn(), zustellungWiderrufen: vi.fn(), zustellungAendern: vi.fn(),
    abmelden: vi.fn(),
  }
})

const TEXTE: EinwilligungDaten['texte'] = {
  version: 'v1',
  zustellung: {
    art: 'portal_zustellung', ueberschrift: 'Zustellung über das Portal', pflicht: true,
    haken: 'Ich stimme der Zustellung über das Portal zu', erlaeuterung: 'Erläuterung vom Backend',
    hinweis_ohne_zustimmung: 'Ohne Zustimmung geht es nicht.', text_sha256: 'x',
  },
  zusatzkopie: {
    art: 'zusatzkopie', ueberschrift: 'Zusätzliche Kopie', hinweis: 'Jederzeit änderbar', vorgabe: 'keine',
    optionen: [
      { wert: 'keine', bezeichnung: 'Nur im Portal', preis: 'kostenlos', beschreibung: 'b1', text_sha256: 'a' },
      { wert: 'email', bezeichnung: 'Per E-Mail', preis: 'kostenlos', beschreibung: 'b2', text_sha256: 'b' },
      { wert: 'post', bezeichnung: 'Per Post', preis: 'kostenpflichtig', beschreibung: 'b3', text_sha256: 'c' },
    ],
  },
  werbung: {
    ueberschrift: 'Informationen und Angebote', hinweis: 'Jederzeit widerrufbar',
    optionen: [
      { art: 'werbung_demme', firma: 'Demme', text: 'Infos per E-Mail', text_sha256: 'd' },
      { art: 'werbung_maurer', firma: 'Maurer', text: 'Angebote per Mail', text_sha256: 'e' },
    ],
  },
}

function daten(stand: Partial<EinwilligungDaten['stand']> = {}): EinwilligungDaten {
  return {
    texte: TEXTE, name: 'Muster', anrede: 'Herr', text_version: 'v1', erforderlich: true,
    stand: { portal_zustellung: null, zusatzkopie: null, werbung_demme: null, werbung_maurer: null, ...stand },
  }
}

function rendere(pfad: string, element: React.ReactNode, route = pfad) {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[pfad]}>
        <Routes>
          <Route path={route} element={element} />
          <Route path="/portal/einheiten" element={<div>Einheiten-Seite</div>} />
          <Route path="/portal/willkommen" element={<div>Willkommen-Ziel</div>} />
          <Route path="/portal/login" element={<div>Login-Seite</div>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.setItem('portal_token', 'abc')
})

describe('PortalWillkommen', () => {
  it('zeigt Backend-Texte, Werbe-Haken sind nicht vorausgewählt', async () => {
    vi.mocked(einwilligungLaden).mockResolvedValue(daten())
    rendere('/portal/willkommen', <PortalWillkommen />)
    expect(await screen.findByText(/Willkommen im Eigentümer-Portal, Herr Muster/)).toBeInTheDocument()
    expect(screen.getByLabelText(/Ich stimme der Zustellung/)).not.toBeChecked()
    expect(screen.getByLabelText(/Infos per E-Mail/)).not.toBeChecked()
    expect(screen.getByLabelText(/Angebote per Mail/)).not.toBeChecked()
    expect(screen.getByLabelText(/Nur im Portal/)).toBeChecked()
  })

  it('zeigt den Kopie-Hinweis und verlinkt die Datenschutzhinweise', async () => {
    vi.mocked(einwilligungLaden).mockResolvedValue(daten())
    rendere('/portal/willkommen', <PortalWillkommen />)
    expect(await screen.findByText('Jederzeit änderbar')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Datenschutzhinweisen zum Portal' })).toHaveAttribute('href', '/portal/datenschutz')
  })

  it('zeigt ohne Pflicht-Haken den Fehler und speichert nichts', async () => {
    vi.mocked(einwilligungLaden).mockResolvedValue(daten())
    rendere('/portal/willkommen', <PortalWillkommen />)
    await userEvent.click(await screen.findByRole('button', { name: 'Speichern und Portal öffnen' }))
    expect(screen.getByRole('alert')).toHaveTextContent('Ohne Zustimmung geht es nicht.')
    expect(screen.getByLabelText(/Ich stimme der Zustellung/)).toHaveAttribute('aria-invalid', 'true')
    expect(einwilligungSpeichern).not.toHaveBeenCalled()
  })

  it('sendet die Auswahl und öffnet das Portal', async () => {
    vi.mocked(einwilligungLaden).mockResolvedValue(daten())
    vi.mocked(einwilligungSpeichern).mockResolvedValue({ text_version: 'v1', stand: daten().stand, erforderlich: false })
    rendere('/portal/willkommen', <PortalWillkommen />)
    await userEvent.click(await screen.findByLabelText(/Ich stimme der Zustellung/))
    await userEvent.click(screen.getByLabelText(/Per E-Mail/))
    await userEvent.click(screen.getByLabelText(/Angebote per Mail/))
    await userEvent.click(screen.getByRole('button', { name: 'Speichern und Portal öffnen' }))
    await waitFor(() => expect(einwilligungSpeichern).toHaveBeenCalled())
    expect(vi.mocked(einwilligungSpeichern).mock.calls[0][0]).toEqual({
      zustellung: true, zusatzkopie: 'email', werbung_demme: false, werbung_maurer: true,
    })
    expect(await screen.findByText('Einheiten-Seite')).toBeInTheDocument()
  })

  it('Abmelden speichert nichts und führt zum Login', async () => {
    vi.mocked(einwilligungLaden).mockResolvedValue(daten())
    vi.mocked(abmelden).mockResolvedValue()
    rendere('/portal/willkommen', <PortalWillkommen />)
    await userEvent.click(await screen.findByRole('button', { name: 'Abmelden' }))
    expect(await screen.findByText('Login-Seite')).toBeInTheDocument()
    expect(einwilligungSpeichern).not.toHaveBeenCalled()
  })
})

describe('PortalAnmelden Weiche', () => {
  const ergebnis = { token: 't', gueltig_bis: '', gueltig_stunden: 1, erstanmeldung: true, name: 'M' }

  it('leitet bei einwilligung_erforderlich zur Willkommen-Seite', async () => {
    vi.mocked(tokenEinloesen).mockResolvedValue({ ...ergebnis, einwilligung_erforderlich: true })
    rendere('/portal/anmelden/xyz', <PortalAnmelden />, '/portal/anmelden/:token')
    expect(await screen.findByText('Willkommen-Ziel')).toBeInTheDocument()
  })

  it('leitet sonst zu den Einheiten', async () => {
    vi.mocked(tokenEinloesen).mockResolvedValue({ ...ergebnis, einwilligung_erforderlich: false })
    rendere('/portal/anmelden/xyz', <PortalAnmelden />, '/portal/anmelden/:token')
    expect(await screen.findByText('Einheiten-Seite')).toBeInTheDocument()
  })
})

describe('MeineDaten Widerruf', () => {
  const stammdaten = {
    person_id: '1', personennummer: '1', name: 'Muster', anrede: 'Herr', strasse: '', hausnummer: '',
    plz: '', ort: '', telefon: '', email: 'a@b.de', email_pending: '', iban: '', bic: '',
    hat_aktives_mandat: false, mandatsreferenz: null,
  }

  it('fragt vor dem Widerruf nach und meldet danach ab', async () => {
    vi.mocked(meineDaten).mockResolvedValue(stammdaten)
    vi.mocked(einwilligungLaden).mockResolvedValue(daten({
      portal_zustellung: { wert: 'erteilt', zeitpunkt: '2026-12-21T10:00:00Z', text_version: 'v1', quelle: 'portal', text: 'Erteilter Text' },
    }))
    vi.mocked(zustellungWiderrufen).mockResolvedValue({ detail: 'ok' })
    rendere('/portal/daten', <MeineDaten />)

    await userEvent.click(await screen.findByRole('button', { name: 'Zustellung über das Portal widerrufen' }))
    const dialog = screen.getByRole('dialog')
    expect(dialog).toHaveTextContent('Damit endet Ihr Zugang zum Portal.')
    expect(zustellungWiderrufen).not.toHaveBeenCalled()

    await userEvent.click(screen.getByRole('button', { name: 'Widerrufen und abmelden' }))
    await waitFor(() => expect(zustellungWiderrufen).toHaveBeenCalled())
    expect(await screen.findByText('Login-Seite')).toBeInTheDocument()
    expect(localStorage.getItem('portal_token')).toBeNull()
  })
})
