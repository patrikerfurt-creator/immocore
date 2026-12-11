import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, within, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { AxiosError } from 'axios'
import { MietRuecklastschriftHinweise, MIET_RL_HINWEIS_TEXT, ampelFuer } from './MietRuecklastschriftHinweise'
import { mietRuecklastschriftHinweiseApi } from '../../api/mietRuecklastschriftHinweise'
import type { MietRlHinweis, MietRlHinweisErgebnis } from '../../api/mietRuecklastschriftHinweise'

vi.mock('../../api/mietRuecklastschriftHinweise', () => ({
  mietRuecklastschriftHinweiseApi: { liste: vi.fn(), detail: vi.fn(), verwerfen: vi.fn() },
}))

const api = vi.mocked(mietRuecklastschriftHinweiseApi)

function hinweis(extra: Partial<MietRlHinweis> = {}): MietRlHinweis {
  return {
    id: 'h1', import_log_id: 'l1', objekt: { id: 'o1', bezeichnung: 'Haus A' }, konto_iban_maskiert: '…2051',
    e2e: '123456789012345', r_code: 'AM04', r_code_text: 'Guthaben auf dem Konto nicht ausreichend', r_zusatzinfo: '',
    betrag_original: '1428.00', betrag_buchung: '1428.00', gebuehr: '4.50', waehrung: 'EUR',
    buchungsdatum: '2027-03-03', valutadatum: '2027-03-03', ergebnis: 'eindeutig', ergebnis_anzeige: 'Eindeutig zugeordnet',
    begruendung: 'Genau eine Lastschrift-Zahlung passt.', status: 'offen', status_anzeige: 'Offen',
    miet_zahlung: {
      id: 'z1', belegnr: 'MZ-2027-000001', mieter_name: 'Erika Testmieterin', vertragsnummer: 'MV-1',
      betrag: '1428.00', status: 'aktiv',
    },
    sollstellung: { id: 's1', opos_nr: '123456789012345' },
    kandidaten: [], verworfen_am: null, verworfen_von_name: null, verworfen_grund: '', erstellt_am: '2027-03-03T10:00:00Z',
    ...extra,
  }
}

function rendere(objektId?: string | null) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MietRuecklastschriftHinweise objektId={objektId} />
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.resetAllMocks()
})

describe('ampelFuer', () => {
  it('ordnet jedes Ergebnis einer Farbe zu', () => {
    const erwartet: Record<MietRlHinweisErgebnis, string> = {
      eindeutig: 'gruen', betrag_abweichend: 'gelb', mehrdeutig: 'gelb',
      bereits_zurueckgegeben: 'grau', storniert: 'grau', doppelt: 'grau', keine_lastschrift: 'rot',
    }
    for (const [ergebnis, farbe] of Object.entries(erwartet)) {
      expect(ampelFuer(ergebnis as MietRlHinweisErgebnis)).toBe(farbe)
    }
  })
})

