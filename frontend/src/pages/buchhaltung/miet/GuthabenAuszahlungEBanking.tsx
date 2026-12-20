import { useState } from 'react'
import { buchhaltungApi } from '../../../api/buchhaltung'
import { Button } from '../../../components/ui/Button'
import type { BankBuchung } from '../../../types'
import { GuthabenAuszahlungDialog } from './GuthabenAuszahlungDialog'

/**
 * E-Banking, ausgehender Kontoumsatz bei ZH/SEV: „Als Guthaben-Auszahlung an Mieter buchen“. Öffnet denselben Dialog wie das Mieterkonto,
 * mit festem Kontoumsatz und den Mieterkonten mit IBAN-Treffer als Kandidaten. Gebucht wird über den eigenen Endpunkt der Guthaben-Auszahlung
 * (nicht über „Verbuchen“ des Umsatzes); danach wird der Umsatz neu geladen.
 */
export function EBankingGuthabenAuszahlung({
  buchung, objektId, onSaved,
}: { buchung: BankBuchung; objektId: string; onSaved: (updated: BankBuchung) => void }) {
  const [offen, setOffen] = useState(false)
  return (
    <section data-testid="ebanking-guthaben-auszahlung">
      <h3 className="text-xs font-semibold text-gray-400 uppercase tracking-wide mb-2">Guthaben-Auszahlung</h3>
      <p className="text-xs text-gray-600 mb-2">
        Wurde mit diesem Ausgang ein Guthaben an einen Mieter zurückgezahlt (Überzahlung, BK-Erstattung)? Dann hier als Guthaben-Auszahlung buchen —
        nicht auf ein Erlös- oder Aufwandskonto. Kautionen zahlen Sie über die Art „Mietkaution“ zurück.
      </p>
      <Button variant="secondary" size="sm" onClick={() => setOffen(true)}>
        Als Guthaben-Auszahlung an Mieter buchen
      </Button>
      {offen && (
        <GuthabenAuszahlungDialog
          objektId={objektId}
          kontoumsatz={buchung}
          onClose={() => setOffen(false)}
          onErfolg={() => { void buchhaltungApi.eBankingBuchung(buchung.id).then(onSaved) }}
        />
      )}
    </section>
  )
}
