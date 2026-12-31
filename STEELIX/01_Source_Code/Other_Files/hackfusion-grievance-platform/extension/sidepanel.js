import { ApiError, extractDocument } from './api.js';
import { valueWarning } from './checks.js';
import { isTextFile, readTextLocally } from './local.js';
import { matchFieldsLocally } from './matcher.js';
import { normalizeValueForField } from './normalizer.js';
import { disconnect, getToken, requestConnection } from './session.js';
import {
  clearVault,
  deleteVaultField,
  isSensitiveKey,
  loadVault,
  upsertVaultFields,
} from './vault.js';

let currentTabId = null;
let lastMatchResults = [];
let lastSummary = null;
let vaultCache = {};
let activeRecognition = null;

const $ = (id) => document.getElementById(id);

function warningLine(text) {
  const p = document.createElement('p');
  p.className = 'value-warning';
  p.textContent = text;
  return p;
}

function maskValue(value) {
  const text = String(value ?? '').replace(/\s+/g, '');
  return text.length > 6 ? `•••• ${text.slice(-4)}` : '••••';
}

function showToast(message, variant = '') {
  const el = $('toast');
  el.textContent = message;
  el.className = `toast ${variant}`;
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => {
    el.className = 'toast hidden';
  }, 4200);
}

async function getActiveTab() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  return tab || null;
}

async function ensureContentScript(tab) {
  await chrome.scripting.executeScript({
    target: { tabId: tab.id },
    files: ['content.js'],
  });
}

function switchTab(tabName) {
  document.querySelectorAll('.tab').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.tab === tabName);
  });
  document.querySelectorAll('.panel').forEach((panel) => {
    panel.classList.toggle('active', panel.id === `tab-${tabName}`);
  });
}

function requirementBadge(req) {
  const badge = document.createElement('span');
  if (req === 'mandatory') {
    badge.className = 'badge badge-mandatory';
    badge.textContent = 'Mandatory';
  } else if (req === 'optional') {
    badge.className = 'badge badge-optional';
    badge.textContent = 'Optional';
  } else {
    badge.className = 'badge badge-uncertain';
    badge.textContent = 'Uncertain';
  }
  return badge;
}

function jumpButton(fieldId) {
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = 'btn-jump';
  btn.textContent = 'Show';
  btn.title = 'Scroll to this field on the webpage';
  btn.addEventListener('click', async (e) => {
    e.stopPropagation();
    if (currentTabId == null) return;
    await chrome.tabs
      .sendMessage(currentTabId, { type: 'LOKSUNO_JUMP_TO_FIELD', field_id: fieldId })
      .catch(() => showToast('The page has changed. Scan it again.', 'error'));
  });
  return btn;
}

function renderVault() {
  const entries = Object.values(vaultCache);
  $('vault-count').textContent = String(entries.length);
  const container = $('vault-list');
  container.innerHTML = '';

  if (entries.length === 0) {
    const empty = document.createElement('p');
    empty.className = 'muted empty';
    empty.textContent = 'Your local vault is empty. Upload a document or add a field below.';
    container.appendChild(empty);
    return;
  }

  for (const entry of entries) {
    const item = document.createElement('div');
    item.className = 'vault-item';

    const top = document.createElement('div');
    top.className = 'item-top';

    const keyEl = document.createElement('span');
    keyEl.className = 'item-key';
    keyEl.textContent = entry.label || entry.key;

    const delBtn = document.createElement('button');
    delBtn.type = 'button';
    delBtn.className = 'btn btn-danger-outline btn-xs';
    delBtn.textContent = 'Remove';
    delBtn.addEventListener('click', async () => {
      vaultCache = await deleteVaultField(entry.key);
      renderVault();
      showToast(`Removed ${entry.key} from local vault.`);
    });

    top.append(keyEl, delBtn);

    const valEl = document.createElement('div');
    valEl.className = 'item-value';
    valEl.textContent = entry.value;

    const meta = document.createElement('div');
    meta.className = 'item-meta';
    const srcSpan = document.createElement('span');
    srcSpan.textContent = `Source: ${entry.source_document}`;
    const confSpan = document.createElement('span');
    confSpan.className = `badge ${entry.confidence < 0.78 ? 'badge-review' : 'badge-ok'}`;
    confSpan.textContent = `${Math.round(entry.confidence * 100)}%`;
    meta.append(srcSpan, confSpan);

    if (entry.sensitive) {
      const sBadge = document.createElement('span');
      sBadge.className = 'badge badge-sensitive';
      sBadge.textContent = 'Sensitive';
      meta.appendChild(sBadge);
    }

    item.append(top, valEl, meta);
    const warning = valueWarning(entry.key, entry.value, entry.valid_until);
    if (warning) item.appendChild(warningLine(warning));
    container.appendChild(item);
  }
}

