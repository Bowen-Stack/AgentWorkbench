import { expect, test } from '@playwright/test'

const authFrontendPort = Number(process.env.AW_E2E_AUTH_FRONTEND_PORT ?? 15174)

// Auth-enabled backend + frontend pair started by playwright.config.ts.
test.use({ baseURL: `http://127.0.0.1:${authFrontendPort}` })

test('requires login, registers a user, runs a task, and lets an admin manage users', async ({
  page,
}) => {
  await page.goto('/')
  await expect(page).toHaveURL(/\/login$/)
  await expect(page.getByRole('heading', { name: '登录' })).toBeVisible()

  // Register a brand-new account (auto-login) and land back on the app.
  await page.getByRole('tab', { name: '注册' }).click()
  await page.getByLabel('用户名', { exact: true }).fill('e2euser')
  await page.getByLabel('密码').fill('e2e-password-1')
  await page.getByRole('button', { name: '注册并登录' }).click()
  await expect(page).toHaveURL(/\/$/)
  await expect(page.getByTestId('current-user')).toContainText('e2euser')

  // The authenticated session can launch and finish a scripted mock task.
  await page.getByPlaceholder(/研究目标/).fill('E2E auth：登录后的任务')
  await page.getByRole('button', { name: '创建并开始研究任务' }).click()
  await expect(page).toHaveURL(/\/task\/[^/]+$/)
  await expect(page.getByRole('link', { name: /查看报告/ })).toBeVisible({ timeout: 60_000 })

  // Logging out returns to the login page.
  await page.getByRole('button', { name: '退出登录' }).click()
  await expect(page).toHaveURL(/\/login$/)

  // Bootstrap admin can sign in and reach user management.
  await page.getByLabel('用户名或邮箱').fill('admin')
  await page.getByLabel('密码').fill('admin-e2e-pass')
  await page.getByRole('button', { name: '登录账号' }).click()
  await expect(page.getByTestId('current-user')).toContainText('admin')

  await page.getByRole('link', { name: '用户管理' }).click()
  await expect(page).toHaveURL(/\/admin\/users$/)
  await expect(page.getByRole('heading', { name: '用户管理' })).toBeVisible()
  await expect(page.getByText('e2euser').first()).toBeVisible()

  // Admin creates another user from the management page.
  await page.getByLabel('用户名', { exact: true }).fill('e2ecreated')
  await page.getByLabel('初始密码').fill('created-pass-1')
  await page.getByRole('button', { name: '创建用户' }).click()
  await expect(page.getByText('e2ecreated', { exact: true })).toBeVisible()
})
