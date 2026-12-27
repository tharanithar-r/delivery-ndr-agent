import { useCallback, useEffect, useRef, useState } from 'react'

export interface Polled<T> {
  data: T | null
  /** true when the most recent refresh failed - the data on screen is old */
  stale: boolean
  refresh: () => Promise<void>
}

/**
 * Poll a loader. The previous payload stays on screen when a refresh fails, so
 * the console never goes blank - and `stale` is what tells the operator that
 * what they are looking at is no longer live.
 *
 * The payload is tagged with the key it was loaded for. A new key therefore
 * shows nothing until its own data arrives, and a response that lands after
 * the key moved on is dropped - so a thread can never render another thread's
 * messages under its own composer.
 */
export function usePolling<T>(load: () => Promise<T>, intervalMs: number, key = ''): Polled<T> {
  const [held, setHeld] = useState<{ key: string; data: T | null }>({ key, data: null })
  const [staleKey, setStaleKey] = useState<string | null>(null)
  const loadRef = useRef(load)
  const keyRef = useRef(key)
  const ticket = useRef(0)

  useEffect(() => {
    loadRef.current = load
  }, [load])

  const refresh = useCallback(async () => {
    const at = keyRef.current
    const mine = ++ticket.current
    try {
      const next = await loadRef.current()
      if (at !== keyRef.current || mine !== ticket.current) return
      setHeld({ key: at, data: next })
      setStaleKey(null)
    } catch {
      if (at === keyRef.current) setStaleKey(at)
    }
  }, [])

  useEffect(() => {
    keyRef.current = key
    void refresh()
    const timer = window.setInterval(() => void refresh(), intervalMs)
    return () => window.clearInterval(timer)
  }, [refresh, intervalMs, key])

  return { data: held.key === key ? held.data : null, stale: staleKey === key, refresh }
}
