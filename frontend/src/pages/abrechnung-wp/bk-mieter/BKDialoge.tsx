import { useState } from 'react'
import { Button } from '../../../components/ui/Button'
import { DialogRahmen, FehlerText } from '../../../components/DialogRahmen'
import { bkFehler, bkFehlerText } from './bkMieter'

interface BestaetigenProps {
  titel: string
  text: string
  /** Beschriftung des Bestätigen-Buttons. */
  aktion: string
  /** Führt die Aktion aus; ein Fehler (axios) bleibt mit dem Backend-Text im Dialog sichtbar. */
  onBestaetigen: () => Promise<unknown>
  onClose: () => void
  danger?: boolean
}

/** Generischer Bestätigungsdialog (z. B. Löschen einer Kostenzuordnung). Der Button ist gesperrt, solange die Aktion läuft. */
export function BKBestaetigenDialog({ titel, text, aktion, onBestaetigen, onClose, danger = true }: BestaetigenProps) {
  const [laeuft, setLaeuft] = useState(false)
  const [fehler, setFehler] = useState<string | null>(null)
  async function ausfuehren() {
    setLaeuft(true)
    setFehler(null)
    try {
      await onBestaetigen()
      onClose()
    } catch (e) {
      setFehler(bkFehlerText(bkFehler(e)))
    } finally {
      setLaeuft(false)
    }
  }
  return (
    <DialogRahmen titel={titel} onClose={onClose}
      footer={(
        <>
          <Button variant="secondary" onClick={onClose} disabled={laeuft}>Abbrechen</Button>
          <Button variant={danger ? 'danger' : 'primary'} onClick={ausfuehren} disabled={laeuft} data-testid="bk-bestaetigen">
            {laeuft ? 'Bitte warten…' : aktion}
          </Button>
        </>
      )}>
      <p className="text-sm text-gray-700 whitespace-pre-line">{text}</p>
      {fehler && <FehlerText text={fehler} />}
    </DialogRahmen>
  )
}
