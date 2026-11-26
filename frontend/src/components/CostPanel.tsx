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
    { label: 'steps', value: steps.length },
    { label: 'tokens', value: totalTokens },
    { label: 'tools', value: toolCalls },
  ]

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-3 divide-x divide-hud">
        {stats.map((stat) => (
          <div key={stat.label} className="px-3 first:pl-0">
            <CountUp value={stat.value} className="font-tech text-xl font-semibold text-frost" />
            <p className="micro mt-0.5">{stat.label}</p>
          </div>
        ))}
      </div>
      <div>
        <p className="micro pb-2">cumulative tokens / step</p>
        <div className="h-36">
          <ResponsiveContainer width="100%" height="100%">
            <AreaChart data={points} margin={{ top: 4, right: 0, bottom: 0, left: -22 }}>
              <defs>
                <linearGradient id="tokenFade" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor="rgba(79,70,229,0.22)" />
                  <stop offset="100%" stopColor="rgba(79,70,229,0)" />
                </linearGradient>
              </defs>
              <XAxis
                dataKey="step"
                stroke="rgba(13,17,23,0.12)"
                tick={{ fontSize: 9, fill: '#8a9099', fontFamily: '"JetBrains Mono", monospace' }}
                tickLine={false}
                axisLine={false}
              />
              <YAxis
                stroke="rgba(13,17,23,0.12)"
                tick={{ fontSize: 9, fill: '#8a9099' }}
                tickLine={false}
                axisLine={false}
              />
              <Tooltip
                contentStyle={{
                  background: 'rgba(251,251,249,0.97)',
                  border: '1px solid rgba(79,70,229,0.28)',
                  borderRadius: 8,
                  fontSize: 11,
                  fontFamily: '"JetBrains Mono", monospace',
                  color: '#0d1117',
                  boxShadow: '0 12px 30px rgba(13,17,23,0.12)',
                }}
                labelStyle={{ color: '#8a9099' }}
                itemStyle={{ color: '#4f46e5' }}
                cursor={{ stroke: 'rgba(79,70,229,0.2)' }}
              />
              <Area
                type="monotone"
                dataKey="tokens"
                stroke="#4f46e5"
                strokeWidth={1.5}
                fill="url(#tokenFade)"
                style={{ filter: 'drop-shadow(0 0 6px rgba(79,70,229,0.3))' }}
              />
            </AreaChart>
          </ResponsiveContainer>
        </div>
      </div>
    </div>
  )
}

export default CostPanel
