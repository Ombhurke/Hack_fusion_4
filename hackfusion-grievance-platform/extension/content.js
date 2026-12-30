// LokSuno content script
// - Injected only when the user clicks "Scan This Page", with temporary access to that tab
// - Stored values are never written into page elements before the user accepts them, because the
//   page can read its own elements. Hints say that a suggestion exists; the panel shows the value.
// - Only real key presses and clicks are obeyed, not events made by the page
// - Multi-signal label & mandatory / optional / uncertain classification
// - Filters out search bars, nav controls, passwords, OTPs, and CAPTCHAs
// - Independent per-field hint state machine:
//     pending | focused | filled | missing | needs_confirmation | unavailable
// - Keyboard UX: press TAB on an empty focused field to accept its pending suggestion
// - Mouse UX: focus hides that hint; blur while empty restores it; typing closes it; clearing restores it
// - MutationObserver repositioning + full cleanup on re-scan / page navigation
// - HARD GUARDRAIL: Never submits any form, never solves CAPTCHAs, never handles OTPs or passwords

(() => {
  if (window.__LOKSUNO_CONTENT_LOADED__) {
    return;
  }
  window.__LOKSUNO_CONTENT_LOADED__ = true;

  const ELEMENT_REGISTRY = new Map();
  const FIELD_STATES = new Map(); // field_id -> { state, baseState, value, label, source_document, requirement, el, hintEl, listeners }
  let UNDO_SNAPSHOT = [];
  let SCAN_OVERLAY = null;
  let REPOSITION_RAF = null;
  let MUTATION_OBSERVER = null;
  let LAST_URL = window.location.href;

  const SKIP_TYPES = new Set(['password', 'hidden', 'submit', 'button', 'reset', 'image', 'search']);
  // Keep in step with _SECRET_WORDS in backend/app/features/browser_extension/service.py.
  const SECRET_WORDS = new RegExp(
    '\\botp|otp\\b|captcha|password|passwd|passcode|passphrase|\\bpwd\\b|\\bcvv|\\bcvc|' +
      '\\b[mt]pin\\b|\\b(atm|upi|secret|security|login|transaction|card) ?pin\\b|' +
      '\\bone time (code|pin)\\b|\\b(verification|authentication|auth|security|login) ?code\\b|' +
      '\\bsecurity (question|answer|text)\\b|\\b2fa\\b'
  );
  const SECRET_WORDS_INDIC = ['ओटीपी', 'पासवर्ड', 'कॅप्चा', 'कैप्चा'];

  /** True for passwords, one-time codes, CAPTCHAs and PINs, also inside names like loginOtp. */
  function isSecretField(text) {
    const words = text.replace(/([a-z0-9])([A-Z])/g, '$1 $2').replace(/[^A-Za-z0-9]+/g, ' ').toLowerCase();
    return SECRET_WORDS.test(words) || SECRET_WORDS_INDIC.some((word) => text.includes(word));
  }

  const SEARCH_KEYWORDS = /\b(search|find scheme|lookup|query)\b/i;
  const OPTIONAL_KEYWORDS = /(\(optional\)|\boptional\b|वैकल्पिक|ऐच्छिक)/i;
  const MANDATORY_TEXT_KEYWORDS = /(\(required\)|\bmandatory\b|\brequired\b|आवश्यक|अनिवार्य)/i;

  const MULTILINGUAL_OPTION_SYNONYMS = {
    male: ['male', 'm', 'पुरुष', 'पु'],
    female: ['female', 'f', 'महिला', 'स्त्री', 'म'],
    other: ['other', 'others', 'इतर', 'अन्य'],
    maharashtra: ['maharashtra', 'महाराष्ट्र', 'mh'],
  };

  function isVisible(el) {
    if (!el || el.disabled) return false;
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || Number(style.opacity) === 0) {
      return false;
    }
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  }

  function isLikelySearchOrNav(el, combinedText) {
    if ((el.getAttribute('role') || '').toLowerCase() === 'searchbox') return true;
    if (el.closest('[role="search"], nav')) return true;
    const inHeader = Boolean(el.closest('header'));
    if (inHeader && SEARCH_KEYWORDS.test(combinedText)) return true;
    const nameId = `${el.getAttribute('name') || ''} ${el.getAttribute('id') || ''} ${el.getAttribute('placeholder') || ''}`;
    if (SEARCH_KEYWORDS.test(nameId) && !el.closest('form')) return true;
    return false;
  }

  function findRawLabel(el) {
    if (el.id) {
      const explicit = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (explicit && explicit.innerText.trim()) return explicit.innerText.trim();
    }
    const wrappingLabel = el.closest('label');
    if (wrappingLabel && wrappingLabel.innerText.trim()) {
      return wrappingLabel.innerText.trim();
    }
    const labelledBy = el.getAttribute('aria-labelledby');
    if (labelledBy) {
      const parts = labelledBy
        .split(/\s+/)
        .map((id) => document.getElementById(id)?.innerText?.trim())
        .filter(Boolean);
      if (parts.length) return parts.join(' ');
    }
    const prev = el.previousElementSibling;
    if (prev && ['LABEL', 'SPAN', 'DIV', 'P'].includes(prev.tagName)) {
      const text = prev.innerText?.trim() || '';
      if (text && text.length <= 140) return text;
    }
    const td = el.closest('td');
    if (td && td.previousElementSibling) {
      const text = td.previousElementSibling.innerText?.trim() || '';
      if (text && text.length <= 140) return text;
    }
    const parent = el.parentElement;
    if (parent) {
      const lbl = parent.querySelector('label');
      if (lbl && lbl.innerText.trim() && lbl.innerText.trim().length <= 140) {
        return lbl.innerText.trim();
      }
    }
    return el.getAttribute('data-label') || '';
  }

  function findDescriptionText(el) {
    const describedBy = el.getAttribute('aria-describedby');
    if (describedBy) {
      return describedBy
        .split(/\s+/)
        .map((id) => document.getElementById(id)?.innerText?.trim())
        .filter(Boolean)
        .join(' ')
        .slice(0, 160);
    }
    const next = el.nextElementSibling;
    if (next && ['SMALL', 'SPAN', 'P'].includes(next.tagName) && !next.dataset.loksunoHint) {
      const txt = next.innerText?.trim() || '';
      if (txt.length <= 100) return txt;
    }
    return '';
  }

  function classifyRequirement(el, rawLabel, description) {
    const text = `${rawLabel} ${description} ${el.getAttribute('placeholder') || ''}`;
    const hasRequiredAttr =
      el.required ||
      el.getAttribute('aria-required') === 'true' ||
      el.hasAttribute('data-required');
    const hasAsterisk =
      rawLabel.includes('*') ||
      (el.getAttribute('placeholder') || '').includes('*') ||
      Boolean(el.closest('.field, .form-group, tr')?.querySelector('.required, .req, [aria-hidden="true"]')?.innerText?.includes('*'));

    if (hasRequiredAttr || hasAsterisk || MANDATORY_TEXT_KEYWORDS.test(text)) {
      return 'mandatory';
    }
    if (OPTIONAL_KEYWORDS.test(text)) {
      return 'optional';
    }
    return 'uncertain';
  }

  function startScanAnimation(fieldElements) {
    stopScanAnimation();
    if (window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
      return;
    }

    const overlay = document.createElement('div');
    overlay.id = 'loksuno-scan-overlay';
    overlay.style.cssText = [
      'position:fixed',
      'inset:0',
      'pointer-events:none',
      'z-index:2147483635',
      'overflow:hidden',
      'background:rgba(20,33,61,0.06)',
      'transition:opacity 0.25s ease',
    ].join(';');

    const beam = document.createElement('div');
    beam.style.cssText = [
      'position:absolute',
      'left:0',
      'right:0',
      'height:3px',
      'background:linear-gradient(90deg, transparent, #fca311 20%, #14213d 50%, #fca311 80%, transparent)',
      'box-shadow:0 0 18px 4px rgba(252,163,17,0.55)',
      'top:-4px',
      'transition:top 0.85s cubic-bezier(0.4, 0, 0.2, 1)',
    ].join(';');

    const pill = document.createElement('div');
    pill.textContent = `LokSuno scanning ${fieldElements.length} field${fieldElements.length === 1 ? '' : 's'}…`;
    pill.style.cssText = [
      'position:fixed',
      'top:14px',
      'left:50%',
      'transform:translateX(-50%)',
      'background:#14213d',
      'color:#fca311',
      'border:1px solid #fca311',
      'border-radius:999px',
      'padding:6px 14px',
      'font-size:12px',
      'font-weight:700',
      'font-family:system-ui,sans-serif',
      'box-shadow:0 6px 20px rgba(0,0,0,0.28)',
    ].join(';');

    overlay.append(beam, pill);
    document.body.appendChild(overlay);
    SCAN_OVERLAY = overlay;

    requestAnimationFrame(() => {
      beam.style.top = '100%';
    });

    fieldElements.forEach((el, idx) => {
      const prevOutline = el.style.outline;
      const prevOffset = el.style.outlineOffset;
      const prevTransition = el.style.transition;
      setTimeout(() => {
        if (!el.isConnected) return;
        el.style.transition = 'outline-color 0.2s ease, outline-offset 0.2s ease';
        el.style.outline = '2px solid #fca311';
        el.style.outlineOffset = '2px';
        setTimeout(() => {
          if (!el.isConnected) return;
          el.style.outline = prevOutline;
          el.style.outlineOffset = prevOffset;
          el.style.transition = prevTransition;
        }, 380);
      }, Math.min(idx * 55, 480));
    });
  }

  function stopScanAnimation() {
    if (SCAN_OVERLAY) {
      SCAN_OVERLAY.style.opacity = '0';
      const old = SCAN_OVERLAY;
      SCAN_OVERLAY = null;
      setTimeout(() => old.remove(), 220);
    }
  }

  function isFieldFilled(el) {
    const tag = el.tagName.toLowerCase();
    const rawType = tag === 'input' ? (el.getAttribute('type') || 'text').toLowerCase() : tag;
    if (rawType === 'checkbox' || rawType === 'radio') return Boolean(el.checked);
    return String(el.value || '').trim().length > 0;
  }

  /** Whole words only: "male" must not choose "Female". */
  function pickOption(options, value, textsOf) {
    const target = String(value ?? '').trim().toLowerCase();
    if (!target) return null;
    const group = Object.values(MULTILINGUAL_OPTION_SYNONYMS).find((words) => words.includes(target)) || [target];
    const texts = options.map((o) => textsOf(o).map((t) => String(t || '').trim().toLowerCase()));
    const exact = texts.findIndex((list) => list.some((t) => group.includes(t)));
    if (exact >= 0) return options[exact];
    const words = texts.findIndex((list) => list.some((t) => {
      const parts = t.split(/[^\p{L}\p{M}\p{N}]+/u).join(' ');
      return group.some((g) => g.length > 2 && ` ${parts} `.includes(` ${g} `));
    }));
    return words >= 0 ? options[words] : null;
  }

  function setNativeValue(el, value) {
    const tag = el.tagName.toLowerCase();
    const rawType = tag === 'input' ? (el.getAttribute('type') || 'text').toLowerCase() : tag;

    if (tag === 'select') {
      const match = pickOption(Array.from(el.options), value, (o) => [o.value, o.text]);
      if (!match) return false;
      const desc = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value');
      if (desc && desc.set) desc.set.call(el, match.value);
      else el.value = match.value;
      el.dispatchEvent(new Event('input', { bubbles: true }));
      el.dispatchEvent(new Event('change', { bubbles: true }));
      return true;
    }

    if (rawType === 'checkbox' || rawType === 'radio') {
      const yes = ['true', 'yes', '1', 'on'].includes(String(value || '').trim().toLowerCase());
      // One radio button stands for one answer, so choose it only when that answer matches.
      if (rawType === 'radio' && !pickOption([el], value, () => [el.value, el.closest('label')?.innerText || findRawLabel(el)])) return false;
      el.checked = rawType === 'radio' ? true : yes;
      el.dispatchEvent(new Event('change', { bubbles: true }));
      return true;
    }

    const proto = tag === 'textarea' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    const descriptor = Object.getOwnPropertyDescriptor(proto, 'value');
    if (descriptor && descriptor.set) descriptor.set.call(el, String(value ?? ''));
    else el.value = String(value ?? '');
    el.dispatchEvent(new Event('input', { bubbles: true }));
    el.dispatchEvent(new Event('change', { bubbles: true }));
    return true;
  }

  function applyHighlight(el, color = '#fca311') {
    const origOutline = el.style.outline;
    const origOffset = el.style.outlineOffset;
    const origBg = el.style.backgroundColor;
    el.style.outline = `2px solid ${color}`;
    el.style.outlineOffset = '2px';
    el.style.backgroundColor = '#fffbeb';
    setTimeout(() => {
      el.style.outline = origOutline;
      el.style.outlineOffset = origOffset;
      el.style.backgroundColor = origBg;
    }, 2600);
  }

  function positionHint(entry) {
    const { el, hintEl } = entry;
    if (!hintEl || !el || !el.isConnected) return;
    const rect = el.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) {
      hintEl.style.display = 'none';
      return;
    }
    hintEl.style.top = `${window.scrollY + rect.bottom + 3}px`;
    hintEl.style.left = `${window.scrollX + rect.left}px`;
    hintEl.style.maxWidth = `${Math.max(rect.width, 190)}px`;
  }

  function updateHintVisibility(entry) {
    const { hintEl, state } = entry;
    if (!hintEl) return;
    if (state === 'focused' || state === 'filled') {
      hintEl.style.display = 'none';
    } else {
      hintEl.style.display = 'inline-flex';
      positionHint(entry);
    }
  }

  function scheduleRepositionAll() {
    if (REPOSITION_RAF) return;
    REPOSITION_RAF = requestAnimationFrame(() => {
      REPOSITION_RAF = null;
      if (window.location.href !== LAST_URL) {
        LAST_URL = window.location.href;
        clearAllHintsAndState();
        return;
      }
      for (const entry of FIELD_STATES.values()) {
        if (!entry.el.isConnected) {
          if (entry.hintEl) entry.hintEl.remove();
          continue;
        }
        positionHint(entry);
      }
    });
  }

  function clearAllHintsAndState() {
    for (const entry of FIELD_STATES.values()) {
      if (entry.hintEl) entry.hintEl.remove();
      if (entry.el && entry.listeners) {
        entry.el.removeEventListener('focus', entry.listeners.onFocus);
        entry.el.removeEventListener('blur', entry.listeners.onBlur);
        entry.el.removeEventListener('input', entry.listeners.onInput);
        entry.el.removeEventListener('keydown', entry.listeners.onKeyDown);
      }
    }
    FIELD_STATES.clear();
    document.querySelectorAll('[data-loksuno-hint="1"]').forEach((node) => node.remove());
    if (MUTATION_OBSERVER) {
      MUTATION_OBSERVER.disconnect();
      MUTATION_OBSERVER = null;
    }
    window.removeEventListener('scroll', scheduleRepositionAll, true);
    window.removeEventListener('resize', scheduleRepositionAll);
  }

  function acceptFieldSuggestion(fieldId) {
    const entry = FIELD_STATES.get(fieldId);
    if (!entry || !entry.el || !entry.el.isConnected) return false;
    // Sensitive and uncertain values are confirmed in the panel, never from the page.
    if (entry.baseState !== 'pending') return false;

    const prevValue = entry.el.value;
    const prevChecked = entry.el.checked;
    const ok = setNativeValue(entry.el, entry.value);
    if (!ok) return false;

    UNDO_SNAPSHOT.push({
      el: entry.el,
      prevValue,
      prevChecked,
      isCheckbox: entry.el.type === 'checkbox' || entry.el.type === 'radio',
    });
    entry.state = 'filled';
    updateHintVisibility(entry);
    applyHighlight(entry.el, '#10b981');
    return true;
  }

  function buildHintElement(fieldId, meta) {
    const el = document.createElement('div');
    el.dataset.loksunoHint = '1';
    el.setAttribute('role', 'note');

    const dotColor =
      meta.requirement === 'mandatory'
        ? '#dc2626'
        : meta.requirement === 'optional'
          ? '#64748b'
          : '#d97706';

    let bg = '#14213d';
    let fg = '#f8fafc';
    let border = '#fca311';
    let text = '';

    if (meta.state === 'pending') {
      text = 'LokSuno has a suggestion';
    } else if (meta.state === 'needs_confirmation') {
      bg = '#fef2f2';
      fg = '#991b1b';
      border = '#fca5a5';
      text = 'Confirm this one in the LokSuno panel';
    } else if (meta.state === 'missing') {
      bg = '#fffbeb';
      fg = '#92400e';
      border = '#fcd34d';
      text = meta.recommended_document
        ? `Missing · Upload ${meta.recommended_document}`
        : 'Missing · Enter or speak in LokSuno';
    } else {
      bg = '#f1f5f9';
      fg = '#475569';
      border = '#cbd5e1';
      text = 'Select manually';
    }

    el.style.cssText = [
      'position:absolute',
      'z-index:2147483630',
      'display:inline-flex',
      'align-items:center',
      'gap:5px',
      `background:${bg}`,
      `color:${fg}`,
      `border:1px solid ${border}`,
      'border-radius:5px',
      'padding:2px 7px',
      'font-size:10.5px',
      'font-weight:600',
      'font-family:system-ui,-apple-system,sans-serif',
      'line-height:1.3',
      'box-shadow:0 2px 6px rgba(15,23,42,0.16)',
      'white-space:nowrap',
      'overflow:hidden',
      'text-overflow:ellipsis',
      meta.state === 'pending' ? 'cursor:pointer' : 'pointer-events:none',
    ].join(';');

    const dot = document.createElement('span');
    dot.style.cssText = `width:6px;height:6px;border-radius:50%;background:${dotColor};flex-shrink:0;`;

    const label = document.createElement('span');
    label.style.cssText = 'overflow:hidden;text-overflow:ellipsis;';
    label.textContent = text;
    el.append(dot, label);

    if (meta.state === 'pending') {
      const kbd = document.createElement('span');
      kbd.textContent = 'Tab';
      kbd.style.cssText =
        'background:rgba(252,163,17,0.22);color:#fca311;border:1px solid rgba(252,163,17,0.55);border-radius:3px;padding:0 4px;font-size:9px;font-weight:700;flex-shrink:0;';
      el.appendChild(kbd);
    }

    if (meta.state === 'pending') {
      el.addEventListener('mousedown', (e) => {
        if (!e.isTrusted) return;
        e.preventDefault();
        e.stopPropagation();
        acceptFieldSuggestion(fieldId);
      });
    }

    return el;
  }

  function applyFieldHints(hints) {
    clearAllHintsAndState();
    LAST_URL = window.location.href;

    for (const meta of hints) {
      const el = ELEMENT_REGISTRY.get(meta.field_id);
      if (!el || !el.isConnected) continue;

      const baseState = meta.state;
      const initialState = isFieldFilled(el) ? 'filled' : baseState;
      const hintEl = buildHintElement(meta.field_id, meta);
      document.body.appendChild(hintEl);

      const entry = {
        ...meta,
        baseState,
        state: initialState,
        el,
        hintEl,
        listeners: null,
      };

      const onFocus = () => {
        if (entry.state !== 'filled') {
          entry.state = 'focused';
          updateHintVisibility(entry);
        }
      };

      const onInput = () => {
        if (isFieldFilled(el)) {
          entry.state = 'filled';
          updateHintVisibility(entry);
        } else {
          entry.state = entry.baseState;
          updateHintVisibility(entry);
        }
      };

      const onBlur = () => {
        if (isFieldFilled(el)) {
          entry.state = 'filled';
        } else {
          entry.state = entry.baseState;
        }
        updateHintVisibility(entry);
      };

      const onKeyDown = (e) => {
        // Only accept via TAB when field is empty and has a non-sensitive pending suggestion
        if (
          e.isTrusted &&
          e.key === 'Tab' &&
          !e.shiftKey &&
          !e.ctrlKey &&
          !e.altKey &&
          !e.metaKey &&
          entry.baseState === 'pending' &&
          !isFieldFilled(el)
        ) {
          acceptFieldSuggestion(meta.field_id);
          // Do NOT preventDefault — preserves natural Tab navigation to the next field
        }
      };

      entry.listeners = { onFocus, onBlur, onInput, onKeyDown };
      el.addEventListener('focus', onFocus);
      el.addEventListener('blur', onBlur);
      el.addEventListener('input', onInput);
      el.addEventListener('keydown', onKeyDown);

      FIELD_STATES.set(meta.field_id, entry);
      updateHintVisibility(entry);
    }

    window.addEventListener('scroll', scheduleRepositionAll, true);
    window.addEventListener('resize', scheduleRepositionAll);
    MUTATION_OBSERVER = new MutationObserver(scheduleRepositionAll);
    MUTATION_OBSERVER.observe(document.body, { childList: true, subtree: true });

    return { hintCount: FIELD_STATES.size };
  }

  function scanFormFields() {
    ELEMENT_REGISTRY.clear();
    const nodes = Array.from(document.querySelectorAll('input, textarea, select'));
    const fields = [];
    let counter = 0;

    for (const el of nodes) {
      if (!isVisible(el)) continue;
      const tag = el.tagName.toLowerCase();
      const rawType = tag === 'input' ? (el.getAttribute('type') || 'text').toLowerCase() : tag;
      if (SKIP_TYPES.has(rawType)) continue;
      if ((el.getAttribute('autocomplete') || '').toLowerCase() === 'one-time-code') continue;

      const rawLabel = findRawLabel(el).replace(/\s+/g, ' ').trim();
      const description = findDescriptionText(el);
      const placeholder = (el.getAttribute('placeholder') || '').trim();
      const name = (el.getAttribute('name') || '').trim();
      const id = (el.getAttribute('id') || '').trim();
      const ariaLabel = (el.getAttribute('aria-label') || '').trim();

      const combined = `${rawLabel} ${description} ${placeholder} ${name} ${id} ${ariaLabel}`;
      if (isSecretField(combined)) continue;
      if (isLikelySearchOrNav(el, combined)) continue;

      const requirement = classifyRequirement(el, rawLabel, description);
      const cleanLabel = rawLabel.replace(/\*+$/, '').trim();

      counter += 1;
      const fieldId = `ls_f_${counter}`;
      ELEMENT_REGISTRY.set(fieldId, el);

      const options =
        tag === 'select'
          ? Array.from(el.options)
              .map((o) => (o.text || o.value || '').trim())
              .filter(Boolean)
              .slice(0, 50)
          : [];

      fields.push({
        field_id: fieldId,
        label: cleanLabel.slice(0, 200),
        raw_label: rawLabel.slice(0, 200),
        description: description.slice(0, 160),
        placeholder: placeholder.slice(0, 200),
        name: name.slice(0, 160),
        id: id.slice(0, 160),
        aria_label: ariaLabel.slice(0, 200),
        field_type: rawType,
        required: requirement === 'mandatory',
        requirement,
        unavailable: rawType === 'file',
        filled: isFieldFilled(el),
        autocomplete: (el.getAttribute('autocomplete') || '').slice(0, 80),
        options,
      });
    }

    return {
      page_url_host: window.location.hostname || '',
      fields,
    };
  }

  function fillFields(items) {
    const snapshot = [];
    let filledCount = 0;

    for (const item of items) {
      const el = ELEMENT_REGISTRY.get(item.field_id);
      if (!el || !el.isConnected) continue;

      const tag = el.tagName.toLowerCase();
      const rawType = tag === 'input' ? (el.getAttribute('type') || 'text').toLowerCase() : tag;
      if (SKIP_TYPES.has(rawType) || rawType === 'file') continue;

      snapshot.push({
        el,
        prevValue: el.value,
        prevChecked: el.checked,
        isCheckbox: rawType === 'checkbox' || rawType === 'radio',
      });

      const ok = setNativeValue(el, item.value);
      if (ok) {
        filledCount += 1;
        applyHighlight(el, '#fca311');
        const entry = FIELD_STATES.get(item.field_id);
        if (entry) {
          entry.state = 'filled';
          updateHintVisibility(entry);
        }
      }
    }

    if (snapshot.length > 0) {
      UNDO_SNAPSHOT = snapshot;
    }
    return { filledCount, canUndo: UNDO_SNAPSHOT.length > 0 };
  }

  function undoLastFill() {
    let reverted = 0;
    for (const entry of UNDO_SNAPSHOT) {
      if (!entry.el || !entry.el.isConnected) continue;
      if (entry.isCheckbox) {
        entry.el.checked = Boolean(entry.prevChecked);
        entry.el.dispatchEvent(new Event('change', { bubbles: true }));
      } else {
        setNativeValue(entry.el, entry.prevValue ?? '');
      }
      reverted += 1;
    }
    UNDO_SNAPSHOT = [];
    for (const fs of FIELD_STATES.values()) {
      fs.state = isFieldFilled(fs.el) ? 'filled' : fs.baseState;
      updateHintVisibility(fs);
    }
    return { reverted };
  }

  function jumpToField(fieldId) {
    const el = ELEMENT_REGISTRY.get(fieldId);
    if (!el || !el.isConnected) return false;
    el.scrollIntoView({ behavior: 'smooth', block: 'center' });
    applyHighlight(el, '#2563eb');
    try {
      el.focus({ preventScroll: true });
    } catch {
      // ignore
    }
    return true;
  }

  window.addEventListener('pagehide', clearAllHintsAndState);

  chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
    if (sender?.id !== chrome.runtime.id || !message || !message.type) return false;
    if (message.type === 'LOKSUNO_SCAN_FORM') {
      const result = scanFormFields();
      startScanAnimation(Array.from(ELEMENT_REGISTRY.values()));
      sendResponse(result);
      return true;
    }
    if (message.type === 'LOKSUNO_STOP_SCAN_ANIM') {
      stopScanAnimation();
      sendResponse({ ok: true });
      return true;
    }
    if (message.type === 'LOKSUNO_APPLY_HINTS') {
      sendResponse(applyFieldHints(message.hints || []));
      return true;
    }
    if (message.type === 'LOKSUNO_FILL_FIELDS') {
      sendResponse(fillFields(message.items || []));
      return true;
    }
    if (message.type === 'LOKSUNO_UNDO_FILL') {
      sendResponse(undoLastFill());
      return true;
    }
    if (message.type === 'LOKSUNO_CLEAR_HINTS') {
      clearAllHintsAndState();
      sendResponse({ ok: true });
      return true;
    }
    if (message.type === 'LOKSUNO_JUMP_TO_FIELD') {
      sendResponse({ ok: jumpToField(message.field_id) });
      return true;
    }
    return false;
  });
})();
