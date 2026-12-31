# LokSuno Form Assistant (Manifest V3)

Fills civic forms from details that you keep in your browser. You start every scan, approve every
fill and submit the form yourself.

## What goes where
- **Saved details** stay in `chrome.storage.local`, encrypted with AES-GCM. The key is non-extractable
  and lives in IndexedDB. This does not protect against someone who controls your computer account.
- **Scanning a page** reads field labels in that tab after you click. Nothing about the page is sent.
- **Hints on the page** show the saved value inside each empty field, in a closed layer that page scripts cannot open. ID and bank numbers show only their last 4 characters. The page receives a value only when you accept it.
- **A text file (`.txt`) with labels**, such as `Full Name: ...`, is read in the browser. No sign-in is needed and nothing is sent.
- **Any other document you upload** goes to the LokSuno API, only after you tick the consent for that upload.
  It is not kept. It goes to the AI provider only if you also allow that.
- **Doubtful values**, such as a 9-digit mobile number, are marked and never selected for you. A certificate, licence or passport is also marked when its document has expired. The date is read only where it is clearly labelled, such as `Valid until: 31/03/2027`.
- **Voice input** uses Chrome's speech service, which may process audio on its servers.
- **Never:** submitting a form, or reading passwords, OTPs, CAPTCHAs or PINs.

## Permissions
| Permission | Why |
|---|---|
| `activeTab`, `scripting` | Scan and fill the current tab after you click the toolbar icon |
| `sidePanel` | The panel |
| `storage` | Encrypted details, and the short-lived sign-in (memory only) |
| `http://127.0.0.1:8000/*` | The LokSuno API |

For another environment, change `config.js` and the matching entries in `manifest.json`.

## Quick Start (3 Steps)
1. **Start the LokSuno Backend** (from the repo root):
   ```powershell
   .\scripts\development\dev-backend.ps1
   ```
2. **Load the Extension in Chrome / Edge:**
   - Open `chrome://extensions`
   - Enable **Developer mode** (top right)
   - Click **Load unpacked** and select this `extension/` folder
3. **Try It Out:**
   - Open `extension/test-form.html` in a browser tab
     (for a `file://` page, turn on **Allow access to file URLs** in the extension's details)
   - Click the **LokSuno** toolbar icon on that page to open the panel
   - In **Vault**, choose `sample-citizen-doc.txt`, then **Read in this browser**
     (PDFs and photos need **Connect account** first)
   - In **Scan Site**, choose **Scan This Page**, then **Fill Approved Fields**

## Tests
From `frontend/`: `npx vitest run extension`
