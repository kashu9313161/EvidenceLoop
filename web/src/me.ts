import { useEffect, useState } from 'react'
import { api, type Me, setCsrfToken } from './api'
import { applyTheme, currentTheme } from './util'

/** Who is signed in, shared by every component. Fetched once; `refreshMe` after signing in or out.
 * With sign-in off the answer is `{ auth_enabled: false }` and nothing else changes. */
let current: Me | null = null
let loading: Promise<Me> | null = null
const listeners = new Set<(me: Me) => void>()

const SIGNED_OUT: Me = { auth_enabled: false, github_enabled: false, user: null, csrf: null }

function publish(me: Me) {
  current = me
  setCsrfToken(me.csrf)
  // The account's theme follows the person to this browser.
  const saved = me.user?.settings.theme
  if (saved && saved !== currentTheme()) applyTheme(saved)
  listeners.forEach((listener) => listener(me))
}

export function refreshMe(): Promise<Me> {
  loading = api.me().catch(() => SIGNED_OUT).then((me) => {
    publish(me)
    return me
  })
  return loading
}

export function useMe(): Me | null {
  const [me, setMe] = useState<Me | null>(current)
  useEffect(() => {
    listeners.add(setMe)
    if (!current && !loading) refreshMe()
    return () => {
      listeners.delete(setMe)
    }
  }, [])
  return me
}

/** `leave` runs between signing out and the refresh, so a page that needs an account (Settings)
 * is left before it notices and sends you to /signin. */
export async function signOut(leave?: () => void) {
  await api.signOut()
  leave?.()
  await refreshMe()
}

// A theme the person picks is kept with their account when they're signed in.
if (typeof window !== 'undefined') {
  window.addEventListener('el-theme-chosen', (event) => {
    const theme = (event as CustomEvent<'dark' | 'light'>).detail
    if (current?.user) api.saveSettings({ theme }).catch(() => { /* kept locally anyway */ })
  })
}
