import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import Aktenansicht, { gruppenSchluessel, nachJahr } from './Aktenansicht'
import { aktenApi, type Akte, type AktenDokument, type RegisterGruppe } from '../../api/akten'

vi.mock('../../api/akten', async (orig) => {
  const echt = await orig<typeof import('../../api/akten')>()
  return {
    ...echt,
    aktenApi: {
      sammelEinsortieren: vi.fn(),
      einsortieren: vi.fn(),
      registervorschlag: vi.fn(),
      unterregisterAnlegen: vi.fn(),
    },
  }
})
vi.mock('../../api/dokumente', () => ({
  dokumenteApi: { openDatei: vi.fn(), openMailVorschau: vi.fn() },
}))

const mockSammel = vi.mocked(aktenApi.sammelEinsortieren)

function dok(id: string, jahr: number | null, extra: Partial<AktenDokument> = {}): AktenDokument {
  return {
    id, dateiname: `${id}.pdf`, titel: '', anzeigename: `Dokument ${id}`,
    dokument_typ: 'sonstiges', kategorie: 'Test', beschreibung: '',
    dokument_datum: jahr ? `${jahr}-06-01` : null, hochgeladen_am: '2026-12-01T10:00:00Z',
    version: 1, ist_mail: false, herkunft: 'Objekt', jahr,
    register_quelle: '', register_bezeichnung: '', ...extra,
  }
}

function gruppe(extra: Partial<RegisterGruppe>): RegisterGruppe {
  const dokumente = extra.dokumente ?? []
  return {
    register_id: null, art: 'register', code: '', bezeichnung: '', pfad: '',
    ebene: 0, objektspezifisch: false, hinweis: '', ...extra,
    dokumente, anzahl: dokumente.length,
  }
}

const AKTE: Akte = {
  titel: 'Hausakte', aktenart: 'haus', anzahl_dokumente: 5,
  register: [
    gruppe({ register_id: 'r19', code: '19', bezeichnung: 'Abrechnung / Wirtschaftsplan',
             dokumente: [dok('a', 2024), dok('b', 2025), dok('c', 2025, { register_quelle: 'regel' })] }),
    gruppe({ register_id: 'r06', code: '06', bezeichnung: 'Versicherung' }),
    gruppe({ art: 'ohne_register', bezeichnung: 'Ohne Register', dokumente: [dok('d', 2026)] }),
    gruppe({ art: 'andere_akte', bezeichnung: 'In anderer Akte einsortiert',
             dokumente: [dok('e', 2025, { register_bezeichnung: 'WE01 Wirtschaftsplan / Abrechnung (Einzel)' })] }),
  ],
}

function renderAkte(akte = AKTE) {
  const onReload = vi.fn()
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={qc}>
      <Aktenansicht akte={akte} aktenart="haus" objektId="o1" kontextKey="o1" onReload={onReload} />
    </QueryClientProvider>,
  )
  return { onReload }
}

beforeEach(() => { vi.clearAllMocks() })

describe('Hilfsfunktionen', () => {
  it('unterscheidet die beiden Sammelgruppen ohne register_id', () => {
    const [, , ohne, andere] = AKTE.register
    expect(gruppenSchluessel(ohne)).toBe('ohne_register')
    expect(gruppenSchluessel(andere)).toBe('andere_akte')
    expect(gruppenSchluessel(AKTE.register[0])).toBe('r19')
  })

  it('gruppiert nach Jahr, neueste zuerst, ohne Jahr ans Ende', () => {
    const jahre = nachJahr([dok('x', 2023), dok('y', null), dok('z', 2025), dok('w', 2023)])
    expect(jahre.map(j => j.jahr)).toEqual([2025, 2023, null])
    expect(jahre[1].dokumente.map(d => d.id)).toEqual(['x', 'w'])
  })
})

describe('Aktenansicht', () => {
  it('gliedert ein Register mit mehreren Jahren nach Jahr', () => {
    renderAkte()
    expect(screen.getByRole('heading', { name: /2025/ })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: /2024/ })).toBeInTheDocument()
    expect(screen.getByText('Regel')).toBeInTheDocument()
  })

  it('zeigt bei "In anderer Akte einsortiert" das Register, in dem das Dokument liegt', async () => {
    renderAkte()
    await userEvent.click(screen.getByRole('button', { name: /In anderer Akte einsortiert/ }))
    expect(screen.getByText(/liegt in WE01 Wirtschaftsplan/)).toBeInTheDocument()
    // Die Arbeitsliste ist eine andere Gruppe und bleibt eigenständig wählbar.
    await userEvent.click(screen.getByRole('button', { name: /Ohne Register/ }))
    expect(screen.getByText(/Dokument d$/)).toBeInTheDocument()
    expect(screen.queryByText(/Dokument e$/)).not.toBeInTheDocument()
  })

  it('sortiert mehrere ausgewählte Dokumente gemeinsam ein', async () => {
    mockSammel.mockResolvedValue({ anzahl: 2 })
    const { onReload } = renderAkte()

    await userEvent.click(screen.getByLabelText('Dokument a auswählen'))
    await userEvent.click(screen.getByLabelText('Dokument b auswählen'))
    const leiste = screen.getByRole('region', { name: 'Sammel-Einsortieren' })
    expect(within(leiste).getByText(/2 ausgewählt/)).toBeInTheDocument()

    await userEvent.selectOptions(within(leiste).getByLabelText('Register für die Auswahl'), 'r06')

    expect(mockSammel).toHaveBeenCalledWith(['a', 'b'], 'r06')
    await vi.waitFor(() => expect(onReload).toHaveBeenCalled())
  })

  it('"Alle auswählen" nimmt alle Dokumente des Registers', async () => {
    renderAkte()
    await userEvent.click(screen.getByLabelText('Alle 3 auswählen'))
    expect(screen.getByText(/3 ausgewählt/)).toBeInTheDocument()
  })
})
