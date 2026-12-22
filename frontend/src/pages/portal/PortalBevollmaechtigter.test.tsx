import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { PortalLayout } from './PortalLayout'
import { MeineEinheiten } from './MeineEinheiten'
import { MeineDaten } from './MeineDaten'
import { VorgaengeReiter } from './VorgaengeReiter'
import { baueKontextWert, PortalKontextContext } from './PortalKontextContext'
import {
  bankverbindungSpeichern, eigentuemerDaten, einwilligungLaden, ibanPruefen, meineDaten, meineEinheiten,
  meineFaelligkeiten, meineVorgaenge, meinSaldo, portalKontext, sepaMandatStatus, vorgangAnlegen, vorgangTypen,
} from '../../api/portal'
import type { PortalKontext, SepaMandatStatus } from '../../api/portal'

vi.mock('../../api/portal', async () => {
  const echt = await vi.importActual<typeof import('../../api/portal')>('../../api/portal')
  return {
    ...echt,
    portalKontext: vi.fn(), meineEinheiten: vi.fn(), meinSaldo: vi.fn(), meineFaelligkeiten: vi.fn(),
    meineVorgaenge: vi.fn(), vorgangTypen: vi.fn(), vorgangAnlegen: vi.fn(), sepaMandatStatus: vi.fn(),
    meineDaten: vi.fn(), eigentuemerDaten: vi.fn(), bankverbindungSpeichern: vi.fn(),
    einwilligungLaden: vi.fn(), ibanPruefen: vi.fn(),
  }
})

const KONTEXT: PortalKontext = {
  rolle: 'bevollmaechtigter', name: 'Bernd Bevoll',
  vertretene: [
    { id: 'e1', name: 'Anna Alt', personennummer: '10001' },
    { id: 'e2', name: 'Bruno Baum', personennummer: '10002' },
  ],
}

const SEPA: SepaMandatStatus = {
  kann_erteilen: true, hinderungsgrund: null, empfaenger_email_maskiert: 'b***@example.de',
  kopfzeile_aktion: 'erteilen' as const, auswahl_noetig: false, offene_anfrage: null,
  geltungsbereiche: [{ schluessel: 'alle' as const, ev_id: null, bezeichnung: 'Alle Einheiten', aktion: 'erteilen' as const, mandat: null }],
}

function client() {
  return new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
}

function mitKontext(kinder: ReactNode, kontext: PortalKontext = KONTEXT, auswahl: string | null = null) {
  return (
    <QueryClientProvider client={client()}>
      <MemoryRouter>
        <PortalKontextContext.Provider value={baueKontextWert(kontext, auswahl, () => {})}>
          {kinder}
        </PortalKontextContext.Provider>
      </MemoryRouter>
    </QueryClientProvider>
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.setItem('portal_token', 'abc')
  vi.mocked(portalKontext).mockResolvedValue(KONTEXT)
  vi.mocked(sepaMandatStatus).mockResolvedValue(SEPA)
  vi.mocked(meineEinheiten).mockResolvedValue([])
  vi.mocked(meinSaldo).mockResolvedValue([])
  vi.mocked(meineFaelligkeiten).mockResolvedValue([])
})

describe('Kontext-Kopfzeile und Eigentümer-Auswahl', () => {
  function layout() {
    return render(
      <QueryClientProvider client={client()}>
        <MemoryRouter initialEntries={['/portal/einheiten']}>
          <Routes>
            <Route path="/portal" element={<PortalLayout />}>
              <Route path="einheiten" element={<MeineEinheiten />} />
            </Route>
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    )
  }

  it('zeigt die Kopfzeile mit den Vertretenen und filtert nach der Auswahl', async () => {
    const user = userEvent.setup()
    layout()
    const kopf = await screen.findByTestId('bevollmaechtigter-kopf')
    expect(kopf).toHaveTextContent('Zugang als Zustellungsbevollmächtigter für: Anna Alt, Bruno Baum')
    await waitFor(() => expect(meineEinheiten).toHaveBeenCalledWith(null))

    await user.selectOptions(screen.getByLabelText('Eigentümer'), 'e2')
    await waitFor(() => expect(meineEinheiten).toHaveBeenLastCalledWith('e2'))
    expect(meinSaldo).toHaveBeenLastCalledWith('e2')
    expect(meineFaelligkeiten).toHaveBeenLastCalledWith('e2')

    await user.selectOptions(screen.getByLabelText('Eigentümer'), '')
    await waitFor(() => expect(meineEinheiten).toHaveBeenLastCalledWith(null))
  })

  it('zeigt bei nur einem Vertretenen keine Auswahl', async () => {
    vi.mocked(portalKontext).mockResolvedValue({ ...KONTEXT, vertretene: [KONTEXT.vertretene[0]] })
    layout()
    await screen.findByTestId('bevollmaechtigter-kopf')
    expect(screen.queryByLabelText('Eigentümer')).not.toBeInTheDocument()
  })

  it('zeigt für Eigentümer keine Bevollmächtigten-Kopfzeile', async () => {
    vi.mocked(portalKontext).mockResolvedValue({ rolle: 'eigentuemer', name: 'Eva', vertretene: [] })
    layout()
    await waitFor(() => expect(portalKontext).toHaveBeenCalled())
    expect(screen.queryByTestId('bevollmaechtigter-kopf')).not.toBeInTheDocument()
  })
})

