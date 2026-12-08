import { describe, it, expect, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Step10_Review } from './Step10_Review'

const EINHEITEN = [
  { wohnungsbezeichnung: 'WE01', einheit_typ: 'Gewerbe', lage: 'EG', flaechennummer: 'F7' },
]

function renderReview(stepsData: Record<string, unknown>) {
  return render(
    <Step10_Review prozessId="p1" stepsData={stepsData} initialData={{}}
      onWeiter={vi.fn().mockResolvedValue(undefined)} isLoading={false} errors={[]} />,
  )
}

const basis = {
  '2': { bezeichnung: 'Haus', strasse: 'Str. 1', plz: '60000', ort: 'Stadt' },
  '4': { jahr: 2026 },
  '5': { einheiten: EINHEITEN },
}

describe('Step10_Review — Abschnitte passen zu den Schrittnummern', () => {
  it('4 = Wirtschaftsjahr, 5 = Einheiten (kein Abschnitt „Eigentümer“)', async () => {
    const user = userEvent.setup()
    renderReview({ ...basis, '1': { objekt_typ: 'WEG' } })
    expect(screen.getByText('4 – Wirtschaftsjahr')).toBeInTheDocument()
    expect(screen.getByText('5 – Einheiten')).toBeInTheDocument()
    expect(screen.queryByText('4 – Einheiten')).not.toBeInTheDocument()
    expect(screen.queryByText('5 – Eigentümer')).not.toBeInTheDocument()

    await user.click(screen.getByText('4 – Wirtschaftsjahr'))
    expect(screen.getByText(/"jahr": 2026/)).toBeInTheDocument()
    await user.click(screen.getByText('5 – Einheiten'))
    expect(screen.getByText('WE01')).toBeInTheDocument()
    expect(screen.getByText('F7')).toBeInTheDocument()
  })

  it('WEG: Abschnitt 8 bleibt „Verträge“ mit den Rohdaten', () => {
    renderReview({ ...basis, '1': { objekt_typ: 'WEG' }, '8': { vertraege: [] } })
    expect(screen.getByText('8 – Verträge')).toBeInTheDocument()
    expect(screen.queryByText('8 – Mietverträge')).not.toBeInTheDocument()
  })
})

describe('Step10_Review — ZH/SEV Mietverträge', () => {
  const vertrag = {
    einheit_nr: 'WE01', person_id: 'p-1', person_name: 'Max Muster', beginn: '2026-01-01',
    ende: null, kaltmiete: '650.00', nebenkosten_vorauszahlung: '0', kaution: '0',
    umsatzsteuer_option: true, ust_satz: '19.00', kuendigungsverzicht_bis: '2029-12-31',
    staffeln: [{ gueltig_ab: '2027-01-01', kaltmiete: '700.00' }, { gueltig_ab: '2028-01-01', kaltmiete: '750.00' }],
  }

  it.each(['ZH', 'SEV'])('%s: fasst Mietverträge zusammen', (typ) => {
    renderReview({
      ...basis, '1': { objekt_typ: typ, umsatzsteuer_pflichtig: true, versteuerung: 'ist' },
      '8': { vertraege: [vertrag] },
    })
    expect(screen.getByText('8 – Mietverträge')).toBeInTheDocument()
    expect(screen.queryByText('8 – Verträge')).not.toBeInTheDocument()
    expect(screen.getByText('Max Muster')).toBeInTheDocument()
    expect(screen.getByText('2026-01-01')).toBeInTheDocument()
    expect(screen.getByText(/650,00/)).toBeInTheDocument()
    expect(screen.getByText('Ja (19,00 %)')).toBeInTheDocument()
    expect(screen.getByText('bis 2029-12-31')).toBeInTheDocument()
    expect(screen.getByText('2')).toBeInTheDocument()
    // Steuer-Zusammenfassung bleibt
    expect(screen.getByText('Objekt mit Steuer')).toBeInTheDocument()
  })

  it('ohne Verträge: alle Einheiten leerstehend', () => {
    renderReview({
      ...basis, '1': { objekt_typ: 'ZH', umsatzsteuer_pflichtig: false }, '8': { vertraege: [] },
    })
    expect(screen.getByText(/alle Einheiten gelten als leerstehend/)).toBeInTheDocument()
  })

  it('altes EV-Format wird als Fehler markiert', () => {
    renderReview({
      ...basis, '1': { objekt_typ: 'ZH', umsatzsteuer_pflichtig: false },
      '8': { vertraege: [{ einheit_nr: 'WE01', person_id: 'p', hausgeld_eintraege: [] }] },
    })
    expect(screen.getByRole('alert')).toHaveTextContent(/Mietverträge neu erfassen/)
  })
})
