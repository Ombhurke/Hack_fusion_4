import { expect, test } from '@playwright/test'

/**
 * Reproducible LokSuno Nyaya 4-account E2E test.
 * All URLs and synthetic account credentials MUST be provided via environment
 * variables (never committed to Git). Keep nyaya_live_referrals_enabled=false.
 *
 * Required env vars:
 *   NYAYA_E2E_WEB_URL      (default http://127.0.0.1:5173)
 *   NYAYA_E2E_API_URL      (default http://127.0.0.1:8000/api/v1)
 *   NYAYA_E2E_SUPABASE_URL (e.g. http://127.0.0.1:54321)
 *   NYAYA_E2E_SUPABASE_KEY (local publishable/anon key)
 *   NYAYA_E2E_CITIZEN_EMAIL / NYAYA_E2E_CITIZEN_PASSWORD
 *   NYAYA_E2E_OFFICER_EMAIL / NYAYA_E2E_OFFICER_PASSWORD
 *   NYAYA_E2E_UNRELATED_EMAIL / NYAYA_E2E_UNRELATED_PASSWORD
 *   NYAYA_E2E_ADMIN_EMAIL / NYAYA_E2E_ADMIN_PASSWORD
 *   NYAYA_E2E_OFFICER_ID
 */

const WEB_URL = process.env.NYAYA_E2E_WEB_URL ?? 'http://127.0.0.1:5173'
const API_URL = process.env.NYAYA_E2E_API_URL ?? 'http://127.0.0.1:8000/api/v1'
const SUPA_URL = process.env.NYAYA_E2E_SUPABASE_URL
const SUPA_KEY = process.env.NYAYA_E2E_SUPABASE_KEY
const STORAGE_KEY = 'sb-127-auth-token'

const hasEnv = Boolean(
  SUPA_URL &&
    SUPA_KEY &&
    process.env.NYAYA_E2E_CITIZEN_EMAIL &&
    process.env.NYAYA_E2E_CITIZEN_PASSWORD &&
    process.env.NYAYA_E2E_OFFICER_EMAIL &&
    process.env.NYAYA_E2E_OFFICER_PASSWORD &&
    process.env.NYAYA_E2E_UNRELATED_EMAIL &&
    process.env.NYAYA_E2E_UNRELATED_PASSWORD &&
    process.env.NYAYA_E2E_ADMIN_EMAIL &&
    process.env.NYAYA_E2E_ADMIN_PASSWORD &&
    process.env.NYAYA_E2E_OFFICER_ID,
)

async function signIn(email: string, password: string) {
  const res = await fetch(`${SUPA_URL}/auth/v1/token?grant_type=password`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', apikey: SUPA_KEY! },
    body: JSON.stringify({ email, password }),
  })
  if (!res.ok) throw new Error(`Sign-in failed for ${email}: ${res.status}`)
  return res.json()
}

