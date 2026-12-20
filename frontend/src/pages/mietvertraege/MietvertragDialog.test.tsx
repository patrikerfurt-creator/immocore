import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor, fireEvent } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MietvertragDialog } from './MietvertragDialog'
import { mietvertraegeApi, type Mietvertrag } from '../../api/mietvertraege'
import { personenApi } from '../../api/personen'

vi.mock('../../api/mietvertraege', () => ({
  mietvertraegeApi: { create: vi.fn(), update: vi.fn(), warnungen: vi.fn() },
  mietvertragPersonenApi: { liste: vi.fn().mockResolvedValue([]), anlegen: vi.fn(), loeschen: vi.fn() },
}))
// Betriebskosten-Abschnitt der Maske (Stufe 6e): Kostenarten für die Auswahl.
vi.mock('../../api/mietBkStammdaten', () => ({ mietBkStammdatenApi: { kostenarten: vi.fn().mockResolvedValue([]) } }))
vi.mock('../../api/personen', () => ({
  personenApi: { list: vi.fn() },
}))

const mockCreate = vi.mocked(mietvertraegeApi.create)
const mockUpdate = vi.mocked(mietvertraegeApi.update)
const mockWarnungen = vi.mocked(mietvertraegeApi.warnungen)
const mockPersonen = vi.mocked(personenApi.list)

const EINHEIT = { id: 'e-1', einheit_nr: '3' }

function gespeichert(patch: Partial<Mietvertrag> = {}): Mietvertrag {
  return {
    id: 'mv-1', einheit: 'e-1', mieter: 'p-1', beginn: '2025-01-01', ende: null,
    kaltmiete: '500.00', nebenkosten_vorauszahlung: '0', umsatzsteuer_option: false,
    ust_satz: '19.00', kaution: '0', status: 'aktiv', vertragsnummer: 'MV-H1-0001',
    vertragsabschluss: null, kuendigungsverzicht_bis: null, staffeln: [], warnungen: [],
    personenkonto_id: null, personenkonto_nr: null, mieter_name: 'Max Muster', einheit_nr: '3',
    objekt_id: 'o-1', objekt_bezeichnung: 'Haus', objekt_nummer: 'H1', ...patch,
  }
}

function renderDialog(props: Partial<Parameters<typeof MietvertragDialog>[0]> = {}) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const onClose = vi.fn()
  const onGespeichert = vi.fn()
  render(
    <QueryClientProvider client={qc}>
      <MietvertragDialog einheit={EINHEIT} objektUmsatzsteuerPflichtig={true}
        onClose={onClose} onGespeichert={onGespeichert} {...props} />
    </QueryClientProvider>,
  )
  return { onClose, onGespeichert }
}

async function mieterWaehlen(user: ReturnType<typeof userEvent.setup>) {
  await user.type(screen.getByLabelText('Mieter suchen'), 'Mus')
  await user.click(await screen.findByText('Max Muster'))
}

beforeEach(() => {
  vi.clearAllMocks()
  mockWarnungen.mockResolvedValue({ warnungen: [] })
  mockPersonen.mockResolvedValue([
    { id: 'p-1', name: 'Max Muster', email: 'max@example.org' },
  ] as never)
})

