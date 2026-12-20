import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor, fireEvent } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MietvertragPersonenzahl, PERSONENZAHL_HINWEIS } from './MietvertragPersonenzahl'
import { mietvertragPersonenApi } from '../../api/mietvertraege'

vi.mock('../../api/mietvertraege', () => ({
  mietvertragPersonenApi: { liste: vi.fn(), anlegen: vi.fn(), loeschen: vi.fn() },
}))
const api = vi.mocked(mietvertragPersonenApi)

function rendere() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}><MietvertragPersonenzahl vertragId="mv1" /></QueryClientProvider>)
}
const gesperrt = (text: string) => ({ response: { status: 400, data: { error: text } } })

beforeEach(() => {
  vi.clearAllMocks()
  api.liste.mockResolvedValue([{ id: 'p1', vertrag: 'mv1', gueltig_ab: '2025-01-01', anzahl: 2 }])
})

describe('MietvertragPersonenzahl', () => {
  it('listet die Historie mit Hinweis zur unbekannten Personenzahl vor dem ersten Eintrag', async () => {
    rendere()
    expect(await screen.findByTestId('personenzahl-eintrag')).toHaveTextContent('ab 01.01.2025: 2 Personen')
    expect(api.liste).toHaveBeenCalledWith('mv1')
    expect(screen.getByText(PERSONENZAHL_HINWEIS)).toBeInTheDocument()
  })

  it('Anlegen sendet Vertrag, Datum und Anzahl und lädt neu; „Hinzufügen“ erst bei gültiger Eingabe', async () => {
    const user = userEvent.setup()
    api.anlegen.mockResolvedValue({ id: 'p2', vertrag: 'mv1', gueltig_ab: '2026-03-01', anzahl: 3 })
    rendere()
    await screen.findByTestId('personenzahl-eintrag')
    const knopf = screen.getByRole('button', { name: 'Hinzufügen' })
    expect(knopf).toBeDisabled()
    fireEvent.change(screen.getByLabelText('Neu: ab'), { target: { value: '2026-03-01' } })
    await user.type(screen.getByLabelText('Anzahl'), '3')
    expect(knopf).toBeEnabled()
    await user.click(knopf)
    await waitFor(() => expect(api.anlegen).toHaveBeenCalledWith({ vertrag: 'mv1', gueltig_ab: '2026-03-01', anzahl: 3 }))
    await waitFor(() => expect(api.liste).toHaveBeenCalledTimes(2))
  })

  it('Löschen ruft die API mit der Eintrags-ID', async () => {
    const user = userEvent.setup()
    api.loeschen.mockResolvedValue(undefined as never)
    rendere()
    await user.click(await screen.findByRole('button', { name: 'Eintrag ab 01.01.2025 löschen' }))
    await waitFor(() => expect(api.loeschen).toHaveBeenCalledWith('p1'))
  })

  it('400-Sperrtext beim Anlegen und beim Löschen wird angezeigt', async () => {
    const user = userEvent.setup()
    api.anlegen.mockRejectedValue(gesperrt('Der Vertrag ist in einer Betriebskostenabrechnung enthalten.'))
    api.loeschen.mockRejectedValue(gesperrt('Löschen gesperrt: Vertrag in Abrechnung.'))
    rendere()
    await screen.findByTestId('personenzahl-eintrag')
    fireEvent.change(screen.getByLabelText('Neu: ab'), { target: { value: '2026-03-01' } })
    await user.type(screen.getByLabelText('Anzahl'), '0')
    await user.click(screen.getByRole('button', { name: 'Hinzufügen' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('in einer Betriebskostenabrechnung enthalten')
    await user.click(screen.getByRole('button', { name: 'Eintrag ab 01.01.2025 löschen' }))
    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('Löschen gesperrt'))
  })
})
