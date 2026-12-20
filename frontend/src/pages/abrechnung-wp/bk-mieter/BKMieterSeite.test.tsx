import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, within, waitFor, fireEvent } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { BKMieterSeite } from './BKMieterSeite'
import { mietBkStammdatenApi } from '../../../api/mietBkStammdaten'
import { mietBkAbrechnungApi } from '../../../api/mietBkAbrechnung'
import { wirtschaftsjahreApi } from '../../../api/wirtschaftsjahre'
import { mietvertraegeApi } from '../../../api/mietvertraege'
import { objekteApi } from '../../../api/objekte'
import { useObjektStore } from '../../../stores/objekt'
import { abrechnung, schalter, stammdaten, verbuchungsvorschau } from './bkMieter.testdaten'

vi.mock('../../../api/mietBkStammdaten', () => ({
  mietBkStammdatenApi: { stammdaten: vi.fn(), kostenarten: vi.fn().mockResolvedValue([]) },
}))
vi.mock('../../../api/mietBkAbrechnung', () => ({
  mietBkAbrechnungApi: { liste: vi.fn(), anlegen: vi.fn(), verbuchungsvorschau: vi.fn() },
}))
vi.mock('../../../api/wirtschaftsjahre', () => ({ wirtschaftsjahreApi: { list: vi.fn() } }))
vi.mock('../../../api/mietvertraege', () => ({
  mietvertraegeApi: { list: vi.fn().mockResolvedValue([]), get: vi.fn() },
  mietvertragPersonenApi: { liste: vi.fn(), anlegen: vi.fn(), loeschen: vi.fn() },
}))
vi.mock('../../../api/objekte', () => ({ objekteApi: { get: vi.fn().mockResolvedValue({ umsatzsteuer_pflichtig: false, einheiten: [] }), verteilerschluessel: vi.fn() } }))

function Ort() {
  const l = useLocation()
  return <span data-testid="ort">{l.pathname}{l.search}</span>
}
function rendere(pfad = '/abrechnung-wp/bk-mieter') {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}><MemoryRouter initialEntries={[pfad]}><BKMieterSeite /><Ort /></MemoryRouter></QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  useObjektStore.setState({ selectedId: 'o1', selectedName: 'Haus', selectedNummer: 'H1', selectedTyp: 'ZH' })
  vi.mocked(mietBkStammdatenApi.stammdaten).mockResolvedValue(stammdaten())
  vi.mocked(mietvertraegeApi.list).mockResolvedValue([])
  vi.mocked(objekteApi.get).mockResolvedValue({ umsatzsteuer_pflichtig: false, einheiten: [] } as never)
  vi.mocked(mietBkAbrechnungApi.liste).mockResolvedValue([])
  vi.mocked(mietBkAbrechnungApi.verbuchungsvorschau).mockResolvedValue(verbuchungsvorschau())
  vi.mocked(wirtschaftsjahreApi.list).mockResolvedValue([])
})

