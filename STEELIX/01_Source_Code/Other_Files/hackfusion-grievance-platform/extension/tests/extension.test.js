// Runs with the frontend's Vitest: from frontend/, `npx vitest run extension`.
import { readFileSync } from 'node:fs';
import { webcrypto } from 'node:crypto';

const root = new URL('../', `file:///${process.cwd().replace(/\\/g, '/')}/../extension/tests/`);
const read = (name) => readFileSync(new URL(name, root), 'utf8');

function area() {
  const data = {};
  const listeners = [];
  return {
    data,
    get: async (keys) => Object.fromEntries([keys].flat().filter((k) => k in data).map((k) => [k, structuredClone(data[k])])),
    set: async (values) => { Object.assign(data, structuredClone(values)); listeners.forEach((l) => l()); },
    remove: async (keys) => { for (const k of [keys].flat()) delete data[k]; listeners.forEach((l) => l()); },
    onChanged: { addListener: (l) => listeners.push(l) },
  };
}

// Enough of IndexedDB for one object store. Values are kept as they are, as the browser does for keys.
function fakeIndexedDb() {
  const rows = new Map();
  const later = (target, name) => setTimeout(() => target[name]?.(), 0);
  return {
    rows,
    open() {
      const request = {};
      request.result = {
        createObjectStore() {},
        close() {},
        transaction() {
          const tx = {
            objectStore: () => ({
              get: (k) => ({ result: rows.get(k) }),
              put: (v, k) => { rows.set(k, v); return {}; },
              clear: () => { rows.clear(); return {}; },
            }),
          };
          later(tx, 'oncomplete');
          return tx;
        },
      };
      later(request, 'onsuccess');
      return request;
    },
  };
}

const jwt = (seconds) => `h.${btoa(JSON.stringify({ exp: Math.floor(Date.now() / 1000) + seconds })).replace(/=+$/, '')}.s`;
const SITE = { origin: 'http://127.0.0.1:5173' };
let chromeStub;

beforeEach(() => {
  vi.resetModules();
  chromeStub = {
    storage: { local: area(), session: area() },
    tabs: { create: vi.fn(async () => ({})), query: vi.fn(async () => []), sendMessage: vi.fn(async () => ({})) },
    scripting: { executeScript: vi.fn(async () => []) },
    runtime: { id: 'self', getURL: (p) => p, onMessage: { addListener: vi.fn() }, sendMessage: vi.fn(async () => {}) },
  };
  vi.stubGlobal('chrome', chromeStub);
  vi.stubGlobal('indexedDB', fakeIndexedDb());
  vi.stubGlobal('crypto', webcrypto);
});
afterEach(() => { vi.unstubAllGlobals(); vi.useRealTimers(); document.body.innerHTML = ''; });

