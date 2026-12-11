import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, within, waitFor, fireEvent } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { AxiosError } from 'axios'
import { MietvertragMandat, MANDAT_SEQUENZ_HINWEIS } from './MietvertragMandat'
import { mietMandatApi } from '../../api/mietMandat'
import type { Mietvertrag } from '../../api/mietvertraege'

vi.mock('../../api/mietMandat', () => ({
  mietMandatApi: { create: vi.fn(), deaktivieren: vi.fn(), list: vi.fn() },
}))
vi.mock('../../api/client', () => ({
  default: { get: vi.fn().mockResolvedValue({ data: { valid: true, bic: 'COBADEFFXXX', bank_name: 'Commerzbank' } }) },
}))

const mCreate = vi.mocked(mietMandatApi.create)
const mDeakt = vi.mocked(mietMandatApi.deaktivieren)

const IBAN = 'DE89370400440532013000'

function vertrag(patch: Partial<Mietvertrag> = {}): Mietvertrag {
  return {
    id: 'mv-1', einheit: 'e-1', mieter: 'p-1', beginn: '2025-01-01', ende: null,
    kaltmiete: '500.00', nebenkosten_vorauszahlung: '0', umsatzsteuer_option: false,
    ust_satz: '19.00', kaution: '0', status: 'aktiv', vertragsnummer: 'MV-H1-0001',
    vertragsabschluss: null, kuendigungsverzicht_bis: null, staffeln: [], warnungen: [],
    personenkonto_id: 'pk-1', personenkonto_nr: '5000', mieter_name: 'Max Muster', einheit_nr: '3',
    objekt_id: 'o-1', objekt_bezeichnung: 'Haus', objekt_nummer: 'H1',
    sepa_mandat_aktiv: false, sepa_mandat: null, ...patch,
  }
}
const MIT_MANDAT = vertrag({
  sepa_mandat_aktiv: true,
  sepa_mandat: { id: 'm-1', mandatsreferenz: 'REF-0815', iban_maskiert: 'DE89 **** 3000', unterzeichnet_am: '2026-11-02', sequence_type: 'RCUR' },
})

function rendere(v: Mietvertrag) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const invalidate = vi.spyOn(qc, 'invalidateQueries')
  render(<QueryClientProvider client={qc}><MietvertragMandat vertrag={v} /></QueryClientProvider>)
  return { invalidate }
}

function axiosFehler(error: string) {
  const e = new AxiosError('Request failed with status code 400')
  e.response = { status: 400, data: { error }, statusText: '', headers: {}, config: {} as never }
  return e
}

beforeEach(() => {
  vi.clearAllMocks()
  mCreate.mockResolvedValue({} as never)
  mDeakt.mockResolvedValue({} as never)
})

describe('MietvertragMandat — Anzeige', () => {
  it('ohne Mandat: "kein Mandat" und Aktion "Mandat erfassen"', () => {
    rendere(vertrag())
    expect(screen.getByText(/SEPA-Mandat: kein Mandat/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Mandat erfassen' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Mandat deaktivieren' })).not.toBeInTheDocument()
  })

  it('mit Mandat: aktiv mit Referenz und maskierter IBAN, Aktion "Mandat deaktivieren"', () => {
    rendere(MIT_MANDAT)
    expect(screen.getByText('aktiv')).toBeInTheDocument()
    expect(screen.getByText(/REF-0815, DE89 \*\*\*\* 3000, 02\.11\.2026/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Mandat deaktivieren' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Mandat erfassen' })).not.toBeInTheDocument()
  })

  it('Antwort ohne sepa_mandat-Felder (alter Stand): wie "kein Mandat"', () => {
    const v = vertrag(); delete v.sepa_mandat_aktiv; delete v.sepa_mandat
    rendere(v)
    expect(screen.getByText(/kein Mandat/)).toBeInTheDocument()
  })

  it('Mandat zeigt die Sequenz: RCUR als Folgelastschrift', () => {
    rendere(MIT_MANDAT)
    expect(screen.getByText(/REF-0815.*Folgelastschrift \(RCUR\)/)).toBeInTheDocument()
  })

  it('FRST-Mandat: Sequenz Erstlastschrift (FRST), kein Hinweis auf fehlende Einziehbarkeit', () => {
    rendere(vertrag({
      sepa_mandat_aktiv: true,
      sepa_mandat: { id: 'm-2', mandatsreferenz: 'R2', iban_maskiert: 'DE89 **** 3000', unterzeichnet_am: '2026-11-02', sequence_type: 'FRST' },
    }))
    expect(screen.getByText(/R2.*Erstlastschrift \(FRST\)/)).toBeInTheDocument()
    expect(screen.queryByText(/nicht eingezogen/)).not.toBeInTheDocument()
  })
})

