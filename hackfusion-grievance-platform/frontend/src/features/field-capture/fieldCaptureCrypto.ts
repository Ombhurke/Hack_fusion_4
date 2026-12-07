/**
 * Browser-side Web Crypto AES-GCM envelope protection for queued field-capture drafts.
 *
 * Threat model & limitations:
 * - Protects stored IndexedDB payloads against casual disk/DevTools inspection when
 *   paired with an in-memory or non-extractable CryptoKey.
 * - Cannot defend against same-origin XSS or compromised browser extensions.
 * - Never stores passwords, refresh tokens, or raw authentication credentials.
 */

export interface EncryptedEnvelope {
  alg: 'AES-GCM'
  ivBase64: string
  ciphertextBase64: string
}

export interface FieldCaptureKeyStore {
  loadKey: (keyId: string) => Promise<CryptoKey | null>
  saveKey: (keyId: string, key: CryptoKey) => Promise<void>
}

export interface FieldCaptureCryptoProvider {
  isSupported: () => boolean
  encryptJson: (payload: unknown, scopeId?: string) => Promise<EncryptedEnvelope | null>
  decryptJson: <T>(envelope: EncryptedEnvelope, scopeId?: string) => Promise<T>
}

function bytesToBase64(bytes: Uint8Array): string {
  let binary = ''
  for (let i = 0; i < bytes.length; i += 1) {
    binary += String.fromCharCode(bytes[i])
  }
  return btoa(binary)
}

function base64ToBytes(b64: string): Uint8Array {
  const binary = atob(b64)
  const out = new Uint8Array(binary.length)
  for (let i = 0; i < binary.length; i += 1) {
    out[i] = binary.charCodeAt(i)
  }
  return out
}

export function createWebCryptoProvider(
  keyStore?: FieldCaptureKeyStore,
): FieldCaptureCryptoProvider {
  const memoryKeys = new Map<string, CryptoKey>()
  const inFlightKeys = new Map<string, Promise<CryptoKey>>()

  const isSupported = (): boolean =>
    typeof globalThis !== 'undefined' &&
    Boolean(globalThis.crypto?.subtle) &&
    Boolean(globalThis.crypto?.getRandomValues)

  const getOrCreateKey = async (scopeId = 'default'): Promise<CryptoKey> => {
    const keyId = `field-capture-aes-v1:${scopeId}`
    const cached = memoryKeys.get(keyId)
    if (cached) return cached

    const inFlight = inFlightKeys.get(keyId)
    if (inFlight) return inFlight

    const promise = (async (): Promise<CryptoKey> => {
      if (keyStore) {
        const persisted = await keyStore.loadKey(keyId)
        if (persisted) {
          memoryKeys.set(keyId, persisted)
          return persisted
        }
      }

      const generated = await globalThis.crypto.subtle.generateKey(
        { name: 'AES-GCM', length: 256 },
        false, // non-extractable
        ['encrypt', 'decrypt'],
      )
      if (keyStore) {
        await keyStore.saveKey(keyId, generated)
      }
      memoryKeys.set(keyId, generated)
      return generated
    })()

    inFlightKeys.set(keyId, promise)
    try {
      return await promise
    } finally {
      inFlightKeys.delete(keyId)
    }
  }

  const encryptJson = async (
    payload: unknown,
    scopeId = 'default',
  ): Promise<EncryptedEnvelope | null> => {
    if (!isSupported()) return null
    const key = await getOrCreateKey(scopeId)
    const iv = globalThis.crypto.getRandomValues(new Uint8Array(12))
    const encoded = new TextEncoder().encode(JSON.stringify(payload))
    const ciphertext = await globalThis.crypto.subtle.encrypt(
      { name: 'AES-GCM', iv },
      key,
      encoded,
    )
    return {
      alg: 'AES-GCM',
      ivBase64: bytesToBase64(iv),
      ciphertextBase64: bytesToBase64(new Uint8Array(ciphertext)),
    }
  }

  const decryptJson = async <T>(
    envelope: EncryptedEnvelope,
    scopeId = 'default',
  ): Promise<T> => {
    if (!isSupported()) {
      throw new Error('Web Crypto is unavailable to decrypt local capture envelope.')
    }
    const key = await getOrCreateKey(scopeId)
    const iv = base64ToBytes(envelope.ivBase64)
    const ciphertext = base64ToBytes(envelope.ciphertextBase64)
    const decrypted = await globalThis.crypto.subtle.decrypt(
      { name: 'AES-GCM', iv: iv as unknown as BufferSource },
      key,
      ciphertext as unknown as BufferSource,
    )
    return JSON.parse(new TextDecoder().decode(decrypted)) as T
  }

  return { isSupported, encryptJson, decryptJson }
}
