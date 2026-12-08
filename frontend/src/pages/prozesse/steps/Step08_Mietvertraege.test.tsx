import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { Step08_Mietvertraege } from './Step08_Mietvertraege'
import { mietvertraegeApi } from '../../../api/mietvertraege'
import { personenApi } from '../../../api/personen'

vi.mock('../../../api/mietvertraege', () => ({
  mietvertraegeApi: { warnungen: vi.fn() },
}))
vi.mock('../../../api/personen', () => ({
  personenApi: { list: vi.fn() },
}))

const mockWarnungen = vi.mocked(mietvertraegeApi.warnungen)
const mockPersonen = vi.mocked(personenApi.list)
const onWeiter = vi.fn().mockResolvedValue(undefined)

const EINHEITEN = [
  { wohnungsbezeichnung: 'WE01', einheit_typ: 'Gewerbe', lage: 'EG' },
  { wohnungsbezeichnung: 'WE02', einheit_typ: 'Wohnung', lage: '1.OG' },
]

function stepsDaten(steuer: boolean | null = true, typ = 'ZH') {
  const s1: Record<string, unknown> = { objekt_typ: typ }
  if (steuer !== null) s1.umsatzsteuer_pflichtig = steuer
  return { '1': s1, '5': { einheiten: EINHEITEN } } as Record<string, unknown>
}

function renderStep(
  { steps = stepsDaten(), initialData = {}, errors = [] }:
    { steps?: Record<string, unknown>; initialData?: Record<string, unknown>; errors?: string[] } = {},
) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <Step08_Mietvertraege prozessId="p1" stepsData={steps} initialData={initialData}
        onWeiter={onWeiter} isLoading={false} errors={errors} />
    </QueryClientProvider>,
  )
}

const weiter = () => screen.getByRole('button', { name: 'Weiter' })
const erfassen = (nr: string) => screen.getByRole('button', { name: `Mietvertrag erfassen – Einheit ${nr}` })

async function mieterWaehlen(user: ReturnType<typeof userEvent.setup>) {
  await user.type(screen.getByLabelText('Mieter suchen'), 'Mus')
  await user.click(await screen.findByText('Max Muster'))
}

async function vertragErfassen(user: ReturnType<typeof userEvent.setup>, nr: string, miete = '650,00') {
  await user.click(erfassen(nr))
  await mieterWaehlen(user)
  const panel = screen.getByRole('group', { name: `Mietvertrag Einheit ${nr}` })
  await user.type(within(panel).getByLabelText(/^Beginn/), '2026-01-01')
  await user.type(within(panel).getByLabelText(/^Kaltmiete/), miete)
  await user.click(within(panel).getByRole('button', { name: 'Übernehmen' }))
}

beforeEach(() => {
  vi.clearAllMocks()
  mockWarnungen.mockResolvedValue({ warnungen: [] })
  mockPersonen.mockResolvedValue([
    { id: 'p-1', name: 'Max Muster', email: 'max@example.org' },
  ] as never)
})

