// LokSuno Local Privacy-First Semantic Field Matcher
// Runs 100% inside the browser — zero network calls, zero raw PII transmitted.

import { KEY_SYNONYMS, valueWarning } from './checks.js';
import { deriveSplitNames, normalizeValueForField } from './normalizer.js';
import { isSensitiveKey } from './vault.js';

export const FIELD_ALIASES = {
  full_name: [
    'full name', 'fullname', 'applicant name', 'citizen name', 'complainant name',
    'your name', 'candidate name', 'name of applicant', 'student name',
    'पूर्ण नाव', 'संपूर्ण नाव', 'नाव', 'अर्जदाराचे नाव',
    'पूरा नाम', 'नाम', 'आवेदक का नाम',
  ],
  first_name: ['first name', 'firstname', 'given name', 'forename', 'पहिले नाव', 'प्रथम नाम'],
  middle_name: ['middle name', 'middlename', 'father middle', 'मधले नाव', 'मध्य नाम'],
  last_name: ['last name', 'lastname', 'surname', 'family name', 'आडनाव', 'उपनाम'],
  father_name: [
    'father name', "father's name", 'guardian name', "guardian's name",
    'वडिलांचे नाव', 'पिता का नाम',
  ],
  mother_name: ['mother name', "mother's name", 'आईचे नाव', 'माता का नाम'],
  dob: [
    'date of birth', 'dob', 'birth date', 'birthdate', 'd.o.b',
    'जन्मतारीख', 'जन्म दिनांक', 'जन्म तिथि', 'जन्म तारीख',
  ],
  gender: ['gender', 'sex', 'लिंग'],
  email: ['email', 'e-mail', 'email address', 'mail id', 'ईमेल', 'ई-मेल'],
  phone: [
    'phone', 'mobile', 'contact number', 'contact no', 'phone number',
    'mobile number', 'mobile no', 'whatsapp', 'telephone', 'tel',
    'मोबाईल', 'मोबाइल', 'मोबाइल नंबर', 'मोबाईल क्रमांक', 'दूरध्वनी', 'फोन',
  ],
  address: [
    'address', 'residential address', 'permanent address', 'current address',
    'communication address', 'correspondence address', 'home address', 'street',
    'पत्ता', 'रहिवासी पत्ता', 'कायमचा पत्ता', 'पता', 'राहण्याचे ठिकाण',
  ],
  city: ['city', 'town', 'village', 'शहर', 'गाव', 'गांव', 'नगर'],
  taluka: ['taluka', 'tehsil', 'taluk', 'block', 'तालुका', 'तहसील'],
  district: ['district', 'जिल्हा', 'जिला'],
  state: ['state', 'province', 'राज्य'],
  pincode: [
    'pincode', 'pin code', 'postal code', 'zip', 'zip code', 'post code',
    'पिनकोड', 'पिन कोड',
  ],
  aadhaar_number: ['aadhaar', 'aadhar', 'uid', 'uidai', 'आधार', 'आधार क्रमांक', 'आधार संख्या'],
  pan_number: [
    'pan', 'pan number', 'pan card', 'permanent account number',
    'पॅन', 'पॅन क्रमांक', 'पैन',
  ],
  voter_id: ['voter id', 'epic', 'election card', 'मतदार', 'मतदार ओळखपत्र'],
  passport_number: ['passport', 'पासपोर्ट'],
  driving_license: ['driving license', 'driving licence', 'dl number', 'वाहन परवाना'],
  ration_card_number: ['ration card', 'रेशन कार्ड', 'राशन कार्ड', 'रेशन कार्ड क्रमांक'],
  bank_account: [
    'bank account', 'account number', 'account no', 'a/c number',
    'बँक खाते', 'बँक खाते क्रमांक', 'खाता संख्या',
  ],
  ifsc_code: ['ifsc', 'ifsc code', 'आयएफएससी', 'आयएफएससी कोड'],
  annual_income: ['annual income', 'income', 'family income', 'उत्पन्न', 'वार्षिक उत्पन्न', 'वार्षिक आय'],
  caste_category: ['caste', 'category', 'social category', 'जात', 'जातीचा प्रवर्ग', 'जाति', 'प्रवर्ग'],
  occupation: ['occupation', 'profession', 'job', 'व्यवसाय', 'पेशा'],
  college_name: ['college name', 'college', 'institute name', 'institution', 'university', 'school name', 'महाविद्यालय', 'कॉलेज'],
  grievance_subject: ['subject', 'title', 'complaint title', 'विषय'],
  valid_until: ['valid until', 'valid upto', 'valid up to', 'valid till', 'date of expiry'],
  reference_id: ['reference', 'certificate no', 'certificate number', 'application no', 'संदर्भ क्रमांक'],
};

