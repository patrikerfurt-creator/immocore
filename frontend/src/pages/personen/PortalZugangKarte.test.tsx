import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { PortalZugangKarte } from './PortalZugangKarte'
import { portalZugaengeLaden, einwilligungVerlaufLaden } from '../../api/portal'
import type { PortalZugangVerwaltung } from '../../api/portal'

vi.mock('../../api/portal', async () => {
  const echt = await vi.importActual<typeof import('../../api/portal')>('../../api/portal')
  return { ...echt, portalZugaengeLaden: vi.fn(), einwilligungVerlaufLaden: vi.fn(), portalEinladen: vi.fn() }
})

function zugang(teil: Partial<PortalZugangVerwaltung>): PortalZugangVerwaltung {
  return {
    id: 'z1', person_id: 'p1', person_name: 'X', email: 'x@example.de', status: 'ruht', aktiv: true,
    eingeladen_am: '2026-01-01T10:00:00Z', eingeladen_von: 'MA', erstaktivierung_am: null, letzter_login: null,
    email_pending: '', ...teil,
  }
}

function rendere(props: Partial<React.ComponentProps<typeof PortalZugangKarte>>) {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <PortalZugangKarte personId="p1" {...props} />
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(einwilligungVerlaufLaden).mockResolvedValue([])
})

describe('PortalZugangKarte Ruht und Bevollmächtigter', () => {
  it.each([
    ['bevollmaechtigter', 'Ruht – Zustellungsbevollmächtigter eingetragen'],
    ['neu_einladen', 'Ruht – bitte neu einladen'],
    ['keine_vertretenen', 'Ruht – vertritt keine Eigentümer'],
  ] as const)('zeigt den Ruht-Grund %s lesbar', async (grund, text) => {
    vi.mocked(portalZugaengeLaden).mockResolvedValue([zugang({ ruht_grund: grund })])
    rendere({ personTyp: grund === 'keine_vertretenen' ? '500' : '100' })
    expect(await screen.findByText(text)).toBeInTheDocument()
  })

  it('bietet bei Typ 100 mit Bevollmächtigtem keine Einladung an und nennt ihn', async () => {
    vi.mocked(portalZugaengeLaden).mockResolvedValue([])
    rendere({ personTyp: '100', bevollmaechtigterName: 'Bernd Bevoll' })
    expect(await screen.findByText(/Portal läuft über Bernd Bevoll/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /einladen|erneut senden/i })).not.toBeInTheDocument()
  })

  it('bietet bei Typ 100 mit Bevollmächtigtem und ruhendem Zugang keine erneute Einladung an', async () => {
    vi.mocked(portalZugaengeLaden).mockResolvedValue([
      zugang({ ruht_grund: 'bevollmaechtigter', bevollmaechtigter: { id: 'b', name: 'Bernd Bevoll' } }),
    ])
    rendere({ personTyp: '100' })
    expect(await screen.findByText(/Portal läuft über Bernd Bevoll/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Einladung erneut senden' })).not.toBeInTheDocument()
  })

  it('zeigt bei Typ 500 die Vertretenen und den Einladen-Knopf', async () => {
    vi.mocked(portalZugaengeLaden).mockResolvedValue([])
    rendere({ personTyp: '500' })
    expect(await screen.findByRole('button', { name: 'Portal-Zugang einladen' })).toBeInTheDocument()
  })

  it('listet bei Typ 500 mit Zugang die vertretenen Eigentümer', async () => {
    vi.mocked(portalZugaengeLaden).mockResolvedValue([
      zugang({ status: 'aktiv', rolle: 'bevollmaechtigter', vertretene: [{ id: 'e1', name: 'Anna Alt', personennummer: '10001' }] }),
    ])
    rendere({ personTyp: '500' })
    expect(await screen.findByText('Anna Alt (10001)')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Einladung erneut senden' })).toBeInTheDocument()
  })
})
