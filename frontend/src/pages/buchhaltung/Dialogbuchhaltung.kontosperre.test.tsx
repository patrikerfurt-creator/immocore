import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, within, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { AxiosError } from 'axios'
import { Dialogbuchhaltung } from './Dialogbuchhaltung'
import { buchhaltungApi } from '../../api/buchhaltung'
import { rechnungenApi } from '../../api/rechnungen'
import { wirtschaftsjahreApi } from '../../api/wirtschaftsjahre'
import { useObjektStore } from '../../stores/objekt'
import type { Konto } from '../../types'

/**
 * Stufe 5c-6b (Entscheidung B): In ZH/SEV bietet die Dialogbuchhaltung 1576/1780 nicht mehr zur Auswahl an (Soll/Haben,
 * Sachkonto-Saldovortrag, Kreditor-Ausbuchung/Gegenkonto); WEG unverändert. Backend-Fehlertexte (400) bleiben lesbar.
 */

vi.mock('../../api/buchhaltung', () => ({
  buchhaltungApi: {
    stapelListe: vi.fn(), stapelAnlegen: vi.fn(), stapelAusbuchen: vi.fn(), buchungsartenManuell: vi.fn(), buchungsarten: vi.fn(),
    konten: vi.fn(), personenkontenMitSaldo: vi.fn(), buchungen: vi.fn(), getBuchung: vi.fn(), createBuchung: vi.fn(),
    updateBuchung: vi.fn(), eBankingKreditorOPs: vi.fn(), hausgeldSollstellungen: vi.fn(),
  },
}))
vi.mock('../../api/rechnungen', () => ({ rechnungenApi: { kreditoren: vi.fn() } }))
vi.mock('../../api/wirtschaftsjahre', () => ({ wirtschaftsjahreApi: { list: vi.fn() } }))

const api = vi.mocked(buchhaltungApi)

function konto(id: string, nr: string, name: string): Konto {
  return {
    id, wirtschaftsjahr: 'wj1', wirtschaftsjahr_jahr: 2027, kontonummer: nr, kontoname: name, abrechnungsart: null,
    direktes_buchen: true, verteilerschluessel: null, kontoart: 'standard', arge_konto: false, arge_kostenart: null, aktiv: true,
  }
}

const KONTEN = [
  konto('k0', '18000', 'Bank'), konto('k1', '1776', 'Umsatzsteuer'), konto('k2', '1576', 'Vorsteuer'),
  konto('k3', '1780', 'Verrechnung Finanzamt'), konto('k4', '50100', 'Instandhaltung'), konto('k9', '90000', 'Saldovortrag'),
  konto('k5', '1650', 'Erhaltene Mietkautionen'), konto('k6', '18100', 'Kautionskonto'),
]

function rendere() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}><MemoryRouter><Dialogbuchhaltung /></MemoryRouter></QueryClientProvider>,
  )
}

function optionen(select: HTMLElement): string[] {
  return within(select).getAllByRole('option').map(o => o.textContent ?? '')
}

async function sachkontoSelects(): Promise<HTMLElement[]> {
  await waitFor(() => {
    const s = screen.getAllByRole('combobox').filter(c => optionen(c).some(t => /^— Sachkonto wählen/.test(t)))
    expect(s).toHaveLength(2)
    expect(optionen(s[0]).length).toBeGreaterThan(1)
  })
  return screen.getAllByRole('combobox').filter(c => optionen(c).some(t => /^— Sachkonto wählen/.test(t)))
}

function setzeObjekt(typ: string) {
  useObjektStore.setState({ selectedId: 'o1', selectedName: 'Haus', selectedNummer: '1', selectedTyp: typ })
}

beforeEach(() => {
  vi.clearAllMocks()
  useObjektStore.setState({ selectedId: null, selectedName: null, selectedNummer: null, selectedTyp: null })
  api.stapelListe.mockResolvedValue([])
  api.buchungsartenManuell.mockResolvedValue([])
  api.buchungsarten.mockResolvedValue([])
  api.konten.mockResolvedValue(KONTEN)
  api.personenkontenMitSaldo.mockResolvedValue([])
  api.buchungen.mockResolvedValue([])
  api.eBankingKreditorOPs.mockResolvedValue([])
  vi.mocked(rechnungenApi.kreditoren).mockResolvedValue([])
  vi.mocked(wirtschaftsjahreApi.list).mockResolvedValue([{ id: 'wj1', jahr: 2027, status: 'offen' }] as never)
})

