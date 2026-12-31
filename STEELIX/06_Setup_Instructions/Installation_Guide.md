# Run LokSuno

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

1. Copy `.env.example` to `.env` if you have no private configuration. Follow the [environment guide](Environment_Configuration.md). The main Vite app reads the parent directory's environment.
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
5. Start the API, workflow worker and web UI together. For a laptop-only session, set the host in the shell first.

```powershell
$env:LOKSUNO_BACKEND_BIND_HOST = "127.0.0.1"
& $py run_project.py --no-reload
```

Open [the web app](http://127.0.0.1:5173), [API health](http://127.0.0.1:8000/health) and [API documentation](http://127.0.0.1:8000/docs). Use `/portal/report` for intake and `/portal/grievances` for tracking. Staff use `/officer/grievances` and `/admin` with authorized accounts. Stop the launcher with Ctrl+C.

## Mobile client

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
