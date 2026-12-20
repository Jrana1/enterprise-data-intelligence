import { describe, expect, it } from 'vitest'
import { resolveAuthMode } from '../../src/config'

describe('resolveAuthMode', () => {
  it('enables local development sign-in only on the dev server', () => {
    expect(resolveAuthMode('dev', true)).toBe('dev')
  })

  it.each([
    ['dev', false],
    [undefined, true],
    ['oidc', true],
    ['DEV', true],
  ])('uses OIDC for VITE_AUTH_MODE=%s (dev server: %s)', (requested, isDevServer) => {
    expect(resolveAuthMode(requested, isDevServer)).toBe('oidc')
  })
})
