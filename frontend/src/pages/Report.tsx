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
            <p className="micro">declassified · {id?.slice(0, 8)}</p>
            <h2 className="mt-1 font-tech text-lg font-semibold text-frost">研究结论报告</h2>
          </div>
          <Link to={`/task/${id}`} className="btn-ghost">
            ◂ CONSOLE
          </Link>
        </header>
      </Reveal>
      {report.isError && (
        <p className="font-mono text-[11px] text-slate">报告未就绪（任务未完成或不存在）。</p>
      )}
      {report.data && (
        <Reveal delay={0.08}>
          <HudPanel index="R1" title="Mission report" scan>
            <article className="text-[14px] leading-7 text-frost/75 [&_a]:text-teal [&_a]:underline-offset-4 [&_code]:font-mono [&_code]:text-[12px] [&_code]:text-amberink [&_h1]:mb-4 [&_h1]:font-tech [&_h1]:text-xl [&_h1]:font-semibold [&_h1]:text-frost [&_h2]:mb-2 [&_h2]:mt-6 [&_h2]:font-tech [&_h2]:text-base [&_h2]:font-semibold [&_h2]:text-teal/90 [&_hr]:my-6 [&_hr]:border-hud [&_li]:ml-5 [&_li]:list-disc [&_p]:mb-3">
              <ReactMarkdown>{report.data.markdown}</ReactMarkdown>
            </article>
          </HudPanel>
        </Reveal>
      )}
    </div>
  )
}

export default Report
