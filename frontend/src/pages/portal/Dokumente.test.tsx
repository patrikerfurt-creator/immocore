import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { DokumenteListe } from './DokumenteListe'
import { baueKontextWert, PortalKontextContext } from './PortalKontextContext'
import { dokumentLaden, meineDokumente } from '../../api/portal'
import type { PortalDokument, PortalKontext } from '../../api/portal'

vi.mock('../../api/portal', async () => {
  const echt = await vi.importActual<typeof import('../../api/portal')>('../../api/portal')
  return { ...echt, meineDokumente: vi.fn(), dokumentLaden: vi.fn() }
})

const DOK: PortalDokument = {
  id: 'd1', titel: 'Mahnung März', kategorie: 'korrespondenz', bereitgestellt_am: '2026-03-01T10:00:00Z',
  eigentuemer_id: 'e1', eigentuemer_name: 'Anna Alt', objekt_bezeichnung: 'WEG Eins',
  einheit_id: 'u1', einheit_bezeichnung: '0001 - EG links', zuerst_abgerufen_am: null, neu: true,
}

const KONTEXT: PortalKontext = {
  rolle: 'bevollmaechtigter', name: 'Bernd',
  vertretene: [{ id: 'e1', name: 'Anna Alt', personennummer: '1' }, { id: 'e2', name: 'Bruno Baum', personennummer: '2' }],
}

function rendere(auswahl: string | null = null, kontext?: PortalKontext, props = {}) {
  const wert = baueKontextWert(kontext, auswahl, () => {})
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <PortalKontextContext.Provider value={wert}>
          <DokumenteListe {...props} />
        </PortalKontextContext.Provider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(meineDokumente).mockResolvedValue([DOK])
  vi.mocked(dokumentLaden).mockResolvedValue(new Blob(['%PDF'], { type: 'application/pdf' }))
  URL.createObjectURL = vi.fn(() => 'blob:x')
  URL.revokeObjectURL = vi.fn()
})

describe('Portal-Dokumente', () => {
  it('lädt mit Einheit- und Eigentümer-Filter und markiert Neu', async () => {
    rendere('e1', KONTEXT, { einheitId: 'u1' })
    expect(await screen.findByText('Mahnung März')).toBeInTheDocument()
    expect(screen.getByText('Neu')).toBeInTheDocument()
    expect(meineDokumente).toHaveBeenCalledWith({ eigentuemerId: 'e1', einheitId: 'u1', ungelesen: false })
    // Bevollmächtigter sieht die Eigentümer-Spalte
    expect(screen.getByText('Anna Alt')).toBeInTheDocument()
  })

  it('zeigt freundlichen Leerzustand', async () => {
    vi.mocked(meineDokumente).mockResolvedValue([])
    rendere()
    expect(await screen.findByText('Noch keine Dokumente im Portal.')).toBeInTheDocument()
  })

  it('Ansehen ruft den Blob-Endpunkt mit art=ansicht und lädt die Liste neu', async () => {
    const fenster = { location: { href: '' }, close: vi.fn() }
    vi.spyOn(window, 'open').mockReturnValue(fenster as unknown as Window)
    rendere()
    await userEvent.click(await screen.findByRole('button', { name: 'Mahnung März ansehen' }))
    await waitFor(() => expect(dokumentLaden).toHaveBeenCalledWith('d1', 'ansicht'))
    await waitFor(() => expect(fenster.location.href).toBe('blob:x'))
    await waitFor(() => expect(meineDokumente).toHaveBeenCalledTimes(2))
  })

  it('Herunterladen ruft art=download', async () => {
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    rendere()
    await userEvent.click(await screen.findByRole('button', { name: 'Mahnung März herunterladen' }))
    await waitFor(() => expect(dokumentLaden).toHaveBeenCalledWith('d1', 'download'))
  })

  it('Filter „nur neue“ fragt ungelesen=true ab', async () => {
    rendere(null, undefined, { mitFilterNeu: true })
    await userEvent.click(await screen.findByLabelText('Nur neue Dokumente'))
    await waitFor(() => expect(meineDokumente).toHaveBeenLastCalledWith(
      { eigentuemerId: null, einheitId: null, ungelesen: true }))
  })

  it('gliedert nach Dokumenttyp, zählt neue und lässt Gruppen zuklappen', async () => {
    vi.mocked(meineDokumente).mockResolvedValue([
      { ...DOK, id: '1', titel: 'Übernahme', kategorie: 'Allg. Schriftverkehr', neu: false },
      { ...DOK, id: '2', titel: 'Umlage W1', kategorie: 'Sonderumlage' },
      { ...DOK, id: '3', titel: 'Umlage W2', kategorie: 'Sonderumlage', neu: false },
      { ...DOK, id: '4', titel: 'Hausordnung', kategorie: 'Hausordnung', neu: false },
      { ...DOK, id: '5', titel: 'Unbenannt', kategorie: '', neu: false },
    ])
    rendere()
    await screen.findByText('Umlage W1')
    const gruppen = screen.getAllByRole('button', { expanded: true }).map(b => b.textContent)
    expect(gruppen).toEqual([
      '▾Sonderumlagen(2)1 neu', '▾Allgemeiner Schriftverkehr(1)', '▾Hausordnung(1)', '▾Sonstiges(1)',
    ])
    await userEvent.click(screen.getByRole('button', { name: /Sonderumlagen/ }))
    expect(screen.queryByText('Umlage W1')).not.toBeInTheDocument()
    expect(screen.getByText('Übernahme')).toBeInTheDocument()
  })
})
