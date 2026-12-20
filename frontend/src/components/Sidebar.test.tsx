import { describe, it, expect, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { Sidebar, abrechnungWpItems, buchhaltungItems, menuepunktSichtbar, zahlungsverkehrItems } from './Sidebar'
import client from '../api/client'
import { VORSTEUER_AUFTEILUNG_PFAD } from '../pages/rechnungen/vorsteuerHilfen'

vi.mock('../api/objekte', () => ({ objekteApi: { list: vi.fn().mockResolvedValue([]) } }))
vi.mock('../api/client', () => ({
  default: { get: vi.fn().mockResolvedValue({ data: { gruppen: [] } }), post: vi.fn() },
}))

describe('Sidebar — Mietlauf', () => {
  it('ist unter Buchhaltung registriert (objektbezogen), direkt nach der Hausgeld-Sollstellung', () => {
    const idx = buchhaltungItems.findIndex(i => i.to === '/buchhaltung/sollstellungen')
    expect(buchhaltungItems[idx + 1]).toMatchObject({ to: '/buchhaltung/mietlauf', label: 'Mietlauf', objektAware: true })
  })

  it('zeigt den Menüpunkt "Mietlauf" mit Link und klappt Buchhaltung auf der Seite selbst auf', async () => {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter initialEntries={['/buchhaltung/mietlauf']}>
          <Sidebar />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    const link = await screen.findByRole('link', { name: /Mietlauf/ })
    await vi.waitFor(() => expect(vi.mocked(client.get)).toHaveBeenCalled())
    expect(link).toHaveAttribute('href', '/buchhaltung/mietlauf')
    expect(screen.getByRole('link', { name: /Sollstellung$/ })).toHaveAttribute('href', '/buchhaltung/sollstellungen')
  })
})

describe('Sidebar — Mieter-Offene-Posten', () => {
  it('ist unter Buchhaltung registriert (objektbezogen), direkt nach dem Mietlauf', () => {
    const idx = buchhaltungItems.findIndex(i => i.to === '/buchhaltung/mietlauf')
    expect(buchhaltungItems[idx + 1]).toMatchObject({
      to: '/buchhaltung/mieter-offene-posten', label: 'Mieter-Offene-Posten', objektAware: true,
    })
  })

  it('zeigt den Menüpunkt mit Link und klappt Buchhaltung auf der Seite selbst auf', async () => {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter initialEntries={['/buchhaltung/mieter-offene-posten']}>
          <Sidebar />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    const link = await screen.findByRole('link', { name: /Mieter-Offene-Posten/ })
    expect(link).toHaveAttribute('href', '/buchhaltung/mieter-offene-posten')
  })
})

describe('Sidebar — Mieter-Lastschrift', () => {
  it('ist unter Zahlungsverkehr registriert (objektbezogen), direkt nach der WEG-Lastschrift', () => {
    const idx = zahlungsverkehrItems.findIndex(i => i.to === '/zahlungsverkehr/lastschrift')
    expect(idx).toBeGreaterThanOrEqual(0)
    expect(zahlungsverkehrItems[idx + 1]).toMatchObject({
      to: '/zahlungsverkehr/mieter-lastschrift', label: 'Mieter-Lastschrift', objektAware: true,
    })
    // WEG-Eintrag unverändert
    expect(zahlungsverkehrItems[idx]).toMatchObject({ label: 'Lastschrift', objektAware: true })
  })

  it('zeigt den Menüpunkt mit Link und klappt Zahlungsverkehr auf der Seite selbst auf', async () => {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter initialEntries={['/zahlungsverkehr/mieter-lastschrift']}>
          <Sidebar />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    const link = await screen.findByRole('link', { name: /Mieter-Lastschrift/ })
    expect(link).toHaveAttribute('href', '/zahlungsverkehr/mieter-lastschrift')
    expect(screen.getByRole('link', { name: /^🔄\s*Lastschrift$/ })).toHaveAttribute('href', '/zahlungsverkehr/lastschrift')
  })
})

describe('Sidebar — Mahnwesen Mieter', () => {
  it('ist unter Buchhaltung registriert (objektbezogen), direkt nach Mieter-Offene-Posten; Basiszinssätze folgen (global)', () => {
    const idx = buchhaltungItems.findIndex(i => i.to === '/buchhaltung/mieter-offene-posten')
    expect(buchhaltungItems[idx + 1]).toMatchObject({
      to: '/buchhaltung/mahnwesen-mieter', label: 'Mahnwesen Mieter', objektAware: true,
    })
    expect(buchhaltungItems[idx + 2]).toMatchObject({ to: '/buchhaltung/basiszinssaetze', label: 'Basiszinssätze' })
    expect(buchhaltungItems[idx + 2].objektAware).toBeFalsy()
  })

  it('zeigt den Menüpunkt mit Link und klappt Buchhaltung auf der Seite selbst auf', async () => {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter initialEntries={['/buchhaltung/mahnwesen-mieter']}>
          <Sidebar />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    const link = await screen.findByRole('link', { name: /Mahnwesen Mieter/ })
    expect(link).toHaveAttribute('href', '/buchhaltung/mahnwesen-mieter')
    expect(screen.getByRole('link', { name: /Basiszinssätze/ })).toHaveAttribute('href', '/buchhaltung/basiszinssaetze')
  })
})

describe('Sidebar — USt-Voranmeldung', () => {
  it('ist unter Buchhaltung registriert (objektbezogen), direkt nach den (globalen) Basiszinssätzen', () => {
    const idx = buchhaltungItems.findIndex(i => i.to === '/buchhaltung/basiszinssaetze')
    expect(buchhaltungItems[idx + 1]).toMatchObject({
      to: '/buchhaltung/ust-voranmeldung', label: 'USt-Voranmeldung', objektAware: true,
    })
  })

  it('zeigt den Menüpunkt mit Link auf der Seite selbst', async () => {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter initialEntries={['/buchhaltung/ust-voranmeldung']}>
          <Sidebar />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    const link = await screen.findByRole('link', { name: /USt-Voranmeldung/ })
    expect(link).toHaveAttribute('href', '/buchhaltung/ust-voranmeldung')
  })
})

describe('Sidebar — Vorsteuer-Aufteilung', () => {
  it('ist unter Buchhaltung registriert (objektbezogen), direkt nach der USt-Voranmeldung', () => {
    const idx = buchhaltungItems.findIndex(i => i.to === '/buchhaltung/ust-voranmeldung')
    expect(buchhaltungItems[idx + 1]).toMatchObject({
      to: '/buchhaltung/vorsteuer-aufteilung', label: 'Vorsteuer-Aufteilung', objektAware: true,
    })
  })

  it('zeigt den Menüpunkt mit Link auf der Seite selbst (Pfad wie VORSTEUER_AUFTEILUNG_PFAD)', async () => {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter initialEntries={[VORSTEUER_AUFTEILUNG_PFAD]}>
          <Sidebar />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    const link = await screen.findByRole('link', { name: /Vorsteuer-Aufteilung/ })
    expect(link).toHaveAttribute('href', VORSTEUER_AUFTEILUNG_PFAD)
    expect(screen.getByRole('link', { name: /USt-Voranmeldung/ })).toHaveAttribute('href', '/buchhaltung/ust-voranmeldung')
  })
})

describe('Sidebar — Mietkautionen (Stufe 4f-8c)', () => {
  const item = buchhaltungItems.find(i => i.to === '/buchhaltung/mietkautionen')

  it('ist unter Buchhaltung registriert, objektbezogen und nur für Mietobjekte', () => {
    expect(item).toMatchObject({ label: 'Mietkautionen', objektAware: true, nurMietobjekt: true })
  })

  it('sichtbar bei ZH/SEV und ohne Objekt, ausgeblendet bei WEG', () => {
    expect(menuepunktSichtbar(item!, 'ZH')).toBe(true)
    expect(menuepunktSichtbar(item!, 'SEV')).toBe(true)
    expect(menuepunktSichtbar(item!, null)).toBe(true)
    expect(menuepunktSichtbar(item!, 'WEG')).toBe(false)
    const andere = buchhaltungItems.find(i => i.to === '/buchhaltung/mietlauf')!
    expect(menuepunktSichtbar(andere, 'WEG')).toBe(true)
  })
})

describe('Sidebar — BK-Abrechnung Mieter (Stufe 6e)', () => {
  const item = abrechnungWpItems.find(i => i.to === '/abrechnung-wp/bk-mieter')

  it('ist unter „Abrechnung & WP“ registriert, objektbezogen und nur für Mietobjekte', () => {
    expect(item).toMatchObject({ label: 'BK-Abrechnung Mieter', objektAware: true, nurMietobjekt: true })
  })

  it('sichtbar bei ZH/SEV und ohne Objekt, ausgeblendet bei WEG; die WEG-Punkte bleiben sichtbar', () => {
    expect(menuepunktSichtbar(item!, 'ZH')).toBe(true)
    expect(menuepunktSichtbar(item!, 'SEV')).toBe(true)
    expect(menuepunktSichtbar(item!, null)).toBe(true)
    expect(menuepunktSichtbar(item!, 'WEG')).toBe(false)
    for (const weg of abrechnungWpItems.filter(i => i !== item)) expect(menuepunktSichtbar(weg, 'ZH')).toBe(true)
  })

  it('erscheint im Menü mit Link auf der Seite selbst', async () => {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter initialEntries={['/abrechnung-wp/bk-mieter']}>
          <Sidebar />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    const link = await screen.findByRole('link', { name: /BK-Abrechnung Mieter/ })
    expect(link).toHaveAttribute('href', '/abrechnung-wp/bk-mieter')
  })
})