async function startVoiceInput(targetInput, micBtn) {
  const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SpeechRec) {
    showToast('Voice input is not supported in this browser.', 'error');
    return;
  }
  if (activeRecognition) {
    try {
      activeRecognition.stop();
    } catch {
      // ignore
    }
    activeRecognition = null;
    document.querySelectorAll('.btn-mic.listening').forEach((b) => b.classList.remove('listening'));
    if (micBtn.dataset.wasListening === '1') {
      micBtn.dataset.wasListening = '0';
      return;
    }
  }

  // Chrome Side Panels cannot show the mic permission prompt directly;
  // check permission first and open the one-time helper tab if needed.
  if (navigator.permissions && navigator.permissions.query) {
    try {
      const perm = await navigator.permissions.query({ name: 'microphone' });
      if (perm.state === 'prompt' || perm.state === 'denied') {
        showToast('Opening tab to enable microphone permission once…');
        await chrome.tabs.create({ url: chrome.runtime.getURL('mic-permission.html') });
        return;
      }
    } catch {
      // Ignore if permissions.query({ name: 'microphone' }) is unavailable
    }
  }

  const recognition = new SpeechRec();
  recognition.lang = $('voice-lang')?.value || 'en-IN';
  recognition.interimResults = false;
  recognition.maxAlternatives = 1;

  activeRecognition = recognition;
  micBtn.classList.add('listening');
  micBtn.dataset.wasListening = '1';
  showToast(`Listening (${recognition.lang})… speak now.`);

  recognition.onresult = (event) => {
    const transcript = event.results?.[0]?.[0]?.transcript?.trim() || '';
    if (transcript) {
      targetInput.value = transcript;
      showToast(`Heard: "${transcript}" — click Save & Fill to apply.`, 'ok');
    }
  };
  recognition.onerror = async (event) => {
    const err = event?.error || 'unknown';
    if (err === 'not-allowed' || err === 'audio-capture' || err === 'service-not-allowed') {
      showToast('Microphone permission needed — opening setup tab…', 'error');
      await chrome.tabs.create({ url: chrome.runtime.getURL('mic-permission.html') });
      return;
    }
    if (err === 'no-speech') {
      showToast('No speech detected. Try speaking closer to the mic.', 'error');
      return;
    }
    showToast(`Voice input stopped (${err}).`, 'error');
  };
  recognition.onend = () => {
    micBtn.classList.remove('listening');
    micBtn.dataset.wasListening = '0';
    if (activeRecognition === recognition) activeRecognition = null;
  };

  try {
    recognition.start();
  } catch (err) {
    micBtn.classList.remove('listening');
    micBtn.dataset.wasListening = '0';
    activeRecognition = null;
    showToast('Voice input could not start.', 'error');
  }
}

const labelOf = (r) => r.field.label || r.field.placeholder || r.field.name || r.field.field_id;

function matchedItem(r) {
  const box = document.createElement('div');
  box.className = 'match-item';

  const label = document.createElement('label');
  label.className = 'inline-check';

  const cb = document.createElement('input');
  cb.type = 'checkbox';
  cb.className = 'match-checkbox';
  // A sensitive or uncertain value is never chosen in advance.
  cb.checked = !r.needs_confirmation;
  cb.dataset.fieldId = r.field.field_id;
  cb.dataset.sensitive = r.sensitive ? '1' : '0';
  cb.dataset.value = r.value;

  const textWrap = document.createElement('div');
  textWrap.style.flex = '1';

  const top = document.createElement('div');
  top.className = 'item-top';
  const title = document.createElement('span');
  title.className = 'item-key';
  title.textContent = labelOf(r);
  top.append(title, jumpButton(r.field.field_id));

  const val = document.createElement('div');
  val.className = 'item-value';
  val.textContent = r.value;

  const meta = document.createElement('div');
  meta.className = 'item-meta';
  meta.appendChild(requirementBadge(r.requirement));
  const src = document.createElement('span');
  src.textContent = `From ${r.source_document}`;
  meta.appendChild(src);
  if (r.format_hint) {
    const fmt = document.createElement('span');
    fmt.className = 'badge badge-ok';
    fmt.textContent = r.format_hint;
    meta.appendChild(fmt);
  }
  if (r.sensitive) {
    const sb = document.createElement('span');
    sb.className = 'badge badge-sensitive';
    sb.textContent = 'Sensitive';
    meta.appendChild(sb);
  } else if (r.needs_confirmation) {
    const cbBadge = document.createElement('span');
    cbBadge.className = 'badge badge-review';
    cbBadge.textContent = 'Confirm';
    meta.appendChild(cbBadge);
  }

  textWrap.append(top, val, meta);
  label.append(cb, textWrap);
  box.appendChild(label);
  if (r.warning) {
    box.append(
      warningLine(r.warning),
      valueInputRow(r, r.vault_key, 'Type the correct value', (value) => {
        if (r.needs_confirmation && !r.sensitive) lastSummary.needs_confirmation -= 1;
        Object.assign(r, { value, warning: '', needs_confirmation: r.sensitive, source_document: 'Manual / Voice Entry' });
        box.replaceWith(matchedItem(r));
        renderStats();
        updateFillCount();
      })
    );
  }
  return box;
}