describe('MietvertragDialog — Anlegen', () => {
  it('sendet Einheit, Mieter und normalisierte Felder; schließt ohne Warnungen', async () => {
    const user = userEvent.setup()
    mockCreate.mockResolvedValue(gespeichert())
    const { onClose, onGespeichert } = renderDialog()
    await mieterWaehlen(user)
    fireEvent.change(screen.getByLabelText('Beginn *'), { target: { value: '2025-01-01' } })
    await user.type(screen.getByLabelText('Kaltmiete (Anfangsmiete) *'), '1.200,50')
    await user.type(screen.getByLabelText('Kaution'), '3600')
    await user.click(screen.getByRole('button', { name: 'Speichern' }))

    await waitFor(() => expect(mockCreate).toHaveBeenCalledTimes(1))
    expect(mockCreate).toHaveBeenCalledWith({
      einheit: 'e-1', mieter: 'p-1',
      beginn: '2025-01-01', ende: null, vertragsabschluss: null, kuendigungsverzicht_bis: null,
      kaltmiete: '1200.50', nebenkosten_vorauszahlung: '0', kaution: '3600',
      umsatzsteuer_option: false, staffeln: [],
    })
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    expect(onGespeichert).toHaveBeenCalled()
  })

  it('verlangt Mieter, Beginn und Kaltmiete ohne API-Aufruf', async () => {
    const user = userEvent.setup()
    renderDialog()
    await user.click(screen.getByRole('button', { name: 'Speichern' }))
    expect(mockCreate).not.toHaveBeenCalled()
    expect(screen.getByText('Bitte einen Mieter wählen.')).toBeInTheDocument()
    expect(screen.getByText('Bitte den Vertragsbeginn angeben.')).toBeInTheDocument()
    expect(screen.getByText('Bitte die Kaltmiete (Anfangsmiete) angeben.')).toBeInTheDocument()
  })

  it('zeigt Backend-Warnungen nach dem Speichern und schließt erst auf Klick', async () => {
    const user = userEvent.setup()
    mockCreate.mockResolvedValue(gespeichert({ warnungen: ['Option auf einer Wohnung gesetzt.'] }))
    const { onClose } = renderDialog()
    await mieterWaehlen(user)
    fireEvent.change(screen.getByLabelText('Beginn *'), { target: { value: '2025-01-01' } })
    await user.type(screen.getByLabelText('Kaltmiete (Anfangsmiete) *'), '500')
    await user.click(screen.getByRole('button', { name: 'Speichern' }))

    const box = await screen.findByRole('status', { name: 'Hinweise zum gespeicherten Mietvertrag' })
    expect(box).toHaveTextContent('Option auf einer Wohnung gesetzt.')
    expect(screen.getByText(/MV-H1-0001 wurde gespeichert/)).toBeInTheDocument()
    expect(onClose).not.toHaveBeenCalled()
    await user.click(screen.getByRole('button', { name: 'Schließen' }))
    expect(onClose).toHaveBeenCalled()
  })

  it('stellt 400-Fehler feldgenau dar (staffeln als Liste, Verzicht, Einheit im Kopf)', async () => {
    const user = userEvent.setup()
    mockCreate.mockRejectedValue({
      response: {
        status: 400,
        data: {
          staffeln: ['Staffel ab 2025-01-01: Die Stufe muss nach dem Vertragsbeginn liegen.'],
          kuendigungsverzicht_bis: ['Der Verzicht darf nicht vor dem Beginn enden.'],
          einheit: ['Für diese Einheit existiert bereits ein aktiver Mietvertrag.'],
        },
      },
    })
    const { onClose } = renderDialog()
    await mieterWaehlen(user)
    fireEvent.change(screen.getByLabelText('Beginn *'), { target: { value: '2025-01-01' } })
    await user.type(screen.getByLabelText('Kaltmiete (Anfangsmiete) *'), '500')
    await user.click(screen.getByRole('button', { name: 'Speichern' }))

    expect(await screen.findByText('Staffel ab 2025-01-01: Die Stufe muss nach dem Vertragsbeginn liegen.')).toBeInTheDocument()
    expect(screen.getByText('Der Verzicht darf nicht vor dem Beginn enden.')).toBeInTheDocument()
    expect(screen.getByText('einheit: Für diese Einheit existiert bereits ein aktiver Mietvertrag.')).toBeInTheDocument()
    expect(onClose).not.toHaveBeenCalled()
  })

  it('USt-Option ist bei Objekt ohne Steuer gesperrt', () => {
    renderDialog({ objektUmsatzsteuerPflichtig: false })
    expect(screen.getByLabelText(/Umsatzsteuer-Option/)).toBeDisabled()
  })
})