describe('Dialogbuchhaltung — Kontosperre 1576/1780 in ZH/SEV', () => {
  it.each(['ZH', 'SEV'])('%s: Soll und Haben bieten 1576, 1650 (Mietkaution) und 1780 nicht an; übrige Konten (auch 1776, 18100) bleiben', async typ => {
    setzeObjekt(typ)
    rendere()
    const [soll, haben] = await sachkontoSelects()
    for (const sel of [soll, haben]) {
      const o = optionen(sel)
      expect(o.some(t => t.startsWith('1576'))).toBe(false)
      expect(o.some(t => t.startsWith('1780'))).toBe(false)
      expect(o.some(t => t.startsWith('1650'))).toBe(false)
      for (const nr of ['18000', '18100', '1776', '50100']) expect(o.some(t => t.startsWith(nr))).toBe(true)
    }
    expect(screen.getByTestId('konto-gesperrt-hinweis')).toHaveTextContent(/1576.*1780.*1650/)
  })

  it('WEG: Kontoauswahl unverändert (inkl. 1576/1780), kein Sperr-Hinweis', async () => {
    setzeObjekt('WEG')
    rendere()
    const [soll] = await sachkontoSelects()
    const o = optionen(soll)
    for (const nr of ['1576', '1650', '1776', '1780']) expect(o.some(t => t.startsWith(nr))).toBe(true)
    expect(screen.queryByTestId('konto-gesperrt-hinweis')).not.toBeInTheDocument()
  })

  it('Bearbeiten eines Entwurfs mit 1576: Konto wird nicht übernommen, Hinweis erscheint', async () => {
    setzeObjekt('ZH')
    api.buchungen.mockResolvedValue([{
      id: 'b1', buchungsdatum: '2027-03-01', buchungsart_kuerzel: '', soll_konto_nr: '1576', haben_konto_nr: '18000',
      buchungstext: 'Alt', betrag: '10.00', status: 'entwurf',
    }] as never)
    api.getBuchung.mockResolvedValue({
      id: 'b1', buchungsart: '', buchungsdatum: '2027-03-01', belegnr: '', buchungstext: 'Alt', betrag: '10.00',
      soll_konto: 'k2', haben_konto: 'k0',
    } as never)
    rendere()
    await userEvent.setup().click(await screen.findByTitle('Buchung bearbeiten'))
    expect(await screen.findByTestId('konto-gesperrt-edit')).toHaveTextContent(/Soll-Konto ist gesperrt.*Bitte ein anderes Konto wählen/)
    const [soll, haben] = await sachkontoSelects()
    expect(soll).toHaveValue('')
    expect(haben).toHaveValue('k0')
  })

  it('Backend-Fehler (400) beim Buchen bleibt lesbar', async () => {
    setzeObjekt('ZH')
    const e = new AxiosError('x')
    e.response = {
      status: 400, statusText: '', headers: {}, config: {} as never,
      data: { error: 'Das Verrechnungskonto Finanzamt (1780) wird nur über die Zahlung zur Voranmeldung gebucht.' },
    }
    api.createBuchung.mockRejectedValue(e)
    api.stapelAnlegen.mockResolvedValue({ id: 's1' } as never)
    const user = userEvent.setup()
    const { container } = rendere()
    const [soll, haben] = await sachkontoSelects()
    await user.selectOptions(soll, 'k0')
    await user.selectOptions(haben, 'k4')
    await user.type(container.querySelector('input[type="number"]') as HTMLElement, '10')
    await user.click(screen.getByRole('button', { name: 'Buchen' }))
    expect(await screen.findByText(/Verrechnungskonto Finanzamt \(1780\) wird nur über die Zahlung/)).toBeInTheDocument()
  })
})