/** A box to type or speak a value, with a button that saves it and fills the field. */
function valueInputRow(r, key, placeholder, onSaved) {
  const fieldLabel = labelOf(r);
  let doubted = null;
  const inputRow = document.createElement('div');
  inputRow.className = 'missing-input-row';
  const input = document.createElement('input');
  input.type = 'text';
  input.placeholder = placeholder;
  input.setAttribute('aria-label', `${placeholder}: ${fieldLabel}`);

  const micBtn = document.createElement('button');
  micBtn.type = 'button';
  micBtn.className = 'btn-mic';
  micBtn.title = 'Speak value (EN / HI / MR)';
  micBtn.innerHTML =
    '<svg class="icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 1a3 3 0 0 0-3 3v8a3 3 0 0 0 6 0V4a3 3 0 0 0-3-3z"></path><path d="M19 10v2a7 7 0 0 1-14 0v-2"></path><line x1="12" y1="19" x2="12" y2="23"></line><line x1="8" y1="23" x2="16" y2="23"></line></svg>';
  micBtn.addEventListener('click', () => startVoiceInput(input, micBtn));

  const applyBtn = document.createElement('button');
  applyBtn.type = 'button';
  applyBtn.className = 'btn btn-secondary btn-xs';
  applyBtn.textContent = 'Save & Fill';
  applyBtn.addEventListener('click', async () => {
    const val = input.value.trim();
    if (!val) return;
    const warning = valueWarning(key, val);
    if (warning && doubted !== val) {
      doubted = val;
      showToast(`${warning} Press Save & Fill again to use it anyway.`, 'error');
      return;
    }
    const value = normalizeValueForField(key, val, r.format_hint, r.field.field_type);
    vaultCache = await upsertVaultFields([
      {
        key,
        label: fieldLabel,
        value: val,
        source_document: 'Manual / Voice Entry',
        confidence: 1.0,
        sensitive: isSensitiveKey(key),
      },
    ]);
    renderVault();
    if (currentTabId != null) {
      const res = await chrome.tabs
        .sendMessage(currentTabId, { type: 'LOKSUNO_FILL_FIELDS', items: [{ field_id: r.field.field_id, value }] })
        .catch(() => null);
      if (!res?.filledCount) {
        showToast(`Saved "${fieldLabel}", but the page did not accept it. Fill it in yourself.`, 'error');
        return;
      }
      $('btn-undo').disabled = !res.canUndo;
    }
    onSaved?.(value);
    showToast(`Saved "${fieldLabel}" in this browser and filled the field.`, 'ok');
  });

  inputRow.append(input, micBtn, applyBtn);
  return inputRow;
}

function updateFillCount() {
  const boxes = Array.from(document.querySelectorAll('.match-checkbox'));
  const chosen = boxes.filter((cb) => cb.checked).length;
  $('btn-fill').disabled = boxes.length === 0;
  $('btn-fill').textContent = chosen ? `Fill Approved Fields (${chosen})` : 'Fill Approved Fields';
  $('select-all-matched').checked = boxes.length > 0 && chosen === boxes.length;
}

function renderStats() {
  const { total, matched, missing, mandatory, optional, uncertain, needs_confirmation: confirm } = lastSummary;
  const ready = matched - confirm;
  const numbers = { total, matched, missing, mandatory, optional, uncertain, confirm, ready };
  for (const [name, value] of Object.entries(numbers)) $(`stat-${name}`).textContent = String(value);
  const shares = { ready, confirm, missing: total - matched };
  for (const [name, value] of Object.entries(shares)) $(`bar-${name}`).style.flexGrow = String(value);
}

