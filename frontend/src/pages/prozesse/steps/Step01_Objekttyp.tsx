import React, { useState } from 'react'
import { Button } from '../../../components/ui/Button'
import {
  STEUER_AUSWAHL_FEHLT, VERSTEUERUNG_HINWEIS, baueObjekttypPayload, istSteuerfaehigerTyp,
  leseSteuerAuswahl, steuerAuswahlFehlt, type Versteuerung,
} from '../../objekte/objektSteuer'

interface StepProps {
  prozessId: string
  stepsData: Record<string, unknown>
  initialData: Record<string, unknown>
  onWeiter: (daten: Record<string, unknown>) => Promise<void>
  isLoading: boolean
  errors: string[]
}

type ObjektTyp = 'WEG' | 'ZH' | 'SEV'

const TYPEN: { value: ObjektTyp; label: string; beschreibung: string; disabled: boolean }[] = [
  {
    value: 'WEG',
    label: 'WEG – Wohnungseigentumsgemeinschaft',
    beschreibung: 'Verwaltung von Eigentumswohnungen in einer Gemeinschaft.',
    disabled: false,
  },
  {
    value: 'ZH',
    label: 'ZH – Zinshaus / Mietverwaltung',
    beschreibung: 'Verwaltung von Mietobjekten (Zinshäuser).',
    disabled: false,
  },
  {
    value: 'SEV',
    label: 'SEV – Sondereigentumsverwaltung',
    beschreibung: 'Verwaltung einzelner Eigentumswohnungen im Auftrag.',
    disabled: false,
  },
]

export function Step01_Objekttyp({ initialData, onWeiter, isLoading, errors }: StepProps) {
  const [selected, setSelected] = useState<ObjektTyp>(
    (initialData.objekt_typ as ObjektTyp) ?? 'WEG'
  )

  // Steuerauswahl: bewusst OHNE Vorbelegung (null) — der Anwender muss aktiv wählen.
  const vorbelegung = leseSteuerAuswahl(initialData)
  const [steuer, setSteuer] = useState<boolean | null>(vorbelegung.steuer)
  const [versteuerung, setVersteuerung] = useState<Versteuerung>(vorbelegung.versteuerung)

  const waehleTyp = (typ: ObjektTyp) => {
    setSelected(typ)
    if (!istSteuerfaehigerTyp(typ)) {
      // Zurück auf WEG: Steuerwerte zurücksetzen
      setSteuer(null)
      setVersteuerung('ist')
    }
  }

  const steuerFehlt = steuerAuswahlFehlt(selected, steuer)

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (steuerFehlt) return
    await onWeiter(baueObjekttypPayload(selected, steuer, versteuerung))
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      <div>
        <p className="text-sm text-gray-600 mb-4">
          Wählen Sie den Verwaltungstyp für das neue Objekt.
        </p>
        <div className="space-y-3">
          {TYPEN.map(typ => (
            <label
              key={typ.value}
              className={`flex items-start gap-3 p-4 rounded-lg border-2 transition-all ${
                typ.disabled
                  ? 'border-gray-100 bg-gray-50 cursor-not-allowed opacity-50'
                  : selected === typ.value
                  ? 'border-primary-500 bg-primary-50 cursor-pointer'
                  : 'border-gray-200 bg-white cursor-pointer hover:border-gray-300'
              }`}
            >
              <input
                type="radio"
                name="objekt_typ"
                value={typ.value}
                checked={selected === typ.value}
                onChange={() => waehleTyp(typ.value)}
                disabled={typ.disabled}
                className="mt-0.5 accent-primary-600"
              />
              <div>
                <span className={`text-sm font-semibold ${typ.disabled ? 'text-gray-400' : 'text-gray-800'}`}>
                  {typ.label}
                </span>
                <p className={`text-xs mt-0.5 ${typ.disabled ? 'text-gray-400 italic' : 'text-gray-500'}`}>
                  {typ.beschreibung}
                </p>
              </div>
            </label>
          ))}
        </div>
      </div>

      {istSteuerfaehigerTyp(selected) && (
        <fieldset className="space-y-3 rounded-lg border border-gray-200 bg-white p-4">
          <legend className="px-1 text-sm font-semibold text-gray-800">
            Umsatzsteuer <span className="text-red-500">*</span>
          </legend>
          <div role="radiogroup" aria-label="Umsatzsteuer" className="flex flex-wrap gap-6">
            <label className="flex items-center gap-2 text-sm text-gray-700 cursor-pointer">
              <input
                type="radio"
                name="umsatzsteuer_pflichtig"
                checked={steuer === true}
                onChange={() => setSteuer(true)}
                className="accent-primary-600"
              />
              Objekt mit Steuer
            </label>
            <label className="flex items-center gap-2 text-sm text-gray-700 cursor-pointer">
              <input
                type="radio"
                name="umsatzsteuer_pflichtig"
                checked={steuer === false}
                onChange={() => setSteuer(false)}
                className="accent-primary-600"
              />
              Objekt ohne Steuer
            </label>
          </div>
          {steuerFehlt && (
            <p className="text-xs text-gray-500">{STEUER_AUSWAHL_FEHLT}</p>
          )}
          {steuer === true && (
            <div className="space-y-1">
              <label htmlFor="versteuerung" className="block text-xs font-medium text-gray-600">
                Versteuerungsart
              </label>
              <select
                id="versteuerung"
                value={versteuerung}
                onChange={e => setVersteuerung(e.target.value as Versteuerung)}
                className="w-full max-w-xs rounded border border-gray-300 px-2.5 py-1.5 text-sm focus:outline-none focus:ring-1 focus:ring-primary-400"
              >
                <option value="ist">Ist-Versteuerung</option>
                <option value="soll">Soll-Versteuerung</option>
              </select>
              <p className="text-xs text-gray-500">{VERSTEUERUNG_HINWEIS}</p>
            </div>
          )}
        </fieldset>
      )}

      {errors.length > 0 && (
        <div className="rounded-md bg-red-50 p-3 space-y-1">
          {errors.map((err, i) => (
            <p key={i} className="text-sm text-red-600">{err}</p>
          ))}
        </div>
      )}

      <div className="flex justify-end pt-2">
        <Button type="submit" disabled={isLoading || steuerFehlt}>
          {isLoading ? 'Speichern…' : 'Weiter'}
        </Button>
      </div>
    </form>
  )
}