describe('manifest', () => {
  const manifest = JSON.parse(read('manifest.json'));
  it('asks for the current tab and the LokSuno API only', () => {
    expect(manifest.permissions.toSorted()).toEqual(['activeTab', 'scripting', 'sidePanel', 'storage']);
    expect(manifest.host_permissions).toEqual(['http://127.0.0.1:8000/*']);
    expect(manifest.content_scripts).toBeUndefined();
    expect(manifest.externally_connectable.matches.every((m) => /^http:\/\/(127\.0\.0\.1|localhost):5173\//.test(m))).toBe(true);
    expect(manifest.content_security_policy.extension_pages).toContain('connect-src http://127.0.0.1:8000;');
  });
  it('has the extension ID that the website sends to', async () => {
    const digest = new Uint8Array(await webcrypto.subtle.digest('SHA-256', Buffer.from(manifest.key, 'base64')));
    const id = [...digest.slice(0, 16)].flatMap((b) => [b >> 4, b & 15]).map((n) => String.fromCharCode(97 + n)).join('');
    expect(read('../frontend/src/features/browser-extension/ExtensionConnectPage.tsx')).toContain(`'${id}'`);
  });
  it('opens the panel from the toolbar click and logs no form data', () => {
    expect(read('background.js')).toContain('openPanelOnActionClick: false');
    const code = ['background.js', 'api.js', 'session.js', 'vault.js', 'matcher.js', 'content.js', 'sidepanel.js'].map(read).join('\n');
    expect(code).not.toMatch(/console\.(log|info|debug|error)/);
    expect(code).not.toMatch(/\.submit\(|requestSubmit/);
    expect(['background.js', 'session.js', 'vault.js', 'matcher.js', 'content.js', 'sidepanel.js'].map(read).join('\n')).not.toMatch(/\bfetch\(|XMLHttpRequest|sendBeacon|WebSocket/);
  });
});

describe('account connection', () => {
  it('accepts a token only from LokSuno, only after a request, and only once', async () => {
    const { acceptConnection, getToken, requestConnection } = await import('../session.js');
    const message = { type: 'LOKSUNO_CONNECT', access_token: jwt(3600) };
    expect(await acceptConnection(message, SITE)).toEqual({ ok: false, error: 'not_requested' });
    await requestConnection();
    expect(await acceptConnection(message, { origin: 'https://evil.example' })).toEqual({ ok: false, error: 'origin' });
    expect(await acceptConnection({ ...message, access_token: 'junk' }, SITE)).toEqual({ ok: false, error: 'expired' });
    expect(await acceptConnection(message, SITE)).toEqual({ ok: true });
    expect(await getToken()).toBe(message.access_token);
    expect(await acceptConnection(message, SITE)).toEqual({ ok: false, error: 'not_requested' });
    expect(chromeStub.storage.local.data).toEqual({});
  });
  it('drops the token when it expires', async () => {
    const { acceptConnection, getToken, requestConnection } = await import('../session.js');
    await requestConnection();
    await acceptConnection({ type: 'LOKSUNO_CONNECT', access_token: jwt(10) }, SITE);
    expect(await getToken()).toBeNull();
    expect(chromeStub.storage.session.data).toEqual({});
  });
});

describe('upload', () => {
  const pdf = () => new File(['%PDF-1.7 synthetic'], 'doc.pdf', { type: 'application/pdf' });
  const reply = (body, status = 200) => new Response(typeof body === 'string' ? body : JSON.stringify(body), { status });
  async function connected() {
    const session = await import('../session.js');
    await session.requestConnection();
    await session.acceptConnection({ type: 'LOKSUNO_CONNECT', access_token: jwt(3600) }, SITE);
    return import('../api.js');
  }
  // jsdom's File has no slice().arrayBuffer().
  beforeEach(() => {
    vi.stubGlobal('File', class extends Blob { constructor(parts, name, o) { super(parts, o); this.name = name; } });
    vi.stubGlobal('Blob', globalThis.Blob);
    Blob.prototype.arrayBuffer ??= function arrayBuffer() {
      return new Promise((resolve) => { const r = new FileReader(); r.onload = () => resolve(r.result); r.readAsArrayBuffer(this); });
    };
  });

  it('sends nothing without a sign-in', async () => {
    const fetchMock = vi.fn(); vi.stubGlobal('fetch', fetchMock);
    const { extractDocument } = await import('../api.js');
    await expect(extractDocument(pdf(), { allowAi: false })).rejects.toMatchObject({ code: 'signin' });
    expect(fetchMock).not.toHaveBeenCalled();
  });
  it.each([
    ['wrong ending', () => new File(['%PDF-'], 'doc.exe', { type: 'application/pdf' })],
    ['renamed content', () => new File(['MZ\0\0'], 'doc.pdf', { type: 'application/pdf' })],
    ['wrong type', () => new File(['%PDF-'], 'doc.pdf', { type: 'text/html' })],
    ['empty', () => new File([], 'doc.txt', { type: 'text/plain' })],
    ['too large', () => new File([new Uint8Array(10 * 1024 * 1024 + 1).fill(65)], 'doc.txt', { type: 'text/plain' })],
  ])('refuses a file before upload: %s', async (_name, make) => {
    const fetchMock = vi.fn(); vi.stubGlobal('fetch', fetchMock);
    const { extractDocument } = await connected();
    await expect(extractDocument(make(), { allowAi: false })).rejects.toMatchObject({ code: 'file' });
    expect(fetchMock).not.toHaveBeenCalled();
  });
  it('sends the consent choice and keeps only well-formed fields', async () => {
    const fetchMock = vi.fn(async () => reply({
      source_document: 'doc.pdf',
      fields: [
        { key: 'full_name', label: 'Full Name', value: 'A\u0000 B', confidence: 0.9 },
        { key: 'BAD KEY<', value: 'x' }, { key: 'dob', value: { a: 1 } }, null,
        { key: 'city', value: 'Nanded', confidence: 9 },
      ],
      warnings: [],
    }));
    vi.stubGlobal('fetch', fetchMock);
    const { extractDocument } = await connected();
    const { fields } = await extractDocument(pdf(), { allowAi: false });
    expect(fields.map((f) => [f.key, f.value, f.confidence])).toEqual([['full_name', 'A B', 0.9], ['city', 'Nanded', 0]]);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('http://127.0.0.1:8000/api/v1/extension/extract-document');
    expect(init.body.get('allow_ai')).toBe('false');
    expect(init.headers.Authorization).toMatch(/^Bearer /);
    expect(init.credentials).toBe('omit');
  });
  it('signs out when the server says the sign-in ended', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => reply({ detail: 'jwt expired at x' }, 401)));
    const { extractDocument } = await connected();
    await expect(extractDocument(pdf(), { allowAi: false })).rejects.toMatchObject({ code: 'signin', message: expect.not.stringContaining('jwt') });
    expect(await (await import('../session.js')).getToken()).toBeNull();
  });
  it.each([[403, 'may not use'], [413, 'larger than 10 MB'], [429, 'Wait a minute'], [500, 'could not read']])('explains status %i without server details', async (status, text) => {
    vi.stubGlobal('fetch', vi.fn(async () => reply({ detail: 'psycopg secret-host' }, status)));
    const { extractDocument } = await connected();
    const error = await extractDocument(pdf(), { allowAi: false }).catch((e) => e);
    expect(error.message).toContain(text);
    expect(error.message).not.toContain('secret-host');
  });
  it('handles a lost network and an unreadable answer', async () => {
    const { extractDocument } = await connected();
    vi.stubGlobal('fetch', vi.fn(async () => { throw new TypeError('Failed to fetch'); }));
    await expect(extractDocument(pdf(), { allowAi: false })).rejects.toMatchObject({ code: 'network' });
    vi.stubGlobal('fetch', vi.fn(async () => reply('<html>')));
    await expect(extractDocument(pdf(), { allowAi: false })).rejects.toMatchObject({ code: 'response' });
  });
});

describe('saved details', () => {
  it('encrypts with a key that cannot be exported and stores no key beside the data', async () => {
    const { loadVault, upsertVaultFields } = await import('../vault.js');
    await upsertVaultFields([{ key: 'pan_number', value: 'ABCDE1234F' }]);
    expect((await loadVault()).pan_number).toMatchObject({ value: 'ABCDE1234F', sensitive: true });
    expect(JSON.stringify(chromeStub.storage.local.data)).not.toMatch(/ABCDE1234F|"k"|jwk/);
    const [key] = indexedDB.rows.values();
    await expect(crypto.subtle.exportKey('jwk', key)).rejects.toThrow();
  });
  it('keeps details saved by version 1.0.0 and removes its readable key', async () => {
    const key = await crypto.subtle.generateKey({ name: 'AES-GCM', length: 256 }, true, ['encrypt', 'decrypt']);
    const iv = crypto.getRandomValues(new Uint8Array(12));
    const cipher = await crypto.subtle.encrypt({ name: 'AES-GCM', iv }, key, new TextEncoder().encode('{"city":{"key":"city","value":"Nanded"}}'));
    const b64 = (b) => Buffer.from(b).toString('base64');
    await chromeStub.storage.local.set({ loksuno_vault_key_jwk: await crypto.subtle.exportKey('jwk', key), loksuno_vault_cipher: b64(cipher), loksuno_vault_iv: b64(iv), loksuno_vault_updated_at: Date.now() - 1000 });
    const { loadVault } = await import('../vault.js');
    expect((await loadVault()).city.value).toBe('Nanded');
    expect(chromeStub.storage.local.data.loksuno_vault_key_jwk).toBeUndefined();
    expect((await loadVault()).city.value).toBe('Nanded');
  });
});

describe('page scan', () => {
  let send;
  beforeEach(() => {
    // jsdom has no layout, so every element is given a size and a text.
    Element.prototype.getBoundingClientRect = () => ({ width: 100, height: 20, top: 0, left: 0, bottom: 20, right: 100 });
    Object.defineProperty(HTMLElement.prototype, 'innerText', { configurable: true, get() { return this.textContent; } });
    globalThis.CSS ??= { escape: (s) => s };
    delete window.__LOKSUNO_CONTENT_LOADED__;
    window.matchMedia = () => ({ matches: true });
    chromeStub.runtime.onMessage.addListener.mockImplementation((listener) => {
      send = (message, sender = { id: 'self' }) => { let answer; listener(message, sender, (r) => { answer = r; }); return answer; };
    });
  });
  const load = (html) => { document.body.innerHTML = html; (0, eval)(read('content.js')); };
  const idsFound = () => send({ type: 'LOKSUNO_SCAN_FORM' }).fields.map((f) => f.id);

  it('skips passwords, codes, CAPTCHAs and PINs under any naming style', () => {
    load(['full_name', 'pincode', 'otp_code', 'loginOtp', 'user_password', 'txtCaptcha', 'cvv', 'mpin'].map((id) => `<label for="${id}">Field</label><input id="${id}">`).join('')
      + '<input id="secret" type="password"><input id="code" autocomplete="one-time-code">');
    expect(idsFound()).toEqual(['full_name', 'pincode']);
  });
  it('reads labels, not what was typed', () => {
    load('<label for="a">Name</label><input id="a" value="Typed Secret">');
    expect(JSON.stringify(send({ type: 'LOKSUNO_SCAN_FORM' }))).not.toContain('Typed Secret');
  });
  it('writes no saved value into the page and ignores events made by the page', () => {
    load('<label for="a">Name</label><input id="a"><label for="b">Aadhaar</label><input id="b">');
    send({ type: 'LOKSUNO_SCAN_FORM' });
    send({ type: 'LOKSUNO_APPLY_HINTS', hints: [{ field_id: 'ls_f_1', state: 'pending', value: 'Asha Private' }, { field_id: 'ls_f_2', state: 'needs_confirmation', value: '' }] });
    expect(document.documentElement.outerHTML).not.toContain('Asha Private');
    const input = document.getElementById('a');
    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', bubbles: true }));
    document.querySelectorAll('[data-loksuno-hint]').forEach((h) => h.dispatchEvent(new MouseEvent('mousedown', { bubbles: true })));
    expect([input.value, document.getElementById('b').value]).toEqual(['', '']);
  });
  it('shows the value in a closed layer that the page cannot open', () => {
    const roots = [];
    const attach = Element.prototype.attachShadow;
    const spy = vi.spyOn(Element.prototype, 'attachShadow').mockImplementation(function (init) {
      const root = attach.call(this, init);
      roots.push({ mode: init.mode, root });
      return root;
    });
    load('<label for="a">Name</label><input id="a"><label for="b">Aadhaar</label><input id="b">');
    send({ type: 'LOKSUNO_SCAN_FORM' });
    send({ type: 'LOKSUNO_APPLY_HINTS', hints: [{ field_id: 'ls_f_1', state: 'pending', value: 'Asha Private' }, { field_id: 'ls_f_2', state: 'needs_confirmation', value: '', display: '•••• 9012' }] });
    spy.mockRestore();
    expect(roots.map((r) => r.mode)).toEqual(['closed', 'closed']);
    expect(roots.map((r) => r.root.querySelector('.text').dataset.text)).toEqual(['Asha Private', '•••• 9012']);
    expect([...document.querySelectorAll('[data-loksuno-hint]')].map((h) => h.shadowRoot)).toEqual([null, null]);
  });
  it('fills only on request, can undo, and never submits', () => {
    const submitted = vi.fn((e) => e.preventDefault());
    load('<form><label for="a">Name</label><input id="a"><button>Send</button></form>');
    document.querySelector('form').addEventListener('submit', submitted);
    send({ type: 'LOKSUNO_SCAN_FORM' });
    expect(send({ type: 'LOKSUNO_FILL_FIELDS', items: [{ field_id: 'ls_f_1', value: 'A B' }] })).toEqual({ filledCount: 1, canUndo: true });
    expect(document.getElementById('a').value).toBe('A B');
    send({ type: 'LOKSUNO_UNDO_FILL' });
    expect(document.getElementById('a').value).toBe('');
    expect(submitted).not.toHaveBeenCalled();
    expect(send({ type: 'LOKSUNO_SCAN_FORM' }, { id: 'another-extension' })).toBeUndefined();
  });
  it('undoes a suggestion accepted with Tab, one step at a time, and tells the panel without the value', () => {
    load('<label for="a">Name</label><input id="a"><label for="g">Gender</label><select id="g"><option value="">Select</option><option value="2">Male</option></select>');
    const keydown = {};
    for (const id of ['a', 'g']) {
      const el = document.getElementById(id);
      const add = el.addEventListener.bind(el);
      el.addEventListener = (type, fn, ...rest) => { if (type === 'keydown') keydown[id] = fn; add(type, fn, ...rest); };
    }
    send({ type: 'LOKSUNO_SCAN_FORM' });
    send({ type: 'LOKSUNO_APPLY_HINTS', hints: [{ field_id: 'ls_f_1', state: 'pending', value: 'Asha Private' }, { field_id: 'ls_f_2', state: 'pending', value: 'Male' }] });
    // A page cannot make a trusted event, so the handler is called as the browser would.
    keydown.a({ isTrusted: true, key: 'Tab' });
    keydown.g({ isTrusted: true, key: 'Tab' });
    const values = () => ['a', 'g'].map((id) => document.getElementById(id).value);
    expect(values()).toEqual(['Asha Private', '2']);
    expect(chromeStub.runtime.sendMessage.mock.calls).toEqual([[{ type: 'LOKSUNO_ACCEPTED' }], [{ type: 'LOKSUNO_ACCEPTED' }]]);
    expect(send({ type: 'LOKSUNO_UNDO_FILL' })).toEqual({ reverted: 1, canUndo: true });
    expect(values()).toEqual(['Asha Private', '']);
    expect(send({ type: 'LOKSUNO_UNDO_FILL' })).toEqual({ reverted: 1, canUndo: false });
    expect(values()).toEqual(['', '']);
  });
  it('chooses the matching answer, so "Male" never selects "Female"', () => {
    load('<label for="g">Gender</label><select id="g"><option value="">Select</option><option value="1">Female</option><option value="2">Male</option></select>'
      + '<label><input type="radio" name="r" value="F" id="rf">Female</label><label><input type="radio" name="r" value="M" id="rm">Male</label>');
    send({ type: 'LOKSUNO_SCAN_FORM' });
    send({ type: 'LOKSUNO_FILL_FIELDS', items: ['ls_f_1', 'ls_f_2', 'ls_f_3'].map((field_id) => ({ field_id, value: 'Male' })) });
    expect(document.getElementById('g').value).toBe('2');
    expect([document.getElementById('rf').checked, document.getElementById('rm').checked]).toEqual([false, true]);
  });
});

describe('value checks', () => {
  it('names what is wrong and stays quiet about good values', async () => {
    const { valueWarning } = await import('../checks.js');
    const good = [['phone', '9876543210'], ['phone', '+91 98765 43210'], ['phone', '09876543210'], ['phone', '९८७६५४३२१०'], ['pincode', '431 602'], ['email', 'a.b@example.com'],
      ['dob', '14/05/1998'], ['dob', '29-02-2000'], ['pan_number', 'abcde1234f'], ['ifsc_code', 'SBIN0001234'], ['aadhaar_number', '9999 9999 0019'], ['full_name', 'आशा पाटील'], ['occupation', 'x'], ['reference_id', 'A1']];
    expect(good.filter(([k, v]) => valueWarning(k, v))).toEqual([]);
    const bad = [['phone', '987654321'], ['phone', '1234567890'], ['phone', '98765432101'], ['pincode', '43160'], ['pincode', '4316022'], ['email', 'a.b@example'], ['dob', '31/02/1998'],
      ['dob', '14/05/2990'], ['dob', '5 May'], ['pan_number', 'ABCD1234F'], ['ifsc_code', 'SBIN1001234'], ['aadhaar_number', '9999 9999 0018'], ['aadhaar_number', '99999999'], ['mobile_number', '987'], ['full_name', 'Asha 9']];
    expect(bad.filter(([k, v]) => !valueWarning(k, v))).toEqual([]);
  });
  it('warns about a certificate from a text file whose date has passed', async () => {
    const { readLabelledText } = await import('../local.js');
    const { upsertVaultFields } = await import('../vault.js');
    const { matchFieldsLocally } = await import('../matcher.js');
    const states = async (until) => {
      const vault = await upsertVaultFields(readLabelledText(`Full Name: Asha P\nAnnual Income: 90000\nValid until: ${until}`, 'income.txt'));
      return matchFieldsLocally([{ field_id: '1', label: 'Annual Income' }, { field_id: '2', label: 'Full Name' }], vault).results.map((r) => [r.state, Boolean(r.warning)]);
    };
    expect(await states('31/03/2020')).toEqual([['needs_confirmation', true], ['pending', false]]);
    expect(await states('31/03/2990')).toEqual([['pending', false], ['pending', false]]);
  });
  it('warns when the server says that an uploaded document has expired', async () => {
    const { readFields } = await import('../api.js');
    const { upsertVaultFields } = await import('../vault.js');
    const { matchFieldsLocally } = await import('../matcher.js');
    const field = (key, value) => ({ key, value, label: key, confidence: 0.9, sensitive: false, needs_review: false });
    const { fields } = readFields({ source_document: 'c.pdf', fields: [field('annual_income', '90000'), field('valid_until', '31/03/2020')] });
    const [result] = matchFieldsLocally([{ field_id: '1', label: 'Annual Income' }], await upsertVaultFields(fields)).results;
    expect([result.state, result.warning]).toEqual(['needs_confirmation', 'The document this came from expired on 31/03/2020.']);
  });
  it('never chooses a doubtful value in advance, and lets the person correct it', async () => {
    document.body.innerHTML = read('sidepanel.html').replace(/<script[^>]*><\/script>/g, '');
    const { upsertVaultFields } = await import('../vault.js');
    await upsertVaultFields([{ key: 'phone', value: '987654321' }]);
    chromeStub.tabs.query.mockResolvedValue([{ id: 7, url: 'https://example.org/' }]);
    chromeStub.tabs.sendMessage.mockImplementation(async (_tab, m) => (m.type === 'LOKSUNO_SCAN_FORM' ? { fields: [{ field_id: 'f1', label: 'Mobile Number', field_type: 'tel', requirement: 'mandatory' }] } : { filledCount: 1, canUndo: true }));
    await import('../sidepanel.js');
    await vi.waitFor(() => expect(document.getElementById('account-status').textContent).toBe('Not connected'));
    // The panel is ready once its saved details and sign-in state are loaded.
    await new Promise((r) => setTimeout(r, 60));
    document.getElementById('btn-scan').click();
    await vi.waitFor(() => expect(document.querySelector('.match-item .value-warning')).not.toBeNull());
    expect(document.querySelector('.match-checkbox').checked).toBe(false);
    const hints = chromeStub.tabs.sendMessage.mock.calls.find(([, m]) => m.type === 'LOKSUNO_APPLY_HINTS')[1].hints;
    expect(hints[0]).toMatchObject({ state: 'needs_confirmation', value: '', check: true });
    const fills = () => chromeStub.tabs.sendMessage.mock.calls.filter(([, m]) => m.type === 'LOKSUNO_FILL_FIELDS').map(([, m]) => m.items[0].value);
    const save = (value) => { document.querySelector('.match-item .missing-input-row input').value = value; document.querySelector('.match-item .missing-input-row .btn').click(); };
    save('12345');
    await new Promise((r) => setTimeout(r, 30));
    expect(fills()).toEqual([]);
    save('98765 43210');
    await vi.waitFor(() => expect(fills()).toEqual(['9876543210']));
    await vi.waitFor(() => expect(document.querySelector('.match-item .value-warning')).toBeNull());
    expect(document.getElementById('stat-ready').textContent).toBe('1');
  });
  it('turns on Undo when the scanned tab reports an accepted suggestion', async () => {
    document.body.innerHTML = read('sidepanel.html').replace(/<script[^>]*><\/script>/g, '');
    chromeStub.tabs.query.mockResolvedValue([{ id: 7, url: 'https://example.org/' }]);
    chromeStub.tabs.sendMessage.mockResolvedValue({ fields: [{ field_id: 'f1', label: 'Zzz' }] });
    await import('../sidepanel.js');
    await vi.waitFor(() => expect(document.getElementById('account-status').textContent).toBe('Not connected'));
    // The panel is ready once its saved details and sign-in state are loaded.
    await new Promise((r) => setTimeout(r, 60));
    document.getElementById('btn-scan').click();
    await vi.waitFor(() => expect(document.getElementById('scan-summary').classList.contains('hidden')).toBe(false));
    const undo = document.getElementById('btn-undo');
    const tell = chromeStub.runtime.onMessage.addListener.mock.calls.at(-1)[0];
    tell({ type: 'LOKSUNO_ACCEPTED' }, { id: 'self', tab: { id: 8 } });
    expect(undo.disabled).toBe(true);
    tell({ type: 'LOKSUNO_ACCEPTED' }, { id: 'self', tab: { id: 7 } });
    expect(undo.disabled).toBe(false);
  });
});

describe('panel consent', () => {
  it('uploads only after the consent box is ticked, and asks again each time', async () => {
    document.body.innerHTML = read('sidepanel.html').replace(/<script[^>]*><\/script>/g, '');
    const upload = vi.fn(async () => ({ fields: [], source: 'x', warning: 'none' }));
    vi.doMock('../api.js', () => ({ extractDocument: upload, ApiError: class extends Error {} }));
    await import('../sidepanel.js');
    await vi.waitFor(() => expect(document.getElementById('account-status').textContent).toBe('Not connected'));
    const [input, consent, button] = ['doc-input', 'consent-upload', 'btn-extract'].map((id) => document.getElementById(id));
    Object.defineProperty(input, 'files', { configurable: true, value: [new File(['%PDF-'], 'a.pdf', { type: 'application/pdf' })] });
    input.dispatchEvent(new Event('change'));
    expect(button.disabled).toBe(true);
    consent.checked = true; consent.dispatchEvent(new Event('change'));
    expect(button.disabled).toBe(false);
    button.click();
    await vi.waitFor(() => expect(upload).toHaveBeenCalledTimes(1));
    expect(upload.mock.calls[0][1]).toEqual({ allowAi: false });
    await vi.waitFor(() => expect(consent.checked).toBe(false));
    expect(button.disabled).toBe(true);
    vi.doUnmock('../api.js');
  });

  it('reads a labelled text file without a sign-in, a consent or any request', async () => {
    document.body.innerHTML = read('sidepanel.html').replace(/<script[^>]*><\/script>/g, '');
    const network = vi.fn();
    vi.stubGlobal('fetch', network);
    await import('../sidepanel.js');
    await vi.waitFor(() => expect(document.getElementById('account-status').textContent).toBe('Not connected'));
    const [input, button] = ['doc-input', 'btn-extract'].map((id) => document.getElementById(id));
    const file = new File([read('sample-citizen-doc.txt')], 'details.txt', { type: 'text/plain' });
    Object.defineProperty(input, 'files', { configurable: true, value: [file] });
    input.dispatchEvent(new Event('change'));
    expect([button.disabled, button.textContent]).toEqual([false, 'Read in this browser']);
    button.click();
    await vi.waitFor(() => expect(document.getElementById('vault-count').textContent).toBe('15'));
    expect(network).not.toHaveBeenCalled();
    const consent = document.getElementById('consent-upload');
    consent.checked = true; consent.dispatchEvent(new Event('change'));
    expect(button.textContent).toBe('Upload and extract');
  });
});

describe('local reading', () => {
  it('takes known labels in three languages and ignores everything else', async () => {
    const { readLabelledText } = await import('../local.js');
    const found = readLabelledText([
      'Name of applicant (as on card): Test Person', 'पत्ता: चाचणी पत्ता', 'मोबाइल नंबर = 0000000000',
      'Aadhaar No.: 0000 0000 0000', 'Password: hunter2', 'OTP: 1234', 'Meeting at 10:30', 'Full Name: Second Person', 'City:',
    ].join('\r\n'), 'a.txt');
    expect(found.map((f) => [f.key, f.value])).toEqual([
      ['full_name', 'Test Person'], ['address', 'चाचणी पत्ता'], ['phone', '0000000000'], ['aadhaar_number', '0000 0000 0000'],
    ]);
    expect(found.map((f) => f.sensitive)).toEqual([false, false, false, true]);
  });

  it('refuses a file that is not text or not UTF-8', async () => {
    const { readTextLocally } = await import('../local.js');
    const file = (bytes) => new File([new Uint8Array(bytes)], 'a.txt', { type: 'text/plain' });
    await expect(readTextLocally(file([0x25, 0x50, 0x44, 0x46, 0x2d]))).rejects.toThrow('does not match');
    await expect(readTextLocally(file([0x4e, 0x3a, 0xff, 0xfe]))).rejects.toThrow('UTF-8');
  });
});