function renderScanResults() {
  if (!lastSummary) return;
  $('scan-summary').classList.remove('hidden');
  renderStats();

  const matchedItems = lastMatchResults.filter((r) => r.matched);
  const missingItems = lastMatchResults.filter((r) => r.state === 'missing' || r.state === 'unavailable');

  $('matched-count').textContent = String(matchedItems.length);
  $('missing-count').textContent = String(missingItems.length);

  const matchedContainer = $('matched-list');
  matchedContainer.innerHTML = '';
  let hasSensitive = false;

  if (matchedItems.length === 0) {
    const p = document.createElement('p');
    p.className = 'muted empty';
    p.textContent = 'No matching vault fields found for this page yet.';
    matchedContainer.appendChild(p);
  } else {
    for (const r of matchedItems) {
      if (r.sensitive) hasSensitive = true;
      matchedContainer.appendChild(matchedItem(r));
    }
  }

  $('sensitive-gate').classList.toggle('hidden', !hasSensitive);
  $('confirm-sensitive').checked = false;
  updateFillCount();
  $('btn-clear-hints').disabled = lastMatchResults.length === 0;

  // Missing + Gap Assistant + Voice Fill
  const missingContainer = $('missing-list');
  const gapSummary = $('gap-summary');
  missingContainer.innerHTML = '';

  if (missingItems.length === 0) {
    gapSummary.classList.add('hidden');
    const p = document.createElement('p');
    p.className = 'muted empty';
    p.textContent = 'All detected fields matched your local Vault!';
    missingContainer.appendChild(p);
    return;
  }

  const docCounts = new Map();
  for (const r of missingItems) {
    if (r.recommended_document) {
      docCounts.set(r.recommended_document, (docCounts.get(r.recommended_document) || 0) + 1);
    }
  }
  const totalFillable = matchedItems.length + missingItems.length;
  if (docCounts.size > 0) {
    const docsText = Array.from(docCounts.entries())
      .map(([doc, count]) => `${doc} (${count})`)
      .join(', ');
    gapSummary.textContent = `Matched ${matchedItems.length}/${totalFillable} fields. Upload: ${docsText} — or type/speak them below.`;
  } else {
    gapSummary.textContent = `Matched ${matchedItems.length}/${totalFillable} fields. Enter or speak the remaining ${missingItems.length} field(s) below.`;
  }
  gapSummary.classList.remove('hidden');

  for (const r of missingItems) {
    const fieldLabel = labelOf(r);
    const box = document.createElement('div');
    box.className = 'missing-item';

    const top = document.createElement('div');
    top.className = 'item-top';
    const lbl = document.createElement('span');
    lbl.className = 'item-key';
    lbl.textContent = fieldLabel;
    top.append(lbl, jumpButton(r.field.field_id));
    box.appendChild(top);

    const meta = document.createElement('div');
    meta.className = 'item-meta';
    meta.appendChild(requirementBadge(r.requirement));
    if (r.state === 'unavailable') {
      const ub = document.createElement('span');
      ub.className = 'badge badge-optional';
      ub.textContent = 'Manual file upload';
      meta.appendChild(ub);
    } else if (r.recommended_document) {
      const docBadge = document.createElement('span');
      docBadge.className = 'badge badge-doc';
      docBadge.textContent = `Upload: ${r.recommended_document}`;
      meta.appendChild(docBadge);
    }
    box.appendChild(meta);

    if (r.state !== 'unavailable') {
      const key =
        r.suggested_key ||
        fieldLabel.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_|_$/g, '') ||
        r.field.field_id;
      box.appendChild(valueInputRow(r, key, `Type or speak ${fieldLabel}`));
    }

    missingContainer.appendChild(box);
  }
}

async function renderAccount() {
  const connected = Boolean(await getToken());
  $('account-status').textContent = connected ? 'LokSuno account connected' : 'Not connected';
  $('btn-connect').textContent = connected ? 'Disconnect' : 'Connect account';
  $('btn-connect').dataset.connected = connected ? '1' : '0';
}

// A text file is read in this browser unless the person chooses to send it.
function readsHere() {
  return isTextFile($('doc-input').files?.[0]) && !$('consent-upload').checked;
}

