import { describe, it, expect } from 'vitest'
import { render, screen } from '@testing-library/react'
import { PortalDatenschutz } from './PortalDatenschutz'

describe('PortalDatenschutz', () => {
  it('ist ohne Anmeldung lesbar und nennt Verantwortlichen und Empfänger', () => {
    localStorage.clear()
    render(<PortalDatenschutz />)
    expect(screen.getByRole('heading', { name: 'Datenschutzhinweise zum Eigentümer-Portal' })).toBeInTheDocument()
    expect(screen.getByText(/Coventrystraße 32/)).toBeInTheDocument()
    expect(screen.getByText(/Maurer Immobilien Service, nur wenn/)).toBeInTheDocument()
  })
})