describe('Step08_Mietvertraege — Erfassen und Entfernen', () => {
  it('leerer Schritt ist erlaubt: Weiter sendet eine leere Vertragsliste', async () => {
    const user = userEvent.setup()
    renderStep()
    expect(screen.getAllByText('leerstehend')).toHaveLength(2)
    await user.click(weiter())
    expect(onWeiter).toHaveBeenCalledWith({ vertraege: [] })
  })

  it('erfasst einen Mietvertrag und sendet ihn im Backend-Format in steps_data', async () => {
    const user = userEvent.setup()
    renderStep()
    await vertragErfassen(user, 'WE01')

    expect(screen.queryByRole('group', { name: 'Mietvertrag Einheit WE01' })).not.toBeInTheDocument()
    expect(screen.getByText('Max Muster')).toBeInTheDocument()
    expect(screen.getAllByText('leerstehend')).toHaveLength(1)
    expect(screen.getByRole('button', { name: 'Mietvertrag bearbeiten – Einheit WE01' })).toBeInTheDocument()

    await user.click(weiter())
    expect(onWeiter).toHaveBeenCalledWith({
      vertraege: [{
        einheit_nr: 'WE01', person_id: 'p-1', person_name: 'Max Muster',
        beginn: '2026-01-01', ende: null, vertragsabschluss: null, kuendigungsverzicht_bis: null,
        kaltmiete: '650.00', nebenkosten_vorauszahlung: '0', kaution: '0',
        umsatzsteuer_option: false, staffeln: [],
      }],
    })
  })

  it('Pflichtfelder fehlen: Hinweise, nichts wird übernommen', async () => {
    const user = userEvent.setup()
    renderStep()
    await user.click(erfassen('WE01'))
    await user.click(screen.getByRole('button', { name: 'Übernehmen' }))
    expect(screen.getByText('Bitte einen Mieter wählen.')).toBeInTheDocument()
    expect(screen.getByText('Bitte den Vertragsbeginn angeben.')).toBeInTheDocument()
    expect(screen.getByText('Bitte die Kaltmiete (Anfangsmiete) angeben.')).toBeInTheDocument()
    expect(screen.getByRole('group', { name: 'Mietvertrag Einheit WE01' })).toBeInTheDocument()
  })

  it('Entfernen nimmt den Vertrag wieder heraus (Einheit wird leerstehend)', async () => {
    const user = userEvent.setup()
    renderStep()
    await vertragErfassen(user, 'WE01')
    await user.click(screen.getByRole('button', { name: 'Mietvertrag entfernen – Einheit WE01' }))
    expect(screen.getAllByText('leerstehend')).toHaveLength(2)
    await user.click(weiter())
    expect(onWeiter).toHaveBeenCalledWith({ vertraege: [] })
  })

  it('Bearbeiten öffnet die gespeicherten Werte vor, Abbrechen verwirft Änderungen', async () => {
    const user = userEvent.setup()
    renderStep()
    await vertragErfassen(user, 'WE01', '650,00')
    await user.click(screen.getByRole('button', { name: 'Mietvertrag bearbeiten – Einheit WE01' }))
    const panel = screen.getByRole('group', { name: 'Mietvertrag Einheit WE01' })
    const miete = within(panel).getByLabelText(/^Kaltmiete/)
    expect(miete).toHaveValue('650,00')
    await user.clear(miete)
    await user.type(miete, '999')
    await user.click(within(panel).getByRole('button', { name: 'Abbrechen' }))
    await user.click(weiter())
    expect(onWeiter.mock.calls[0][0].vertraege[0].kaltmiete).toBe('650.00')
  })

  it('Weiter ist gesperrt, solange ein Vertrag geöffnet ist', async () => {
    const user = userEvent.setup()
    renderStep()
    await user.click(erfassen('WE02'))
    expect(weiter()).toBeDisabled()
    await user.click(screen.getByRole('button', { name: 'Abbrechen' }))
    expect(weiter()).toBeEnabled()
  })

  it('Staffel, Verzicht und USt-Option (Objekt mit Steuer) landen im Payload', async () => {
    const user = userEvent.setup()
    renderStep()
    await user.click(erfassen('WE01'))
    await mieterWaehlen(user)
    const panel = screen.getByRole('group', { name: 'Mietvertrag Einheit WE01' })
    await user.type(within(panel).getByLabelText(/^Beginn/), '2026-01-01')
    await user.type(within(panel).getByLabelText(/^Kaltmiete/), '1.000,50')
    await user.click(within(panel).getByRole('button', { name: 'Staffelstufe hinzufügen' }))
    await user.type(within(panel).getByLabelText('Staffel 1 gültig ab'), '2027-01-01')
    await user.type(within(panel).getByLabelText('Staffel 1 Kaltmiete'), '1100')
    await user.type(within(panel).getByLabelText('Kündigungsverzicht bis'), '2029-12-31')
    await user.click(within(panel).getByLabelText(/Umsatzsteuer-Option/))
    await user.click(within(panel).getByRole('button', { name: 'Übernehmen' }))

    expect(screen.getByText('USt-Option: Ja (19,00 %)')).toBeInTheDocument()
    expect(screen.getByText('Kündigungsverzicht bis 2029-12-31')).toBeInTheDocument()
    expect(screen.getByText('1 Staffelstufe(n)')).toBeInTheDocument()

    await user.click(weiter())
    expect(onWeiter).toHaveBeenCalledWith({
      vertraege: [expect.objectContaining({
        einheit_nr: 'WE01', kaltmiete: '1000.50', umsatzsteuer_option: true, ust_satz: '19.00',
        kuendigungsverzicht_bis: '2029-12-31',
        staffeln: [{ gueltig_ab: '2027-01-01', kaltmiete: '1100' }],
      })],
    })
  })

  it('Backend-Fehler des Schritts werden angezeigt', () => {
    renderStep({ errors: ['Einheit WE01: Bitte einen Mieter wählen.'] })
    expect(screen.getByText('Einheit WE01: Bitte einen Mieter wählen.')).toBeInTheDocument()
  })
})