export const RECOMMENDED_DOCUMENTS = {
  full_name: 'Aadhaar Card / PAN Card',
  first_name: 'Aadhaar Card / PAN Card',
  middle_name: 'Aadhaar Card / PAN Card',
  last_name: 'Aadhaar Card / PAN Card',
  father_name: 'Aadhaar Card / Birth Certificate',
  mother_name: 'Birth Certificate / School Leaving Certificate',
  dob: 'Aadhaar Card / Birth Certificate',
  gender: 'Aadhaar Card',
  address: 'Aadhaar Card / Address Proof',
  city: 'Aadhaar Card / Address Proof',
  taluka: 'Aadhaar Card / Domicile Certificate',
  district: 'Aadhaar Card / Domicile Certificate',
  state: 'Aadhaar Card / Domicile Certificate',
  pincode: 'Aadhaar Card / Address Proof',
  aadhaar_number: 'Aadhaar Card',
  pan_number: 'PAN Card',
  voter_id: 'Voter ID (EPIC)',
  passport_number: 'Passport',
  driving_license: 'Driving License',
  ration_card_number: 'Ration Card',
  bank_account: 'Bank Passbook / Cancelled Cheque',
  ifsc_code: 'Bank Passbook / Cancelled Cheque',
  annual_income: 'Income Certificate (उत्पन्न दाखला)',
  caste_category: 'Caste Certificate (जात प्रमाणपत्र)',
  occupation: 'Income Certificate / Employment ID',
  college_name: 'College ID / Bonafide Certificate',
  reference_id: 'Previous Acknowledgement / Certificate',
};

