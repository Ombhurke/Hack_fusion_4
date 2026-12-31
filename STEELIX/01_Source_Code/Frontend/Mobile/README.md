# LokSuno Mobile — Citizen Portal Only (Tauri v2 + Rust Core)

Standalone sibling mobile app for **LokSuno Citizen Portal**, sharing the exact same FastAPI + Supabase backend as the web portal. Zero officer, admin, or contractor routes are bundled.

## What's Inside
- **Mobile UI (`src/`)**: React 19 + TypeScript + Tailwind v4 with 5 bottom tabs (`Home`, `Report`, `Cases`, `Sahayak`, `Profile`), EN/HI/MR localization, Olostep **Know your rights**, GPS + camera/EXIF capture, PDF receipts, live ward queue, communication thread, resolution feedback, and public reference tracking.
- **Rust Core (`src-tauri/loksuno-core`)**:
  - `vault_encrypt` / `vault_decrypt` (AES-256-GCM)
  - `queue_enqueue` / `queue_list` / `queue_mark_synced` / `queue_remove` (SQLite persistent offline sync queue with `Idempotency-Key`)
  - `inspect_image_exif` (`kamadak-exif` GPS/timestamp inspection + SHA-256)
  - `haversine_distance_km` (offline geodesic math via `geo` crate)
- **Zero secrets in binary**: `.env.local` contains only `VITE_API_BASE_URL`, `VITE_SUPABASE_URL`, and `VITE_SUPABASE_PUBLISHABLE_KEY`.

## 1. Browser Preview (works right now without Rust)
```powershell
pnpm install
pnpm dev
```
Opens at `http://127.0.0.1:5174` (pointing at FastAPI `http://127.0.0.1:8000`).

## 2. Install Rust & Build Android APK (Tauri v2 Mobile)
```powershell
# 1. Install Rust (rustup)
winget install --id Rustlang.Rustup -e

# 2. Add Android Rust targets (after restarting terminal)
rustup target add aarch64-linux-android armv7-linux-androideabi x86_64-linux-android

# 3. Point to your existing Android SDK & NDK
$env:ANDROID_HOME = "$env:LOCALAPPDATA\Android\Sdk"
$env:NDK_HOME = "$env:LOCALAPPDATA\Android\Sdk\ndk\28.2.13676358"

# 4. Initialize Android project & run on connected phone/emulator
pnpm tauri:android:init
pnpm tauri:android:dev
```
For Android emulator connecting to your host FastAPI server, set `VITE_API_BASE_URL=http://10.0.2.2:8000` in `.env.local`.
