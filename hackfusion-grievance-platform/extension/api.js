// The only file that sends anything over the network.
import { API_BASE } from './config.js';
import { disconnect, getToken } from './session.js';

export const MAX_UPLOAD_BYTES = 10 * 1024 * 1024;
const TIMEOUT_MS = 60_000;
const TYPES = {
  pdf: 'application/pdf', jpg: 'image/jpeg', jpeg: 'image/jpeg', png: 'image/png', webp: 'image/webp', txt: 'text/plain',
};

export class ApiError extends Error {
  constructor(code, message) {
    super(message);
    this.code = code;
  }
}

export async function detectType(file) {
  const head = new Uint8Array(await file.slice(0, 12).arrayBuffer());
  const text = String.fromCharCode(...head);
  if (text.startsWith('%PDF-')) return 'application/pdf';
  if (text.startsWith('\xff\xd8\xff')) return 'image/jpeg';
  if (text.startsWith('\x89PNG\r\n\x1a\n')) return 'image/png';
  if (text.startsWith('RIFF') && text.slice(8, 12) === 'WEBP') return 'image/webp';
  return head.includes(0) ? 'unknown' : 'text/plain';
}

/** Early feedback only. The server repeats every check. */
export async function checkFile(file) {
  const expected = TYPES[file.name.split('.').pop().toLowerCase()];
  if (!expected || !file.name.includes('.')) throw new ApiError('file', 'Choose a PDF, JPG, PNG, WebP or TXT file.');
  if (file.size === 0) throw new ApiError('file', 'This file is empty.');
  if (file.size > MAX_UPLOAD_BYTES) throw new ApiError('file', 'This file is larger than 10 MB.');
  if (file.type !== expected || (await detectType(file)) !== expected) throw new ApiError('file', 'The file content does not match its name.');
}

// Server text is not shown for these, so an internal detail can never reach the panel.
const MESSAGES = {
  403: 'Your LokSuno account may not use this feature.',
  411: 'The upload could not be sent. Try again.',
  413: 'This file is larger than 10 MB.',
  429: 'Too many documents in a short time. Wait a minute and try again.',
};

/** Keep only well-formed fields. The response is treated as untrusted input. */
export function readFields(data) {
  if (!data || !Array.isArray(data.fields)) throw new ApiError('response', 'The answer from LokSuno could not be read.');
  const clean = (value, max) => (typeof value === 'string' ? value.replace(/[\s\u0000-\u001f\u007f]+/g, ' ').trim().slice(0, max) : '');
  const source = clean(data.source_document, 255) || 'Uploaded document';
  const fields = data.fields.slice(0, 60).flatMap((item) => {
    const key = clean(item?.key, 80);
    const value = clean(item?.value, 1000);
    if (!/^[a-z0-9_]+$/.test(key) || !value) return [];
    const confidence = Number(item.confidence);
    return [{
      key,
      value,
      label: clean(item.label, 120) || key.replace(/_/g, ' '),
      confidence: confidence >= 0 && confidence <= 1 ? confidence : 0,
      sensitive: item.sensitive === true,
      needs_review: item.needs_review === true,
      source_document: source,
    }];
  });
  const warning = Array.isArray(data.warnings) ? clean(data.warnings[0], 240) : '';
  return { fields, source, warning };
}

export async function extractDocument(file, { allowAi }) {
  await checkFile(file);
  const token = await getToken();
  if (!token) throw new ApiError('signin', 'Connect your LokSuno account first.');
  const body = new FormData();
  body.append('allow_ai', allowAi === true ? 'true' : 'false');
  body.append('file', file);
  let response;
  try {
    response = await fetch(`${API_BASE}/api/v1/extension/extract-document`, {
      method: 'POST',
      headers: { Authorization: `Bearer ${token}` },
      body,
      credentials: 'omit',
      redirect: 'error',
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
  } catch (error) {
    throw error?.name === 'TimeoutError'
      ? new ApiError('timeout', 'LokSuno took too long to answer. Nothing was saved.')
      : new ApiError('network', 'LokSuno could not be reached. Nothing was saved.');
  }
  if (response.status === 401) {
    await disconnect();
    throw new ApiError('signin', 'Your LokSuno sign-in has ended. Connect again.');
  }
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const refused = response.status === 400 && typeof data?.detail === 'string' ? data.detail.slice(0, 160) : '';
    throw new ApiError('server', MESSAGES[response.status] ?? (refused || 'LokSuno could not read this document. Nothing was saved.'));
  }
  return readFields(data);
}