test.describe('LokSuno Nyaya 4-account E2E (isolated local/staging)', () => {
  test.skip(!hasEnv, 'Set NYAYA_E2E_* environment variables against isolated local/staging Supabase.')

  test('citizen -> assign -> officer workflow -> outcome appeal -> admin privacy', async ({ browser }) => {
    const health = await (await fetch(`${API_URL}/nyaya/health`)).json()
    expect(health.storage_mode).toBe('postgres')
    expect(health.intake_enabled).toBe(true)

    const citSess = await signIn(process.env.NYAYA_E2E_CITIZEN_EMAIL!, process.env.NYAYA_E2E_CITIZEN_PASSWORD!)
    const offSess = await signIn(process.env.NYAYA_E2E_OFFICER_EMAIL!, process.env.NYAYA_E2E_OFFICER_PASSWORD!)
    const unrSess = await signIn(process.env.NYAYA_E2E_UNRELATED_EMAIL!, process.env.NYAYA_E2E_UNRELATED_PASSWORD!)
    const admSess = await signIn(process.env.NYAYA_E2E_ADMIN_EMAIL!, process.env.NYAYA_E2E_ADMIN_PASSWORD!)

    const newAuthed = async (session: unknown) => {
      const ctx = await browser.newContext({ viewport: { width: 1280, height: 820 } })
      await ctx.addInitScript(({ key, val }) => window.localStorage.setItem(key, JSON.stringify(val)), {
        key: STORAGE_KEY,
        val: session,
      })
      return ctx
    }

    // 1. Citizen submits sensitive harassment report without photo or GPS
    const citCtx = await newAuthed(citSess)
    const citPage = await citCtx.newPage()
    await citPage.goto(`${WEB_URL}/nyaya`, { waitUntil: 'networkidle' })
    await citPage.locator('#nyaya-text').fill(
      'SYNTHETIC E2E TEST: My supervisor is subjecting me to repeated workplace sexual harassment.',
    )
    await citPage.getByRole('button', { name: 'Submit Confidentially' }).click()
    await citPage.waitForSelector('text=NY-2026-', { timeout: 15000 })
    const trackingRef = (await citPage.innerText('body')).match(/NY-\d{4}-[A-F0-9]+/)?.[0]
    expect(trackingRef).toBeTruthy()

    const myCases = await (
      await fetch(`${API_URL}/nyaya/my-cases`, { headers: { Authorization: `Bearer ${citSess.access_token}` } })
    ).json()
    const caseId = myCases[0].case_id as string

    // 2. Admin assigns authorized Nyaya officer
    const assignRes = await fetch(`${API_URL}/nyaya/coordination/assignments`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${admSess.access_token}` },
      body: JSON.stringify({
        protected_case_id: caseId,
        preferred_officer_user_id: process.env.NYAYA_E2E_OFFICER_ID,
        reason_code: 'E2E_ASSIGNMENT',
      }),
    })
    expect(assignRes.status).toBe(200)
    expect((await assignRes.json()).assigned).toBe(true)

    // 3. Unrelated officer is denied with 403
    expect(
      (
        await fetch(`${API_URL}/nyaya/coordination/my-assigned-cases`, {
          headers: { Authorization: `Bearer ${unrSess.access_token}` },
        })
      ).status,
    ).toBe(403)
    expect(
      (
        await fetch(`${API_URL}/nyaya/coordination/cases/${caseId}/notes`, {
          headers: { Authorization: `Bearer ${unrSess.access_token}` },
        })
      ).status,
    ).toBe(403)

    // 4. Officer runs Legal Assistant, approves, dispatches simulated referral, verifies outcome
    const offCtx = await newAuthed(offSess)
    const offPage = await offCtx.newPage()
    await offPage.goto(`${WEB_URL}/officer/nyaya`, { waitUntil: 'networkidle' })
    await offPage.waitForSelector(`text=${trackingRef}`, { timeout: 15000 })
    await offPage.getByRole('button', { name: 'Run Legal Assistant' }).click()
    await offPage.getByRole('button', { name: 'Approve', exact: true }).click()
    await offPage.getByRole('button', { name: 'Create & Dispatch Simulated Referral' }).click()
    await offPage
      .getByPlaceholder('Official outcome summary to record & verify…')
      .fill('Synthetic inquiry report verified in local E2E.')
    await offPage.getByRole('button', { name: 'Record & Verify Outcome' }).click()
    await offPage.waitForSelector('text=Official outcome recorded and verified.', { timeout: 15000 })

    // 5. Citizen reloads, sees verified outcome, requests appeal assistance
    await citPage.reload({ waitUntil: 'networkidle' })
    await citPage.waitForSelector('text=Synthetic inquiry report verified in local E2E.', { timeout: 15000 })
    await citPage.getByRole('button', { name: 'Request Appeal Assistance' }).click()
    await citPage.waitForSelector('text=Acknowledgement does not mean agreement.', { timeout: 15000 })

    // 6. Admin console exposes zero confidential complaint text
    const admCtx = await newAuthed(admSess)
    const admPage = await admCtx.newPage()
    await admPage.goto(`${WEB_URL}/admin/nyaya`, { waitUntil: 'networkidle' })
    await admPage.waitForSelector('text=Nyaya Coordination & Directory', { timeout: 15000 })
    expect(await admPage.innerText('body')).not.toContain('repeated workplace sexual harassment')

    await citCtx.close()
    await offCtx.close()
    await admCtx.close()
  })
})
