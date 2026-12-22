import { describe, it, expect, beforeEach, vi } from 'vitest'
import axios from 'axios'

// Interceptor-Weiche: 403 mit Code einwilligung_erforderlich → /portal/willkommen.
describe('Portal-Interceptor', () => {
  beforeEach(() => {
    localStorage.setItem('portal_token', 'abc')
    Object.defineProperty(window, 'location', {
      writable: true,
      value: { pathname: '/portal/einheiten', href: '' },
    })
  })

  async function ruf(status: number, data: unknown, pfad: string) {
    window.location.pathname = pfad
    window.location.href = ''
    // Der Portal-Client ist nicht exportiert und erbt beim Anlegen die axios-Defaults:
    // Adapter vor dem Import umbiegen.
    axios.defaults.adapter = ((config: unknown) =>
      Promise.reject({ config, isAxiosError: true, response: { status, data } })) as never
    vi.resetModules()
    const mod = await import('./portal')
    return mod.meineEinheiten().catch(() => undefined)
  }

  it('leitet bei 403 einwilligung_erforderlich zur Willkommen-Seite', async () => {
    await ruf(403, { code: 'einwilligung_erforderlich' }, '/portal/einheiten')
    expect(window.location.href).toBe('/portal/willkommen')
  })

  it('leitet auf der Willkommen-Seite selbst nicht weiter', async () => {
    await ruf(403, { code: 'einwilligung_erforderlich' }, '/portal/willkommen')
    expect(window.location.href).toBe('')
  })

  it('401 räumt weiter das Token ab und geht zum Login', async () => {
    await ruf(401, {}, '/portal/einheiten')
    expect(window.location.href).toBe('/portal/login')
    expect(localStorage.getItem('portal_token')).toBeNull()
  })
})
