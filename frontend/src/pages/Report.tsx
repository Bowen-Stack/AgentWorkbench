import { useQuery } from '@tanstack/react-query'
import { Link, useParams } from 'react-router-dom'
import ReactMarkdown from 'react-markdown'
import { HudPanel } from '../components/hud'
import { Reveal } from '../components/motion'
import { api } from '../lib/api'

export function Report() {
  const { id } = useParams<{ id: string }>()
  const report = useQuery({
    queryKey: ['report', id],
    queryFn: () => api.getReport(id!),
    enabled: Boolean(id),
    retry: false,
  })

  return (
    <div className="mx-auto max-w-3xl space-y-4 px-5 pb-8 pt-20">
      <Reveal>
        <header className="hud-panel flex items-center gap-4 px-4 py-3">
          <div className="flex-1">
            <p className="micro">报告 · {id?.slice(0, 8)}</p>
            <h2 className="mt-1 font-tech text-lg font-semibold text-ink">研究结论报告</h2>
          </div>
          <Link to={`/task/${id}`} className="btn ghost">
            ◂ 返回控制台
          </Link>
        </header>
      </Reveal>
      {report.isError && (
        <p className="font-mono text-[11px] text-muted">报告未就绪（任务未完成或不存在）。</p>
      )}
      {report.data && (
        <Reveal delay={0.08}>
          <HudPanel index="R1" title="任务报告" scan>
            <article className="text-[14px] leading-7 text-ink/75 [&_a]:text-brand [&_a]:underline-offset-4 [&_code]:font-mono [&_code]:text-[12px] [&_code]:text-warning-text [&_h1]:mb-4 [&_h1]:font-tech [&_h1]:text-xl [&_h1]:font-semibold [&_h1]:text-ink [&_h2]:mb-2 [&_h2]:mt-6 [&_h2]:font-tech [&_h2]:text-base [&_h2]:font-semibold [&_h2]:text-brand/90 [&_hr]:my-6 [&_hr]:border-hud [&_li]:ml-5 [&_li]:list-disc [&_p]:mb-3">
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
          </HudPanel>
        </Reveal>
      )}
    </div>
  )
}

/**
 * SEC-14 前端纵深防御：报告里的 <img src> 只放行 data:image/、blob:、以及
 * 同源/相对路径；外链 http(s):// 一律替换为空，杜绝追踪像素与任意外链加载。
 * 后端已加 CSP `img-src 'self' data:`，此处是「最后一公里」的前端兜底。
 */
function sanitizeImgSrc(src: string | undefined): string {
  if (!src) return ''
  if (src.startsWith('data:image/') || src.startsWith('blob:')) return src
  if (/^(https?:)?\/\//i.test(src)) return '' // 外链（含协议相对 //）拒绝
  return src // 相对路径 / 同源
}

export default Report
