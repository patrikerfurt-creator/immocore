import type { BKPdfDownload } from '../../../api/mietBkAbrechnung'

/** Speichert ein heruntergeladenes PDF über einen temporären Link (Dateiname aus `Content-Disposition`, sonst `fallback`). */
export function speicherePdf(d: BKPdfDownload, fallback: string): string {
  const name = d.dateiname ?? fallback
  const url = URL.createObjectURL(d.blob)
  const a = document.createElement('a')
  a.href = url
  a.download = name
  document.body.appendChild(a)
  a.click()
  a.remove()
  URL.revokeObjectURL(url)
  return name
}