describe('MietRuecklastschriftHinweise', () => {
  it('zeigt den festen Hinweistext, auch ohne Daten', async () => {
    api.liste.mockResolvedValue([])
    rendere()
    expect(screen.getByTestId('miet-rl-festtext')).toHaveTextContent(MIET_RL_HINWEIS_TEXT)
    expect(MIET_RL_HINWEIS_TEXT).toBe(
      'Hinweis – es wurde nichts gebucht. Eine Rücklastschrift wird erst gebucht, wenn Sie sie über „Bestätigen“ ausdrücklich bestätigen.',
    )
    expect(await screen.findByText('Keine offenen Hinweise vorhanden')).toBeInTheDocument()
  })

  it('rendert Zeile mit Datum, E2E, R-Code + Klartext, Betrag, Gebühr, Zuordnung, Begründung', async () => {
    api.liste.mockResolvedValue([hinweis()])
    rendere()
    const zeile = await screen.findByTestId('miet-rl-zeile-h1')
    expect(zeile).toHaveTextContent('03.03.2027')
    expect(zeile).toHaveTextContent('123456789012345')
    expect(zeile).toHaveTextContent('AM04')
    expect(zeile).toHaveTextContent('Guthaben auf dem Konto nicht ausreichend')
    expect(zeile.textContent).toMatch(/1\.428,00\s*€/)
    expect(zeile.textContent).toMatch(/4,50\s*€/)
    expect(zeile).toHaveTextContent('Erika Testmieterin · Vertrag MV-1 · MZ-2027-000001')
    expect(zeile).toHaveTextContent('Genau eine Lastschrift-Zahlung passt.')
    expect(within(zeile).getByTestId('ampel')).toHaveAttribute('data-ampel', 'gruen')
    // IBAN/Rohdaten werden nicht angezeigt
    expect(zeile.textContent).not.toMatch(/DE\d{2}/)
  })

  it('Ampelfarbe je Ergebnis in der Tabelle', async () => {
    api.liste.mockResolvedValue([
      hinweis({ id: 'a', ergebnis: 'eindeutig' }),
      hinweis({ id: 'b', ergebnis: 'betrag_abweichend', ergebnis_anzeige: 'Betrag weicht ab' }),
      hinweis({ id: 'c', ergebnis: 'mehrdeutig', miet_zahlung: null }),
      hinweis({ id: 'd', ergebnis: 'keine_lastschrift', miet_zahlung: null, sollstellung: null }),
      hinweis({ id: 'e', ergebnis: 'doppelt', miet_zahlung: null }),
      hinweis({ id: 'f', ergebnis: 'storniert' }),
      hinweis({ id: 'g', ergebnis: 'bereits_zurueckgegeben' }),
    ])
    rendere()
    await screen.findByTestId('miet-rl-zeile-a')
    const farbe = (id: string) => within(screen.getByTestId(`miet-rl-zeile-${id}`)).getByTestId('ampel').getAttribute('data-ampel')
    expect(['a', 'b', 'c', 'd', 'e', 'f', 'g'].map(farbe)).toEqual(['gruen', 'gelb', 'gelb', 'rot', 'grau', 'grau', 'grau'])
  })

  it('mehrdeutig: zeigt die Kandidaten statt einer Zuordnung', async () => {
    api.liste.mockResolvedValue([hinweis({
      ergebnis: 'mehrdeutig', miet_zahlung: null,
      kandidaten: [
        { zahlung_id: 'z1', belegnr: 'MZ-2027-000001', vertragsnummer: 'MV-1', betrag: '1428.00', status: 'aktiv', einzugsdatum: '2027-02-28', in_frage: true },
        { zahlung_id: 'z2', belegnr: 'MZ-2027-000002', vertragsnummer: 'MV-1', betrag: '1428.00', status: 'aktiv', einzugsdatum: '2027-03-28', in_frage: true },
      ],
    })])
    rendere()
    const zeile = await screen.findByTestId('miet-rl-zeile-h1')
    expect(zeile).toHaveTextContent('2 Kandidaten')
    expect(zeile).toHaveTextContent('MZ-2027-000001')
    expect(zeile).toHaveTextContent('MZ-2027-000002')
  })

  it('Filter: Standard offen, Wechsel auf verworfen lädt neu; Objekt wird übergeben', async () => {
    const user = userEvent.setup()
    api.liste.mockResolvedValue([])
    rendere('o1')
    await waitFor(() => expect(api.liste).toHaveBeenCalledWith({ status: 'offen', objekt: 'o1' }))
    api.liste.mockResolvedValue([hinweis({
      status: 'verworfen', status_anzeige: 'Verworfen', verworfen_grund: 'Fehlalarm der Bank',
    })])
    await user.selectOptions(screen.getByLabelText('Status'), 'verworfen')
    await waitFor(() => expect(api.liste).toHaveBeenCalledWith({ status: 'verworfen', objekt: 'o1' }))
    const zeile = await screen.findByTestId('miet-rl-zeile-h1')
    expect(zeile).toHaveTextContent('Verworfen: Fehlalarm der Bank')
    expect(within(zeile).queryByRole('button', { name: 'Verwerfen' })).not.toBeInTheDocument()
  })

  it('ohne Objekt wird kein objekt-Filter gesendet', async () => {
    api.liste.mockResolvedValue([])
    rendere(null)
    await waitFor(() => expect(api.liste).toHaveBeenCalledWith({ status: 'offen' }))
  })

  it('Verwerfen: Grund ist Pflicht, Senden mit getrimmtem Grund, danach Neuladen', async () => {
    const user = userEvent.setup()
    api.liste.mockResolvedValue([hinweis()])
    api.verwerfen.mockResolvedValue(hinweis({ status: 'verworfen' }))
    rendere()
    await user.click(await screen.findByRole('button', { name: 'Verwerfen' }))
    const dialog = screen.getByRole('dialog', { name: 'Hinweis verwerfen' })
    const ok = within(dialog).getByRole('button', { name: 'Verwerfen' })
    expect(ok).toBeDisabled()
    await user.type(within(dialog).getByLabelText('Grund (Pflicht)'), '   ')
    expect(ok).toBeDisabled()
    await user.type(within(dialog).getByLabelText('Grund (Pflicht)'), 'Fehlalarm der Bank ')
    expect(ok).toBeEnabled()
    api.liste.mockResolvedValue([])
    await user.click(ok)
    await waitFor(() => expect(api.verwerfen).toHaveBeenCalledWith('h1', 'Fehlalarm der Bank'))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    await waitFor(() => expect(api.liste.mock.calls.length).toBeGreaterThan(1))
  })

  it('Abbrechen sendet nichts', async () => {
    const user = userEvent.setup()
    api.liste.mockResolvedValue([hinweis()])
    rendere()
    await user.click(await screen.findByRole('button', { name: 'Verwerfen' }))
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Abbrechen' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(api.verwerfen).not.toHaveBeenCalled()
  })

  it('Backend-Fehler (409) wird im Dialog angezeigt, Dialog bleibt offen', async () => {
    const user = userEvent.setup()
    api.liste.mockResolvedValue([hinweis()])
    const err = new AxiosError('x', '409', undefined, undefined, {
      status: 409, statusText: 'Conflict', headers: {}, config: {} as never,
      data: { error: "Der Hinweis hat den Status 'Verworfen' und kann nur im Status 'Offen' verworfen werden." },
    })
    api.verwerfen.mockRejectedValue(err)
    rendere()
    await user.click(await screen.findByRole('button', { name: 'Verwerfen' }))
    const dialog = screen.getByRole('dialog')
    await user.type(within(dialog).getByLabelText('Grund (Pflicht)'), 'Test')
    await user.click(within(dialog).getByRole('button', { name: 'Verwerfen' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent("kann nur im Status 'Offen' verworfen werden")
  })
})