function escapeRegExp(str) {
  return str.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function isAscii(str) {
  return /^[\x00-\x7F]*$/.test(str);
}

function scoreAlias(fieldText, canonicalKey) {
  const normalized = fieldText.toLowerCase();
  const aliases = [...(FIELD_ALIASES[canonicalKey] || []), canonicalKey.replace(/_/g, ' ')];
  let bestScore = 0;
  let bestAlias = '';
  let bestLen = 0;

  for (const rawAlias of aliases) {
    const al = rawAlias.toLowerCase().trim();
    if (!al) continue;
    if (normalized === al) {
      return { score: 0.99, alias: rawAlias, len: al.length };
    }
    if (isAscii(al)) {
      const re = new RegExp(`\\b${escapeRegExp(al)}\\b`, 'i');
      if (re.test(normalized)) {
        const score = Math.min(0.80 + al.length * 0.012, 0.97);
        if (score > bestScore || (score === bestScore && al.length > bestLen)) {
          bestScore = score;
          bestAlias = rawAlias;
          bestLen = al.length;
        }
      }
    } else if (normalized.includes(al)) {
      const score = Math.min(0.88 + al.length * 0.008, 0.96);
      if (score > bestScore || (score === bestScore && al.length > bestLen)) {
        bestScore = score;
        bestAlias = rawAlias;
        bestLen = al.length;
      }
    }
  }
  return { score: bestScore, alias: bestAlias, len: bestLen };
}

function inferFormatHint(field, canonicalKey) {
  const ftype = String(field.field_type || 'text').toLowerCase();
  const combined = `${field.label || ''} ${field.placeholder || ''} ${field.name || ''}`.toLowerCase();
  if (canonicalKey === 'dob') {
    if (ftype === 'date') return 'YYYY-MM-DD';
    if (combined.includes('dd/mm/yyyy')) return 'DD/MM/YYYY';
    if (combined.includes('dd-mm-yyyy')) return 'DD-MM-YYYY';
  }
  if (canonicalKey === 'phone') {
    if (combined.includes('+91')) return '+91';
    return '10-digit';
  }
  if (combined.includes('uppercase') || combined.includes('capital') || combined.includes('block letter')) {
    return 'UPPERCASE';
  }
  return null;
}

function buildEffectiveVault(vaultEntries) {
  const base = { ...deriveSplitNames(vaultEntries), ...vaultEntries };
  // Provide canonical aliases so phone_number <-> phone etc. always match seamlessly
  for (const [aliasKey, canonicalKey] of Object.entries(KEY_SYNONYMS)) {
    if (base[aliasKey] && !base[canonicalKey]) {
      base[canonicalKey] = base[aliasKey];
    }
  }
  return base;
}

function findBestKey(field, candidateKeys) {
  const ftype = String(field.field_type || 'text').toLowerCase();
  if (ftype === 'email' && candidateKeys.includes('email')) {
    return { key: 'email', confidence: 0.99, reason: "Matched input type 'email'" };
  }

  const combined = [field.label, field.aria_label, field.description, field.placeholder, field.name, field.id]
    .filter(Boolean)
    .join(' ')
    .trim();
  if (!combined) return null;

  let best = null;
  for (const key of candidateKeys) {
    // Type-safety guard: never match postal address onto an email input
    if (ftype === 'email' && key === 'address') continue;
    const { score, alias, len } = scoreAlias(combined, key);
    if (score <= 0) continue;

    let adjusted = score;
    if (ftype === 'tel' && key === 'phone') adjusted = Math.min(adjusted + 0.08, 0.99);
    if (ftype === 'date' && key === 'dob') adjusted = Math.min(adjusted + 0.08, 0.99);

    if (!best || adjusted > best.confidence || (adjusted === best.confidence && len > best.len)) {
      best = {
        key,
        confidence: Math.round(adjusted * 100) / 100,
        reason: `Matched '${alias}'`,
        len,
      };
    }
  }
  return best && best.confidence >= 0.78 ? best : null;
}

const REQUIREMENT_RANK = { mandatory: 0, uncertain: 1, optional: 2 };

export function matchFieldsLocally(scannedFields, vaultEntries) {
  const effectiveVault = buildEffectiveVault(vaultEntries || {});
  const vaultKeys = Object.keys(effectiveVault);
  const allKnownKeys = Object.keys(FIELD_ALIASES);

  const results = [];
  for (const field of scannedFields) {
    const req = field.requirement || (field.required ? 'mandatory' : 'uncertain');
    const ftype = String(field.field_type || 'text').toLowerCase();

    if (ftype === 'file' || field.unavailable) {
      results.push({
        field,
        requirement: req,
        state: 'unavailable',
        matched: false,
        sensitive: false,
        needs_confirmation: false,
        reason: 'File uploads must be selected manually by you.',
      });
      continue;
    }

    const match = findBestKey(field, vaultKeys);
    if (match && effectiveVault[match.key]) {
      const entry = effectiveVault[match.key];
      const sensitive = Boolean(entry.sensitive) || isSensitiveKey(match.key);
      const formatHint = inferFormatHint(field, match.key);
      const value = normalizeValueForField(match.key, entry.value, formatHint, ftype);
      const lowConfidence = match.confidence < 0.85 || Number(entry.confidence ?? 1) < 0.78;
      // The saved text is checked, because formatting can cut a wrong number down to a right length.
      const warning = valueWarning(match.key, entry.value, entry.valid_until);
      const needsConfirm = sensitive || lowConfidence || Boolean(warning);

      results.push({
        field,
        requirement: req,
        state: needsConfirm ? 'needs_confirmation' : 'pending',
        matched: true,
        vault_key: match.key,
        value,
        source_document: entry.source_document || 'Local Vault',
        confidence: match.confidence,
        format_hint: formatHint,
        sensitive,
        needs_confirmation: needsConfirm,
        warning,
        reason: match.reason,
      });
    } else {
      const suggested = findBestKey(field, allKnownKeys);
      const suggestedKey = suggested ? suggested.key : null;
      const recommendedDoc = suggestedKey ? RECOMMENDED_DOCUMENTS[suggestedKey] || null : null;
      results.push({
        field,
        requirement: req,
        state: 'missing',
        matched: false,
        suggested_key: suggestedKey,
        recommended_document: recommendedDoc,
        sensitive: suggestedKey ? isSensitiveKey(suggestedKey) : false,
        needs_confirmation: false,
        reason: recommendedDoc
          ? `Upload ${recommendedDoc} or enter/speak value.`
          : 'Not in local vault — type, speak, or upload a document.',
      });
    }
  }

  // Always prioritize mandatory fields first, then uncertain, then optional
  results.sort((a, b) => (REQUIREMENT_RANK[a.requirement] ?? 1) - (REQUIREMENT_RANK[b.requirement] ?? 1));

  const summary = {
    total: results.length,
    mandatory: results.filter((r) => r.requirement === 'mandatory').length,
    optional: results.filter((r) => r.requirement === 'optional').length,
    uncertain: results.filter((r) => r.requirement === 'uncertain').length,
    matched: results.filter((r) => r.matched).length,
    missing: results.filter((r) => r.state === 'missing').length,
    needs_confirmation: results.filter((r) => r.state === 'needs_confirmation').length,
  };

  return { results, summary };
}
