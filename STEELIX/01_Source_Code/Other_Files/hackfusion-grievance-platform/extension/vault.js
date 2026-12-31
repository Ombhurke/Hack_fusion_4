// Details kept for form filling, encrypted in this browser (AES-GCM, 256-bit). Nothing in this file
// uses the network. A value leaves the browser only when you fill it into a page.

const KEY_STORAGE = 'loksuno_vault_key_jwk';
const CIPHER_STORAGE = 'loksuno_vault_cipher';
const IV_STORAGE = 'loksuno_vault_iv';
const UPDATED_AT_STORAGE = 'loksuno_vault_updated_at';
const TTL_STORAGE = 'loksuno_vault_ttl';

const SENSITIVE_KEYS = new Set([
  'aadhaar_number',
  'pan_number',
  'bank_account',
  'ifsc_code',
  'passport_number',
  'voter_id',
  'driving_license',
  'ration_card_number',
]);

function bytesToBase64(bytes) {
  let binary = '';
  for (let i = 0; i < bytes.length; i += 1) {
    binary += String.fromCharCode(bytes[i]);
  }
  return btoa(binary);
}

function base64ToBytes(b64) {
  const binary = atob(b64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) {
    bytes[i] = binary.charCodeAt(i);
  }
  return bytes;
}

// The key is created as non-extractable and kept in IndexedDB, so no script can read it out, not
// even this one. It is not a defence against someone who controls this computer account.
function keyStore(mode, action) {
  return new Promise((resolve, reject) => {
    const open = indexedDB.open('loksuno-vault', 1);
    open.onupgradeneeded = () => open.result.createObjectStore('keys');
    open.onerror = () => reject(open.error);
    open.onsuccess = () => {
      const db = open.result;
      const tx = db.transaction('keys', mode);
      const request = action(tx.objectStore('keys'));
      tx.oncomplete = () => { db.close(); resolve(request.result); };
      tx.onabort = tx.onerror = () => { db.close(); reject(tx.error); };
    };
  });
}

async function getOrCreateKey() {
  const saved = await keyStore('readonly', (store) => store.get('aes'));
  if (saved) return saved;
  const key = await crypto.subtle.generateKey({ name: 'AES-GCM', length: 256 }, false, ['encrypt', 'decrypt']);
  await keyStore('readwrite', (store) => store.put(key, 'aes'));
  return key;
}

/** Version 1.0.0 stored a readable key beside the data. Use it once, then replace it. */
async function migrateLegacyKey() {
  const stored = await chrome.storage.local.get([KEY_STORAGE, CIPHER_STORAGE, IV_STORAGE, UPDATED_AT_STORAGE]);
  if (!stored[KEY_STORAGE]) return;
  if (stored[CIPHER_STORAGE] && stored[IV_STORAGE]) {
    try {
      const old = await crypto.subtle.importKey('jwk', stored[KEY_STORAGE], { name: 'AES-GCM' }, false, ['decrypt']);
      const entries = await decryptEntries(old, stored[CIPHER_STORAGE], stored[IV_STORAGE]);
      await saveVault(entries, stored[UPDATED_AT_STORAGE]);
    } catch {
      await chrome.storage.local.remove([CIPHER_STORAGE, IV_STORAGE, UPDATED_AT_STORAGE]);
    }
  }
  await chrome.storage.local.remove(KEY_STORAGE);
}

async function decryptEntries(key, cipher, iv) {
  const plain = await crypto.subtle.decrypt({ name: 'AES-GCM', iv: base64ToBytes(iv) }, key, base64ToBytes(cipher));
  const parsed = JSON.parse(new TextDecoder().decode(plain));
  return parsed && typeof parsed === 'object' ? parsed : {};
}

export function isSensitiveKey(key) {
  const k = String(key || '').toLowerCase();
  if (SENSITIVE_KEYS.has(k)) return true;
  return ['aadhaar', 'aadhar', 'pan_number', 'bank', 'account', 'ifsc', 'passport'].some((t) =>
    k.includes(t)
  );
}

export async function getVaultTtl() {
  const stored = await chrome.storage.local.get(TTL_STORAGE);
  return stored[TTL_STORAGE] || '24h';
}

export async function setVaultTtl(ttl) {
  await chrome.storage.local.set({ [TTL_STORAGE]: ttl });
}

export async function loadVault() {
  await migrateLegacyKey();
  const stored = await chrome.storage.local.get([
    CIPHER_STORAGE,
    IV_STORAGE,
    UPDATED_AT_STORAGE,
    TTL_STORAGE,
  ]);
  const cipher = stored[CIPHER_STORAGE];
  const iv = stored[IV_STORAGE];
  if (!cipher || !iv) {
    return {};
  }

  const ttl = stored[TTL_STORAGE] || '24h';
  const updatedAt = Number(stored[UPDATED_AT_STORAGE] || 0);
  if (ttl === '24h' && updatedAt > 0 && Date.now() - updatedAt > 24 * 60 * 60 * 1000) {
    await clearVault();
    return {};
  }
  if (ttl === '1h' && updatedAt > 0 && Date.now() - updatedAt > 60 * 60 * 1000) {
    await clearVault();
    return {};
  }

  try {
    return await decryptEntries(await getOrCreateKey(), cipher, iv);
  } catch {
    await clearVault();
    return {};
  }
}

export async function saveVault(entries, updatedAt = Date.now()) {
  const key = await getOrCreateKey();
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const encoded = new TextEncoder().encode(JSON.stringify(entries));
  const cipherBuf = await crypto.subtle.encrypt(
    { name: 'AES-GCM', iv },
    key,
    encoded
  );
  await chrome.storage.local.set({
    [CIPHER_STORAGE]: bytesToBase64(new Uint8Array(cipherBuf)),
    [IV_STORAGE]: bytesToBase64(iv),
    [UPDATED_AT_STORAGE]: updatedAt || Date.now(),
  });
}

export async function upsertVaultFields(fields) {
  const current = await loadVault();
  // Fields saved together come from one document, so its expiry date belongs to each of them.
  const validUntil = fields.find((f) => f?.key === 'valid_until')?.value || '';
  for (const field of fields) {
    if (!field || !field.key || !field.value) continue;
    const key = String(field.key).trim();
    current[key] = {
      key,
      label: String(field.label || key.replace(/_/g, ' ')),
      value: String(field.value).trim(),
      source_document: String(field.source_document || 'Manual Entry'),
      confidence: typeof field.confidence === 'number' ? field.confidence : 1.0,
      sensitive: Boolean(field.sensitive) || isSensitiveKey(key),
      needs_review: Boolean(field.needs_review),
      valid_until: String(validUntil),
      updated_at: Date.now(),
    };
  }
  await saveVault(current);
  return current;
}

export async function deleteVaultField(key) {
  const current = await loadVault();
  delete current[key];
  await saveVault(current);
  return current;
}

export async function clearVault() {
  await chrome.storage.local.remove([
    CIPHER_STORAGE,
    IV_STORAGE,
    UPDATED_AT_STORAGE,
    KEY_STORAGE,
  ]);
  await keyStore('readwrite', (store) => store.clear());
}
