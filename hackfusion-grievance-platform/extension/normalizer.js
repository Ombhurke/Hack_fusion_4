// Smart format normalizer for Indian government & citizen web forms.

function parseDateParts(raw) {
  const s = String(raw || '').trim();
  let match = s.match(/^(\d{4})[/\-.](\d{2})[/\-.](\d{2})$/);
  if (match) {
    return { y: match[1], m: match[2], d: match[3] };
  }
  match = s.match(/^(\d{2})[/\-.](\d{2})[/\-.](\d{4})$/);
  if (match) {
    return { d: match[1], m: match[2], y: match[3] };
  }
  return null;
}

export function normalizeValueForField(vaultKey, rawValue, formatHint, fieldType) {
  const value = String(rawValue || '').trim();
  if (!value) return value;

  const hint = String(formatHint || '').toUpperCase();
  const type = String(fieldType || '').toLowerCase();

  if (vaultKey === 'dob' || type === 'date') {
    const parts = parseDateParts(value);
    if (parts) {
      if (type === 'date' || hint === 'YYYY-MM-DD') {
        return `${parts.y}-${parts.m}-${parts.d}`;
      }
      if (hint === 'DD/MM/YYYY') {
        return `${parts.d}/${parts.m}/${parts.y}`;
      }
      if (hint === 'DD-MM-YYYY') {
        return `${parts.d}-${parts.m}-${parts.y}`;
      }
    }
  }

  if (vaultKey === 'phone') {
    const digits = value.replace(/\D/g, '');
    const tenDigit = digits.length >= 10 ? digits.slice(-10) : digits;
    if (hint === '+91' && tenDigit.length === 10) {
      return `+91${tenDigit}`;
    }
    if (tenDigit.length === 10) {
      return tenDigit;
    }
  }

  if (hint === 'UPPERCASE') {
    return value.toUpperCase();
  }

  if (vaultKey === 'pan_number' || vaultKey === 'ifsc_code') {
    return value.toUpperCase().replace(/\s+/g, '');
  }

  if (vaultKey === 'pincode') {
    const digits = value.replace(/\D/g, '');
    if (digits.length >= 6) return digits.slice(0, 6);
  }

  return value;
}

export function deriveSplitNames(vaultEntries) {
  const full = vaultEntries?.full_name?.value;
  if (!full) return {};
  const parts = String(full).trim().split(/\s+/).filter(Boolean);
  const derived = {};
  if (parts.length >= 1 && !vaultEntries.first_name) {
    derived.first_name = {
      key: 'first_name',
      label: 'First Name (derived)',
      value: parts[0],
      source_document: vaultEntries.full_name.source_document,
      confidence: Math.min(vaultEntries.full_name.confidence, 0.9),
      sensitive: false,
      needs_review: false,
    };
  }
  if (parts.length >= 3 && !vaultEntries.middle_name) {
    derived.middle_name = {
      key: 'middle_name',
      label: 'Middle Name (derived)',
      value: parts.slice(1, -1).join(' '),
      source_document: vaultEntries.full_name.source_document,
      confidence: Math.min(vaultEntries.full_name.confidence, 0.85),
      sensitive: false,
      needs_review: true,
    };
  }
  if (parts.length >= 2 && !vaultEntries.last_name) {
    derived.last_name = {
      key: 'last_name',
      label: 'Last Name (derived)',
      value: parts[parts.length - 1],
      source_document: vaultEntries.full_name.source_document,
      confidence: Math.min(vaultEntries.full_name.confidence, 0.9),
      sensitive: false,
      needs_review: false,
    };
  }
  return derived;
}
