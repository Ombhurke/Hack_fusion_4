// The LokSuno sign-in. Only the short-lived access token is held, in memory, for this browser session.
// Web pages and content scripts cannot read chrome.storage.session.
import { WEB_BASE, WEB_ORIGINS } from './config.js';

const SESSION = 'loksuno_session';
const PENDING = 'loksuno_connect_requested_at';
const CONNECT_WINDOW_MS = 5 * 60 * 1000;

/** Expiry in milliseconds, or 0 when the value is not a token. The server checks the signature. */
export function tokenExpiry(token) {
  try {
    const body = String(token).split('.')[1].replace(/-/g, '+').replace(/_/g, '/');
    const { exp } = JSON.parse(atob(body));
    return Number.isFinite(exp) ? exp * 1000 : 0;
  } catch {
    return 0;
  }
}

export async function requestConnection() {
  await chrome.storage.session.set({ [PENDING]: Date.now() });
  await chrome.tabs.create({ url: `${WEB_BASE}/extension/connect` });
}

/** Accept a token only from the LokSuno site, and only shortly after the person asked for it here. */
export async function acceptConnection(message, sender) {
  if (!WEB_ORIGINS.includes(sender?.origin ?? '')) return { ok: false, error: 'origin' };
  if (message?.type !== 'LOKSUNO_CONNECT' || typeof message.access_token !== 'string' || message.access_token.length > 8192) {
    return { ok: false, error: 'message' };
  }
  const stored = await chrome.storage.session.get(PENDING);
  if (!stored[PENDING] || Date.now() - stored[PENDING] > CONNECT_WINDOW_MS) return { ok: false, error: 'not_requested' };
  const expiresAt = tokenExpiry(message.access_token);
  if (expiresAt <= Date.now()) return { ok: false, error: 'expired' };
  await chrome.storage.session.remove(PENDING);
  await chrome.storage.session.set({ [SESSION]: { token: message.access_token, expiresAt } });
  return { ok: true };
}

/** The token, or null once it is within 30 seconds of its end. */
export async function getToken() {
  const { [SESSION]: session } = await chrome.storage.session.get(SESSION);
  if (!session?.token) return null;
  if (session.expiresAt - 30_000 <= Date.now()) {
    await disconnect();
    return null;
  }
  return session.token;
}

export const disconnect = () => chrome.storage.session.remove(SESSION);
