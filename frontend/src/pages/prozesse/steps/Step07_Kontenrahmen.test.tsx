import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { Step07_Kontenrahmen } from './Step07_Kontenrahmen'
import { buchhaltungApi } from '../../../api/buchhaltung'

vi.mock('../../../api/buchhaltung', () => ({
  buchhaltungApi: { musterkontenrahmen: vi.fn() },
}))

const mockMuster = vi.mocked(buchhaltungApi.musterkontenrahmen)
const onWeiter = vi.fn().mockResolvedValue(undefined)

const konto = (kontonummer: string, kontoname: string, extra: Record<string, unknown> = {}) => ({
  kontonummer, kontoname, abrechnungsart: '', direktes_buchen: false,
  verteilerschluessel: '', kontoart: 'standard', arge_konto: false, ...extra,
})

const MIETE_RAHMEN = [
  konto('1576', 'Abziehbare Vorsteuer'),
  konto('1650', 'Erhaltene Mietkautionen (Treuhand)'),
  konto('1776', 'Umsatzsteuer (Verbindlichkeit)'),
  konto('1780', 'USt-Zahllast / -Vorauszahlung'),
  konto('13700', 'Ungeklärte Posten', { direktes_buchen: true }),
  konto('41500', 'Erlöse Miete'),
  konto('41600', 'Erlöse NK-Vorauszahlung'),
]

function renderStep(
  { typ = 'WEG', initialData = {}, errors = [], steps = {} }:
    { typ?: string; initialData?: Record<string, unknown>; errors?: string[]; steps?: Record<string, unknown> } = {},
) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <Step07_Kontenrahmen prozessId="p1" stepsData={{ '1': { objekt_typ: typ }, ...steps }}
        initialData={initialData} onWeiter={onWeiter} isLoading={false} errors={errors} />
    </QueryClientProvider>,
  )
}

const weiter = () => screen.getByRole('button', { name: 'Weiter' })

beforeEach(() => {
  vi.clearAllMocks()
  mockMuster.mockResolvedValue(MIETE_RAHMEN as never)
})

