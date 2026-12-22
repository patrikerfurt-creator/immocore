import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { SammeleinladungSection } from './SammeleinladungSection'
import * as api from '../../api/portal'

vi.mock('../../api/portal', () => ({
  sammeleinladungVorschau: vi.fn(),
  sammeleinladungStarten: vi.fn(),
  sammeleinladungStatus: vi.fn(),
  sammeleinladungLaeufe: vi.fn(),
}))

const kand = (id: string, name: string, kategorie: string, extra = {}) => ({
  person_id: id, name, personennummer: id, person_typ: '100', fuer: [], einheiten: ['0001'],
  email: `${id}@x.de`, kategorie, grund: '', ...extra,
})

const protokoll = (extra = {}) => ({
  id: 'p1', objekt: 'o1', erstellt_am: '2026-12-22T10:00:00Z', erstellt_von: 'Sabine',
  anzahl_geplant: 1, anzahl_versendet: 0, anzahl_fehler: 0, status: 'laufend', fehler: [], ...extra,
})

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(api.sammeleinladungLaeufe).mockResolvedValue([])
  vi.mocked(api.sammeleinladungVorschau).mockResolvedValue({
    kandidaten: [
      kand('a', 'Anna A', 'einladen'),
      kand('b', 'Bernd B', 'einladen'),
      kand('c', 'Carla C', 'erneut'),
      kand('d', 'Dora D', 'uebersprungen', { grund: 'Hat sich bereits angemeldet.' }),
    ],
    zaehler: { einladen: 2, erneut: 1, uebersprungen: 1 },
  } as never)
})

async function oeffneDialog() {
  const user = userEvent.setup()
  render(<SammeleinladungSection objektId="o1" />)
  await user.click(screen.getByRole('button', { name: 'Eigentümer zum Portal einladen' }))
  await screen.findByText('Werden eingeladen (2)')
  return user
}

describe('SammeleinladungSection', () => {
  it('lädt die Vorschau mit der Objekt-ID und zeigt Abschnitte', async () => {
    await oeffneDialog()
    expect(api.sammeleinladungVorschau).toHaveBeenCalledWith('o1')
    expect(screen.getByText('Anna A')).toBeInTheDocument()
    expect(screen.getByText(/Übersprungen \(1\)/)).toBeInTheDocument()
    expect(screen.getByText(/Die Eigentümer erhalten eine E-Mail/)).toBeInTheDocument()
  })

  it('zeigt den Grund erst nach Aufklappen', async () => {
    const user = await oeffneDialog()
    expect(screen.queryByText(/Hat sich bereits angemeldet/)).not.toBeInTheDocument()
    await user.click(screen.getByText(/Übersprungen \(1\)/))
    expect(screen.getByText(/Hat sich bereits angemeldet/)).toBeInTheDocument()
  })

  it('schickt nur die ausgewählten person_ids', async () => {
    vi.mocked(api.sammeleinladungStarten).mockResolvedValue(protokoll() as never)
    const user = await oeffneDialog()
    await user.click(screen.getByLabelText(/Bernd B/))
    await user.click(screen.getByRole('button', { name: '1 Einladungen versenden' }))
    await user.click(screen.getByRole('button', { name: /Ja, 1 Einladungen jetzt versenden/ }))
    expect(api.sammeleinladungStarten).toHaveBeenCalledWith('o1', ['a'], false)
  })

  it('erneut-Häkchen nimmt die erneut Einzuladenden mit', async () => {
    vi.mocked(api.sammeleinladungStarten).mockResolvedValue(protokoll() as never)
    const user = await oeffneDialog()
    await user.click(screen.getByLabelText(/Bereits Eingeladene ohne Anmeldung erneut einladen \(1\)/))
    await user.click(screen.getByRole('button', { name: '3 Einladungen versenden' }))
    await user.click(screen.getByRole('button', { name: /Ja, 3 Einladungen/ }))
    expect(api.sammeleinladungStarten).toHaveBeenCalledWith('o1', ['a', 'b', 'c'], true)
  })

  it('zeigt Fortschritt per Polling und danach das Ergebnis mit Fehlern', async () => {
    vi.mocked(api.sammeleinladungStarten).mockResolvedValue(protokoll({ anzahl_geplant: 2 }) as never)
    vi.mocked(api.sammeleinladungStatus).mockResolvedValue(protokoll({
      anzahl_geplant: 2, anzahl_versendet: 1, anzahl_fehler: 1, status: 'fertig',
      fehler: [{ person: 'Bernd B', text: 'SMTP fehlt' }],
    }) as never)
    const user = await oeffneDialog()
    await user.click(screen.getByRole('button', { name: '2 Einladungen versenden' }))
    await user.click(screen.getByRole('button', { name: /Ja, 2 Einladungen/ }))
    expect(await screen.findByText(/Versand läuft/)).toBeInTheDocument()
    expect(await screen.findByText(/Fertig: 1 von 2 versendet, 1 Fehler/, {}, { timeout: 4000 })).toBeInTheDocument()
    expect(screen.getByText(/Bernd B: SMTP fehlt/)).toBeInTheDocument()
    await waitFor(() => expect(api.sammeleinladungLaeufe).toHaveBeenCalledTimes(2))
  })

  it('zeigt den letzten Lauf unter dem Knopf', async () => {
    vi.mocked(api.sammeleinladungLaeufe).mockResolvedValue([protokoll({ anzahl_versendet: 5, status: 'fertig' })] as never)
    render(<SammeleinladungSection objektId="o1" />)
    expect(await screen.findByText(/5 versendet/)).toBeInTheDocument()
    expect(screen.getByText(/von Sabine/)).toBeInTheDocument()
  })
})
