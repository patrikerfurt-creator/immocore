/** Platzhalter für „Verbuchen“ und „Versand“ (folgen im nächsten Ausbauschritt). */
export function BKSchrittSpaeter({ titel }: { titel: string }) {
  return (
    <section className="bg-white border rounded-lg p-4 space-y-2" data-testid="bk-schritt-spaeter">
      <h2 className="text-sm font-semibold text-gray-800">{titel}</h2>
      <p className="text-sm text-gray-600">Dieser Schritt ist in der aktuellen Ausbaustufe noch nicht verfügbar.</p>
    </section>
  )
}
