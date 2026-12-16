import { afterEach, expect, test, vi } from 'vitest'
import { newSendKey } from './chatDrafts'

afterEach(() => vi.unstubAllGlobals())

test('a send key is a dashed v4 UUID the server accepts, also outside a secure context', () => {
  const real = globalThis.crypto
  // Over plain http on another host, `randomUUID` does not exist.
  vi.stubGlobal('crypto', { getRandomValues: real.getRandomValues.bind(real) })
  const key = newSendKey()
  expect(key).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/)
  expect(newSendKey()).not.toBe(key)
})
