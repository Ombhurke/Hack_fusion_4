# Run LokSuno

## Install on Android

**For evaluators • Citizen portal • No laptop or build tools required**

Use a 64-bit ARM Android phone (ARM64, Android 7.0 or newer) with internet access. This HackFusion debug build contains the citizen app. The officer and administrator portals run in the web browser. Use a test account and fictional reports.

1. **Get the APK on your phone.** Ask the STEELIX presenter for the demo file and open the supplied download on your Android phone. Save `app-universal-debug.apk` (306 MB, about 292 MiB). The filename says “universal”, but this build contains only the ARM64 native library.
2. **Install it.** Open **Files → Downloads**, tap the APK and choose **Install**. If Android prompts you, review the source and allow that browser or file manager to install this app. Turn that permission off again afterwards. Keep Play Protect on. [Android installation help](https://support.google.com/android/answer/9457058?hl=en)
3. **Sign in to LokSuno.** Use your demo email and password. For a new account, complete email verification if prompted. The team provides the network and API address for the live demonstration.
4. **Connect to the team server.** Join the demo Wi-Fi with internet access. Go to **Profile → Backend server (wireless)**. Paste the exact API base URL supplied by STEELIX, including the scheme and port if supplied. Leave off `/api/v1`, `/health` and any page path. Tap **Save URL** and **Test connection**. Look for **Connected to** followed by the server address.
5. **Try a case.** In **Report**, describe a leaking pipe near the market, add a sample photo and confirm the location. In **Cases**, follow the reference and check messages. Use **Sahayak** for guidance. When the completion receipt arrives, answer whether the problem was fixed separately from your rating.

**If the connection test fails**, confirm the current address with the team. On a phone, `localhost` and `127.0.0.1` point to the phone itself. The demo requires the team server to be reachable. If the team supplies a hosted HTTPS address, save it in the same field. You can switch servers without reinstalling the app.

<details>
<summary>Build identity and checksum</summary>

- Application ID `com.loksuno.citizen` · version `0.1.0` · build `1000`
- Android API 24 or later · `arm64-v8a` · debug signature verified with Android SDK `apksigner`
- SHA-256 of the APK

```text
f9b673a417986d6a31a2d213eae7a137c5bb20355737b658299f5ccb0607fa46
```

</details>

### Team hosts

For a live Wi-Fi session, run the API and workflow worker on the team host with the team's demo database. Use a trusted test network and a reachable API address. The laptop-only setting below restricts access to that host. For a LAN demo, bind to the host's demo interface using `LOKSUNO_BACKEND_BIND_HOST` and provide the corresponding base URL to the evaluator. Confirm the phone can reach `/api/v1/health`. Use HTTPS for public access.

## Developer setup

The following instructions are for running the platform from source.


Use **Python 3.14**, **Node.js 22.12+ or 24** and **pnpm 10.33.0**. The commands below use PowerShell. On macOS or Linux, use `python3.14` and `backend/.venv/bin/python` instead of the Windows paths.

## Choose a workspace

**Full repository.** Clone once and use the original runtime paths. The Render configuration, Vite environment loading and Python imports all refer to these paths.

```powershell
git clone https://github.com/Ombhurke/Hack_fusion_4.git
Set-Location Hack_fusion_4
$team = (Resolve-Path STEELIX).Path
Set-Location hackfusion-grievance-platform
```

**Only the STEELIX folder.** Start in its parent directory instead. The offline assembler copies Web, Mobile, Backend, Database and Other_Files into a new directory with the same paths as the repository. It refuses to overwrite an existing folder.

```powershell
$team = (Resolve-Path STEELIX).Path
py -3.14 "$team\06_Setup_Instructions\assemble.py" .\loksuno-run
Set-Location .\loksuno-run\hackfusion-grievance-platform
```

## Offline quick start

Run from `hackfusion-grievance-platform`. Installing packages needs network access or a populated package cache. The policy checks use local synthetic files and require no service keys.

```powershell
py -3.14 -m venv backend/.venv
$py = (Resolve-Path backend/.venv/Scripts/python.exe).Path
& $py -m pip install -r "$team\06_Setup_Instructions\Requirements.txt"
& $py "$team\04_Test_Cases\check_examples.py" .
& $py backend/scripts/run_policy_oracle.py
```

Look for `9 checks passed` and `total_fixture_cases_evaluated` equal to `24000`. The JSON reports policy decisions on sample inputs. It creates no tickets and sends no messages.

## Start the full application

1. Copy `01_Source_Code/Other_Files/hackfusion-grievance-platform/.env.example` to `.env` in the `STEELIX` root if you have no private configuration. The launcher loads this file for the backend and passes only `VITE_` values to the web app. Follow the [environment guide](Environment_Configuration.md).
2. Use a dedicated Supabase project with Auth, Storage and a PostgreSQL database supporting PostGIS and vector. For a new instance, review the numbered SQL files under `supabase/migrations` against the migration ledger. Apply the numbered migrations once in timestamp order using the project owner connection. Exclude the `proposals` directory. Use the [migration inventory](../01_Source_Code/Other_Files/hackfusion-grievance-platform/docs/integration/loksuno-consolidated-migration-inventory.md) and [evidence storage guide](../01_Source_Code/Other_Files/hackfusion-grievance-platform/docs/setup/c1-supabase-storage-setup.md). Keep the runtime connection restricted.
3. From the application folder, install the web packages and validate the source data.

```powershell
pnpm install --frozen-lockfile
pnpm --dir frontend install --frozen-lockfile
Push-Location backend
& $py -m app.db.seeds.import_source_data --dry-run
& $py scripts/import_policy_updates.py --sequence V2 V3 V4
Pop-Location
```

4. On a new demonstration database only, the database owner can rerun the source import with `--apply` in place of `--dry-run`. The separate policy importer accepts `--apply` after validation. Use V1 first if demonstrating a change on an existing case. Import only policy definitions. Keep `policy_cases.csv` as test data. For the first administrator use `backend/scripts/bootstrap_admin.py` with the private bootstrap settings. Provision staff and scope their department access before testing officer actions.
5. From the `STEELIX` project root, prepare dependencies on first use and start the API, workflow worker and web UI together. Add `--tunnel` to expose only the restricted Meta and Voice webhook relays; install `ngrok` and `cloudflared`, make them available on `PATH`, and configure an ngrok auth token first. The tunnel option does not expose the API or frontend.

```powershell
Set-Location $team
py -3.14 -m venv .\01_Source_Code\Backend\.venv
& .\01_Source_Code\Backend\.venv\Scripts\python.exe -m pip install -e .\01_Source_Code\Backend
pnpm --dir .\01_Source_Code\Frontend\Web install --frozen-lockfile
python run_project.py --tunnel
```

On later runs, skip the venv and package-install commands. The launcher checks `Backend/.venv`, the full repository's original backend venv and the current Python interpreter, in that order. The terminal prints the public callback URLs for Meta and Voice. Open [the web app](http://127.0.0.1:5173), [API health](http://127.0.0.1:8000/health) and [API documentation](http://127.0.0.1:8000/docs). Use `/portal/report` for intake and `/portal/grievances` for tracking. Staff use `/officer/grievances` and `/admin` with authorized accounts. Stop the launcher with Ctrl+C.

## Optional mobile development preview

To add the browser preview to the same launcher session from the `STEELIX` root, run `pnpm --dir .\01_Source_Code\Frontend\Mobile install --frozen-lockfile` once, then run `python run_project.py --tunnel --mobile`. Open [the mobile preview](http://127.0.0.1:5174).

The sibling `loksuno-mobile` directory contains its own dependency lock, Rust crates and Tauri configuration. In a second terminal, start in `hackfusion-grievance-platform`.

```powershell
Set-Location ../loksuno-mobile
Copy-Item .env.example .env.local -Confirm
# Fill the three public VITE values in .env.local before starting.
pnpm install --frozen-lockfile
pnpm typecheck
pnpm dev
```

The browser preview uses port 5174. For a physical device, use a reachable API URL and an approved network. See the [mobile guide](../01_Source_Code/Frontend/Mobile/README.md) for native tooling and Android commands. Web preview requires no Rust build.

## Run targeted regressions

From the application folder with `$py` set as above, exercise the extension modules directly.

```powershell
Push-Location backend
& $py -m pytest -q tests/test_policy_updates_v2_v4.py tests/test_dev_a_a2_simulator.py tests/test_ai_b01_runtime.py tests/v4/A06 tests/v4/B03 tests/v4/B05 tests/v4/B08 tests/test_o10_sla_escalation.py
Pop-Location
pnpm --dir frontend exec vitest run offlineResilience slaEscalation resolutionFeedbackDispute eventReplay
```

The [test report](../04_Test_Cases/Test_Cases.pdf) separates automated component checks from the cross-service demonstrations. For local checks keep outbound delivery disabled.
