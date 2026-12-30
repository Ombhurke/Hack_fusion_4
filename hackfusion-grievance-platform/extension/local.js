// Reads a labelled text file inside the browser. Nothing in this file uses the network.
import { ApiError, checkFile } from './api.js';
import { FIELD_ALIASES } from './matcher.js';
import { isSensitiveKey } from './vault.js';

const tidy = (text) => text.normalize('NFC').toLowerCase().replace(/[’`]/g, "'").replace(/[\s.*_-]+/g, ' ').trim();
const KEYS = new Map(
  Object.entries(FIELD_ALIASES).flatMap(([key, names]) => [key.replace(/_/g, ' '), ...names].map((name) => [tidy(name), key])),
);

export const isTextFile = (file) => /\.txt$/i.test(file?.name ?? '');

function keyFor(label) {
  const name = tidy(label.replace(/\(.*?\)/g, ' '));
  return KEYS.get(name) ?? KEYS.get(name.replace(/ (number|no|क्रमांक|संख्या)$/, ''));
}

/** Only lines such as "Full Name: ..." with a known label are taken. The first one of a kind wins. */
export function readLabelledText(text, source) {
  const found = new Map();
  for (const line of text.split(/\r?\n/).slice(0, 2000)) {
    const [, label, value] = line.match(/^\s*([^:=\t]{2,60})[:=\t]\s*(\S.*)$/) ?? [];
    const key = label && keyFor(label);
    if (!key || found.has(key)) continue;
    found.set(key, {
      key,
      value: value.replace(/[\s\u0000-\u001f\u007f]+/g, ' ').trim().slice(0, 1000),
      label: label.trim(),
      confidence: 0.95,
      sensitive: isSensitiveKey(key),
      needs_review: isSensitiveKey(key),
      source_document: source.slice(0, 255),
    });
  }
  return [...found.values()];
}

export async function readTextLocally(file) {
  await checkFile(file);
  const text = await file.text();
  if (text.includes('\uFFFD')) throw new ApiError('file', 'This text file is not in UTF-8. Save it as UTF-8 and try again.');
  return {
    fields: readLabelledText(text, file.name),
    source: file.name,
    warning: 'No known labels were found. Write one detail on each line, such as "Full Name: ...", or tick the box to send the file.',
  };
}