describe('Step07_Kontenrahmen — Mietobjekte (ZH/SEV)', () => {
  it('ZH: lädt den Rahmen vom Endpunkt und zeigt Miete-Konten inkl. 41500', async () => {
    renderStep({ typ: 'ZH' })
    expect(await screen.findByText('Erlöse Miete')).toBeInTheDocument()
    expect(mockMuster).toHaveBeenCalledTimes(1)
    expect(mockMuster).toHaveBeenCalledWith('ZH')
    expect(screen.getByText('41500')).toBeInTheDocument()
    expect(screen.getByText('1650')).toBeInTheDocument()
    expect(screen.queryByText('41900')).not.toBeInTheDocument()
    expect(screen.getByText('Kontenrahmen Mietverwaltung')).toBeInTheDocument()
    expect(screen.getByText(/41500\/41600 \(Erlöse\)/)).toBeInTheDocument()
    expect(screen.getByText(/1776\/1576\/1780/)).toBeInTheDocument()
    expect(screen.getByText(/1650 \(Kautionen\)/)).toBeInTheDocument()
    // Zähler dynamisch = Listenlänge
    expect(screen.getByText(/Muster-Konten/)).toHaveTextContent(`${MIETE_RAHMEN.length} Muster-Konten`)
  })

  it('SEV: fragt den Endpunkt mit Typ SEV ab', async () => {
    renderStep({ typ: 'SEV' })
    await screen.findByText('Erlöse Miete')
    expect(mockMuster).toHaveBeenCalledWith('SEV')
  })

  it('Weiter ist bis zur geladenen Liste gesperrt', async () => {
    mockMuster.mockReturnValue(new Promise(() => {}) as never)
    renderStep({ typ: 'ZH' })
    expect(await screen.findByText('Kontenrahmen wird geladen…')).toBeInTheDocument()
    expect(weiter()).toBeDisabled()
  })

  it('Ladefehler: Hinweis, Weiter bleibt gesperrt', async () => {
    mockMuster.mockRejectedValue(new Error('500'))
    renderStep({ typ: 'ZH' })
    expect(await screen.findByRole('alert')).toHaveTextContent('konnte nicht geladen werden')
    expect(weiter()).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Erneut laden' })).toBeInTheDocument()
    await userEvent.setup().click(weiter())
    expect(onWeiter).not.toHaveBeenCalled()
  })

  it('Payload enthält nur Endpunkt-Nummern, keine Rücklagen-Generierung', async () => {
    const user = userEvent.setup()
    renderStep({
      typ: 'ZH',
      steps: { '5': { ruecklagenkonten: [{ reihenfolge: 1 }, { reihenfolge: 2 }] } },
    })
    await screen.findByText('Erlöse Miete')
    await user.click(weiter())
    expect(onWeiter).toHaveBeenCalledTimes(1)
    const konten = (onWeiter.mock.calls[0][0] as { konten: Array<{ kontonummer: string; aktiv: boolean }> }).konten
    expect(konten.map(k => k.kontonummer)).toEqual(MIETE_RAHMEN.map(k => k.kontonummer))
    expect(konten.every(k => k.aktiv)).toBe(true)
    expect(screen.queryByText('Generiert')).not.toBeInTheDocument()
  })

  it('Bedienung: deaktiviertes Konto landet mit aktiv=false im Payload', async () => {
    const user = userEvent.setup()
    renderStep({ typ: 'ZH' })
    await screen.findByText('Erlöse Miete')
    const zeile = screen.getByText('41600').closest('tr') as HTMLElement
    const checkboxen = zeile.querySelectorAll('input[type="checkbox"]')
    await user.click(checkboxen[1] as HTMLElement) // Spalte „Aktiv“
    await user.click(weiter())
    const konten = (onWeiter.mock.calls[0][0] as { konten: Array<{ kontonummer: string; aktiv: boolean }> }).konten
    expect(konten.find(k => k.kontonummer === '41600')?.aktiv).toBe(false)
    expect(konten.find(k => k.kontonummer === '41500')?.aktiv).toBe(true)
  })

  it('alter ZH-Entwurf mit WEG-Liste: Overrides unbekannter Nummern (41900) werden verworfen', async () => {
    const user = userEvent.setup()
    renderStep({
      typ: 'ZH',
      initialData: {
        konten: [
          { kontonummer: '41900', kontoname: 'Erlöse Hausgeld VZ', aktiv: false, direktes_buchen: true, verteilerschluessel: '010' },
          { kontonummer: '41500', kontoname: 'Erlöse Miete', aktiv: false, direktes_buchen: true, verteilerschluessel: '100' },
        ],
      },
    })
    await screen.findByText('Erlöse Miete')
    await user.click(weiter())
    const konten = (onWeiter.mock.calls[0][0] as { konten: Array<Record<string, unknown>> }).konten
    expect(konten.find(k => k.kontonummer === '41900')).toBeUndefined()
    expect(konten).toHaveLength(MIETE_RAHMEN.length)
    // Override zu einer bekannten Nummer bleibt erhalten
    expect(konten.find(k => k.kontonummer === '41500')).toMatchObject({
      aktiv: false, direktes_buchen: true, verteilerschluessel: '100',
    })
  })
})

describe('Step07_Kontenrahmen — WEG unverändert', () => {
  it('WEG: kein API-Aufruf, 70 Muster-Konten inkl. 41900, kein Mietbuchhaltungs-Hinweis', async () => {
    renderStep({ typ: 'WEG' })
    expect(mockMuster).not.toHaveBeenCalled()
    expect(screen.getByText('41900')).toBeInTheDocument()
    expect(screen.getByText(/Muster-Konten/)).toHaveTextContent('70 Muster-Konten')
    expect(screen.queryByText('Kontenrahmen Mietverwaltung')).not.toBeInTheDocument()
    expect(screen.queryByText('41500')).not.toBeInTheDocument()
    expect(screen.getAllByRole('row')).toHaveLength(71) // Kopfzeile + 70
  })

  it('WEG: Payload mit 70 Konten plus generierten Rücklagen-Konten', async () => {
    const user = userEvent.setup()
    renderStep({ typ: 'WEG', steps: { '5': { ruecklagenkonten: [{ reihenfolge: 2 }] } } })
    expect(screen.getByText(/generierte Rücklagen-Konten/)).toBeInTheDocument()
    await user.click(weiter())
    const konten = (onWeiter.mock.calls[0][0] as { konten: Array<{ kontonummer: string }> }).konten
    expect(konten).toHaveLength(73)
    expect(mockMuster).not.toHaveBeenCalled()
  })

  it('ohne Objekttyp (Altentwurf): verhält sich wie WEG', () => {
    const qc = new QueryClient()
    render(
      <QueryClientProvider client={qc}>
        <Step07_Kontenrahmen prozessId="p1" stepsData={{}} initialData={{}}
          onWeiter={onWeiter} isLoading={false} errors={[]} />
      </QueryClientProvider>,
    )
    expect(mockMuster).not.toHaveBeenCalled()
    expect(screen.getByText('41900')).toBeInTheDocument()
  })
})
