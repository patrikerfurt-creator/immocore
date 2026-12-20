import { describe, it, expect, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { MietvertragBKFelder } from './MietvertragBKFelder'
import { bkFelderAusVertrag, type MietvertragBKWerte } from './mietvertragBk'
import type { Mietvertrag } from '../../api/mietvertraege'
import { kostenartenListe, vertrag } from '../abrechnung-wp/bk-mieter/bkMieter.testdaten'

function rendere(v: Mietvertrag | null, fehler: Record<string, unknown> = {}) {
  const onChange = vi.fn()
  function Huelle() {
    const [w, setW] = useState<MietvertragBKWerte>(bkFelderAusVertrag(v))
    return <MietvertragBKFelder value={w} onChange={n => { onChange(n); setW(n) }} vertrag={v} kostenarten={kostenartenListe()} fehler={fehler} />
  }
  render(<Huelle />)
  return onChange
}

describe('MietvertragBKFelder: Wohnraum/Gewerbe', () => {
  it('unbestätigte Art: kein Button ist vorgewählt, beide Buttons sichtbar, Vorschlag nur als Text', () => {
    rendere(vertrag({ mietverhaeltnis_art: 'wohnraum', mietverhaeltnis_art_bestaetigt_am: null, mietverhaeltnis_art_vorschlag: 'gewerbe' }))
    expect(screen.getByText('Bitte bestätigen: Wohnraum oder Gewerbe?')).toBeInTheDocument()
    expect(screen.getByTestId('bk-art-unbestaetigt')).toHaveTextContent('Vorschlag aus dem Einheitentyp: Gewerbe')
    const wohnraum = screen.getByRole('button', { name: 'Wohnraum bestätigen' })
    const gewerbe = screen.getByRole('button', { name: 'Gewerbe bestätigen' })
    for (const b of [wohnraum, gewerbe]) expect(b).toHaveAttribute('aria-pressed', 'false')
    expect(screen.queryByTestId('bk-art-geklickt')).not.toBeInTheDocument()
  })

  it('Klick auf „Wohnraum bestätigen“ ruft onChange mit artGeklickt auf; Anzeige wechselt, Rückgängig stellt zurück', async () => {
    const user = userEvent.setup()
    const onChange = rendere(vertrag({ mietverhaeltnis_art: '' }))
    expect(onChange).not.toHaveBeenCalled()
    await user.click(screen.getByRole('button', { name: 'Wohnraum bestätigen' }))
    expect(onChange).toHaveBeenLastCalledWith(expect.objectContaining({ artGeklickt: 'wohnraum' }))
    expect(screen.getByTestId('bk-art-geklickt')).toHaveTextContent('Wird beim Speichern bestätigt: Wohnraum')
    await user.click(screen.getByRole('button', { name: 'Rückgängig' }))
    expect(onChange).toHaveBeenLastCalledWith(expect.objectContaining({ artGeklickt: null }))
    expect(screen.getByRole('button', { name: 'Gewerbe bestätigen' })).toBeInTheDocument()
  })

  it('leerer Vertrag ohne Vorschlag: Hinweis „kein Vorschlag“', () => {
    rendere(vertrag({ mietverhaeltnis_art: '', mietverhaeltnis_art_vorschlag: '' }))
    expect(screen.getByTestId('bk-art-unbestaetigt')).toHaveTextContent('Kein Vorschlag aus dem Einheitentyp')
  })

  it('bestätigte Art zeigt das Datum; erst „Ändern“ zeigt die Bestätigen-Buttons', async () => {
    const user = userEvent.setup()
    rendere(vertrag({ mietverhaeltnis_art: 'gewerbe', mietverhaeltnis_art_bestaetigt_am: '2027-01-02T10:00:00Z' }))
    expect(screen.getByTestId('bk-art-bestaetigt')).toHaveTextContent('Gewerbe – bestätigt am 02.01.2027')
    expect(screen.queryByRole('button', { name: 'Wohnraum bestätigen' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Ändern' }))
    expect(screen.getByRole('button', { name: 'Wohnraum bestätigen' })).toBeInTheDocument()
  })

  it('Anlegen (kein Vertrag): Buttons ohne Vorauswahl', () => {
    rendere(null)
    expect(screen.getByRole('button', { name: 'Gewerbe bestätigen' })).toHaveAttribute('aria-pressed', 'false')
  })
})

describe('MietvertragBKFelder: Umlagemodell und Kostenarten', () => {
  it('Kostenarten nur bei Umlagemodell „Abrechnung“', async () => {
    const user = userEvent.setup()
    rendere(vertrag({ bk_umlage_modell: 'keine' }))
    expect(screen.queryByTestId('bk-kostenarten')).not.toBeInTheDocument()
    await user.selectOptions(screen.getByLabelText('Betriebskosten: Umlagemodell'), 'abrechnung')
    expect(screen.getByTestId('bk-kostenarten')).toBeInTheDocument()
  })

  it('Gewerbe-Zusatzarten nur bei Gewerbe; bei Wohnraum steht der Hinweis', async () => {
    const user = userEvent.setup()
    rendere(vertrag({
      bk_umlage_modell: 'abrechnung', mietverhaeltnis_art: 'wohnraum', mietverhaeltnis_art_bestaetigt_am: '2027-01-02T10:00:00Z',
    }))
    expect(screen.queryByLabelText(/Verwaltungskosten/)).not.toBeInTheDocument()
    expect(screen.getByTestId('bk-hinweis-zusatzarten')).toHaveTextContent('Verwaltung/Instandhaltung nur bei Gewerbe')
    // Klick auf Gewerbe (über „Ändern“) schaltet die Zusatzart frei
    await user.click(screen.getByRole('button', { name: 'Ändern' }))
    await user.click(screen.getByRole('button', { name: 'Gewerbe bestätigen' }))
    expect(screen.getByLabelText(/Verwaltungskosten/)).toBeInTheDocument()
    expect(screen.queryByTestId('bk-hinweis-zusatzarten')).not.toBeInTheDocument()
  })

  it('„Alle BetrKV“ deaktiviert die Einzelarten mit Hinweis, Zusatzarten bleiben wählbar', async () => {
    const user = userEvent.setup()
    const onChange = rendere(vertrag({
      bk_umlage_modell: 'abrechnung', bk_alle_betrkv: false, mietverhaeltnis_art: 'gewerbe', mietverhaeltnis_art_bestaetigt_am: '2027-01-02T10:00:00Z',
    }))
    await user.click(screen.getByLabelText('Alle Betriebskosten nach BetrKV § 2'))
    expect(onChange).toHaveBeenLastCalledWith(expect.objectContaining({ alleBetrkv: true }))
    expect(screen.getByLabelText(/Grundsteuer/)).toBeDisabled()
    expect(screen.getAllByText(/durch „alle nach BetrKV“ abgedeckt/).length).toBeGreaterThan(0)
    const zusatz = screen.getByLabelText(/Verwaltungskosten/)
    expect(zusatz).toBeEnabled()
    await user.click(zusatz)
    expect(onChange).toHaveBeenLastCalledWith(expect.objectContaining({ kostenarten: ['ka9'] }))
  })

  it('gewählte, bei Wohnraum unzulässige Zusatzart bleibt mit Fehlermarkierung sichtbar', () => {
    rendere(vertrag({ bk_umlage_modell: 'abrechnung', bk_kostenarten: ['ka9'], mietverhaeltnis_art: 'wohnraum' }))
    expect(screen.getByLabelText(/Verwaltungskosten/)).toBeChecked()
    expect(screen.getByText(/bei Wohnraum nicht zulässig/)).toBeInTheDocument()
  })

  it('Backend-Feldfehler (z. B. Sperrtext) erscheinen an den Feldern', () => {
    rendere(vertrag({ bk_umlage_modell: 'abrechnung' }), {
      mietverhaeltnis_art: ['Art gesperrt, Vertrag in Abrechnung.'], bk_kostenarten: ['Kostenarten gesperrt.'],
    })
    expect(screen.getByTestId('bk-fehler-art')).toHaveTextContent('Art gesperrt')
    expect(screen.getByTestId('bk-fehler-kostenarten')).toHaveTextContent('Kostenarten gesperrt.')
  })
})
