import { describe, it, expect, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { ObjektVermieterFelder } from './ObjektVermieterFelder'

describe('ObjektVermieterFelder', () => {
  it.each(['ZH', 'SEV'])('%s: vier Felder mit Hinweistext, Eingaben werden gemeldet', async typ => {
    const onChange = vi.fn()
    render(<ObjektVermieterFelder objektTyp={typ} werte={{ vermieter_name: '', vermieter_anschrift: '', vermieter_steuernummer: '', vermieter_ust_idnr: '' }} onChange={onChange} />)
    expect(screen.getByTestId('objekt-vermieter-hinweis')).toHaveTextContent('wird für steuerpflichtige BK-Abrechnungen benötigt')
    expect(screen.getByLabelText('Vermieter: Name (leistender Unternehmer)')).toBeInTheDocument()
    expect(screen.getByLabelText('Vermieter: Anschrift (mehrzeilig)').tagName).toBe('TEXTAREA')
    expect(screen.getByLabelText('Vermieter: Steuernummer')).toBeInTheDocument()
    expect(screen.getByLabelText('Vermieter: USt-IdNr.')).toBeInTheDocument()
    await userEvent.type(screen.getByLabelText('Vermieter: Steuernummer'), '1')
    expect(onChange).toHaveBeenCalledWith('vermieter_steuernummer', '1')
  })

  it('zeigt die gespeicherten Werte', () => {
    render(<ObjektVermieterFelder objektTyp="ZH" werte={{ vermieter_name: 'Haus GmbH', vermieter_ust_idnr: 'DE123456789' }} onChange={() => {}} />)
    expect(screen.getByLabelText('Vermieter: Name (leistender Unternehmer)')).toHaveValue('Haus GmbH')
    expect(screen.getByLabelText('Vermieter: USt-IdNr.')).toHaveValue('DE123456789')
  })

  it('WEG und unbekannter Typ: keine Felder', () => {
    const { rerender } = render(<ObjektVermieterFelder objektTyp="WEG" werte={{}} onChange={() => {}} />)
    expect(screen.queryByTestId('objekt-vermieter-felder')).not.toBeInTheDocument()
    rerender(<ObjektVermieterFelder objektTyp={undefined} werte={{}} onChange={() => {}} />)
    expect(screen.queryByTestId('objekt-vermieter-felder')).not.toBeInTheDocument()
  })
})
