import { expect, test } from '@playwright/test'

test('LokSuno login entry renders brand, credentials and Google sign-in', async ({
  page,
}) => {
  await page.goto('/')
  await page.getByRole('link', { name: 'Sign in', exact: true }).first().click()
  await expect(page).toHaveURL(/\/login/)
  await expect(page.getByRole('region', { name: 'LokSuno civic showcase' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Welcome Back!' })).toBeVisible()
  await expect(page.getByRole('textbox', { name: 'Email address' })).toBeVisible()
  await expect(page.getByLabel('Password', { exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Sign In', exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Sign in with Google' })).toBeVisible()
})
