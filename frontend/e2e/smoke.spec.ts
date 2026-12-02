import { expect, test } from '@playwright/test'

test('launch a mission, watch it complete, read the report', async ({ page }) => {
  await page.goto('/')

  // Mission control: fill the goal and launch.
  await page.getByPlaceholder(/研究目标/).fill('E2E smoke：调研 2026 年 LLM Agent 框架趋势')
  await page.getByRole('button', { name: /启动/ }).click()
  await expect(page).toHaveURL(/\/task\/[^/]+$/)

  // Task detail: start the mission; the offline mock provider completes in seconds.
  await page.getByRole('button', { name: /开始/ }).click()
  await expect(page.getByText('任务完成')).toBeVisible({ timeout: 60_000 })

  // Report page renders the markdown produced by the supervisor.
  await page.getByRole('link', { name: /查看报告/ }).click()
  await expect(page).toHaveURL(/\/report$/)
  await expect(page.getByText('研究结论报告')).toBeVisible()
  const article = page.locator('article')
  await expect(article.locator('h1').first()).toBeVisible()
  await expect(article).toContainText('报告')

  // FE-09: rail anchors on subpages route back to the home sections.
  await page.getByRole('link', { name: '任务', exact: true }).click()
  await expect(page).toHaveURL(/\/#tasks$/)
  await expect(page.locator('#tasks')).toBeInViewport()
})
