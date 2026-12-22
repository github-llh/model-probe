import { useMemo, useState } from 'react'
import { Download, Grid, Loader2, Play, Trophy } from 'lucide-react'
import { api } from '@/api/client'
import { StatusBadge } from '@/components/StatusBadge'
import {
  formatMs,
  type BatchMatrixResponse,
  type ChannelPublic,
  type ProbeResult,
} from '@/types/probe'

interface BatchMatrixPageProps {
  channels: ChannelPublic[]
  onInspect: (result: ProbeResult) => void
  onProbeCompleted: () => void
}

type StatusFilter = 'all' | 'healthy' | 'abnormal' | 'drift'
type SortKey = 'default' | 'ttft' | 'total' | 'tps'

/** 多渠道/多模型横向批量对比矩阵页面。 */
export function BatchMatrixPage({ channels, onInspect, onProbeCompleted }: BatchMatrixPageProps) {
  const [selectedChannelIds, setSelectedChannelIds] = useState<string[]>(() =>
    channels.slice(0, 4).map((c) => c.id),
  )
  const [customModelsText, setCustomModelsText] = useState('')
  const [concurrency, setConcurrency] = useState(4)
  const [stream, setStream] = useState(true)
  const [loading, setLoading] = useState(false)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)
  const [batchResult, setBatchResult] = useState<BatchMatrixResponse | null>(null)
  const [filter, setFilter] = useState<StatusFilter>('all')
  const [sortBy, setSortBy] = useState<SortKey>('default')

  function toggleChannel(id: string) {
    setSelectedChannelIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]))
  }

  async function handleRunBatch() {
    const pickedChannels = channels.filter((c) => selectedChannelIds.includes(c.id))
    if (pickedChannels.length === 0) {
      setErrorMsg('请至少勾选一个已保存的渠道（可先在「渠道管理」添加）')
      return
    }
    const extraModels = customModelsText
      .split(/[\n,]+/)
      .map((m) => m.trim())
      .filter(Boolean)

    const targets: { channel_id: string; channel_name: string; model: string }[] = []
    for (const ch of pickedChannels) {
      const modelsToTest =
        extraModels.length > 0
          ? extraModels
          : ch.models.length > 0
            ? ch.models.slice(0, 8)
            : ch.default_model
              ? [ch.default_model]
              : []
      for (const m of modelsToTest) {
        targets.push({ channel_id: ch.id, channel_name: ch.name, model: m })
      }
    }

    if (targets.length === 0) {
      setErrorMsg('所选渠道未配置模型，请在上方手动输入模型名（逗号或换行分隔）')
      return
    }

    setLoading(true)
    setErrorMsg(null)
    try {
      const res = await api.batchMatrix({
        targets: targets.slice(0, 60),
        concurrency,
        stream,
        save_history: true,
      })
      setBatchResult(res)
      onProbeCompleted()
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : '批量探测失败')
    } finally {
      setLoading(false)
    }
  }

  const displayedResults = useMemo(() => {
    if (!batchResult) return []
    let list = [...batchResult.results]
    if (filter === 'healthy') {
      list = list.filter((r) => r.status === 'healthy')
    } else if (filter === 'drift') {
      list = list.filter((r) => r.status === 'model_drift' || r.fingerprint.model_match === false)
    } else if (filter === 'abnormal') {
      list = list.filter((r) => r.status !== 'healthy')
    }

    if (sortBy === 'ttft') {
      list.sort((a, b) => (a.metrics.ttft_ms ?? 999999) - (b.metrics.ttft_ms ?? 999999))
    } else if (sortBy === 'total') {
      list.sort((a, b) => (a.metrics.total_ms || 999999) - (b.metrics.total_ms || 999999))
    } else if (sortBy === 'tps') {
      list.sort((a, b) => (b.metrics.tps ?? -1) - (a.metrics.tps ?? -1))
    }
    return list
  }, [batchResult, filter, sortBy])

  const batchBenchmarks = useMemo(() => {
    if (!batchResult || batchResult.results.length === 0) return null
    const okList = batchResult.results.filter(
      (r) => r.status === 'healthy' || r.status === 'degraded' || r.status === 'model_drift',
    )
    const fastestTtft = [...okList]
      .filter((r) => r.metrics.ttft_ms !== null && r.metrics.ttft_ms !== undefined)
      .sort((a, b) => (a.metrics.ttft_ms ?? 999999) - (b.metrics.ttft_ms ?? 999999))[0]
    const fastestTotal = [...okList]
      .filter((r) => r.metrics.total_ms > 0)
      .sort((a, b) => a.metrics.total_ms - b.metrics.total_ms)[0]
    const highestTps = [...okList]
      .filter((r) => (r.metrics.tps ?? 0) > 0)
      .sort((a, b) => (b.metrics.tps ?? 0) - (a.metrics.tps ?? 0))[0]
    const maxTtft = Math.max(1, ...batchResult.results.map((r) => r.metrics.ttft_ms ?? 0))
    const maxTotal = Math.max(1, ...batchResult.results.map((r) => r.metrics.total_ms || 0))
    return { fastestTtft, fastestTotal, highestTps, maxTtft, maxTotal }
  }, [batchResult])

  function handleExportJson() {
    if (!batchResult) return
    const blob = new Blob([JSON.stringify(batchResult, null, 2)], { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `model-probe-batch-${batchResult.run_id}.json`
    a.click()
    URL.revokeObjectURL(url)
  }

  return (
    <div className="space-y-5">
      <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
        <div className="mb-3 flex items-center gap-2">
          <Grid className="h-4 w-4 text-indigo-600" />
          <h2 className="text-sm font-semibold text-slate-900">多渠道 × 多模型横向批量对比</h2>
        </div>

        {channels.length === 0 ? (
          <p className="rounded-lg bg-slate-50 p-4 text-xs text-slate-500">
            暂无已保存渠道，请先前往「渠道配置管理」添加至少一个上游渠道。
          </p>
        ) : (
          <div className="space-y-4">
            <div>
              <div className="mb-1.5 text-xs font-medium text-slate-700">1. 选择参与对比的渠道</div>
              <div className="flex flex-wrap gap-2">
                {channels.map((ch) => {
                  const active = selectedChannelIds.includes(ch.id)
                  return (
                    <button
                      key={ch.id}
                      type="button"
                      onClick={() => toggleChannel(ch.id)}
                      className={`rounded-lg border px-3 py-1.5 text-xs transition-colors ${
                        active
                          ? 'border-indigo-300 bg-indigo-50 font-medium text-indigo-800'
                          : 'border-slate-200 bg-white text-slate-700 hover:bg-slate-50'
                      }`}
                    >
                      {active ? '✓ ' : ''}
                      {ch.name}
                      <span className="ml-1.5 font-mono text-[10px] opacity-70">{ch.protocol}</span>
                    </button>
                  )
                })}
              </div>
            </div>

            <div className="grid grid-cols-1 gap-4 md:grid-cols-12">
              <div className="md:col-span-7">
                <label className="mb-1 block text-xs font-medium text-slate-700">
                  2. 覆盖测试模型列表（可选，逗号或换行分隔；留空则自动测每个渠道自带的模型列表）
                </label>
                <textarea
                  rows={2}
                  value={customModelsText}
                  onChange={(e) => setCustomModelsText(e.target.value)}
                  placeholder="例如：gpt-4o-mini, claude-sonnet-4-5, gemini-2.5-flash"
                  className="w-full rounded-lg border border-slate-200 px-3 py-2 font-mono text-xs text-slate-900 focus:border-indigo-500 focus:outline-none"
                />
              </div>
              <div className="flex flex-wrap items-end gap-3 md:col-span-5">
                <div className="w-24">
                  <label className="mb-1 block text-xs font-medium text-slate-700">并发度</label>
                  <input
                    type="number"
                    min={1}
                    max={12}
                    value={concurrency}
                    onChange={(e) => setConcurrency(Number(e.target.value) || 4)}
                    className="w-full rounded-lg border border-slate-200 px-2.5 py-2 font-mono text-xs"
                  />
                </div>
                <label className="mb-2 flex cursor-pointer items-center gap-1.5 text-xs text-slate-700">
                  <input
                    type="checkbox"
                    checked={stream}
                    onChange={(e) => setStream(e.target.checked)}
                    className="h-3.5 w-3.5 rounded border-slate-300 text-indigo-600"
                  />
                  SSE 流式
                </label>
                <button
                  type="button"
                  onClick={handleRunBatch}
                  disabled={loading}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-60"
                >
                  {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <Play className="h-4 w-4" />}
                  {loading ? '批量并发探测中...' : '一键批量跑分'}
                </button>
              </div>
            </div>
          </div>
        )}

        {errorMsg && (
          <div className="mt-3 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800">
            {errorMsg}
          </div>
        )}
      </div>

      {/* 批量对比结果表格 */}
      {batchResult && (
        <div className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white px-4 py-3">
            <div className="flex flex-wrap items-center gap-4 text-xs">
              <span>
                总计 <strong className="font-mono text-slate-900">{batchResult.total}</strong>
              </span>
              <span className="text-emerald-700">
                健康 <strong className="font-mono">{batchResult.healthy}</strong>
              </span>
              <span className="text-amber-700">
                降级/漂移 <strong className="font-mono">{batchResult.degraded_or_drift}</strong>
              </span>
              <span className="text-rose-700">
                失败 <strong className="font-mono">{batchResult.failed}</strong>
              </span>
            </div>

            <div className="flex flex-wrap items-center gap-2 text-xs">
              <select
                value={filter}
                onChange={(e) => setFilter(e.target.value as StatusFilter)}
                className="rounded-lg border border-slate-200 px-2.5 py-1 text-xs"
              >
                <option value="all">全部状态</option>
                <option value="healthy">仅健康</option>
                <option value="abnormal">仅异常/降级</option>
                <option value="drift">仅模型漂移</option>
              </select>
              <select
                value={sortBy}
                onChange={(e) => setSortBy(e.target.value as SortKey)}
                className="rounded-lg border border-slate-200 px-2.5 py-1 text-xs"
              >
                <option value="default">默认排序</option>
                <option value="ttft">按 TTFT 从快到慢排名</option>
                <option value="total">按总耗时从快到慢排名</option>
                <option value="tps">按吞吐 TPS 从高到低排名</option>
              </select>
              <button
                type="button"
                onClick={handleExportJson}
                className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs text-slate-700 hover:bg-slate-100"
              >
                <Download className="h-3.5 w-3.5" />
                导出 JSON
              </button>
            </div>
          </div>

          {/* 速度榜首快捷摘要 */}
          {batchBenchmarks && (batchBenchmarks.fastestTtft || batchBenchmarks.highestTps) && (
            <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
              {batchBenchmarks.fastestTtft && (
                <div className="flex items-center justify-between rounded-xl border border-emerald-200 bg-emerald-50/50 px-3.5 py-2.5 text-xs">
                  <div>
                    <div className="flex items-center gap-1 text-[11px] font-semibold text-emerald-800">
                      <Trophy className="h-3.5 w-3.5 text-amber-500" />
                      最快首字 TTFT
                    </div>
                    <div className="mt-0.5 font-mono text-slate-800">
                      {batchBenchmarks.fastestTtft.channel_name ?? '目标'} / {batchBenchmarks.fastestTtft.model}
                    </div>
                  </div>
                  <span className="font-mono text-sm font-bold text-emerald-700">
                    {formatMs(batchBenchmarks.fastestTtft.metrics.ttft_ms)}
                  </span>
                </div>
              )}
              {batchBenchmarks.fastestTotal && (
                <div className="flex items-center justify-between rounded-xl border border-sky-200 bg-sky-50/50 px-3.5 py-2.5 text-xs">
                  <div>
                    <div className="text-[11px] font-semibold text-sky-800">最快总耗时</div>
                    <div className="mt-0.5 font-mono text-slate-800">
                      {batchBenchmarks.fastestTotal.channel_name ?? '目标'} / {batchBenchmarks.fastestTotal.model}
                    </div>
                  </div>
                  <span className="font-mono text-sm font-bold text-sky-700">
                    {formatMs(batchBenchmarks.fastestTotal.metrics.total_ms)}
                  </span>
                </div>
              )}
              {batchBenchmarks.highestTps && (
                <div className="flex items-center justify-between rounded-xl border border-indigo-200 bg-indigo-50/50 px-3.5 py-2.5 text-xs">
                  <div>
                    <div className="text-[11px] font-semibold text-indigo-800">最高流式吞吐 TPS</div>
                    <div className="mt-0.5 font-mono text-slate-800">
                      {batchBenchmarks.highestTps.channel_name ?? '目标'} / {batchBenchmarks.highestTps.model}
                    </div>
                  </div>
                  <span className="font-mono text-sm font-bold text-indigo-700">
                    {batchBenchmarks.highestTps.metrics.tps}/s
                  </span>
                </div>
              )}
            </div>
          )}

          <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white shadow-xs">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-200 bg-slate-50 text-slate-600">
                <tr>
                  <th className="w-12 px-3 py-2.5 font-medium">名次</th>
                  <th className="px-4 py-2.5 font-medium">渠道</th>
                  <th className="px-4 py-2.5 font-medium">请求模型 → 实际返回</th>
                  <th className="px-4 py-2.5 font-medium">状态</th>
                  <th className="px-4 py-2.5 font-medium">上游网关 &amp; IP</th>
                  <th className="w-32 px-4 py-2.5 font-medium">TTFT</th>
                  <th className="w-32 px-4 py-2.5 font-medium">总耗时</th>
                  <th className="px-4 py-2.5 font-medium">TPS</th>
                  <th className="px-4 py-2.5 font-medium">操作</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {displayedResults.map((r, idx) => {
                  const ttftPct =
                    r.metrics.ttft_ms && batchBenchmarks
                      ? Math.max(5, Math.round((r.metrics.ttft_ms / batchBenchmarks.maxTtft) * 100))
                      : 0
                  const totalPct =
                    r.metrics.total_ms && batchBenchmarks
                      ? Math.max(5, Math.round((r.metrics.total_ms / batchBenchmarks.maxTotal) * 100))
                      : 0
                  const rankCls =
                    idx === 0
                      ? 'bg-amber-100 text-amber-800'
                      : idx === 1
                        ? 'bg-slate-200 text-slate-700'
                        : idx === 2
                          ? 'bg-orange-100 text-orange-800'
                          : 'bg-slate-100 text-slate-500'
                  return (
                  <tr key={r.id} className="hover:bg-slate-50">
                    <td className="px-3 py-2.5">
                      <span className={`inline-flex rounded-full px-1.5 py-0.5 font-mono text-[10px] font-bold ${rankCls}`}>
                        #{idx + 1}
                      </span>
                    </td>
                    <td className="px-4 py-2.5">
                      <div className="font-medium text-slate-900">{r.channel_name ?? '临时目标'}</div>
                      <div className="font-mono text-[11px] text-slate-400">{r.protocol}</div>
                    </td>
                    <td className="px-4 py-2.5 font-mono">
                      <div className="text-slate-900">{r.model}</div>
                      <div
                        className={`text-[11px] ${
                          r.fingerprint.model_match === false ? 'font-semibold text-purple-700' : 'text-slate-500'
                        }`}
                      >
                        → {r.fingerprint.response_model ?? '未返回'}
                      </div>
                    </td>
                    <td className="px-4 py-2.5">
                      <StatusBadge status={r.status} compact />
                      {r.metrics.suspected_fake_stream && (
                        <div className="mt-1 text-[10px] font-medium text-amber-700">疑似假流式</div>
                      )}
                    </td>
                    <td className="px-4 py-2.5">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span
                          className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-semibold text-white"
                          style={{ backgroundColor: r.fingerprint.inferred_provider_color || '#64748b' }}
                        >
                          {r.fingerprint.inferred_provider_name || '未判定'}
                        </span>
                        <span className="text-slate-700">{r.fingerprint.gateway_label}</span>
                      </div>
                      <div className="mt-0.5 font-mono text-[11px] text-slate-400">
                        {r.fingerprint.response_id_shape ? `ID ${r.fingerprint.response_id_shape} · ` : ''}
                        {r.network.proxy_used ? r.network.proxy_display : r.network.resolved_ip ?? '—'}
                      </div>
                    </td>
                    <td className="px-4 py-2.5 font-mono text-slate-800">
                      <div>{formatMs(r.metrics.ttft_ms)}</div>
                      {ttftPct > 0 && (
                        <div className="mt-1 h-1.5 w-20 overflow-hidden rounded-full bg-slate-100">
                          <div className="h-full rounded-full bg-indigo-500" style={{ width: `${ttftPct}%` }} />
                        </div>
                      )}
                    </td>
                    <td className="px-4 py-2.5 font-mono text-slate-800">
                      <div>{formatMs(r.metrics.total_ms)}</div>
                      {totalPct > 0 && (
                        <div className="mt-1 h-1.5 w-20 overflow-hidden rounded-full bg-slate-100">
                          <div className="h-full rounded-full bg-sky-500" style={{ width: `${totalPct}%` }} />
                        </div>
                      )}
                    </td>
                    <td className="px-4 py-2.5 font-mono text-slate-700">
                      {r.metrics.tps ? `${r.metrics.tps}/s` : '—'}
                    </td>
                    <td className="px-4 py-2.5">
                      <button
                        type="button"
                        onClick={() => onInspect(r)}
                        className="font-medium text-indigo-600 hover:underline"
                      >
                        链路详情
                      </button>
                    </td>
                  </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  )
}
