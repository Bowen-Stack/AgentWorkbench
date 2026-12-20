import { expect, test } from '@playwright/test'

test('create, publish, dry-run and use a custom agent in a task', async ({ page }) => {
  await page.goto('/agents')
  await expect(page.getByRole('heading', { name: 'Agent 管理' })).toBeVisible()
  await expect(page.getByRole('heading', { name: '内置预设（只读）' })).toBeVisible()
  await expect(page.getByText('Supervisor 督导')).toBeVisible()

  await page.getByRole('button', { name: '新建 Agent' }).click()
  const editor = page.getByRole('region', { name: 'Agent 编辑器' })
  await expect(editor).toBeVisible()
  await editor.getByLabel('名称').fill('E2E 自定义助手')
  await editor.getByLabel('描述').fill('端到端测试创建的自定义 Agent')
  await editor.getByLabel('系统提示词').fill('你是一个简洁的 E2E 助手，请直接回答问题。')
  await editor.locator('label', { hasText: 'builtin.list_artifacts' }).locator('input').check()
  await editor.getByRole('button', { name: '保存草稿' }).click()
  await expect(page.getByText(/已保存草稿 v1/)).toBeVisible()
  await editor.getByRole('button', { name: '发布草稿' }).click()
  await expect(page.getByText(/已发布版本 v1/)).toBeVisible()
  await expect(page.getByRole('region', { name: '版本历史' })).toContainText('v1 · 当前发布')

  // Dry-run streams a response and shows tool calls.
  await editor.getByLabel('试运行消息').fill('你好，做个自我介绍')
  await editor.getByRole('button', { name: '开始试运行' }).click()
  await expect(page.getByText('状态：已完成')).toBeVisible({ timeout: 30_000 })
  await expect(page.getByLabel('试运行输出')).toContainText('已完成工具调用循环')
  await expect(page.getByTestId('dry-run-tool').first()).toContainText('builtin.list_artifacts')

  // Use the published agent for a single-agent task.
  await page.goto('/')
  await page.getByLabel('任务模式').selectOption('run')
  const agentOption = page
    .getByLabel('Agent 定义')
    .locator('option', { hasText: 'E2E 自定义助手 · 已发布 v1' })
  await expect(agentOption).toHaveCount(1)
  await page.getByLabel('Agent 定义').selectOption({ label: 'E2E 自定义助手 · 已发布 v1' })
  await page.getByPlaceholder(/研究目标/).fill('E2E 自定义 Agent 任务')
  await page.getByRole('button', { name: '创建并开始单 Agent 任务' }).click()
  await expect(page).toHaveURL(/\/task\/[^/]+$/)
  await expect(page.getByTestId('task-agent-usage')).toContainText('E2E 自定义助手 v1')
  await expect(page.getByRole('link', { name: /查看报告/ })).toBeVisible({ timeout: 60_000 })
  await page.getByRole('link', { name: /查看报告/ }).click()
  await expect(page).toHaveURL(/\/report$/)
  await expect(page.getByTestId('task-agent-usage')).toContainText('E2E 自定义助手 v1')
})

test('agent management page is listed in navigation', async ({ page }) => {
  await page.goto('/')
  if (await page.getByRole('button', { name: '打开导航菜单' }).isVisible()) {
    await page.getByRole('button', { name: '打开导航菜单' }).click()
    await page
      .getByRole('navigation', { name: '移动导航' })
      .getByRole('link', { name: 'Agent 管理' })
      .click()
  } else {
    await page.getByRole('link', { name: 'Agent 管理' }).click()
  }
  await expect(page).toHaveURL(/\/agents$/)
  await expect(page.getByRole('heading', { name: 'Agent 管理' })).toBeVisible()
})
