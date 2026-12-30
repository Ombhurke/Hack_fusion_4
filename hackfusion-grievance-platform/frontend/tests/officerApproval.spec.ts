import { expect, test } from '@playwright/test'

test('one inspection approval queues work and requires no second email action', async ({ page }) => {
  test.setTimeout(60_000)
  page.on('pageerror', error => { throw error })
  await page.route('**/approval-fixture', route => route.fulfill({
    contentType: 'text/html',
    body: `<meta name="viewport" content="width=device-width, initial-scale=1">
      <main id="fixture"></main>
      <script type="module">
        import RefreshRuntime from '/@react-refresh'
        RefreshRuntime.injectIntoGlobalHook(window)
        window.$RefreshReg$ = () => {}
        window.$RefreshSig$ = () => type => type
        window.__vite_plugin_react_preamble_installed__ = true
        await import('/tests/officerApprovalFixture.ts')
      </script>`,
  }))
  let requests = 0
  await page.route('**/v4/workspace/officer/cases/case-1/work-order/decision', async route => {
    requests++
    expect(route.request().method()).toBe('POST')
    expect(route.request().postDataJSON()).toMatchObject({
      taskId: 'inspect-1', expectedTaskRevision: 4, expectedEpoch: 2, decision: 'APPROVE',
    })
    await route.fulfill({ json: { status: 'APPROVED_FOR_DISPATCH', resumeJobId: 'job-1' } })
  })
  await page.setViewportSize({ width: 375, height: 720 })
  await page.goto('/approval-fixture')
  await expect(page.getByText(/assigns this case to you/)).toBeVisible({ timeout: 20_000 })
  await expect(page.getByRole('textbox')).toHaveCount(0)
  await page.getByRole('button', { name: 'Approve', exact: true }).click()
  await expect(page.getByRole('status')).toContainText('Work order approved')
  await expect(page.getByRole('button', { name: /approve|send/i })).toHaveCount(0)
  expect(requests).toBe(1)
})