describe('MietvertragDialog — Bearbeiten', () => {
  it('zeigt Vertragsnummer und Mieterkonto, sperrt den Mieter bei vorhandenem Konto', () => {
    renderDialog({
      vertrag: gespeichert({ personenkonto_id: 'pk-1', personenkonto_nr: '5000' }),
    })
    expect(screen.getByText('MV-H1-0001')).toBeInTheDocument()
    expect(screen.getByText('5000')).toBeInTheDocument()
    expect(screen.getByText('Max Muster')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Person entfernen' })).not.toBeInTheDocument()
    expect(screen.getByText(/Mieter und Einheit sind gesperrt/)).toBeInTheDocument()
  })

  it('ohne Konto kann der Mieter entfernt werden', () => {
    renderDialog({ vertrag: gespeichert() })
    expect(screen.getByRole('button', { name: 'Person entfernen' })).toBeInTheDocument()
  })

  it('Status != aktiv verlangt ein Ende (kein API-Aufruf)', async () => {
    const user = userEvent.setup()
    renderDialog({ vertrag: gespeichert() })
    await user.selectOptions(screen.getByLabelText('Status'), 'gekuendigt')
    await user.click(screen.getByRole('button', { name: 'Speichern' }))
    expect(mockUpdate).not.toHaveBeenCalled()
    expect(screen.getByText(/Vertragsende Pflicht/)).toBeInTheDocument()
  })

  it('PATCH mit Status, ohne Einheit; Staffeln werden mitgesendet', async () => {
    const user = userEvent.setup()
    mockUpdate.mockResolvedValue(gespeichert({ status: 'gekuendigt', ende: '2026-06-30' }))
    renderDialog({
      vertrag: gespeichert({
        staffeln: [{ id: 's1', gueltig_ab: '2026-01-01', kaltmiete: '550.00' }],
      }),
    })
    await user.selectOptions(screen.getByLabelText('Status'), 'gekuendigt')
    fireEvent.change(screen.getByLabelText('Ende *'), { target: { value: '2026-06-30' } })
    await user.click(screen.getByRole('button', { name: 'Speichern' }))

    await waitFor(() => expect(mockUpdate).toHaveBeenCalledTimes(1))
    const [id, payload] = mockUpdate.mock.calls[0]
    expect(id).toBe('mv-1')
    expect(payload).toMatchObject({
      mieter: 'p-1', status: 'gekuendigt', ende: '2026-06-30', kaltmiete: '500.00',
      staffeln: [{ gueltig_ab: '2026-01-01', kaltmiete: '550.00' }],
    })
    expect(payload).not.toHaveProperty('einheit')
  })
})

describe('MietvertragDialog — Schuldnertyp (Stufe 4d)', () => {
  async function anlegenAusfuellen(user: ReturnType<typeof userEvent.setup>) {
    await mieterWaehlen(user)
    fireEvent.change(screen.getByLabelText('Beginn *'), { target: { value: '2025-01-01' } })
    await user.type(screen.getByLabelText('Kaltmiete (Anfangsmiete) *'), '500')
  }

  it('Anlegen bei Gewerbe: Vorbelegung „Unternehmer“ (änderbar), Hinweis zu § 288 BGB, wird mitgesendet', async () => {
    const user = userEvent.setup()
    mockCreate.mockResolvedValue(gespeichert())
    renderDialog({ einheitTyp: 'Gewerbe' })
    expect(screen.getByLabelText('Schuldnertyp (Mahnwesen)')).toHaveValue('unternehmer')
    expect(screen.getByText(/§ 288 BGB: 9 Prozentpunkte/)).toBeInTheDocument()
    await anlegenAusfuellen(user)
    await user.click(screen.getByRole('button', { name: 'Speichern' }))
    await waitFor(() => expect(mockCreate).toHaveBeenCalledTimes(1))
    expect(mockCreate.mock.calls[0][0]).toMatchObject({ schuldner_typ: 'unternehmer' })
  })

  it('Anlegen bei Wohnung: Vorbelegung „Verbraucher“, Auswahl überschreibt den Vorschlag', async () => {
    const user = userEvent.setup()
    mockCreate.mockResolvedValue(gespeichert())
    renderDialog({ einheitTyp: 'Wohnung' })
    const sel = screen.getByLabelText('Schuldnertyp (Mahnwesen)')
    expect(sel).toHaveValue('verbraucher')
    await user.selectOptions(sel, 'unternehmer')
    await anlegenAusfuellen(user)
    await user.click(screen.getByRole('button', { name: 'Speichern' }))
    await waitFor(() => expect(mockCreate).toHaveBeenCalledTimes(1))
    expect(mockCreate.mock.calls[0][0]).toMatchObject({ schuldner_typ: 'unternehmer' })
  })

  it('Anlegen ohne Einheitentyp: kein Vorschlag, kein schuldner_typ im Payload', async () => {
    const user = userEvent.setup()
    mockCreate.mockResolvedValue(gespeichert())
    renderDialog()
    expect(screen.getByLabelText('Schuldnertyp (Mahnwesen)')).toHaveValue('')
    await anlegenAusfuellen(user)
    await user.click(screen.getByRole('button', { name: 'Speichern' }))
    await waitFor(() => expect(mockCreate).toHaveBeenCalledTimes(1))
    expect(mockCreate.mock.calls[0][0]).not.toHaveProperty('schuldner_typ')
  })

  it('Bearbeiten: gespeicherter Wert wird gezeigt; unverändert wird er nicht gesendet, geändert schon', async () => {
    const user = userEvent.setup()
    mockUpdate.mockResolvedValue(gespeichert({ schuldner_typ: 'unternehmer' }))
    renderDialog({ vertrag: gespeichert({ schuldner_typ: 'verbraucher' }), einheitTyp: 'Gewerbe' })
    const sel = screen.getByLabelText('Schuldnertyp (Mahnwesen)')
    expect(sel).toHaveValue('verbraucher')
    await user.click(screen.getByRole('button', { name: 'Speichern' }))
    await waitFor(() => expect(mockUpdate).toHaveBeenCalledTimes(1))
    expect(mockUpdate.mock.calls[0][1]).not.toHaveProperty('schuldner_typ')
  })

  it('Bearbeiten mit geändertem Wert sendet schuldner_typ', async () => {
    const user = userEvent.setup()
    mockUpdate.mockResolvedValue(gespeichert({ schuldner_typ: 'unternehmer' }))
    renderDialog({ vertrag: gespeichert({ schuldner_typ: 'verbraucher' }) })
    await user.selectOptions(screen.getByLabelText('Schuldnertyp (Mahnwesen)'), 'unternehmer')
    await user.click(screen.getByRole('button', { name: 'Speichern' }))
    await waitFor(() => expect(mockUpdate).toHaveBeenCalledTimes(1))
    expect(mockUpdate.mock.calls[0][1]).toMatchObject({ schuldner_typ: 'unternehmer' })
  })

  it('Bearbeiten eines Bestands ohne Schuldnertyp: nicht ungefragt vorbelegt, Vorschlag nur angeboten', async () => {
    const user = userEvent.setup()
    mockUpdate.mockResolvedValue(gespeichert())
    renderDialog({ vertrag: gespeichert({ schuldner_typ: null }), einheitTyp: 'Gewerbe' })
    expect(screen.getByLabelText('Schuldnertyp (Mahnwesen)')).toHaveValue('')
    expect(screen.getByText(/Vorschlag laut Einheitentyp: Unternehmer/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Speichern' }))
    await waitFor(() => expect(mockUpdate).toHaveBeenCalledTimes(1))
    expect(mockUpdate.mock.calls[0][1]).not.toHaveProperty('schuldner_typ')
  })

  it('zeigt einen Backend-Fehler zum Schuldnertyp am Feld', async () => {
    const user = userEvent.setup()
    mockUpdate.mockRejectedValue({ response: { status: 400, data: { schuldner_typ: ['„x“ ist keine gültige Auswahl.'] } } })
    renderDialog({ vertrag: gespeichert({ schuldner_typ: 'verbraucher' }) })
    await user.selectOptions(screen.getByLabelText('Schuldnertyp (Mahnwesen)'), 'unternehmer')
    await user.click(screen.getByRole('button', { name: 'Speichern' }))
    expect(await screen.findByText('„x“ ist keine gültige Auswahl.')).toBeInTheDocument()
  })
})

describe('MietvertragDialog — Betriebskosten, Wohnraum/Gewerbe nur per Klick (Stufe 6e, Auflage aus 6a)', () => {
  const unbestaetigt = () => gespeichert({
    mietverhaeltnis_art: 'wohnraum', mietverhaeltnis_art_bestaetigt_am: null, mietverhaeltnis_art_vorschlag: 'wohnraum',
    bk_umlage_modell: 'abrechnung',
  })

  it('PFLICHT: Speichern eines unbestätigten Vertrags ohne Klick sendet kein mietverhaeltnis_art', async () => {
    const user = userEvent.setup()
    mockUpdate.mockResolvedValue(unbestaetigt())
    renderDialog({ vertrag: unbestaetigt(), objektTyp: 'ZH' })
    expect(screen.getByTestId('bk-art-unbestaetigt')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Speichern' }))
    await waitFor(() => expect(mockUpdate).toHaveBeenCalledTimes(1))
    expect(mockUpdate.mock.calls[0][1]).not.toHaveProperty('mietverhaeltnis_art')
  })

  it('PFLICHT: nach Klick auf „Gewerbe bestätigen“ ist mietverhaeltnis_art im Payload', async () => {
    const user = userEvent.setup()
    mockUpdate.mockResolvedValue(unbestaetigt())
    renderDialog({ vertrag: unbestaetigt(), objektTyp: 'SEV' })
    await user.click(screen.getByRole('button', { name: 'Gewerbe bestätigen' }))
    expect(screen.getByTestId('bk-art-geklickt')).toHaveTextContent('Wird beim Speichern bestätigt: Gewerbe')
    await user.click(screen.getByRole('button', { name: 'Speichern' }))
    await waitFor(() => expect(mockUpdate).toHaveBeenCalledTimes(1))
    expect(mockUpdate.mock.calls[0][1]).toMatchObject({ mietverhaeltnis_art: 'gewerbe' })
  })

  it('Rückgängig nimmt den Klick zurück: wieder kein mietverhaeltnis_art', async () => {
    const user = userEvent.setup()
    mockUpdate.mockResolvedValue(unbestaetigt())
    renderDialog({ vertrag: unbestaetigt(), objektTyp: 'ZH' })
    await user.click(screen.getByRole('button', { name: 'Wohnraum bestätigen' }))
    await user.click(screen.getByRole('button', { name: 'Rückgängig' }))
    await user.click(screen.getByRole('button', { name: 'Speichern' }))
    await waitFor(() => expect(mockUpdate).toHaveBeenCalledTimes(1))
    expect(mockUpdate.mock.calls[0][1]).not.toHaveProperty('mietverhaeltnis_art')
  })

  it('Anlegen ohne Klick sendet keinerlei Betriebskostenfelder', async () => {
    const user = userEvent.setup()
    mockCreate.mockResolvedValue(gespeichert())
    renderDialog({ objektTyp: 'ZH' })
    await mieterWaehlen(user)
    fireEvent.change(screen.getByLabelText('Beginn *'), { target: { value: '2025-01-01' } })
    await user.type(screen.getByLabelText('Kaltmiete (Anfangsmiete) *'), '500')
    await user.click(screen.getByRole('button', { name: 'Speichern' }))
    await waitFor(() => expect(mockCreate).toHaveBeenCalledTimes(1))
    const payload = mockCreate.mock.calls[0][0]
    expect(payload).not.toHaveProperty('mietverhaeltnis_art')
    expect(payload).not.toHaveProperty('bk_umlage_modell')
    expect(payload).not.toHaveProperty('bk_kostenarten')
  })

  it('Backend-Sperrtext zu den Kostenarten erscheint am Feld', async () => {
    const user = userEvent.setup()
    mockUpdate.mockRejectedValue({ response: { status: 400, data: { bk_umlage_modell: ['Der Vertrag ist in einer Abrechnung enthalten.'] } } })
    renderDialog({ vertrag: unbestaetigt(), objektTyp: 'ZH' })
    await user.selectOptions(screen.getByLabelText('Betriebskosten: Umlagemodell'), 'pauschale')
    await user.click(screen.getByRole('button', { name: 'Speichern' }))
    expect(await screen.findByTestId('bk-fehler-umlage')).toHaveTextContent('in einer Abrechnung enthalten')
  })

  it('WEG-Objekt: kein Betriebskosten-Abschnitt', () => {
    renderDialog({ vertrag: unbestaetigt(), objektTyp: 'WEG' })
    expect(screen.queryByTestId('bk-felder')).not.toBeInTheDocument()
  })
})
