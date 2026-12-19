import { useQuery } from '@tanstack/react-query'
import { Link, useParams } from 'react-router-dom'
import ReactMarkdown from 'react-markdown'
import { RunModeBanner } from '../components/RunModeBanner'
import { TransitDiagram } from '../components/TransitDiagram'
import { useDocumentTitle } from '../hooks/useDocumentTitle'
import { api } from '../lib/api'

export function Report() {
  const { id } = useParams<{ id: string }>()
  useDocumentTitle('研究结论报告')
  const report = useQuery({
    queryKey: ['report', id],
    queryFn: () => api.getReport(id!),
    enabled: Boolean(id),
    retry: false,
  })

  return (
    <div className="mx-auto max-w-3xl space-y-4 px-5 pb-10 pt-10">
      <RunModeBanner />
      <header className="hud-panel flex items-center gap-4 px-4 py-3">
        <div className="flex-1">
          <p className="micro">终点站报告 · {id?.slice(0, 8)}</p>
          <h2 className="display mt-1 text-lg font-bold">研究结论报告</h2>
        </div>
        <Link to={`/task/${id}`} className="btn ghost">
          ◂ 返回控制台
        </Link>
      </header>

      {report.isError && (
        <p className="font-mono text-[12px] text-muted">报告未就绪（任务未完成或不存在）。</p>
      )}

      {report.data && (
        <>
          <section className="hud-panel p-4">
            <p className="micro mb-1">行程回顾 · 规划 → 采集 → 执行 → 评审 → 定稿</p>
            <TransitDiagram progress={1} />
          </section>
          <section className="hud-panel p-6">
            <article className="text-[14px] leading-7 text-ink-soft [&_a]:text-brand [&_a]:underline-offset-4 [&_code]:font-mono [&_code]:text-[12px] [&_code]:text-warning-text [&_h1]:mb-4 [&_h1]:display [&_h1]:text-xl [&_h1]:font-bold [&_h1]:text-ink [&_h2]:mb-2 [&_h2]:mt-6 [&_h2]:display [&_h2]:text-base [&_h2]:font-bold [&_h2]:text-brand [&_hr]:my-6 [&_hr]:border-hud [&_li]:ml-5 [&_li]:list-disc [&_p]:mb-3 [&_strong]:text-ink">
              <ReactMarkdown
                components={{
                  img: (props) => (
                    <img
                      {...props}
                      src={sanitizeImgSrc(props.src)}
                      alt={props.alt ?? ''}
                      loading="lazy"
                      referrerPolicy="no-referrer"
                    />
                  ),
                }}
              >
                {report.data.markdown}
              </ReactMarkdown>
            </article>
          </section>
        </>
      )}
    </div>
  )
}

/**
 * 前端纵深防御：报告里的 <img src> 只放行 data:image/、blob:、以及
 * 同源/相对路径；外链 http(s):// 一律替换为空，杜绝追踪像素与任意外链加载。
 */
function sanitizeImgSrc(src: string | undefined): string {
  if (!src) return ''
  if (src.startsWith('data:image/') || src.startsWith('blob:')) return src
  if (/^(https?:)?\/\//i.test(src)) return ''
  return src
}

export default Report
