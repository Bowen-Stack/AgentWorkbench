import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import ReactMarkdown from 'react-markdown'
import { Link, useParams } from 'react-router-dom'
import { TaskAgentUsage } from '../components/AgentUsage'
import { RunModeBanner } from '../components/RunModeBanner'
import { TransitDiagram } from '../components/TransitDiagram'
import { useDocumentTitle } from '../hooks/useDocumentTitle'
import { api, ApiError, resetApiKeyPrompt } from '../lib/api'
import type { Citation, QualityStatus, TaskMode } from '../lib/types'
import { QUALITY_LABEL } from '../lib/types'

function errorMessage(exc: unknown): string {
  return exc instanceof Error ? exc.message : String(exc)
}

function isHttpUrl(url: string): boolean {
  return /^https?:\/\//i.test(url)
}

function downloadFile(filename: string, content: string, mime: string): void {
  if (typeof URL.createObjectURL !== 'function') {
    throw new Error('当前浏览器不支持文件下载')
  }
  const blob = new Blob([content], { type: mime })
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  URL.revokeObjectURL(url)
}

async function copyText(text: string): Promise<void> {
  if (navigator.clipboard?.writeText) {
    await navigator.clipboard.writeText(text)
    return
  }
  const textarea = document.createElement('textarea')
  textarea.value = text
  textarea.style.position = 'fixed'
  textarea.style.opacity = '0'
  document.body.appendChild(textarea)
  textarea.select()
  const ok = document.execCommand?.('copy')
  textarea.remove()
  if (!ok) throw new Error('当前浏览器不支持剪贴板')
}

interface FlatCitation extends Citation {
  subtask_id: string
  agent: string
}

function ReportState({
  title,
  message,
  tone = 'status',
  children,
}: {
  title: string
  message: string
  tone?: 'status' | 'alert'
  children?: React.ReactNode
}) {
  return (
    <div className="mx-auto max-w-3xl px-5 pb-10 pt-10">
      <section className="hud-panel p-8 text-center" role={tone}>
        <h1 className="display text-xl font-bold text-ink">{title}</h1>
        <p className="mx-auto mt-2 max-w-lg break-words text-sm leading-6 text-ink-soft">
          {message}
        </p>
        {children && <div className="mt-5 flex flex-wrap justify-center gap-3">{children}</div>}
      </section>
    </div>
  )
}