function updateExtractButton() {
  const here = readsHere();
  $('btn-extract').disabled = !$('doc-input').files?.[0] || (!here && !$('consent-upload').checked);
  $('btn-extract').textContent = here ? 'Read in this browser' : 'Upload and extract';
}

async function handleExtract() {
  const fileInput = $('doc-input');
  const file = fileInput.files?.[0];
  const here = readsHere();
  // The consent covers one upload. It is cleared below and asked for again each time.
  if (!file || (!here && !$('consent-upload').checked)) return;

  const btn = $('btn-extract');
  btn.disabled = true;
  btn.textContent = 'Reading the document…';
  try {
    const { fields, source, warning } = here
      ? await readTextLocally(file)
      : await extractDocument(file, { allowAi: $('consent-ai').checked });
    if (fields.length > 0) {
      vaultCache = await upsertVaultFields(fields);
      renderVault();
      showToast(`Saved ${fields.length} field(s) from ${source} in this browser. Check them before use.`, 'ok');
    } else {
      showToast(warning || 'No fields were found. You can add them yourself.', 'error');
    }
    fileInput.value = '';
    $('upload-label').textContent = 'Choose a document to extract';
  } catch (err) {
    showToast(err instanceof ApiError ? err.message : 'The document could not be read. Nothing was saved.', 'error');
  } finally {
    $('consent-upload').checked = false;
    $('consent-ai').checked = false;
    updateExtractButton();
    await renderAccount();
  }
}

async function handleScanPage() {
  const tab = await getActiveTab();
  if (!tab || typeof tab.id !== 'number') {
    showToast('No active browser tab found.', 'error');
    return;
  }
  // Chrome gives access to a tab only after a click on the toolbar icon in that tab.
  if (!tab.url) {
    showToast('Click the LokSuno toolbar icon on this page first, then scan.', 'error');
    return;
  }
  if (!/^(https?|file):/i.test(tab.url)) {
    showToast('This page cannot be scanned. Open a website form first.', 'error');
    return;
  }

  currentTabId = tab.id;
  const btn = $('btn-scan');
  const progress = $('scan-progress');
  const progressText = $('scan-progress-text');
  btn.disabled = true;
  $('scan-label').textContent = 'Scanning…';
  progress.classList.remove('hidden');
  progressText.textContent = 'Scanning active webpage DOM…';

  try {
    await ensureContentScript(tab);
    const scan = await chrome.tabs.sendMessage(currentTabId, {
      type: 'LOKSUNO_SCAN_FORM',
    });
    const fields = Array.isArray(scan?.fields) ? scan.fields : [];
    $('btn-undo').disabled = !scan?.canUndo;
    if (fields.length === 0) {
      await chrome.tabs.sendMessage(currentTabId, { type: 'LOKSUNO_STOP_SCAN_ANIM' }).catch(() => {});
      showToast('No fillable form fields found on this page.', 'error');
      return;
    }

    progressText.textContent = `Matching ${fields.length} fields in this browser…`;
    const { results, summary } = matchFieldsLocally(fields, vaultCache);
    lastMatchResults = results;
    lastSummary = summary;

    // Immediately show contextual inline hints beside every detected field
    const hintsPayload = results.map((r) => ({
      field_id: r.field.field_id,
      state: r.state,
      requirement: r.requirement,
      // The page side needs a value only where Tab may accept it.
      value: r.state === 'pending' ? r.value : '',
      // Shown on the page but never filled from there. An ID or bank number shows only its last 4.
      display: r.state === 'needs_confirmation' ? (r.sensitive ? maskValue(r.value) : r.value) : '',
      recommended_document: r.recommended_document || null,
      check: Boolean(r.warning),
    }));
    await chrome.tabs.sendMessage(currentTabId, {
      type: 'LOKSUNO_APPLY_HINTS',
      hints: hintsPayload,
    });

    renderScanResults();
    showToast(
      `Found ${summary.total} field(s): ${summary.mandatory} mandatory, ${summary.matched} matched, ${summary.missing} missing.`,
      'ok'
    );
  } catch (err) {
    console.warn('LokSuno scan failed:', err?.name);
    showToast('This page could not be scanned. Click the LokSuno toolbar icon on it and try again.', 'error');
  } finally {
    if (currentTabId != null) {
      setTimeout(() => {
        chrome.tabs.sendMessage(currentTabId, { type: 'LOKSUNO_STOP_SCAN_ANIM' }).catch(() => {});
      }, 650);
    }
    progress.classList.add('hidden');
    btn.disabled = false;
    $('scan-label').textContent = 'Scan This Page';
  }
}

