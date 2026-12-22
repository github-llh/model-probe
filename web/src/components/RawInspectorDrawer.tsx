import { useState } from 'react'
import { Check, Code2, Copy, X } from 'lucide-react'
import { StatusBadge } from '@/components/StatusBadge'
import { UpstreamTraceBar } from '@/components/UpstreamTraceBar'
import { LatencyWaterfall } from '@/components/LatencyWaterfall'
import { CapabilityMatrix } from '@/components/CapabilityMatrix'
import { formatMs, formatTimeShort, type ProbeResult } from '@/types/probe'

interface RawInspectorDrawerProps {
  /** 要检查的完整探测记录，为 null 时关闭抽屉 */
  result: ProbeResult | null
  onClose: () => void
}

type TabKey = 'overview' | 'headers' | 'body' | 'sse'

/** 探测详情与脱敏原始报文抽屉，方便排障查看完整 Headers、Body 与 SSE 分片时间线。 */
export function RawInspectorDrawer({ result, onClose }: RawInspectorDrawerProps) {
  const [tab, setTab] = useState<TabKey>('overview')
  const [copied, setCopied] = useState(false)

  if (!result) return null

  async function handleCopyRaw() {
    if (!result) return
    await navigator.clipboard.writeText(result.raw.response_body_preview || '')
    setCopied(true)
    setTimeout(() => setCopied(false), 1500)
  }

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-slate-900/40 backdrop-blur-[1px]">
      <div className="flex h-full w-full max-w-4xl flex-col bg-slate-50 shadow-2xl">
        {/* 顶部标题栏 */}
        <div className="flex items-center justify-between border-b border-slate-200 bg-white px-5 py-3.5">
          <div className="flex flex-wrap items-center gap-2.5">
            <Code2 className="h-5 w-5 text-indigo-600" />
            <div>
              <div className="flex items-center gap-2">
                <span className="font-mono text-sm font-semibold text-slate-900">{result.model}</span>
                <StatusBadge status={result.status} compact />
                {result.http_status && (
                  <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-xs text-slate-600">
                    HTTP {result.http_status}
                  </span>
                )}
              </div>
              <div className="mt-0.5 text-xs text-slate-500">
                {result.channel_name ? `${result.channel_name} · ` : ''}
                {result.base_url} · {formatTimeShort(result.created_at)}
              </div>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
            aria-label="关闭详情抽屉"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        {/* 内部标签切换 */}
        <div className="flex gap-1 border-b border-slate-200 bg-white px-5 pt-2">
          {(
            [
              ['overview', '链路与性能总览'],
              ['headers', '请求与完整响应头'],
              ['body', '完整原始报文与输出'],
              ['sse', `SSE 分片时间线 (${result.raw.sse_timeline.length})`],
            ] as const
          ).map(([key, label]) => (
            <button
              key={key}
              type="button"
              onClick={() => setTab(key)}
              className={`border-b-2 px-3 py-2 text-xs font-medium transition-colors ${
                tab === key
                  ? 'border-indigo-600 text-indigo-600'
                  : 'border-transparent text-slate-500 hover:text-slate-800'
              }`}
            >
              {label}
            </button>
          ))}
        </div>

        {/* 内容滚动区 */}
        <div className="flex-1 space-y-4 overflow-y-auto p-5">
          {tab === 'overview' && (
            <>
              <div className="rounded-lg border border-slate-200 bg-white px-4 py-3 text-xs text-slate-700">
                <span className="font-semibold text-slate-900">诊断结论：</span>
                {result.status_reason}
              </div>
              <UpstreamTraceBar result={result} />
              <LatencyWaterfall metrics={result.metrics} />
              <CapabilityMatrix capabilities={result.capabilities} />
            </>
          )}

          {tab === 'headers' && (
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
              <div className="rounded-xl border border-slate-200 bg-white p-4">
                <h4 className="mb-2 text-xs font-semibold text-slate-900">
                  Request ({result.raw.request_method})
                </h4>
                <div className="mb-2 break-all rounded bg-slate-50 px-2.5 py-1.5 font-mono text-[11px] text-slate-700">
                  {result.raw.request_url}
                </div>
                <div className="space-y-1 font-mono text-[11px]">
                  {Object.entries(result.raw.request_headers).map(([k, v]) => (
                    <div key={k} className="grid grid-cols-[140px_1fr] gap-2 border-b border-slate-100 py-1">
                      <span className="font-semibold text-slate-700">{k}</span>
                      <span className="break-all text-slate-600">{v}</span>
                    </div>
                  ))}
                </div>
              </div>

              <div className="rounded-xl border border-slate-200 bg-white p-4">
                <h4 className="mb-2 text-xs font-semibold text-slate-900">
                  Response Headers (HTTP {result.raw.response_status ?? '—'})
                </h4>
                <div className="space-y-1 font-mono text-[11px]">
                  {Object.entries(result.raw.response_headers).length === 0 ? (
                    <p className="text-slate-400">无响应头</p>
                  ) : (
                    Object.entries(result.raw.response_headers).map(([k, v]) => {
                      const isKey = k.toLowerCase() in result.fingerprint.key_headers
                      return (
                        <div
                          key={k}
                          className={`grid grid-cols-[160px_1fr] gap-2 border-b border-slate-100 py-1 ${
                            isKey ? 'rounded bg-indigo-50/70 px-1.5' : ''
                          }`}
                        >
                          <span className="font-semibold text-slate-800">{k}</span>
                          <span className="break-all text-slate-600">{v}</span>
                        </div>
                      )
                    })
                  )}
                </div>
              </div>
            </div>
          )}

          {tab === 'body' && (
            <div className="space-y-4">
              {result.raw.output_preview && (
                <div className="rounded-xl border border-slate-200 bg-white p-4">
                  <h4 className="mb-2 text-xs font-semibold text-slate-900">模型输出预览</h4>
                  <pre className="whitespace-pre-wrap rounded-lg bg-slate-900 p-3 font-mono text-xs text-slate-100">
                    {result.raw.output_preview}
                  </pre>
                </div>
              )}
              {result.raw.reasoning_preview && (
                <div className="rounded-xl border border-violet-200 bg-white p-4">
                  <h4 className="mb-2 text-xs font-semibold text-violet-900">Reasoning / Thinking 预览</h4>
                  <pre className="whitespace-pre-wrap rounded-lg bg-violet-950 p-3 font-mono text-xs text-violet-100">
                    {result.raw.reasoning_preview}
                  </pre>
                </div>
              )}
              <div className="rounded-xl border border-slate-200 bg-white p-4">
                <h4 className="mb-2 text-xs font-semibold text-slate-900">Request Body</h4>
                <pre className="max-h-56 overflow-auto whitespace-pre-wrap rounded-lg bg-slate-50 p-3 font-mono text-[11px] text-slate-700">
                  {result.raw.request_body_preview || '—'}
                </pre>
              </div>
              <div className="rounded-xl border border-slate-200 bg-white p-4">
                <div className="mb-2 flex items-center justify-between">
                  <h4 className="text-xs font-semibold text-slate-900">
                    完整原始响应报文（未截断原文，{result.raw.response_body_preview.length} 字符）
                  </h4>
                  <button
                    type="button"
                    onClick={() => void handleCopyRaw()}
                    className="inline-flex items-center gap-1 rounded border border-slate-200 px-2 py-0.5 text-[11px] text-slate-600 hover:bg-slate-50"
                  >
                    {copied ? <Check className="h-3 w-3 text-emerald-600" /> : <Copy className="h-3 w-3" />}
                    {copied ? '已复制' : '复制原文'}
                  </button>
                </div>
                <pre className="max-h-[420px] overflow-auto whitespace-pre-wrap break-all rounded-lg bg-slate-50 p-3 font-mono text-[11px] text-slate-700">
                  {result.raw.response_body_preview || '—'}
                </pre>
              </div>
            </div>
          )}

          {tab === 'sse' && (
            <div className="rounded-xl border border-slate-200 bg-white p-4">
              {result.raw.sse_timeline.length === 0 ? (
                <p className="text-xs text-slate-500">本次探测未采集到 SSE 分片（非流式请求或上游未返回 SSE）。</p>
              ) : (
                <table className="w-full text-left text-xs">
                  <thead>
                    <tr className="border-b border-slate-200 text-slate-500">
                      <th className="py-2 font-medium">#</th>
                      <th className="py-2 font-medium">到达时间</th>
                      <th className="py-2 font-medium">类型</th>
                      <th className="py-2 font-medium">增量字符</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 font-mono">
                    {result.raw.sse_timeline.map((ev) => (
                      <tr key={ev.index}>
                        <td className="py-1.5 text-slate-400">{ev.index}</td>
                        <td className="py-1.5 text-slate-800">{formatMs(ev.elapsed_ms)}</td>
                        <td className="py-1.5">
                          <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[11px] text-slate-700">
                            {ev.kind}
                          </span>
                        </td>
                        <td className="py-1.5 text-slate-800">{ev.delta_chars}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
