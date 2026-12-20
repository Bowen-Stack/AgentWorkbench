import { Area, AreaChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import type { AgentEvent } from '../lib/types'
import { CountUp } from './motion'

interface CostPanelProps {
  events: AgentEvent[]
}

interface StepPoint {
  step: number
  tokens: number
}

export function CostPanel({ events }: CostPanelProps) {
  const steps = events.filter((e) => e.type === 'agent.step')
  const points: StepPoint[] = steps.map((e) => ({
    step: Number(e.payload.step ?? 0),
    tokens: Number(e.payload.tokens_used ?? 0),
  }))
  const totalTokens = points.length > 0 ? points[points.length - 1].tokens : 0
  const toolCalls = events.filter((e) => e.type === 'tool.called').length

  const stats = [
    { label: '步数', value: steps.length },
    { label: 'tokens', value: totalTokens },
    { label: '工具', value: toolCalls },
  ]

  return (
    <div className="space-y-4">
      <div className="grid min-w-0 grid-cols-3 divide-x divide-hud">
        {stats.map((stat) => (
          <div key={stat.label} className="px-3 first:pl-0">
            <CountUp value={stat.value} className="display text-xl font-bold text-ink" />
            <p className="micro mt-0.5">{stat.label}</p>
          </div>
        ))}
      </div>
      <div>
        <p className="micro pb-2">累计 tokens / 步</p>
        <div
          className="h-36 min-w-0"
          role="img"
          aria-label={`累计 tokens 随步数变化：共 ${steps.length} 步，累计 ${totalTokens} tokens`}
        >
          <ResponsiveContainer width="100%" height="100%">
            <AreaChart data={points} margin={{ top: 4, right: 0, bottom: 0, left: -22 }}>
              <defs>
                <linearGradient id="tokenFade" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor="rgba(91,147,255,0.28)" />
                  <stop offset="100%" stopColor="rgba(91,147,255,0)" />
                </linearGradient>
              </defs>
              <XAxis
                dataKey="step"
                stroke="rgba(244,246,250,0.12)"
                tick={{ fontSize: 10, fill: '#93a3be', fontFamily: '"Overpass Mono", monospace' }}
                tickLine={false}
                axisLine={false}
              />
              <YAxis
                stroke="rgba(244,246,250,0.12)"
                tick={{ fontSize: 10, fill: '#93a3be' }}
                tickLine={false}
                axisLine={false}
              />
              <Tooltip
                contentStyle={{
                  background: 'rgba(11,21,38,0.97)',
                  border: '1px solid rgba(244,246,250,0.16)',
                  borderRadius: 8,
                  fontSize: 12,
                  fontFamily: '"Overpass Mono", monospace',
                  color: '#f4f6fa',
                  boxShadow: '0 12px 30px rgba(0,0,0,0.4)',
                }}
                labelStyle={{ color: '#93a3be' }}
                itemStyle={{ color: '#7fb0ff' }}
                cursor={{ stroke: 'rgba(91,147,255,0.25)' }}
              />
              <Area
                type="monotone"
                dataKey="tokens"
                stroke="#5B93FF"
                strokeWidth={1.5}
                fill="url(#tokenFade)"
              />
            </AreaChart>
          </ResponsiveContainer>
        </div>
      </div>
    </div>
  )
}

export default CostPanel