describe('BKMieterSeite', () => {
  it('ohne Objekt: Hinweis, keine Tabs, kein API-Aufruf', () => {
    useObjektStore.setState({ selectedId: null, selectedName: null, selectedNummer: null, selectedTyp: null })
    rendere()
    expect(screen.getByTestId('bk-kein-objekt')).toHaveTextContent('Bitte zuerst ein Objekt auswählen.')
    expect(screen.queryByRole('tablist')).not.toBeInTheDocument()
    expect(mietBkStammdatenApi.stammdaten).not.toHaveBeenCalled()
  })

  it('WEG: Hinweis „nur für Zinshaus- und SEV-Objekte“, kein API-Aufruf', () => {
    useObjektStore.setState({ selectedId: 'o3', selectedName: 'WEG', selectedNummer: 'W1', selectedTyp: 'WEG' })
    rendere()
    expect(screen.getByTestId('bk-nur-mietobjekt')).toHaveTextContent('nur für Zinshaus- und SEV-Objekte, nicht für WEG')
    expect(mietBkStammdatenApi.stammdaten).not.toHaveBeenCalled()
  })

  it('Standard-Tab „Abrechnungen“; Tab-Wechsel setzt ?tab=stammdaten und lädt die Stammdaten', async () => {
    const user = userEvent.setup()
    rendere()
    expect(screen.getByRole('tab', { name: 'Abrechnungen' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByTestId('bk-abrechnungen')).toBeInTheDocument()
    await user.click(screen.getByRole('tab', { name: 'Stammdaten' }))
    expect(await screen.findByTestId('bk-stammdaten')).toBeInTheDocument()
    expect(screen.getByTestId('ort')).toHaveTextContent('?tab=stammdaten')
    expect(mietBkStammdatenApi.stammdaten).toHaveBeenCalledWith('o1')
  })

  it('?tab=stammdaten öffnet direkt den Stammdaten-Tab', async () => {
    rendere('/abrechnung-wp/bk-mieter?tab=stammdaten')
    expect(await screen.findByTestId('bk-stammdaten')).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Stammdaten' })).toHaveAttribute('aria-selected', 'true')
  })

  it('Ladefehler der Stammdaten wird angezeigt', async () => {
    vi.mocked(mietBkStammdatenApi.stammdaten).mockRejectedValue({ response: { status: 400, data: { error: 'Nur ZH/SEV.' } } })
    rendere('/abrechnung-wp/bk-mieter?tab=stammdaten')
    expect(await screen.findByRole('alert')).toHaveTextContent('Nur ZH/SEV.')
  })
})


const plusTage = (tage: number) => {
  const d = new Date(`${new Date().toISOString().slice(0, 10)}T00:00:00Z`)
  d.setUTCDate(d.getUTCDate() + tage)
  return d.toISOString().slice(0, 10)
}

describe('BKAbrechnungsListe', () => {
  it('leere Liste: Hinweis mit Link zu den Stammdaten', async () => {
    rendere()
    const leer = await screen.findByTestId('bk-liste-leer')
    expect(leer).toHaveTextContent('Noch keine Abrechnung. Vorher die Stammdaten prüfen (Kostenzuordnung, Verträge).')
    expect(within(leer).getByRole('link', { name: 'Zu den Stammdaten' })).toBeInTheDocument()
    expect(mietBkAbrechnungApi.liste).toHaveBeenCalledWith('o1')
  })

  it('Liste mit Statusbadges, Fristampel, Summen und Link „Öffnen“; Vorversionen nur aufklappbar', async () => {
    const user = userEvent.setup()
    vi.mocked(mietBkAbrechnungApi.liste).mockResolvedValue([
      abrechnung({ id: 'a2025', zeitraum_von: '2025-01-01', zeitraum_bis: '2025-12-31', status: 'versendet', versendet_am: '2026-03-01T10:00:00Z', summe_kosten: '500.00' }),
      abrechnung({ id: 'a1', version: 1, status: 'ersetzt', frist_bis: '2099-01-01', ersetzt_durch: 'a2' }),
      abrechnung({ id: 'a2', version: 2, ersetzt: 'a1', status: 'berechnet', frist_bis: plusTage(10), summe_kosten: '1190.00', summe_umgelegt: '1000.00', summe_vermieteranteil: '190.00' }),
    ])
    rendere()
    const zeilen = await screen.findAllByTestId('bk-liste-zeile')
    expect(zeilen).toHaveLength(2)
    // neuester Zeitraum zuerst; maßgeblich ist die offene Version V2
    expect(zeilen[0]).toHaveTextContent('V2')
    expect(zeilen[0]).toHaveTextContent('Korrektur')
    expect(within(zeilen[0]).getByTestId('bk-status')).toHaveTextContent('Berechnet')
    expect(within(zeilen[0]).getByTestId('bk-frist')).toHaveAttribute('data-stufe', 'orange')
    expect(zeilen[0]).toHaveTextContent('1.190,00')
    expect(within(zeilen[0]).getByTestId('bk-oeffnen')).toHaveAttribute('href', '/abrechnung-wp/bk-mieter/a2')
    expect(within(zeilen[1]).getByTestId('bk-status')).toHaveTextContent('Versendet')
    expect(within(zeilen[1]).getByTestId('bk-frist')).toHaveTextContent('versendet am 01.03.2026')
    expect(screen.queryByTestId('bk-vorversion-zeile')).not.toBeInTheDocument()
    await user.click(screen.getByTestId('bk-vorversionen-toggle'))
    const vor = await screen.findByTestId('bk-vorversion-zeile')
    expect(vor).toHaveTextContent('V1')
    expect(within(vor).getByTestId('bk-status')).toHaveTextContent('Ersetzt')
    expect(within(vor).getByTestId('bk-frist')).toHaveAttribute('data-stufe', 'keine')
  })

  it('Frist abgelaufen ist rot', async () => {
    vi.mocked(mietBkAbrechnungApi.liste).mockResolvedValue([abrechnung({ frist_bis: '2020-12-31', status: 'entwurf' })])
    rendere()
    expect(await screen.findByTestId('bk-frist')).toHaveAttribute('data-stufe', 'rot')
  })

  it('Schalter gesperrt: grauer Hinweis (Hard-Lock); frei: kein Hinweis', async () => {
    vi.mocked(mietBkAbrechnungApi.liste).mockResolvedValue([abrechnung()])
    vi.mocked(mietBkAbrechnungApi.verbuchungsvorschau).mockResolvedValue(verbuchungsvorschau({
      schalter: schalter({ frei: false, folgestellen_fertig: false, grund: 'Verbuchen ist technisch gesperrt.' }),
    }))
    const { unmount } = rendere()
    expect(await screen.findByTestId('bk-verbuchen-gesperrt')).toHaveTextContent('Verbuchen ist technisch gesperrt.')
    unmount()
    vi.mocked(mietBkAbrechnungApi.verbuchungsvorschau).mockResolvedValue(verbuchungsvorschau())
    rendere()
    await screen.findByTestId('bk-liste-zeile')
    await waitFor(() => expect(mietBkAbrechnungApi.verbuchungsvorschau).toHaveBeenCalledTimes(2))
    expect(screen.queryByTestId('bk-verbuchen-gesperrt')).not.toBeInTheDocument()
  })

  describe('Neue Abrechnung', () => {
    const wjs = [
      { id: 'wj20', jahr: 2020, beginn_monat: 1, beginn_datum: '2020-01-01', ende_datum: '2020-12-31', status: 'abgeschlossen' },
      { id: 'wj21', jahr: 2021, beginn_monat: 1, beginn_datum: '2021-01-01', ende_datum: '2021-12-31', status: 'abgeschlossen' },
      { id: 'wj99', jahr: 2099, beginn_monat: 1, beginn_datum: '2099-01-01', ende_datum: '2099-12-31', status: 'offen' },
    ]
    beforeEach(() => { vi.mocked(wirtschaftsjahreApi.list).mockResolvedValue(wjs as never) })

    it('sendet das vorbelegte Wirtschaftsjahr (neuestes abgelaufenes) und wechselt zur Detailseite', async () => {
      const user = userEvent.setup()
      vi.mocked(mietBkAbrechnungApi.anlegen).mockResolvedValue({ ...abrechnung({ id: 'neu1' }), kostenpositionen: [] } as never)
      rendere()
      await user.click(await screen.findByTestId('bk-neue-abrechnung'))
      const dialog = await screen.findByRole('dialog', { name: 'Neue Abrechnung' })
      await waitFor(() => expect(within(dialog).getByLabelText('Wirtschaftsjahr')).toHaveValue('wj21'))
      await user.click(within(dialog).getByTestId('bk-neu-anlegen'))
      await waitFor(() => expect(mietBkAbrechnungApi.anlegen).toHaveBeenCalledWith('o1', { wirtschaftsjahr: 'wj21' }))
      await waitFor(() => expect(screen.getByTestId('ort')).toHaveTextContent('/abrechnung-wp/bk-mieter/neu1'))
    })

    it('abweichender Zeitraum sendet Monatserster und Monatsletzten; mehr als 12 Monate wird nicht gesendet', async () => {
      const user = userEvent.setup()
      vi.mocked(mietBkAbrechnungApi.anlegen).mockResolvedValue({ ...abrechnung({ id: 'neu2' }), kostenpositionen: [] } as never)
      rendere()
      await user.click(await screen.findByTestId('bk-neue-abrechnung'))
      const dialog = await screen.findByRole('dialog', { name: 'Neue Abrechnung' })
      await user.click(within(dialog).getByTestId('bk-neu-abweichend'))
      fireEvent.change(within(dialog).getByLabelText('Von (Monat)'), { target: { value: '2026-01' } })
      fireEvent.change(within(dialog).getByLabelText('Bis (Monat)'), { target: { value: '2027-01' } })
      await user.click(within(dialog).getByTestId('bk-neu-anlegen'))
      expect(within(dialog).getByRole('alert')).toHaveTextContent('höchstens 12 Monate')
      expect(mietBkAbrechnungApi.anlegen).not.toHaveBeenCalled()
      fireEvent.change(within(dialog).getByLabelText('Bis (Monat)'), { target: { value: '2026-02' } })
      await user.click(within(dialog).getByTestId('bk-neu-anlegen'))
      await waitFor(() => expect(mietBkAbrechnungApi.anlegen).toHaveBeenCalledWith('o1', { zeitraum_von: '2026-01-01', zeitraum_bis: '2026-02-28' }))
    })

    it('409: Text und Link „vorhandene Abrechnung öffnen“ auf die überlappende Abrechnung', async () => {
      const user = userEvent.setup()
      vi.mocked(mietBkAbrechnungApi.liste).mockResolvedValue([
        abrechnung({ id: 'a-alt', status: 'storniert', zeitraum_von: '2021-01-01', zeitraum_bis: '2021-12-31' }),
        abrechnung({ id: 'a-aktiv', status: 'verbucht', zeitraum_von: '2021-01-01', zeitraum_bis: '2021-12-31', version: 2 }),
      ])
      vi.mocked(mietBkAbrechnungApi.anlegen).mockRejectedValue({ response: { status: 409, data: { error: 'Für diesen Zeitraum gibt es bereits eine Abrechnung.' } } })
      rendere()
      await screen.findAllByTestId('bk-liste-zeile')
      await user.click(screen.getByTestId('bk-neue-abrechnung'))
      const dialog = await screen.findByRole('dialog', { name: 'Neue Abrechnung' })
      await waitFor(() => expect(within(dialog).getByLabelText('Wirtschaftsjahr')).toHaveValue('wj21'))
      await user.click(within(dialog).getByTestId('bk-neu-anlegen'))
      expect(await within(dialog).findByRole('alert')).toHaveTextContent('Für diesen Zeitraum gibt es bereits eine Abrechnung.')
      expect(within(dialog).getByTestId('bk-neu-vorhandene')).toHaveAttribute('href', '/abrechnung-wp/bk-mieter/a-aktiv')
    })
  })
})
