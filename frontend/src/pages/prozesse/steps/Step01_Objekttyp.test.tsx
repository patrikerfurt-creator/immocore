import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Step01_Objekttyp } from './Step01_Objekttyp'

const onWeiter = vi.fn().mockResolvedValue(undefined)

function renderStep(initialData: Record<string, unknown> = {}, errors: string[] = []) {
  return render(
    <Step01_Objekttyp
      prozessId="p1"
      stepsData={{}}
      initialData={initialData}
      onWeiter={onWeiter}
      isLoading={false}
      errors={errors}
    />,
  )
}

const weiter = () => screen.getByRole('button', { name: 'Weiter' })

beforeEach(() => {
  vi.clearAllMocks()
})

describe('Step01_Objekttyp — Steuerauswahl', () => {
  it('WEG: keine Steuerauswahl, es wird nichts Steuerliches gesendet', async () => {
    const user = userEvent.setup()
    renderStep()
    expect(screen.queryByText('Objekt mit Steuer')).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Versteuerungsart')).not.toBeInTheDocument()
    await user.click(weiter())
    expect(onWeiter).toHaveBeenCalledWith({ objekt_typ: 'WEG' })
  })

  it('ZH: Pflichtfeld ohne Vorbelegung, Weiter bleibt bis zur Wahl gesperrt', async () => {
    const user = userEvent.setup()
    renderStep()
    await user.click(screen.getByLabelText(/ZH – Zinshaus/))

    const mit = screen.getByLabelText('Objekt mit Steuer')
    const ohne = screen.getByLabelText('Objekt ohne Steuer')
    expect(mit).not.toBeChecked()
    expect(ohne).not.toBeChecked()
    expect(weiter()).toBeDisabled()
    expect(screen.getByText('Bitte wählen: Objekt mit Steuer oder ohne Steuer.')).toBeInTheDocument()
    expect(screen.queryByLabelText('Versteuerungsart')).not.toBeInTheDocument()
  })

  it('SEV ohne Steuer: sendet umsatzsteuer_pflichtig=false ohne Versteuerungsart', async () => {
    const user = userEvent.setup()
    renderStep()
    await user.click(screen.getByLabelText(/SEV – Sondereigentumsverwaltung/))
    await user.click(screen.getByLabelText('Objekt ohne Steuer'))
    expect(weiter()).toBeEnabled()
    expect(screen.queryByLabelText('Versteuerungsart')).not.toBeInTheDocument()
    await user.click(weiter())
    expect(onWeiter).toHaveBeenCalledWith({ objekt_typ: 'SEV', umsatzsteuer_pflichtig: false })
  })

  it('ZH mit Steuer: Versteuerungsart (Ist vorbelegt) samt §-20-Hinweis, Soll wird gesendet', async () => {
    const user = userEvent.setup()
    renderStep()
    await user.click(screen.getByLabelText(/ZH – Zinshaus/))
    await user.click(screen.getByLabelText('Objekt mit Steuer'))

    const art = screen.getByLabelText('Versteuerungsart') as HTMLSelectElement
    expect(art.value).toBe('ist')
    expect(screen.getByText(/Die Ist-Versteuerung \(§ 20 UStG\) setzt einen Antrag beim Finanzamt voraus/)).toBeInTheDocument()
    expect(screen.getByText(/ersetzt die Prüfung je Vermieter nicht/)).toBeInTheDocument()

    await user.selectOptions(art, 'soll')
    await user.click(weiter())
    expect(onWeiter).toHaveBeenCalledWith({
      objekt_typ: 'ZH', umsatzsteuer_pflichtig: true, versteuerung: 'soll',
    })
  })

  it('Wechsel zurück auf WEG setzt die Werte zurück', async () => {
    const user = userEvent.setup()
    renderStep()
    await user.click(screen.getByLabelText(/ZH – Zinshaus/))
    await user.click(screen.getByLabelText('Objekt mit Steuer'))
    await user.selectOptions(screen.getByLabelText('Versteuerungsart'), 'soll')

    await user.click(screen.getByLabelText(/WEG – Wohnungseigentumsgemeinschaft/))
    expect(screen.queryByLabelText('Objekt mit Steuer')).not.toBeInTheDocument()
    await user.click(weiter())
    expect(onWeiter).toHaveBeenLastCalledWith({ objekt_typ: 'WEG' })

    // Zurück zu ZH: wieder ohne Vorbelegung
    await user.click(screen.getByLabelText(/ZH – Zinshaus/))
    expect(screen.getByLabelText('Objekt mit Steuer')).not.toBeChecked()
    expect(weiter()).toBeDisabled()
  })

  it('alter ZH-Entwurf ohne Steuerangabe wird nicht vorbelegt; gespeicherte Wahl wird geladen', () => {
    const { unmount } = renderStep({ objekt_typ: 'ZH' })
    expect(screen.getByLabelText('Objekt mit Steuer')).not.toBeChecked()
    expect(screen.getByLabelText('Objekt ohne Steuer')).not.toBeChecked()
    expect(weiter()).toBeDisabled()
    unmount()

    renderStep({ objekt_typ: 'ZH', umsatzsteuer_pflichtig: true, versteuerung: 'soll' })
    expect(screen.getByLabelText('Objekt mit Steuer')).toBeChecked()
    expect((screen.getByLabelText('Versteuerungsart') as HTMLSelectElement).value).toBe('soll')
    expect(weiter()).toBeEnabled()
  })

  it('zeigt Backend-Fehlermeldungen an', () => {
    renderStep({ objekt_typ: 'ZH' }, ['Bitte wählen: Objekt mit Steuer oder ohne Steuer.'])
    expect(screen.getAllByText('Bitte wählen: Objekt mit Steuer oder ohne Steuer.').length).toBeGreaterThan(0)
  })
})
