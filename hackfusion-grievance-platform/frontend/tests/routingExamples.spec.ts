import { expect, test } from '@playwright/test'

test('citizens can compare automatic coordination, local review and sensitive reports', async ({ page }) => {
  await page.goto('/services')
  const preview = page.getByRole('region', { name: 'How would my report be handled?' })
  const select = preview.getByLabel('Example grievance')
  await expect(preview).toContainText('Eligible for dispatch without prior officer approval')
  await expect(preview).toContainText('Water Supply Department')
  await select.selectOption({ label: 'Missed waste collection in Nanded' })
  await expect(preview).toContainText('Municipal Administration')
  await expect(preview).toContainText('before and after photos')
  await select.selectOption({ label: 'Streetlight outage in Degloor' })
  await expect(preview).toContainText('Officer review required')
  await select.selectOption({ label: 'Water quality concern in Nanded' })
  await expect(preview).toContainText('identity is protected')
  await preview.getByRole('link').click()
  await expect(page).toHaveURL(/login.*water-supply/)
})