describe('Vorgang anlegen als Bevollmächtigter', () => {
  const EIGENTUEMER = [{ id: 'e1', name: 'Anna Alt' }, { id: 'e2', name: 'Bruno Baum' }]

  beforeEach(() => {
    vi.mocked(meineVorgaenge).mockResolvedValue([])
    vi.mocked(vorgangTypen).mockResolvedValue([{ id: 't1', bezeichnung: 'Schaden' }])
  })

  async function formular(auswahl: string | null = null) {
    const user = userEvent.setup()
    render(mitKontext(<VorgaengeReiter einheitId="u1" objektId="o1" eigentuemer={EIGENTUEMER} />, KONTEXT, auswahl))
    await user.click(await screen.findByRole('button', { name: 'Neuer Vorgang' }))
    await screen.findByRole('option', { name: 'Schaden' })
    await user.selectOptions(screen.getAllByRole('combobox')[0], 't1')
    await user.type(screen.getAllByRole('textbox')[0], 'Wasserschaden')
    return user
  }

  it('verlangt bei mehreren Vertretenen an der Einheit die Eigentümer-Wahl und sendet sie', async () => {
    vi.mocked(vorgangAnlegen).mockResolvedValue({ id: 'v1', betreff: 'x', nummer: 'V1', status: 'offen', erstellt_am: '2026-01-01', beschreibung: null, ereignisse: [] } as never)
    const user = await formular()
    const senden = screen.getByRole('button', { name: 'Vorgang anlegen' })
    expect(senden).toBeDisabled()
    await user.selectOptions(screen.getByLabelText('Eigentümer'), 'e2')
    expect(senden).toBeEnabled()
    await user.click(senden)
    await waitFor(() => expect(vorgangAnlegen).toHaveBeenCalled())
    expect(vorgangAnlegen).toHaveBeenCalledWith(expect.objectContaining({ einheit_id: 'u1', eigentuemer_id: 'e2' }))
  })

  it('zeigt den 400-Text des Servers', async () => {
    vi.mocked(vorgangAnlegen).mockRejectedValue({
      response: { status: 400, data: { detail: 'Bitte wählen Sie einen Eigentümer.' } },
    })
    const user = await formular('e1')
    expect(screen.queryByLabelText('Eigentümer')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Vorgang anlegen' }))
    expect(await screen.findByText('Bitte wählen Sie einen Eigentümer.')).toBeInTheDocument()
    expect(vorgangAnlegen).toHaveBeenCalledWith(expect.objectContaining({ eigentuemer_id: 'e1' }))
  })
})

describe('Meine Daten als Bevollmächtigter', () => {
  const EIGEN = {
    id: 'e1', personennummer: '10001', name: 'Anna Alt', anrede: 'Frau', strasse: 'Weg', hausnummer: '1',
    plz: '12345', ort: 'Ort', telefon: '', iban: 'DE89370400440532013000', bic: '',
    hat_aktives_mandat: false, mandatsreferenz: null,
  }

  beforeEach(() => {
    vi.mocked(meineDaten).mockResolvedValue({
      person_id: 'p', personennummer: '50001', name: 'Bernd Bevoll', anrede: 'Herr', strasse: '', hausnummer: '',
      plz: '', ort: '', telefon: '', email: 'b@example.de', email_pending: '', iban: '', bic: '',
      hat_aktives_mandat: false, mandatsreferenz: null, rolle: 'bevollmaechtigter', vertretene: KONTEXT.vertretene,
    })
    vi.mocked(eigentuemerDaten).mockImplementation(async (id: string) => ({ ...EIGEN, id, name: id === 'e1' ? 'Anna Alt' : 'Bruno Baum' }))
    vi.mocked(einwilligungLaden).mockRejectedValue(new Error('egal'))
    vi.mocked(ibanPruefen).mockResolvedValue({ valid: true, iban: 'DE02120300000000202051', bic: '', bank_name: 'X' })
    vi.mocked(bankverbindungSpeichern).mockResolvedValue({ hinweis: '' } as never)
  })

  it('schickt bei der Bankänderung eigentuemer_id und zeigt den Prüfhinweis', async () => {
    const user = userEvent.setup()
    render(mitKontext(<MeineDaten />, KONTEXT, 'e1'))
    const bereich = await screen.findByTestId('eigentuemer-e1')
    expect(screen.queryByTestId('eigentuemer-e2')).not.toBeInTheDocument()
    expect(bereich).toHaveTextContent('Änderungen an Bankdaten und Lastschriftmandat werden von der Verwaltung geprüft.')
    expect(bereich).toHaveTextContent('Eine neue SEPA-Anfrage für einen anderen Eigentümer verwirft eine noch offene Anfrage.')

    const iban = bereich.querySelector('input[placeholder*="DE89"]') as HTMLInputElement
    await user.clear(iban)
    await user.type(iban, 'DE02120300000000202051')
    await waitFor(() => expect(screen.getByRole('button', { name: 'Bankverbindung speichern' })).toBeEnabled())
    await user.click(screen.getByRole('button', { name: 'Bankverbindung speichern' }))
    await waitFor(() => expect(bankverbindungSpeichern).toHaveBeenCalled())
    expect(bankverbindungSpeichern).toHaveBeenCalledWith(expect.objectContaining({ eigentuemer_id: 'e1' }))
  })

  it('zeigt ohne Auswahl einen Bereich je Vertretenem', async () => {
    render(mitKontext(<MeineDaten />))
    expect(await screen.findByTestId('eigentuemer-e1')).toBeInTheDocument()
    expect(await screen.findByTestId('eigentuemer-e2')).toBeInTheDocument()
  })
})
