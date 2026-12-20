import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { GuthabenAuszahlungStornoDialog } from './GuthabenAuszahlungStornoDialog'
import { buchhaltungApi } from '../../../api/buchhaltung'
import { mietGuthabenAuszahlungApi } from '../../../api/mietGuthabenAuszahlung'
import { SCHALTER_AUS, SCHALTER_CODE_GESPERRT, SCHALTER_FREI, apiFehlerMit, auszahlung, hinweis, umsatz } from './guthabenAuszahlung.testdaten'

vi.mock('../../../api/mietGuthabenAuszahlung', () => ({ mietGuthabenAuszahlungApi: { stornieren: vi.fn() } }))
vi.mock('../../../api/buchhaltung', () => ({ buchhaltungApi: { eBankingBuchungen: vi.fn() } }))

const api = vi.mocked(mietGuthabenAuszahlungApi)
const bApi = vi.mocked(buchhaltungApi)
const onClose = vi.fn()
const GRUND = 'Fehlbuchung, Überweisung wurde nie ausgeführt'

beforeEach(() => {
  vi.resetAllMocks()
  bApi.eBankingBuchungen.mockResolvedValue([])
  api.stornieren.mockResolvedValue({ ...auszahlung({ status: 'storniert' }), warnungen: [] })
})

function rendere(schalter = SCHALTER_FREI) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const invalidate = vi.spyOn(qc, 'invalidateQueries')
  const ui = render(
    <QueryClientProvider client={qc}>
      <GuthabenAuszahlungStornoDialog auszahlung={auszahlung()} schalter={schalter} objektId="o1" onClose={onClose} />
    </QueryClientProvider>,
  )
  return { ...ui, invalidate }
}
const stornoKnopf = () => screen.getByRole('button', { name: 'Stornieren' })

