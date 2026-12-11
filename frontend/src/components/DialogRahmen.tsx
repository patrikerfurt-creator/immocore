import type { ReactNode } from 'react'

/** Mehrzeilige Backend-Fehlertexte: Zeilenumbrüche erhalten. */
export function FehlerText({ text }: { text: string }) {
  return <p role="alert" className="text-sm text-red-600 whitespace-pre-line">{text}</p>
}

/** Einfacher modaler Dialog (Kopf mit Schließen, Inhalt, Fußzeile mit Aktionen). */
export function DialogRahmen({
  titel, onClose, children, footer, breit = false,
}: { titel: string; onClose: () => void; children: ReactNode; footer: ReactNode; breit?: boolean }) {
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4" role="dialog" aria-label={titel}>
      <div className={`bg-white rounded-lg shadow-xl w-full ${breit ? 'max-w-4xl' : 'max-w-lg'} max-h-[90vh] overflow-y-auto`}>
        <div className="flex items-center justify-between px-5 py-3 border-b">
          <h2 className="text-base font-semibold text-gray-800">{titel}</h2>
          <button onClick={onClose} aria-label="Schließen" className="text-gray-400 hover:text-gray-600 text-xl leading-none">×</button>
        </div>
        <div className="px-5 py-4 space-y-3">{children}</div>
        <div className="flex justify-end gap-2 px-5 py-3 border-t">{footer}</div>
      </div>
    </div>
  )
}