describe('Step08_Mietvertraege — Gate F2 (USt-Option)', () => {
  it('Objekt ohne Steuer: USt-Option nicht wählbar', async () => {
    const user = userEvent.setup()
    renderStep({ steps: stepsDaten(false) })
    await user.click(erfassen('WE01'))
    expect(screen.getByLabelText(/Umsatzsteuer-Option/)).toBeDisabled()
    expect(screen.getByText(/Das Objekt ist „ohne Steuer“ geführt/)).toBeInTheDocument()
  })

  it('Objekt mit Steuer: USt-Option wählbar', async () => {
    const user = userEvent.setup()
    renderStep({ steps: stepsDaten(true, 'SEV') })
    await user.click(erfassen('WE01'))
    expect(screen.getByLabelText(/Umsatzsteuer-Option/)).toBeEnabled()
  })

  it('gespeicherte USt-Option wird bei Objekt ohne Steuer nicht gesendet', async () => {
    const user = userEvent.setup()
    const gespeichert = {
      vertraege: [{
        einheit_nr: 'WE01', person_id: 'p-1', person_name: 'Max Muster', beginn: '2026-01-01',
        ende: null, kaltmiete: '500.00', nebenkosten_vorauszahlung: '0', kaution: '0',
        umsatzsteuer_option: true, ust_satz: '19.00', staffeln: [],
      }],
    }
    renderStep({ steps: stepsDaten(false), initialData: gespeichert })
    expect(screen.getByText(/eine erfasste Umsatzsteuer-Option wird nicht übernommen/)).toBeInTheDocument()
    await user.click(weiter())
    const gesendet = onWeiter.mock.calls[0][0].vertraege[0]
    expect(gesendet.umsatzsteuer_option).toBe(false)
    expect(gesendet).not.toHaveProperty('ust_satz', '19.00')
  })
})

describe('Step08_Mietvertraege — Entwürfe', () => {
  it('lädt gespeicherte Verträge, ignoriert fremde Einheiten', async () => {
    const user = userEvent.setup()
    renderStep({
      initialData: {
        vertraege: [
          { einheit_nr: 'WE02', person_id: 'p-1', person_name: 'Max Muster', beginn: '2026-02-01',
            ende: null, kaltmiete: '480.00', nebenkosten_vorauszahlung: '0', kaution: '0',
            umsatzsteuer_option: false, staffeln: [] },
          { einheit_nr: 'GIBTS-NICHT', person_id: 'p-1', person_name: 'Max Muster', beginn: '2026-02-01',
            kaltmiete: '1.00', nebenkosten_vorauszahlung: '0', kaution: '0', umsatzsteuer_option: false, staffeln: [] },
        ],
      },
    })
    expect(screen.getByText('Max Muster')).toBeInTheDocument()
    expect(screen.getAllByText('leerstehend')).toHaveLength(1)
    await user.click(weiter())
    expect(onWeiter.mock.calls[0][0].vertraege).toHaveLength(1)
    expect(onWeiter.mock.calls[0][0].vertraege[0].einheit_nr).toBe('WE02')
  })

  it('verwirft Einträge im alten Eigentümer-Format mit Hinweis und sendet sie nicht', async () => {
    const user = userEvent.setup()
    renderStep({
      initialData: {
        vertraege: [{
          einheit_nr: 'WE01', person_id: 'p-1', person_name: 'Max Muster', beginn: '2026-01-01',
          hausgeld_eintraege: [{ abrechnungsart_code: '900', betrag: '250' }],
        }],
      },
    })
    expect(screen.getByText(/Eigentümer-\/Hausgeld-Daten/)).toBeInTheDocument()
    expect(screen.getAllByText('leerstehend')).toHaveLength(2)
    await user.click(weiter())
    expect(onWeiter).toHaveBeenCalledWith({ vertraege: [] })
  })
})
