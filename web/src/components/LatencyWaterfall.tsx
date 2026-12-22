import { AlertTriangle, Gauge } from 'lucide-react'
import { formatMs, type LatencyMetrics } from '@/types/probe'

interface LatencyWaterfallProps {
  /** 阶段耗时与流式吞吐指标 */
  metrics: LatencyMetrics
}

/** 阶段耗时瀑布图与流式吞吐指标卡片，自动标注假流式/攒包风险。 */
export function LatencyWaterfall({ metrics }: LatencyWaterfallProps) {
  const maxRef = Math.max(
    metrics.total_ms || 1,
    metrics.ttft_ms || 0,
    metrics.ttfb_ms || 0,
    (metrics.dns_ms || 0) + (metrics.tcp_ms || 0) + (metrics.tls_ms || 0),
    10,
  )

  const stages = [
    { label: 'DNS 解析', value: metrics.dns_ms, barColor: 'bg-sky-500' },
    { label: 'TCP 建连', value: metrics.tcp_ms, barColor: 'bg-cyan-500' },
    { label: 'TLS 握手', value: metrics.tls_ms, barColor: 'bg-teal-500' },
    { label: '首字节 TTFB', value: metrics.ttfb_ms, barColor: 'bg-indigo-500' },
    { label: '首字 TTFT', value: metrics.ttft_ms, barColor: 'bg-violet-500' },
    { label: '总耗时 Total', value: metrics.total_ms, barColor: 'bg-slate-700' },
  ]

  return (
    <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Gauge className="h-4 w-4 text-indigo-600" />
          <h3 className="text-sm font-semibold text-slate-900">阶段耗时瀑布与流式质量</h3>
        </div>
        <div className="flex flex-wrap items-center gap-3 font-mono text-xs text-slate-600">
          <span>
            TTFT <strong className="text-slate-900">{formatMs(metrics.ttft_ms)}</strong>
          </span>
          <span>
            TPS <strong className="text-slate-900">{metrics.tps ? `${metrics.tps} tok/s` : '—'}</strong>
          </span>
          <span>
            分片 <strong className="text-slate-900">{metrics.chunk_count}</strong>
          </span>
          {metrics.max_chunk_gap_ms !== null && metrics.max_chunk_gap_ms !== undefined && (
            <span>
              最大间隔 <strong className="text-slate-900">{formatMs(metrics.max_chunk_gap_ms)}</strong>
            </span>
          )}
        </div>
      </div>

      {metrics.suspected_fake_stream && (
        <div className="mb-3 flex items-center gap-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">
          <AlertTriangle className="h-4 w-4 shrink-0 text-amber-600" />
          <span>{metrics.fake_stream_reason ?? '检测到疑似假流式（攒包一次性返回）'}</span>
        </div>
      )}

      <div className="space-y-2">
        {stages.map((st) => {
          const pct =
            st.value !== null && st.value !== undefined
              ? Math.max(2, Math.min(100, (st.value / maxRef) * 100))
              : 0
          return (
            <div key={st.label} className="grid grid-cols-[100px_1fr_72px] items-center gap-2 text-xs">
              <span className="text-slate-600">{st.label}</span>
              <div className="h-2.5 w-full overflow-hidden rounded-full bg-slate-100">
                {pct > 0 && (
                  <div
                    className={`h-full rounded-full transition-all ${st.barColor}`}
                    style={{ width: `${pct}%` }}
                  />
                )}
              </div>
              <span className="text-right font-mono font-medium text-slate-800">
                {formatMs(st.value)}
              </span>
            </div>
          )
        })}
      </div>

      {/* Token 用量明细 */}
      <div className="mt-3 flex flex-wrap items-center gap-3 border-t border-slate-100 pt-2.5 text-xs text-slate-600">
        <span>
          Prompt Tokens: <strong className="font-mono text-slate-900">{metrics.prompt_tokens ?? '—'}</strong>
        </span>
        <span>
          Completion Tokens:{' '}
          <strong className="font-mono text-slate-900">{metrics.completion_tokens ?? '—'}</strong>
        </span>
        {metrics.reasoning_tokens !== null && metrics.reasoning_tokens !== undefined && (
          <span className="rounded bg-violet-50 px-1.5 py-0.5 text-violet-700">
            Reasoning: <strong className="font-mono">{metrics.reasoning_tokens}</strong>
          </span>
        )}
        {metrics.cached_tokens !== null && metrics.cached_tokens !== undefined && (
          <span className="rounded bg-emerald-50 px-1.5 py-0.5 text-emerald-700">
            Cached: <strong className="font-mono">{metrics.cached_tokens}</strong>
          </span>
        )}
      </div>
    </div>
  )
}
