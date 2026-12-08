import React, { useState } from 'react'
import { Button } from '../../../components/ui/Button'
import { MietvertragFelder } from '../../mietvertraege/MietvertragFelder'
import { PersonAuswahl } from '../../mietvertraege/PersonAuswahl'
import {
  formatEuro, leereFelderWerte, type MietvertragFelderWerte,
} from '../../mietvertraege/mietvertragFormular'
import {
  baueEintrag, fasseZusammen, istObjektMitSteuer, ladeVertraege, leseEinheiten, pruefeEintrag,
  werteAusEintrag, type WizardMietvertrag,
} from './mietvertraegeSchritt'

interface StepProps {
  prozessId: string
  stepsData: Record<string, unknown>
  initialData: Record<string, unknown>
  onWeiter: (daten: Record<string, unknown>) => Promise<void>
  isLoading: boolean
  errors: string[]
}

/** Geöffneter Entwurf einer Einheit (noch nicht übernommen). */
interface Entwurf {
  einheitNr: string
  mieterId: string
  mieterName: string
  werte: MietvertragFelderWerte
  kopf: string[]
  felder: Record<string, unknown>
}

/**
 * Objektanlage-Wizard Schritt 8 für ZH/SEV: je Einheit optional ein Mietvertrag
 * (Spec 9a). Einheiten ohne Vertrag gelten als leerstehend; ein leerer Schritt ist erlaubt.
 * Gleiche Vertragsfelder wie die Mietvertrag-Maske (MietvertragFelder).
 */
