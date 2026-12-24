# LokSuno — Privacy-First Browser Extension (Manifest V3)

An opt-in, zero-retention, client-side encrypted AI form assistant for government portals, citizen services, and LokSuno.

## Privacy & Safety Guarantees
- **100% Local Encrypted Vault:** Extracted document data is encrypted with Web Crypto (`AES-GCM`, 256-bit) in `chrome.storage.local`. Zero database writes and zero cloud cache storage.
- **Privacy-Safe AI Mapping:** Only form schema metadata (labels/names/types) and vault **key names** are sent to `/api/v1/extension/map-fields` — raw values never leave the browser for mapping.
- **Opt-In Activation (`activeTab`):** Scans only when you click **Scan This Form**.
- **Hard Guardrails:** Never clicks Submit, never touches password/file/CAPTCHA/OTP fields, and requires explicit confirmation before filling sensitive ID/financial fields.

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
   - Click the **LokSuno** toolbar icon to open the Side Panel
   - Upload a PDF/TXT/JPG/PNG in **Vault**, then switch to **Fill Form → Scan This Form → Fill Approved Fields**
