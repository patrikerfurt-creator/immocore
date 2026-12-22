import client from './client'

/** Dateiname aus einem Content-Disposition-Header; null, wenn nicht lesbar. */
export function dateinameAusHeader(header: string | undefined | null): string | null {
  if (!header) return null
  const utf = /filename\*=UTF-8''([^;]+)/i.exec(header)
  if (utf) {
    try { return decodeURIComponent(utf[1].trim()) } catch { /* weiter mit filename= */ }
  }
  const einfach = /filename="?([^";]+)"?/i.exec(header)
  return einfach ? einfach[1].trim() : null
}

/**
 * Lädt eine Datei über den Mitarbeiter-Client (Auth-Header) als Blob und löst
 * den Browser-Download aus. Dateiname aus Content-Disposition, sonst `fallback`.
 */
export async function csvHerunterladen(
  pfad: string, params: object | undefined, fallback: string,
): Promise<void> {
  const res = await client.get<Blob>(pfad, { params, responseType: 'blob' })
  const name = dateinameAusHeader(res.headers?.['content-disposition']) ?? fallback
  const url = URL.createObjectURL(res.data)
  const a = document.createElement('a')
  a.href = url
  a.download = name
  document.body.appendChild(a)
  a.click()
  a.remove()
  URL.revokeObjectURL(url)
}
