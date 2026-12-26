import sdk from '@twa-dev/sdk'

type WebAppInstance = typeof sdk

// Vite's CommonJS interop wraps the SDK export in { default: WebApp }.
// Unwrap until we reach the actual WebApp instance, which always has `platform`.
function unwrapWebApp(value: unknown): WebAppInstance {
  let current: unknown = value
  for (let depth = 0; depth < 3; depth += 1) {
    if (current && typeof current === 'object' && 'platform' in current) {
      return current as WebAppInstance
    }
    if (!current || typeof current !== 'object' || !('default' in current)) break
    current = (current as { default: unknown }).default
  }
  return current as WebAppInstance
}

export const WebApp = unwrapWebApp(sdk)