export function Report() {
  const { id } = useParams<{ id: string }>()
  useDocumentTitle('研究结论报告')
  const [copied, setCopied] = useState<'idle' | 'ok' | 'error'>('idle')
  const [actionError, setActionError] = useState<string | null>(null)
  const [traceBusy, setTraceBusy] = useState(false)
  const [replayBusy, setReplayBusy] = useState(false)

  const taskQuery = useQuery({
    queryKey: ['task', id],
    queryFn: () => api.getTask(id!),
    enabled: Boolean(id),
    retry: false,
  })
  const reportQuery = useQuery({
    queryKey: ['report', id],
    queryFn: () => api.getReport(id!),
    enabled: Boolean(id),
    retry: false,
  })
  // Structured result (quality/review/citations) is optional: older backends or
  // unfinished tasks may not have it, and the report body must still render.
  const resultQuery = useQuery({
    queryKey: ['result', id],
    queryFn: () => api.getResult(id!),
    enabled: Boolean(id) && reportQuery.isSuccess,
    retry: false,
  })

  const task = taskQuery.data
  const report = reportQuery.data
  const result = resultQuery.data
  const mode: TaskMode | null = task?.mode ?? null

  const retryAll = () => {
    resetApiKeyPrompt()
    void taskQuery.refetch()
    void reportQuery.refetch()
    if (resultQuery.isSuccess || resultQuery.isError) void resultQuery.refetch()
  }

  if (!id) {
    return (
      <ReportState title="任务不存在" message="地址中没有任务编号。">
        <Link to="/" className="btn">
          ◂ 返回任务列表
        </Link>
      </ReportState>
    )
  }

  const authFailed =
    (taskQuery.error instanceof ApiError && taskQuery.error.status === 401) ||
    (reportQuery.error instanceof ApiError && reportQuery.error.status === 401)
  if (authFailed) {
    return (
      <ReportState
        title="未授权访问报告"
        message="此服务需要 API key（AW_API_KEY）。请提供正确的密钥后重试。"
        tone="alert"
      >
        <button type="button" className="btn" onClick={retryAll}>
          输入 API key 并重试
        </button>
        <Link to={`/task/${id}`} className="btn ghost">
          ◂ 返回任务
        </Link>
      </ReportState>
    )
  }

  if (taskQuery.error instanceof ApiError && taskQuery.error.status === 404) {
    return (
      <ReportState title="任务不存在" message="该任务可能已被删除，或者任务编号有误。">
        <Link to="/" className="btn">
          ◂ 返回任务列表
        </Link>
      </ReportState>
    )
  }

  if (reportQuery.error instanceof ApiError && reportQuery.error.status === 404) {
    return (
      <ReportState title="报告尚未生成" message="任务尚未完成或报告还未定稿，完成后可在此查看。">
        <button type="button" className="btn" onClick={retryAll}>
          重试 ↻
        </button>
        <Link to={`/task/${id}`} className="btn ghost">
          ◂ 返回任务
        </Link>
      </ReportState>
    )
  }

  if (reportQuery.isError) {
    return (
      <ReportState title="报告加载失败" message={errorMessage(reportQuery.error)} tone="alert">
        <button type="button" className="btn" onClick={retryAll}>
          重试 ↻
        </button>
        <Link to={`/task/${id}`} className="btn ghost">
          ◂ 返回任务
        </Link>
      </ReportState>
    )
  }

  if (reportQuery.isPending || !report) {
    return <ReportState title="报告加载中…" message="正在获取报告内容，请稍候。" />
  }

  const markdown = report.markdown ?? ''
  const quality: QualityStatus | null = result?.quality_status ?? task?.quality_status ?? null
  const review = result?.review ?? null
  const citations: FlatCitation[] = (result?.results ?? []).flatMap((item) =>
    (item.citations ?? []).map((citation) => ({
      ...citation,
      subtask_id: item.subtask_id,
      agent: item.agent,
    })),
  )
  const artifacts = result?.artifacts ?? []

  const handleCopy = async () => {
    setActionError(null)
    try {
      await copyText(markdown)
      setCopied('ok')
      window.setTimeout(() => setCopied('idle'), 2000)
    } catch (exc) {
      setCopied('error')
      setActionError(`复制失败：${errorMessage(exc)}`)
    }
  }

  const handleDownload = () => {
    setActionError(null)
    try {
      downloadFile(`${id}-report.md`, markdown, 'text/markdown;charset=utf-8')
    } catch (exc) {
      setActionError(`下载失败：${errorMessage(exc)}`)
    }
  }

  const handleDownloadTrace = async () => {
    setActionError(null)
    setTraceBusy(true)
    try {
      const trace = await api.getTraceText(id)
      downloadFile(`${id}-trace.jsonl`, trace, 'application/x-ndjson')
    } catch (exc) {
      setActionError(`轨迹下载失败：${errorMessage(exc)}`)
    } finally {
      setTraceBusy(false)
    }
  }

  const handleDownloadReplay = async () => {
    setActionError(null)
    setReplayBusy(true)
    try {
      const replay = await api.getReplay(id)
      downloadFile(
        `${id}-replay.json`,
        JSON.stringify(replay, null, 2),
        'application/json;charset=utf-8',
      )
    } catch (exc) {
      setActionError(`执行步骤导出失败：${errorMessage(exc)}`)
    } finally {
      setReplayBusy(false)
    }
  }

  return (
    <div className="space-y-4 pb-10 pt-6">
      <RunModeBanner />
      <div className="mx-auto max-w-3xl space-y-4 px-5">
        <header className="hud-panel flex flex-wrap items-center gap-3 px-4 py-3">
          <div className="min-w-0 flex-1">
            <p className="micro">终点站报告 · {id.slice(0, 8)}</p>
            <h1 className="display mt-1 text-lg font-bold text-ink">研究结论报告</h1>
            {task && <TaskAgentUsage task={task} />}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button type="button" className="btn ghost" onClick={handleCopy}>
              {copied === 'ok' ? '已复制 ✓' : '复制 Markdown'}
            </button>
            <button type="button" className="btn ghost" onClick={handleDownload}>
              下载 Markdown
            </button>
            <button
              type="button"
              className="btn ghost"
              disabled={traceBusy}
              onClick={() => void handleDownloadTrace()}
            >
              {traceBusy ? '轨迹下载中…' : '下载轨迹'}
            </button>
            <button
              type="button"
              className="btn ghost"
              disabled={replayBusy}
              onClick={() => void handleDownloadReplay()}
            >
              {replayBusy ? '执行步骤导出中…' : '导出执行步骤'}
            </button>
            <Link to={`/task/${id}`} className="btn ghost">
              ◂ 返回任务
            </Link>
          </div>
        </header>

        {copied === 'ok' && (
          <p role="status" className="font-mono text-[12px] text-ink-soft">
            已复制到剪贴板
          </p>
        )}
        {actionError && (
          <p
            role="alert"
            className="rounded-md border border-danger/40 bg-danger/10 px-3 py-2 font-mono text-[12px] text-danger"
          >
            {actionError}
          </p>
        )}

        {task?.goal && (
          <section className="hud-panel p-4">
            <h2 className="micro mb-1">任务目标</h2>
            <p className="whitespace-pre-wrap text-sm leading-6 text-ink-soft">{task.goal}</p>
          </section>
        )}

        {(quality || review) && (
          <div className="grid gap-4 sm:grid-cols-2">
            {quality && (
              <section className="hud-panel p-4">
                <h2 className="micro mb-2">质量结论</h2>
                <span
                  data-quality={quality}
                  className={`inline-block rounded-md border px-2.5 py-1 text-[12px] font-semibold ${
                    quality === 'passed'
                      ? 'border-brand/50 text-ink-soft'
                      : 'border-warning/50 bg-warning/10 text-warning-text'
                  }`}
                >
                  {QUALITY_LABEL[quality]}
                </span>
              </section>
            )}
            {review && (
              <section className="hud-panel p-4">
                <h2 className="micro mb-2">评审意见</h2>
                <p className="text-sm font-semibold text-ink">
                  {review.approved ? '评审通过' : '评审未通过'} · 共 {review.rounds} 轮
                </p>
                {review.comments && (
                  <p className="mt-1 whitespace-pre-wrap text-[13px] leading-6 text-ink-soft">
                    {review.comments}
                  </p>
                )}
              </section>
            )}
          </div>
        )}

        {mode && (
          <section className="hud-panel p-4">
            <h2 className="micro mb-1">
              {mode === 'run'
                ? '流程回顾 · 单 Agent 循环：目标 → 工具调用 → 回答'
                : '多 Agent 行程回顾 · 规划 → 采集 → 执行 → 评审 → 定稿'}
            </h2>
            <TransitDiagram mode={mode} progress={1} />
          </section>
        )}

        <section className="hud-panel p-6">
          <article className="text-[14px] leading-7 text-ink-soft [&_a]:text-brand [&_a]:underline-offset-4 [&_code]:font-mono [&_code]:text-[12px] [&_code]:text-warning-text [&_hr]:my-6 [&_hr]:border-hud [&_li]:ml-5 [&_li]:list-disc [&_p]:mb-3 [&_strong]:text-ink">
            <ReactMarkdown
              urlTransform={transformUrl}
              components={{
                img: ({ src, alt, title }) => (
                  <img
                    src={sanitizeImgSrc(src)}
                    alt={alt ?? ''}
                    title={title}
                    loading="lazy"
                    referrerPolicy="no-referrer"
                  />
                ),
                h1: ({ children }) => (
                  <h2 className="display mb-3 mt-2 text-xl font-bold text-ink">{children}</h2>
                ),
                h2: ({ children }) => (
                  <h3 className="display mb-2 mt-6 text-base font-bold text-brand">{children}</h3>
                ),
                h3: ({ children }) => (
                  <h4 className="display mb-1 mt-4 text-sm font-bold text-ink">{children}</h4>
                ),
                h4: ({ children }) => (
                  <h5 className="display mb-1 mt-3 text-[13px] font-bold text-ink">{children}</h5>
                ),
                a: ({ href, children }) => (
                  <a
                    href={href}
                    target={href && isHttpUrl(href) ? '_blank' : undefined}
                    rel="noopener noreferrer"
                  >
                    {children}
                  </a>
                ),
              }}
            >
              {markdown}
            </ReactMarkdown>
          </article>
        </section>

        {citations.length > 0 && (
          <section className="hud-panel p-4">
            <h2 className="micro mb-2">引用列表（{citations.length}）</h2>
            <ul className="space-y-2.5">
              {citations.map((citation, index) => (
                <li
                  key={`${citation.subtask_id}-${index}-${citation.url}`}
                  className="border-l-2 border-hud pl-3"
                >
                  <p className="break-all font-mono text-[12px]">
                    {isHttpUrl(citation.url) ? (
                      <a
                        href={citation.url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="text-brand underline-offset-4 hover:underline"
                      >
                        {citation.url}
                      </a>
                    ) : (
                      <span className="text-ink-soft">{citation.url}</span>
                    )}
                  </p>
                  {citation.excerpt && (
                    <p className="mt-0.5 text-[12px] leading-5 text-ink-soft">{citation.excerpt}</p>
                  )}
                  <p className="mt-0.5 font-mono text-[11px] text-muted">
                    {citation.agent} · 子任务 {citation.subtask_id} ·{' '}
                    {citation.verified === true
                      ? '引用已验证'
                      : citation.verified === false
                        ? '引用未通过回访'
                        : '未标记回访状态'}
                  </p>
                </li>
              ))}
            </ul>
          </section>
        )}

        {artifacts.length > 0 && (
          <section className="hud-panel p-4">
            <h2 className="micro mb-2">产物清单</h2>
            <ul className="space-y-1 font-mono text-[12px] text-ink-soft">
              {artifacts.map((artifact) => (
                <li key={artifact} className="break-all">
                  {artifact}
                </li>
              ))}
            </ul>
          </section>
        )}
      </div>
    </div>
  )
}

/** Keep safe URLs (including data:image for inline charts) and drop executable schemes. */
function transformUrl(url: string): string {
  if (/^(javascript|vbscript|data):/i.test(url) && !url.startsWith('data:image/')) return ''
  return url
}

/**
 * 前端纵深防御：报告里的 <img src> 只放行 data:image/ 与同源相对路径，
 * 与后端报告 CSP `img-src 'self' data:` 保持一致；外链、协议相对地址及其他
 * 协议（含 blob:）一律替换为空，杜绝追踪像素与任意外链加载。
 */
function sanitizeImgSrc(src: string | undefined): string {
  if (!src) return ''
  if (src.startsWith('data:image/')) return src
  if (/^[a-z][a-z0-9+.-]*:/i.test(src) || src.startsWith('//')) return ''
  return src
}

export default Report
