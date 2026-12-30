import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { DokumenteListe } from './DokumenteListe'
import { dokumenteApi } from '../../api/dokumente'
import { objekteApi } from '../../api/objekte'
import { aktenApi } from '../../api/akten'

vi.mock('../../api/dokumente', () => ({
  dokumenteApi: { list: vi.fn(), delete: vi.fn(), upload: vi.fn(), openDatei: vi.fn() },
}))
vi.mock('../../api/objekte', () => ({ objekteApi: { list: vi.fn() } }))
vi.mock('../../api/akten', () => ({
  aktenApi: { registerListe: vi.fn(), alleRegister: vi.fn() },
}))

const mockList = vi.mocked(dokumenteApi.list)

function letzteParams(): Record<string, string> {
  const aufrufe = mockList.mock.calls
  return (aufrufe[aufrufe.length - 1]?.[0] ?? {}) as Record<string, string>
}

beforeEach(() => {
  vi.clearAllMocks()
  mockList.mockResolvedValue([])
  vi.mocked(objekteApi.list).mockResolvedValue([] as never)
  vi.mocked(aktenApi.registerListe).mockResolvedValue([])
  vi.mocked(aktenApi.alleRegister).mockResolvedValue([
    { id: 'r14', code: '14', bezeichnung: 'Beschlussprotokolle', aktenart: 'haus', objekt: null, aktiv: true },
    { id: 'rx', code: '14/A', bezeichnung: 'nur Objekt', aktenart: 'haus', objekt: 'o1', aktiv: true },
  ])
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter><DokumenteListe /></MemoryRouter>
    </QueryClientProvider>,
  )
})

describe('Dokumentliste — Filter der Ablagestruktur', () => {
  it('bietet nur Register der gemeinsamen Gliederung plus "Ohne Register"', async () => {
    const auswahl = await screen.findByLabelText('Register')
    await within(auswahl).findByRole('option', { name: '14 Beschlussprotokolle' })
    expect(within(auswahl).queryByRole('option', { name: '14/A nur Objekt' })).not.toBeInTheDocument()
    expect(within(auswahl).getByRole('option', { name: 'Ohne Register' })).toBeInTheDocument()
  })

  it('reicht Register, Typ, Jahr und Suche an die API weiter', async () => {
    await screen.findByRole('option', { name: '14 Beschlussprotokolle' })
    await userEvent.selectOptions(screen.getByLabelText('Register'), 'r14')
    await userEvent.selectOptions(screen.getByLabelText('Dokumenttyp'), 'beschluss')
    await userEvent.type(screen.getByLabelText('Jahr'), '2024')
    await userEvent.type(screen.getByLabelText('Suche'), 'Dach')
    await waitFor(() => expect(letzteParams()).toMatchObject({
      register: 'r14', dokument_typ: 'beschluss', jahr: '2024', search: 'Dach',
    }))
  })

  it('sendet ein unvollständiges Jahr nicht mit', async () => {
    await userEvent.type(screen.getByLabelText('Jahr'), '20x2')
    await waitFor(() => expect(mockList).toHaveBeenCalled())
    expect(letzteParams().jahr).toBeUndefined()
    expect((screen.getByLabelText('Jahr') as HTMLInputElement).value).toBe('202')
  })
})
