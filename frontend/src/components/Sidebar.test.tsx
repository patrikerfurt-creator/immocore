import { describe, it, expect, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { Sidebar, buchhaltungItems } from './Sidebar'
import client from '../api/client'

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