export function Step08_Mietvertraege({ stepsData, initialData, onWeiter, isLoading, errors }: StepProps) {
  const einheiten = leseEinheiten(stepsData)
  const mitSteuer = istObjektMitSteuer(stepsData)
  const geladen = React.useMemo(() => ladeVertraege(initialData), [initialData])
  const einheitNrn = new Set(einheiten.map(e => e.einheit_nr))

  const [vertraege, setVertraege] = useState<Record<string, WizardMietvertrag>>(() => {
    const karte: Record<string, WizardMietvertrag> = {}
    for (const v of geladen.vertraege) {
      if (einheitNrn.has(v.einheit_nr)) karte[v.einheit_nr] = v
    }
    return karte
  })
  const [entwurf, setEntwurf] = useState<Entwurf | null>(null)

  const optionZurueckgesetzt = !mitSteuer && Object.values(vertraege).some(v => v.umsatzsteuer_option)

  function oeffne(einheitNr: string) {
    const v = vertraege[einheitNr]
    setEntwurf({
      einheitNr,
      mieterId: v?.person_id ?? '',
      mieterName: v?.person_name ?? '',
      werte: v ? werteAusEintrag(v, mitSteuer) : leereFelderWerte(),
      kopf: [],
      felder: {},
    })
  }

  function uebernehmen() {
    if (!entwurf) return
    const { kopf, felder } = pruefeEintrag(entwurf.mieterId, entwurf.werte)
    if (kopf.length || Object.keys(felder).length) {
      setEntwurf({ ...entwurf, kopf, felder })
      return
    }
    const eintrag = baueEintrag(
      entwurf.einheitNr, { id: entwurf.mieterId, name: entwurf.mieterName }, entwurf.werte,
    )
    setVertraege(prev => ({ ...prev, [entwurf.einheitNr]: eintrag }))
    setEntwurf(null)
  }

  function entfernen(einheitNr: string) {
    setVertraege(prev => {
      const { [einheitNr]: _weg, ...rest } = prev
      return rest
    })
    if (entwurf?.einheitNr === einheitNr) setEntwurf(null)
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (entwurf) return
    const liste = einheiten
      .map(en => vertraege[en.einheit_nr])
      .filter((v): v is WizardMietvertrag => !!v)
      // USt-Option nur im Objekt „mit Steuer“ (Gate F2); Backend prüft zusätzlich.
      .map(v => (mitSteuer ? v : { ...v, umsatzsteuer_option: false, ust_satz: undefined }))
    await onWeiter({ vertraege: liste })
  }

  const anzahl = Object.keys(vertraege).length
  const leerstehend = einheiten.length - anzahl

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      <p className="text-sm text-gray-600">
        Erfassen Sie je Einheit optional einen Mietvertrag (Mieter = bestehende Person). Einheiten
        ohne Mietvertrag gelten als leerstehend; weitere Verträge können nach der Objektanlage
        erfasst werden.
      </p>

      {geladen.verworfen > 0 && (
        <div role="alert" className="rounded-md bg-amber-50 p-3">
          <p className="text-sm text-amber-800">
            Für {geladen.verworfen} Einheit(en) lagen Eigentümer-/Hausgeld-Daten aus einer früheren
            Erfassung vor. Für Mietobjekte werden sie nicht übernommen — bitte die Mietverträge
            neu erfassen.
          </p>
        </div>
      )}

      {einheiten.length === 0 && (
        <div className="rounded-md bg-amber-50 p-3">
          <p className="text-sm text-amber-700">Keine Einheiten gefunden. Bitte Schritt 5 (Einheiten) zuerst ausfüllen.</p>
        </div>
      )}

      {optionZurueckgesetzt && (
        <div role="alert" className="rounded-md bg-amber-50 p-3">
          <p className="text-sm text-amber-800">
            Das Objekt ist „ohne Steuer“ geführt; eine erfasste Umsatzsteuer-Option wird nicht
            übernommen.
          </p>
        </div>
      )}

      {einheiten.length > 0 && (
        <div className="overflow-x-auto rounded-lg border border-gray-200">
          <table className="w-full text-sm" style={{ minWidth: '720px' }}>
            <thead className="bg-gray-50 border-b border-gray-200">
              <tr>
                <th className="text-left px-3 py-2 font-medium text-gray-600">Einheit</th>
                <th className="text-left px-3 py-2 font-medium text-gray-600">Mieter</th>
                <th className="text-left px-3 py-2 font-medium text-gray-600">Beginn</th>
                <th className="text-right px-3 py-2 font-medium text-gray-600">Kaltmiete</th>
                <th className="text-left px-3 py-2 font-medium text-gray-600">Details</th>
                <th className="px-3 py-2"><span className="sr-only">Aktion</span></th>
              </tr>
            </thead>
            <tbody>
              {einheiten.map(en => {
                const v = vertraege[en.einheit_nr]
                const z = v ? fasseZusammen(v) : null
                return (
                  <tr key={en.einheit_nr} className="border-t border-gray-100">
                    <td className="px-3 py-2 font-medium text-gray-700 whitespace-nowrap">
                      {en.einheit_nr}
                      {en.einheit_typ && <span className="block text-xs font-normal text-gray-400">{en.einheit_typ}</span>}
                    </td>
                    <td className="px-3 py-2 text-gray-800">
                      {z ? z.mieter : <span className="text-gray-400">leerstehend</span>}
                    </td>
                    <td className="px-3 py-2 text-gray-600 whitespace-nowrap">{z?.beginn ?? ''}</td>
                    <td className="px-3 py-2 text-right text-gray-800 whitespace-nowrap">{z ? formatEuro(z.kaltmiete) : ''}</td>
                    <td className="px-3 py-2 text-xs text-gray-500">
                      {z && (
                        <>
                          {mitSteuer && <span className="block">USt-Option: {z.ustOption}</span>}
                          {z.verzicht && <span className="block">Kündigungsverzicht bis {z.verzicht}</span>}
                          {z.staffelnAnzahl > 0 && <span className="block">{z.staffelnAnzahl} Staffelstufe(n)</span>}
                        </>
                      )}
                    </td>
                    <td className="px-3 py-2 text-right whitespace-nowrap">
                      <Button type="button" variant="secondary" size="sm"
                        aria-label={`${v ? 'Mietvertrag bearbeiten' : 'Mietvertrag erfassen'} – Einheit ${en.einheit_nr}`}
                        disabled={isLoading}
                        onClick={() => oeffne(en.einheit_nr)}>
                        {v ? 'Mietvertrag bearbeiten' : 'Mietvertrag erfassen'}
                      </Button>
                      {v && (
                        <Button type="button" variant="ghost" size="sm" className="ml-1"
                          aria-label={`Mietvertrag entfernen – Einheit ${en.einheit_nr}`}
                          disabled={isLoading}
                          onClick={() => entfernen(en.einheit_nr)}>
                          Mietvertrag entfernen
                        </Button>
                      )}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}

      {entwurf && (
        <div role="group" aria-label={`Mietvertrag Einheit ${entwurf.einheitNr}`}
          className="rounded-lg border border-primary-200 bg-primary-50/30 p-4 space-y-4"
          onKeyDown={e => {
            // Enter in einem Eingabefeld darf nicht den ganzen Schritt abschicken.
            if (e.key === 'Enter' && (e.target as HTMLElement).tagName === 'INPUT') e.preventDefault()
          }}>
          <h4 className="text-sm font-semibold text-gray-800">Mietvertrag — Einheit {entwurf.einheitNr}</h4>

          {entwurf.kopf.length > 0 && (
            <ul role="alert" className="rounded border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700 space-y-0.5">
              {entwurf.kopf.map((m, i) => <li key={i}>{m}</li>)}
            </ul>
          )}

          <div>
            <span className="block text-xs font-medium text-gray-600 mb-1">Mieter *</span>
            <PersonAuswahl personId={entwurf.mieterId} personName={entwurf.mieterName}
              ariaLabel="Mieter suchen"
              onSelect={p => setEntwurf(prev => prev && { ...prev, mieterId: p?.id ?? '', mieterName: p?.name ?? '' })} />
          </div>

          <MietvertragFelder value={entwurf.werte}
            onChange={werte => setEntwurf(prev => prev && { ...prev, werte })}
            objektUmsatzsteuerPflichtig={mitSteuer} fehler={entwurf.felder} />

          <div className="flex justify-end gap-2">
            <Button type="button" variant="secondary" onClick={() => setEntwurf(null)}>Abbrechen</Button>
            <Button type="button" onClick={uebernehmen}>Übernehmen</Button>
          </div>
        </div>
      )}

      {einheiten.length > 0 && (
        <p className="text-xs text-gray-500">
          {anzahl} Mietvertrag/-verträge erfasst, {leerstehend} Einheit(en) leerstehend.
        </p>
      )}

      {errors.length > 0 && (
        <div className="rounded-md bg-red-50 p-3 space-y-1">
          {errors.map((err, i) => (
            <p key={i} className="text-sm text-red-600">{err}</p>
          ))}
        </div>
      )}

      <div className="flex items-center justify-end gap-3 pt-2">
        {entwurf && (
          <span className="text-xs text-amber-700">
            Bitte den geöffneten Mietvertrag übernehmen oder abbrechen.
          </span>
        )}
        <Button type="submit" disabled={isLoading || !!entwurf}>
          {isLoading ? 'Speichern…' : 'Weiter'}
        </Button>
      </div>
    </form>
  )
}