describe('MietvertragMandat — Mandat erfassen', () => {
  async function oeffne() {
    const user = userEvent.setup()
    const r = rendere(vertrag())
    await user.click(screen.getByRole('button', { name: 'Mandat erfassen' }))
    const dialog = await screen.findByRole('dialog', { name: 'SEPA-Mandat erfassen' })
    return { user, dialog, ...r }
  }

  it('Standard FRST mit Hilfetext, Unterschriftsdatum heute, Mandatsgeber = Mieter; ohne Angaben kein Speichern', async () => {
    const { user, dialog } = await oeffne()
    expect(within(dialog).getByLabelText('Sequenz')).toHaveValue('FRST')
    expect(within(dialog).getByText(MANDAT_SEQUENZ_HINWEIS)).toBeInTheDocument()
    expect(MANDAT_SEQUENZ_HINWEIS).toBe('Neue Mandate starten als Erstlastschrift (FRST); nach dem ersten erfolgreichen Einzug wird automatisch RCUR verwendet.')
    expect(within(dialog).getByLabelText('Unterschriftsdatum *')).not.toHaveValue('')
    expect(within(dialog).getByText(/Mandatsgeber: Max Muster/)).toBeInTheDocument()
    await user.click(within(dialog).getByRole('button', { name: 'Mandat speichern' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Bitte die IBAN angeben.')
    expect(mCreate).not.toHaveBeenCalled()
  })

  it('ungültige IBAN (Prüfsumme) und fehlende Referenz werden abgewiesen', async () => {
    const { user, dialog } = await oeffne()
    await user.type(within(dialog).getByPlaceholderText(/DE89/), 'DE89370400440532013001')
    await user.click(within(dialog).getByRole('button', { name: 'Mandat speichern' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Die IBAN ist ungültig')

    const feld = within(dialog).getByPlaceholderText(/DE89/)
    await user.clear(feld)
    await user.type(feld, IBAN)
    await user.click(within(dialog).getByRole('button', { name: 'Mandat speichern' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Bitte die Mandatsreferenz angeben.')
    expect(mCreate).not.toHaveBeenCalled()
  })

  it('Speichern sendet ohne Änderung explizit sequence_type FRST samt mietvertrag, person (= Mieter), Feldern', async () => {
    const { user, dialog, invalidate } = await oeffne()
    await user.type(within(dialog).getByPlaceholderText(/DE89/), IBAN)
    await user.type(within(dialog).getByLabelText('Mandatsreferenz *'), ' MV-REF-1 ')
    fireEvent.change(within(dialog).getByLabelText('Unterschriftsdatum *'), { target: { value: '2026-12-01' } })

    await user.click(within(dialog).getByRole('button', { name: 'Mandat speichern' }))
    await waitFor(() => expect(mCreate).toHaveBeenCalledTimes(1))
    expect(mCreate.mock.calls[0][0]).toMatchObject({
      mietvertrag: 'mv-1', person: 'p-1', iban: IBAN, mandatsreferenz: 'MV-REF-1',
      unterzeichnet_am: '2026-12-01', sequence_type: 'FRST', aktiv: true,
    })
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ['mietvertraege'] })
  })

  it('Auswahl RCUR wird als sequence_type RCUR gesendet', async () => {
    const { user, dialog } = await oeffne()
    await user.type(within(dialog).getByPlaceholderText(/DE89/), IBAN)
    await user.type(within(dialog).getByLabelText('Mandatsreferenz *'), 'MV-REF-2')
    await user.selectOptions(within(dialog).getByLabelText('Sequenz'), 'RCUR')
    await user.click(within(dialog).getByRole('button', { name: 'Mandat speichern' }))
    await waitFor(() => expect(mCreate).toHaveBeenCalledTimes(1))
    expect(mCreate.mock.calls[0][0]).toMatchObject({ sequence_type: 'RCUR' })
  })

  it('400-Fehler wird mehrzeilig angezeigt, Dialog bleibt offen', async () => {
    mCreate.mockRejectedValue(axiosFehler('Mandat ungültig\nReferenz bereits vergeben'))
    const { user, dialog } = await oeffne()
    await user.type(within(dialog).getByPlaceholderText(/DE89/), IBAN)
    await user.type(within(dialog).getByLabelText('Mandatsreferenz *'), 'R-1')
    await user.click(within(dialog).getByRole('button', { name: 'Mandat speichern' }))
    const alert = await within(dialog).findByRole('alert')
    expect(alert.textContent).toBe('Mandat ungültig\nReferenz bereits vergeben')
    expect(alert.className).toContain('whitespace-pre-line')
    expect(screen.getByRole('dialog')).toBeInTheDocument()
  })
})

describe('MietvertragMandat — Mandat deaktivieren', () => {
  it('verlangt Bestätigung, sendet danach die Deaktivierung', async () => {
    const user = userEvent.setup()
    const { invalidate } = rendere(MIT_MANDAT)
    await user.click(screen.getByRole('button', { name: 'Mandat deaktivieren' }))
    const dialog = await screen.findByRole('dialog', { name: 'SEPA-Mandat deaktivieren' })
    expect(mDeakt).not.toHaveBeenCalled()
    await user.click(within(dialog).getByRole('button', { name: 'Mandat deaktivieren' }))
    await waitFor(() => expect(mDeakt).toHaveBeenCalledWith('m-1'))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ['mietvertraege'] })
  })

  it('Abbrechen deaktiviert nicht; Fehler wird mehrzeilig angezeigt', async () => {
    const user = userEvent.setup()
    rendere(MIT_MANDAT)
    await user.click(screen.getByRole('button', { name: 'Mandat deaktivieren' }))
    let dialog = await screen.findByRole('dialog', { name: 'SEPA-Mandat deaktivieren' })
    await user.click(within(dialog).getByRole('button', { name: 'Abbrechen' }))
    expect(mDeakt).not.toHaveBeenCalled()

    mDeakt.mockRejectedValue(axiosFehler('Nicht möglich\nzweite Zeile'))
    await user.click(screen.getByRole('button', { name: 'Mandat deaktivieren' }))
    dialog = await screen.findByRole('dialog', { name: 'SEPA-Mandat deaktivieren' })
    await user.click(within(dialog).getByRole('button', { name: 'Mandat deaktivieren' }))
    const alert = await within(dialog).findByRole('alert')
    expect(alert.textContent).toBe('Nicht möglich\nzweite Zeile')
  })
})
