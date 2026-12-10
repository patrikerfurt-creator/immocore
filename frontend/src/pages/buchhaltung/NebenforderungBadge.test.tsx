import { describe, it, expect } from 'vitest'
import { render, screen } from '@testing-library/react'
import { NebenforderungBadge, istNebenforderungstyp, NEBENFORDERUNG_LABEL } from './NebenforderungBadge'

describe('NebenforderungBadge', () => {
  it('Klartext je Nebenforderungstyp', () => {
    expect(NEBENFORDERUNG_LABEL).toEqual({
      mahngebuehr: 'Mahngebühr', verzugszinsen: 'Verzugszinsen', ruecklastschriftgebuehr: 'Rücklastschriftgebühr',
    })
    render(<NebenforderungBadge typ="verzugszinsen" />)
    expect(screen.getByTestId('nebenforderung-badge')).toHaveTextContent('Verzugszinsen')
  })

  it('rendert für Miete, unbekannte und fehlende Typen nichts', () => {
    const { container, rerender } = render(<NebenforderungBadge typ="miete" />)
    expect(container).toBeEmptyDOMElement()
    rerender(<NebenforderungBadge typ={undefined} />)
    expect(container).toBeEmptyDOMElement()
    rerender(<NebenforderungBadge typ="irgendwas" />)
    expect(container).toBeEmptyDOMElement()
    expect(istNebenforderungstyp('mahngebuehr')).toBe(true)
    expect(istNebenforderungstyp('miete')).toBe(false)
  })
})
