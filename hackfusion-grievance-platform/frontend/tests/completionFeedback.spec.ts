import { expect, test } from '@playwright/test'

// Mount the production citizen component against a synthetic authenticated case.
// The fixture is served only by Playwright, never by a deployed route.
test('citizen feedback is bound to the current case, cycle and epoch', async ({ page }) => {
  page.on('pageerror', error => { throw error })
  await page.route('**/feedback-fixture', route => route.fulfill({
    contentType: 'text/html',
    body: `<main id="fixture"></main>
      <script type="module">
        import RefreshRuntime from '/@react-refresh'
        RefreshRuntime.injectIntoGlobalHook(window)
        window.$RefreshReg$ = () => {}
        window.$RefreshSig$ = () => type => type
        window.__vite_plugin_react_preamble_installed__ = true
        await import('/tests/feedbackFixture.ts')
      </script>`,
  }))
  await page.route('**/services/authService.ts*', route => route.fulfill({
    contentType: 'application/javascript',
    body: 'export const getCurrentAccessToken = async () => "test-session"',
  }))
  let outcome = ''
  const deadline = '2027-01-07T10:00:00Z'
  await page.route('**/v4/workspace/citizen/cases/case-1', route => route.fulfill({
    json: {
      role: 'citizen', caseId: 'case-1', epoch: 3, trackingRef: 'LS-1',
      consultation: {
        cycleId: 'cycle-1', evidenceVersion: 1, citizenDueIso: deadline,
        acknowledgementDueIso: deadline, committedCompletionIso: deadline, officialSlaDueIso: deadline,
      },
      capabilities: { canSubmitConsultation: true },
      nextPermittedAction: outcome ? 'Recorded ' + outcome : 'Please verify',
    },
  }))
  await page.route('**/v4/consultation/cycles/cycle-1/replies', async route => {
    const request = route.request()
    expect(request.method()).toBe('POST')
    expect(request.postDataJSON()).toMatchObject({case_id: 'case-1', epoch: 3})
    outcome = request.postDataJSON().outcome
    await route.fulfill({ status: 201, json: { reply: { is_late: false } } })
  })
  await page.goto('/feedback-fixture')
  for (const [label, value] of [
    ['Not resolved', 'unresolved'], ['Partially fixed', 'partial'],
    ['Unsure', 'unsure'], ['Resolved', 'confirm'],
  ]) {
    await page.getByRole('button', { name: label, exact: true }).click({ timeout: 8000 })
    await expect(page.getByRole('status')).toHaveText('Recorded ' + value)
  }
})