describe('GuthabenAuszahlungStornoDialog', () => {
  it('zeigt Auszahlung und Hinweis; Pflichtgrund ab 10 Zeichen schaltet den Knopf frei', async () => {
    const user = userEvent.setup()
    rendere()
    expect(screen.getByTestId('ga-storno-kopf')).toHaveTextContent('MZ-2026-000009')
    expect(screen.getByTestId('ga-storno-kopf')).toHaveTextContent('50,00')
    expect(screen.getByTestId('ga-storno-hinweis')).toHaveTextContent('Quellzahlungen aktiv')
    expect(stornoKnopf()).toBeDisabled()
    await user.type(screen.getByLabelText(/Begründung/), 'neun Zeic')
    expect(stornoKnopf()).toBeDisabled()
    await user.type(screen.getByLabelText(/Begründung/), 'h')
    expect(stornoKnopf()).toBeEnabled()
  })

  it('ohne Rücklauf: stornieren mit Grund, Mieterkonto/Auszahlungen werden neu geladen, Dialog schließt', async () => {
    const user = userEvent.setup()
    const { invalidate } = rendere()
    await user.type(screen.getByLabelText(/Begründung/), GRUND)
    await user.click(stornoKnopf())
    await waitFor(() => expect(api.stornieren).toHaveBeenCalledWith('a1', { grund: GRUND }))
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ['kontoauszug'] })
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ['miet-guthaben-auszahlung'] })
  })

  it('Rücklauf: nur offene Eingänge über genau den Betrag werden angeboten und mitgesendet', async () => {
    const user = userEvent.setup()
    bApi.eBankingBuchungen.mockResolvedValue([
      umsatz({ id: 'rl1', betrag: '50.00', buchungsdatum: '2026-12-14' }),
      umsatz({ id: 'rl2', betrag: '49.00', buchungsdatum: '2026-12-14' }),
      umsatz({ id: 'aus', betrag: '-50.00' }),
    ])
    rendere()
    const sel = screen.getByLabelText(/Rücklauf der Überweisung/)
    await waitFor(() => expect(within(sel).getAllByRole('option')).toHaveLength(2))
    await user.selectOptions(sel, 'rl1')
    await user.type(screen.getByLabelText(/Begründung/), GRUND)
    await user.click(stornoKnopf())
    await waitFor(() => expect(api.stornieren).toHaveBeenCalledWith('a1', { grund: GRUND, ruecklauf_kontoumsatz: 'rl1' }))
  })

  it('Warnungen der Antwort bleiben sichtbar (Rücklauf-IBAN weicht ab); Schließen beendet', async () => {
    const user = userEvent.setup()
    api.stornieren.mockResolvedValue({
      ...auszahlung({ status: 'storniert' }),
      warnungen: [hinweis('ruecklauf_iban_abweichend', 'Die IBAN des Rücklaufs (DE99…) passt nicht zur Empfänger-IBAN der Auszahlung (DE02…2051).', 'warnung')],
    })
    rendere()
    await user.type(screen.getByLabelText(/Begründung/), GRUND)
    await user.click(stornoKnopf())
    expect(await screen.findByTestId('ga-storno-erfolg')).toHaveTextContent('wurde storniert')
    expect(screen.getByTestId('ga-warnungen')).toHaveTextContent('Rücklauf-IBAN weicht ab')
    expect(screen.getByTestId('ga-warnungen')).toHaveTextContent('passt nicht zur Empfänger-IBAN')
    expect(onClose).not.toHaveBeenCalled()
    await user.click(within(screen.getByRole('dialog')).getAllByRole('button', { name: 'Schließen' }).slice(-1)[0])
    expect(onClose).toHaveBeenCalled()
  })

  it('409 Quellzahlung nicht mehr aktiv: verständlicher Text mit Handlungshinweis, Dialog bleibt', async () => {
    const user = userEvent.setup()
    api.stornieren.mockRejectedValue(apiFehlerMit(409, {
      error: 'Eine Quellzahlung der Auszahlung ist nicht mehr aktiv (storniert oder zurückgegeben, z. B. Rücklastschrift): die Auszahlung kann nicht mehr storniert werden.',
      fehlercode: 'quelle_nicht_aktiv',
    }))
    rendere()
    await user.type(screen.getByLabelText(/Begründung/), GRUND)
    await user.click(stornoKnopf())
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('Quellzahlung')
    expect(alert).toHaveTextContent('Saldo des Mieterkontos')
    expect(onClose).not.toHaveBeenCalled()
  })

  it('409 Rücklauf auf anderem Bankkonto (400): Hinweis, welches Konto zu wählen ist', async () => {
    const user = userEvent.setup()
    api.stornieren.mockRejectedValue(apiFehlerMit(400, {
      error: 'Der Rücklauf-Eingang liegt auf einem anderen Bankkonto (18200) als die Auszahlung (18000).', fehlercode: 'ruecklauf_bank_abweichend',
    }))
    rendere()
    await user.type(screen.getByLabelText(/Begründung/), GRUND)
    await user.click(stornoKnopf())
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('18200')
    expect(alert).toHaveTextContent('demselben Bankkonto')
  })

  it.each([['Umgebungsschalter aus', SCHALTER_AUS, 'MIET_GUTHABEN_AUSZAHLUNG_AKTIV'], ['harte Code-Sperre', SCHALTER_CODE_GESPERRT, 'technisch gesperrt']])(
    'Sperre ohne Umgehung (%s): Banner mit Grund, Stornieren bleibt trotz Begründung deaktiviert',
    async (_name, schalter, text) => {
      const user = userEvent.setup()
      rendere(schalter)
      expect(screen.getByTestId('ga-sperre')).toHaveTextContent(text)
      await user.type(screen.getByLabelText(/Begründung/), GRUND)
      expect(stornoKnopf()).toBeDisabled()
      await user.click(stornoKnopf())
      expect(api.stornieren).not.toHaveBeenCalled()
    },
  )

  it('unbekannter Schalterstand (Liste noch nicht geladen) gilt als gesperrt', async () => {
    const user = userEvent.setup()
    const qc = new QueryClient()
    render(
      <QueryClientProvider client={qc}>
        <GuthabenAuszahlungStornoDialog auszahlung={auszahlung()} schalter={undefined} objektId="o1" onClose={onClose} />
      </QueryClientProvider>,
    )
    await user.type(screen.getByLabelText(/Begründung/), GRUND)
    expect(stornoKnopf()).toBeDisabled()
  })
})