async function handleFillApproved() {
  if (currentTabId == null) return;
  const checkboxes = Array.from(document.querySelectorAll('.match-checkbox:checked'));
  if (checkboxes.length === 0) {
    showToast('Select at least one field to fill.', 'error');
    return;
  }

  const wantsSensitive = checkboxes.some((cb) => cb.dataset.sensitive === '1');
  if (wantsSensitive && !$('confirm-sensitive').checked) {
    showToast('Please check the Sensitive Fields confirmation box first.', 'error');
    return;
  }

  const items = checkboxes.map((cb) => ({
    field_id: cb.dataset.fieldId,
    value: cb.dataset.value,
  }));

  try {
    const res = await chrome.tabs.sendMessage(currentTabId, {
      type: 'LOKSUNO_FILL_FIELDS',
      items,
    });
    $('btn-undo').disabled = !res?.canUndo;
    showToast(`Filled ${res?.filledCount || 0} field(s). Review & submit manually.`, 'ok');
  } catch (err) {
    console.warn('LokSuno fill failed:', err?.name);
    showToast('The page has changed. Scan it again before you fill.', 'error');
  }
}

async function init() {
  vaultCache = await loadVault();
  renderVault();

  document.querySelectorAll('.tab').forEach((btn) => {
    btn.addEventListener('click', () => switchTab(btn.dataset.tab));
  });

  $('doc-input').addEventListener('change', (e) => {
    const file = e.target.files?.[0];
    $('upload-label').textContent = file ? file.name : 'Choose a document to extract';
    updateExtractButton();
  });
  $('consent-upload').addEventListener('change', updateExtractButton);
  $('btn-connect').addEventListener('click', async () => {
    if ($('btn-connect').dataset.connected === '1') await disconnect();
    else await requestConnection();
    await renderAccount();
  });
  chrome.storage.session.onChanged.addListener(() => void renderAccount());
  await renderAccount();

  $('btn-extract').addEventListener('click', handleExtract);

  $('btn-wipe').addEventListener('click', async () => {
    await clearVault();
    vaultCache = {};
    renderVault();
    showToast('All saved details were deleted from this browser.', 'ok');
  });

  $('btn-manual-save').addEventListener('click', async () => {
    const rawKey = $('manual-key').value.trim();
    const val = $('manual-value').value.trim();
    if (!rawKey || !val) {
      showToast('Enter both a key name and value.', 'error');
      return;
    }
    const key = rawKey.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_|_$/g, '');
    vaultCache = await upsertVaultFields([
      {
        key,
        label: rawKey,
        value: val,
        source_document: 'Manual Entry',
        confidence: 1.0,
        sensitive: isSensitiveKey(key),
      },
    ]);
    $('manual-key').value = '';
    $('manual-value').value = '';
    renderVault();
    showToast(`Saved "${key}" to encrypted local vault.`, 'ok');
  });

  $('btn-scan').addEventListener('click', handleScanPage);
  $('btn-clear-hints').addEventListener('click', async () => {
    if (currentTabId == null) return;
    await chrome.tabs.sendMessage(currentTabId, { type: 'LOKSUNO_CLEAR_HINTS' }).catch(() => {});
    $('btn-clear-hints').disabled = true;
    showToast('Cleared inline page hints.');
  });
  $('btn-fill').addEventListener('click', handleFillApproved);
  chrome.runtime.onMessage.addListener((message, sender) => {
    if (sender?.id !== chrome.runtime.id || message?.type !== 'LOKSUNO_ACCEPTED') return;
    if (sender.tab?.id === currentTabId) $('btn-undo').disabled = false;
  });

  $('btn-undo').addEventListener('click', async () => {
    if (currentTabId == null) return;
    const res = await chrome.tabs.sendMessage(currentTabId, { type: 'LOKSUNO_UNDO_FILL' }).catch(() => null);
    $('btn-undo').disabled = !res?.canUndo;
    showToast(`Reverted ${res?.reverted || 0} field(s).`, 'ok');
  });

  $('select-all-matched').addEventListener('change', (e) => {
    document.querySelectorAll('.match-checkbox').forEach((cb) => {
      cb.checked = e.target.checked;
    });
    updateFillCount();
  });

  $('matched-list').addEventListener('change', updateFillCount);
  $('btn-upload-missing').addEventListener('click', () => switchTab('vault'));
}

init();
