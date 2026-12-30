# Browser extension: security and QA report

30 December 2026. Covers `extension/` (version 1.0.0 to 1.1.0) and `/api/v1/extension/*`.

## Fixed

| # | Severity | Finding in 1.0.0 | Fix |
|---|---|---|---|
| 1 | High | `/extract-document` and `/map-fields` accepted anyone, with no limit, and could spend the AI budget | Verified LokSuno sign-in is required; 10 documents and 30 mappings per minute per account |
| 2 | High | Access to every website and local file (`http://*/*`, `https://*/*`, `file:///*`) | Only the LokSuno API host. A page is reachable only after a toolbar click on it (`activeTab`), and access ends when the tab goes to another site |
| 3 | High | Suggested values, such as a name or phone number, were written into the page, where the website could read them before the user agreed | Hints only say that a suggestion exists. Values appear in the panel |
| 4 | High | The encryption key was saved in readable form beside the encrypted data | Non-extractable key in IndexedDB. Existing data is re-encrypted once and the old key deleted |
| 5 | High | Field names such as `otp_code`, `loginOtp`, `user_password` and `txtCaptcha` were not recognised as secret, on client and server | One rule on both sides handles joined, underscored and camel-case names, and Hindi and Marathi |
| 6 | Medium | The page could trigger acceptance of a value with a simulated key or click | Only real user input counts. Sensitive and uncertain values can be approved only in the panel and are not pre-selected |
| 7 | Medium | A file passed if its extension *or* its declared type looked right; content was never checked | Extension, declared type and real content must agree. PDF structure is checked; text must be valid UTF-8; images are decoded and re-encoded |
| 8 | Medium | Documents went to an AI provider without saying so. The panel claimed "Zero Cloud Storage" and "0 bytes saved" | Consent for each upload, a separate optional consent for AI, and corrected wording |
| 9 | Medium | Photo location data was sent on to the AI provider | Metadata is removed first |
| 10 | Medium | The Gemini key was part of the request address, which proxies and logs record | Sent as a header |
| 11 | Medium | "Male" could select "Female" in a list, and any radio button could be switched on | Whole-word matching; a radio button needs a matching answer |
| 12 | Medium | An upload was read in full before any check, and extraction blocked the API for other users | Identity, limit and size are checked first. Extraction runs outside the event loop |
| 13 | Low | Server error text was shown in the panel | Fixed messages by error type |
| 14 | Low | The API answer was saved without checks | Keys, types, lengths and count are checked |
| 15 | Low | Voice input was described as local. Chrome may process it on its servers | Corrected in the panel |
| 16 | Low | No content policy for extension pages | Scripts from the package only; connections to the API only |

## Checked, no change needed

- Scanning starts only from the user's click, shows its progress, and reads labels, not typed text.
- A labelled `.txt` file is read inside the browser (`extension/local.js`). A test confirms that no request is made.
- No code path submits a form. There is no telemetry, and form data is not logged.
- Text from pages, documents and the API is inserted as text, never as HTML.

## Unresolved

| Item | Effect | Action |
|---|---|---|
| Someone who controls the computer account can still use the extension to read saved details | Encryption here protects copied files, not an unlocked computer | Owner: decide if a passphrase is wanted |
| In-process rate limits | Each API process counts separately | Set `PUBLIC_RATE_LIMITER_BACKEND=postgres` when running more than one |
| Addresses are fixed to the local environment | A deployed site needs its own `config.js` and manifest entries, and `VITE_EXTENSION_ID` | At release |
| Uploads above about 1 MB may touch a temporary file on the API server, deleted after the request | "Not kept" is accurate; "memory only" was not | None, wording corrected |
| Reading photos with a real AI provider was not run | Tested with a simulated provider only | Needs a key and consent to spend |
| No virus scan | Files are parsed, not stored or passed on to others | Accepted for now |
| Only Chrome was tested | Edge should behave the same but is unverified | Before release |

## Tests

- `backend/tests/test_browser_extension.py`
- `extension/tests/extension.test.js`: from `frontend/`, `npx vitest run extension`

Also run by hand in installed Chrome with a temporary profile and synthetic data: sign-in through the website, blocked
upload before consent, extraction by the API, encrypted storage, and page access refused before the toolbar click, allowed
after it and refused again on another site. The API code was real; sign-in tokens were simulated.
