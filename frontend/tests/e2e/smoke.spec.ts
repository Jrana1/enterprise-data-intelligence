import { expect, test } from '@playwright/test'

test('unauthenticated visitors see the sign-in screen and no application data', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Enterprise Data Intelligence' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Sign in' })).toBeVisible()
  await expect(page.getByRole('navigation', { name: 'Main' })).toHaveCount(0)
})
