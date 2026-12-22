import { useCallback, useEffect, useState } from 'react'
import {
  Activity,
  AlertCircle,
  Code2,
  Eye,
  GitCompare,
  History,
  Layers,
  Loader2,
  Play,
  RefreshCw,
  Trash2,
} from 'lucide-react'
import { api } from '@/api/client'
import { CapabilityMatrix } from '@/components/CapabilityMatrix'
import { LatencyWaterfall } from '@/components/LatencyWaterfall'
import { PromptAuditPanel } from '@/components/PromptAuditPanel'
import { StatusBadge } from '@/components/StatusBadge'
import { UpstreamTraceBar } from '@/components/UpstreamTraceBar'
import {
  EXTRA_CAPABILITY_OPTIONS,
  formatMs,
  formatTimeShort,
  PROTOCOL_OPTIONS,
  type CapabilityName,
  type ChannelPublic,
  type ConcurrencyProbeResponse,
  type ProbeResult,
  type PromptAuditHistorySummary,
  type PromptAuditReport,
  type ProtocolType,
  type ProxyCompareResponse,
} from '@/types/probe'

interface QuickProbePageProps {
  /** 已保存的渠道列表，用于一键填充目标 */
  channels: ChannelPublic[]
  /** 打开原始报文与完整详情抽屉 */
  onInspect: (result: ProbeResult) => void
  /** 探测完成后刷新外部大盘/告警计数 */
  onProbeCompleted: () => void
}

type ProbeMode = 'single' | 'proxy_compare' | 'concurrency' | 'prompt_audit'

/** 单点深检工作台：支持 SSE 实时链路探测、直连 vs 代理对比与并发压测。 */
export function QuickProbePage({ channels, onInspect, onProbeCompleted }: QuickProbePageProps) {
  const [mode, setMode] = useState<ProbeMode>('single')
  const [selectedChannelId, setSelectedChannelId] = useState<string>('')
  const [protocol, setProtocol] = useState<ProtocolType>('openai_chat')
  const [baseUrl, setBaseUrl] = useState('https://api.openai.com/v1')
  const [apiKey, setApiKey] = useState('')
  const [model, setModel] = useState('gpt-4o-mini')
  const [availableModels, setAvailableModels] = useState<string[]>([])
  const [proxyUrl, setProxyUrl] = useState('')
  const [stream, setStream] = useState(true)
  const [deepPenetrate, setDeepPenetrate] = useState(true)
  const [timeoutSec, setTimeoutSec] = useState(25)
  const [concurrency, setConcurrency] = useState(4)
  const [selectedCaps, setSelectedCaps] = useState<CapabilityName[]>([])

  const [loading, setLoading] = useState(false)
  const [fetchingModels, setFetchingModels] = useState(false)
  const [stageLogs, setStageLogs] = useState<string[]>([])
  const [errorMsg, setErrorMsg] = useState<string | null>(null)

  const [singleResult, setSingleResult] = useState<ProbeResult | null>(null)
  const [compareResult, setCompareResult] = useState<ProxyCompareResponse | null>(null)
  const [burstResult, setBurstResult] = useState<ConcurrencyProbeResponse | null>(null)
  const [promptAuditResult, setPromptAuditResult] = useState<PromptAuditReport | null>(null)
  const [auditHistory, setAuditHistory] = useState<PromptAuditHistorySummary[]>([])

  const loadAuditHistory = useCallback(async () => {
    try {
      const list = await api.listPromptAuditHistory(20)
      setAuditHistory(list)
    } catch {
      // 忽略瞬时错误
    }
  }, [])

  useEffect(() => {
    if (mode === 'prompt_audit') {
      void loadAuditHistory()
    }
  }, [mode, loadAuditHistory])

  function handleSelectChannel(cid: string) {
    setSelectedChannelId(cid)
    if (!cid) return
    const ch = channels.find((c) => c.id === cid)
    if (!ch) return
    setProtocol(ch.protocol)
    setBaseUrl(ch.base_url)
    setApiKey('')
    if (ch.default_model) setModel(ch.default_model)
    setAvailableModels(ch.models)
    if (ch.proxy_url_masked && !proxyUrl) {
      setProxyUrl('')
    }
  }

  function toggleCap(cap: CapabilityName) {
    setSelectedCaps((prev) => (prev.includes(cap) ? prev.filter((c) => c !== cap) : [...prev, cap]))
  }

  async function handleFetchModels() {
    setFetchingModels(true)
    setErrorMsg(null)
    try {
      const resp = await api.fetchAdhocModels({
        channel_id: selectedChannelId || null,
        protocol,
        base_url: baseUrl.trim() || undefined,
        api_key: apiKey.trim() || undefined,
        proxy_url: proxyUrl.trim() || undefined,
      })
      if (!resp.ok) {
        setErrorMsg(`拉取模型列表失败：${resp.error ?? `HTTP ${resp.http_status}`}`)
      } else {
        setAvailableModels(resp.models)
        if (resp.models.length > 0 && !model.trim()) {
          setModel(resp.models[0])
        }
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : '拉取模型失败')
    } finally {
      setFetchingModels(false)
    }
  }

  async function handleRun() {
    if (!model.trim()) {
      setErrorMsg('请输入或选择要检测的模型名')
      return
    }
    if (!selectedChannelId && !baseUrl.trim()) {
      setErrorMsg('请输入上游 Base URL 或选择已保存渠道')
      return
    }
    if (mode === 'proxy_compare' && !proxyUrl.trim()) {
      setErrorMsg('直连 vs 代理对比模式必须填写自定义代理地址（如 http://127.0.0.1:7890 或 socks5://127.0.0.1:1080）')
      return
    }

    setLoading(true)
    setErrorMsg(null)
    setStageLogs([])

    try {
      if (mode === 'single') {
        setCompareResult(null)
        setBurstResult(null)
        setPromptAuditResult(null)
        const res = await api.quickProbeStream(
          {
            channel_id: selectedChannelId || null,
            protocol,
            base_url: baseUrl.trim() || undefined,
            api_key: apiKey.trim() || undefined,
            model: model.trim(),
            proxy_url: proxyUrl.trim() || undefined,
            timeout_sec: timeoutSec,
            stream,
            deep_penetrate: deepPenetrate,
            capabilities: selectedCaps,
            save_history: true,
          },
          (stage, data) => {
            const msg =
              typeof data.message === 'string'
                ? data.message
                : stage === 'first_token'
                  ? `收到首个 Token（${data.kind}）：${formatMs(Number(data.ttft_ms))}`
                  : `阶段：${stage}`
            setStageLogs((prev) => [...prev, msg])
          },
        )
        setSingleResult(res)
        onProbeCompleted()
      } else if (mode === 'proxy_compare') {
        setSingleResult(null)
        setBurstResult(null)
        setPromptAuditResult(null)
        const res = await api.compareProxy({
          channel_id: selectedChannelId || null,
          protocol,
          base_url: baseUrl.trim() || undefined,
          api_key: apiKey.trim() || undefined,
          model: model.trim(),
          proxy_url: proxyUrl.trim(),
          timeout_sec: timeoutSec,
          stream,
          capabilities: selectedCaps,
        })
        setCompareResult(res)
        onProbeCompleted()
      } else if (mode === 'prompt_audit') {
        setSingleResult(null)
        setCompareResult(null)
        setBurstResult(null)
        const res = await api.auditHiddenPrompt({
          channel_id: selectedChannelId || null,
          protocol,
          base_url: baseUrl.trim() || undefined,
          api_key: apiKey.trim() || undefined,
          model: model.trim(),
          proxy_url: proxyUrl.trim() || undefined,
          timeout_sec: Math.max(timeoutSec, 45),
        })
        setPromptAuditResult(res)
        void loadAuditHistory()
      } else {
        setSingleResult(null)
        setCompareResult(null)
        setPromptAuditResult(null)
        const res = await api.concurrencyProbe({
          channel_id: selectedChannelId || null,
          protocol,
          base_url: baseUrl.trim() || undefined,
          api_key: apiKey.trim() || undefined,
          model: model.trim(),
          proxy_url: proxyUrl.trim() || undefined,
          concurrency,
          timeout_sec: timeoutSec,
          stream,
        })
        setBurstResult(res)
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : '探测执行失败')
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="space-y-5">
      {/* 配置表单卡片 */}
      <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
        {/* 模式切换 */}
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-3.5">
          <div className="flex flex-wrap gap-1.5">
            {(
              [
                ['single', '单点深检（实时追踪）', Activity],
                ['prompt_audit', '15 路底裤透视 & Diff', Eye],
                ['proxy_compare', '直连 vs 代理双路对比', GitCompare],
                ['concurrency', '并发压测 / 轮询漂移检测', Layers],
              ] as const
            ).map(([key, label, Icon]) => (
              <button
                key={key}
                type="button"
                onClick={() => setMode(key)}
                className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition-colors ${
                  mode === key
                    ? 'bg-indigo-600 text-white shadow-xs'
                    : 'bg-slate-100 text-slate-700 hover:bg-slate-200'
                }`}
              >
                <Icon className="h-3.5 w-3.5" />
                {label}
              </button>
            ))}
          </div>

          <div className="flex items-center gap-2 text-xs">
            <label className="text-slate-500">快速载入渠道：</label>
            <select
              value={selectedChannelId}
              onChange={(e) => handleSelectChannel(e.target.value)}
              className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-800 focus:border-indigo-500 focus:outline-none"
            >
              <option value="">临时手填目标</option>
              {channels.map((ch) => (
                <option key={ch.id} value={ch.id}>
                  {ch.name} ({ch.protocol})
                </option>
              ))}
            </select>
          </div>
        </div>

        {/* 核心参数输入 */}
        <div className="grid grid-cols-1 gap-3.5 md:grid-cols-12">
          <div className="md:col-span-3">
            <label className="mb-1 block text-xs font-medium text-slate-700">接口协议</label>
            <select
              value={protocol}
              onChange={(e) => setProtocol(e.target.value as ProtocolType)}
              className="w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs text-slate-900 focus:border-indigo-500 focus:outline-none"
            >
              {PROTOCOL_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </div>

          <div className="md:col-span-5">
            <label className="mb-1 block text-xs font-medium text-slate-700">上游 Base URL</label>
            <input
              type="text"
              value={baseUrl}
              onChange={(e) => setBaseUrl(e.target.value)}
              placeholder="https://api.openai.com/v1 或自建中转地址"
              className="w-full rounded-lg border border-slate-200 px-3 py-2 font-mono text-xs text-slate-900 focus:border-indigo-500 focus:outline-none"
            />
          </div>

          <div className="md:col-span-4">
            <label className="mb-1 block text-xs font-medium text-slate-700">
              API Key{' '}
              {selectedChannelId && <span className="font-normal text-slate-400">（留空则复用已存密钥）</span>}
            </label>
            <input
              type="password"
              value={apiKey}
              onChange={(e) => setApiKey(e.target.value)}
              placeholder={selectedChannelId ? '已绑定渠道密钥（如需临时覆盖可填写）' : 'sk-...'}
              className="w-full rounded-lg border border-slate-200 px-3 py-2 font-mono text-xs text-slate-900 focus:border-indigo-500 focus:outline-none"
            />
          </div>

          <div className="md:col-span-4">
            <label className="mb-1 block text-xs font-medium text-slate-700">目标模型 Model</label>
            <div className="flex gap-1.5">
              <input
                type="text"
                list="available-models-list"
                value={model}
                onChange={(e) => setModel(e.target.value)}
                placeholder="gpt-4o / claude-sonnet-4-5 / gemini-2.5-flash"
                className="w-full rounded-lg border border-slate-200 px-3 py-2 font-mono text-xs text-slate-900 focus:border-indigo-500 focus:outline-none"
              />
              <datalist id="available-models-list">
                {availableModels.map((m) => (
                  <option key={m} value={m} />
                ))}
              </datalist>
              <button
                type="button"
                onClick={handleFetchModels}
                disabled={fetchingModels}
                title="拉取上游 /models 列表"
                className="inline-flex shrink-0 items-center gap-1 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-2 text-xs text-slate-700 hover:bg-slate-100 disabled:opacity-50"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${fetchingModels ? 'animate-spin' : ''}`} />
                拉取
              </button>
            </div>
          </div>

          <div className="md:col-span-4">
            <label className="mb-1 block text-xs font-medium text-slate-700">
              自定义代理（HTTP / SOCKS5）
              {mode === 'proxy_compare' && <span className="ml-1 text-rose-600">*</span>}
            </label>
            <input
              type="text"
              value={proxyUrl}
              onChange={(e) => setProxyUrl(e.target.value)}
              placeholder="可选，如 http://127.0.0.1:7890 或 socks5://127.0.0.1:1080"
              className="w-full rounded-lg border border-slate-200 px-3 py-2 font-mono text-xs text-slate-900 focus:border-indigo-500 focus:outline-none"
            />
          </div>

          <div className="flex items-end gap-3 md:col-span-4">
            <div className="w-24">
              <label className="mb-1 block text-xs font-medium text-slate-700">超时(秒)</label>
              <input
                type="number"
                min={3}
                max={120}
                value={timeoutSec}
                onChange={(e) => setTimeoutSec(Number(e.target.value) || 25)}
                className="w-full rounded-lg border border-slate-200 px-2.5 py-2 font-mono text-xs text-slate-900"
              />
            </div>

            {mode === 'concurrency' && (
              <div className="w-24">
                <label className="mb-1 block text-xs font-medium text-slate-700">并发路数</label>
                <input
                  type="number"
                  min={2}
                  max={12}
                  value={concurrency}
                  onChange={(e) => setConcurrency(Number(e.target.value) || 4)}
                  className="w-full rounded-lg border border-slate-200 px-2.5 py-2 font-mono text-xs text-slate-900"
                />
              </div>
            )}

            <label className="mb-2 flex cursor-pointer items-center gap-1.5 text-xs text-slate-700">
              <input
                type="checkbox"
                checked={stream}
                onChange={(e) => setStream(e.target.checked)}
                className="h-3.5 w-3.5 rounded border-slate-300 text-indigo-600"
              />
              SSE 流式
            </label>

            {mode === 'single' && (
              <label
                className="mb-2 flex cursor-pointer items-center gap-1.5 text-xs font-medium text-indigo-700"
                title="当顶层响应 ID 被网关改写遮蔽时，自动并发执行非流式对比、0 Token 错误体探针与同源跨协议签名穿透"
              >
                <input
                  type="checkbox"
                  checked={deepPenetrate}
                  onChange={(e) => setDeepPenetrate(e.target.checked)}
                  className="h-3.5 w-3.5 rounded border-slate-300 text-indigo-600"
                />
                自动深度穿透上游
              </label>
            )}
          </div>
        </div>

        {/* 扩展能力探针勾选（单点 & 双路模式） */}
        {(mode === 'single' || mode === 'proxy_compare') && (
          <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-slate-100 pt-3.5">
            <span className="text-xs font-medium text-slate-600">附加能力探针（按需勾选）：</span>
            {EXTRA_CAPABILITY_OPTIONS.map((cap) => {
              const checked = selectedCaps.includes(cap.value)
              return (
                <button
                  key={cap.value}
                  type="button"
                  onClick={() => toggleCap(cap.value)}
                  title={cap.desc}
                  className={`rounded-full px-2.5 py-1 text-xs transition-colors ${
                    checked
                      ? 'bg-indigo-50 text-indigo-700 ring-1 ring-indigo-300 font-medium'
                      : 'bg-slate-100 text-slate-600 hover:bg-slate-200'
                  }`}
                >
                  {checked ? '✓ ' : '+ '}
                  {cap.label}
                </button>
              )
            })}
          </div>
        )}

        {/* 提交栏与错误提示 */}
        <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
          <div className="text-xs text-slate-500">
            {availableModels.length > 0 && `已缓存 ${availableModels.length} 个上游模型可供选择`}
          </div>
          <button
            type="button"
            onClick={handleRun}
            disabled={loading}
            className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-5 py-2 text-xs font-semibold text-white shadow-xs hover:bg-indigo-700 disabled:cursor-not-allowed disabled:opacity-60"
          >
            {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <Play className="h-4 w-4" />}
            {loading
              ? '正在深度探测...'
              : mode === 'single'
                ? '开始单点深检'
                : mode === 'prompt_audit'
                  ? '开始 15 路底裤透视 & 可视化 Diff'
                  : mode === 'proxy_compare'
                    ? '执行直连 vs 代理对比'
                    : `发起 ${concurrency} 路并发压测`}
          </button>
        </div>

        {errorMsg && (
          <div className="mt-3 flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800">
            <AlertCircle className="h-4 w-4 shrink-0 text-rose-600" />
            <span>{errorMsg}</span>
          </div>
        )}

        {/* SSE 实时探测步骤日志 */}
        {loading && stageLogs.length > 0 && (
          <div className="mt-3 rounded-lg border border-indigo-100 bg-indigo-50/50 p-3 font-mono text-xs text-indigo-900">
            {stageLogs.map((log, i) => (
              <div key={`${log}-${i}`} className="flex items-center gap-2 py-0.5">
                <span className="h-1.5 w-1.5 rounded-full bg-indigo-500" />
                <span>{log}</span>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* 结果区 1：15 路底裤透视结果 + 持久化历史 */}
      {promptAuditResult && <PromptAuditPanel report={promptAuditResult} />}

      {mode === 'prompt_audit' && auditHistory.length > 0 && (
        <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xs">
          <div className="flex items-center justify-between border-b border-slate-200 px-4 py-3">
            <div className="flex items-center gap-2">
              <History className="h-4 w-4 text-indigo-600" />
              <h3 className="text-xs font-semibold text-slate-900">
                15 路底裤透视历史报告 ({auditHistory.length})
              </h3>
            </div>
            <span className="text-[11px] text-slate-400">每次透视报告已自动保存至本地 SQLite，随时回看完整 Diff</span>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-200 bg-slate-50 text-slate-600">
                <tr>
                  <th className="px-4 py-2 font-medium">时间</th>
                  <th className="px-4 py-2 font-medium">模型 / 协议</th>
                  <th className="px-4 py-2 font-medium">上游性质 / 结论</th>
                  <th className="px-4 py-2 font-medium">透明度评分</th>
                  <th className="px-4 py-2 font-medium">前置开销 / 计费倍率</th>
                  <th className="px-4 py-2 font-medium">操作</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {auditHistory.map((item) => (
                  <tr key={item.id} className="hover:bg-slate-50">
                    <td className="px-4 py-2 font-mono text-[11px] text-slate-500">
                      {formatTimeShort(item.created_at)}
                    </td>
                    <td className="px-4 py-2">
                      <div className="font-mono font-semibold text-slate-900">{item.model}</div>
                      <div className="max-w-[200px] truncate font-mono text-[10px] text-slate-400">
                        {item.protocol} · {item.base_url}
                      </div>
                    </td>
                    <td className="px-4 py-2">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span
                          className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                            item.normalcy_level === 'normal'
                              ? 'bg-emerald-50 text-emerald-700'
                              : item.normalcy_level === 'suspicious'
                                ? 'bg-rose-50 text-rose-700'
                                : 'bg-amber-50 text-amber-800'
                          }`}
                        >
                          {item.verdict_label}
                        </span>
                        {item.identity_mismatch && (
                          <span className="rounded bg-rose-100 px-1.5 py-0.5 text-[10px] font-semibold text-rose-700">
                            身份不符
                          </span>
                        )}
                      </div>
                      <div className="mt-0.5 text-[11px] text-slate-500">{item.upstream_nature}</div>
                    </td>
                    <td className="px-4 py-2 font-mono font-bold text-slate-800">
                      {item.transparency_score} / 100
                    </td>
                    <td className="px-4 py-2 font-mono text-slate-700">
                      {item.estimated_fixed_overhead_tokens !== null &&
                      item.estimated_fixed_overhead_tokens !== undefined
                        ? `+${item.estimated_fixed_overhead_tokens} tok`
                        : '—'}{' '}
                      / {item.estimated_billing_multiplier ? `${item.estimated_billing_multiplier}x` : '—'}
                    </td>
                    <td className="px-4 py-2">
                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          onClick={async () => {
                            const rep = await api.getPromptAuditDetail(item.id)
                            setPromptAuditResult(rep)
                          }}
                          className="font-medium text-indigo-600 hover:underline"
                        >
                          打开报告
                        </button>
                        <button
                          type="button"
                          onClick={async () => {
                            await api.deletePromptAudit(item.id)
                            if (promptAuditResult?.id === item.id) setPromptAuditResult(null)
                            void loadAuditHistory()
                          }}
                          className="rounded p-1 text-slate-400 hover:bg-rose-50 hover:text-rose-600"
                          title="删除取证报告"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {singleResult && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white px-5 py-3.5 shadow-xs">
            <div className="flex flex-wrap items-center gap-3">
              <StatusBadge status={singleResult.status} />
              <span className="font-mono text-sm font-semibold text-slate-900">{singleResult.model}</span>
              {singleResult.http_status && (
                <span className="rounded bg-slate-100 px-2 py-0.5 font-mono text-xs text-slate-600">
                  HTTP {singleResult.http_status}
                </span>
              )}
              <span className="text-xs text-slate-600">{singleResult.status_reason}</span>
            </div>
            <button
              type="button"
              onClick={() => onInspect(singleResult)}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-slate-50 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-100"
            >
              <Code2 className="h-3.5 w-3.5" />
              查看 Raw 报文 / SSE 时间线
            </button>
          </div>

          <UpstreamTraceBar result={singleResult} />
          <LatencyWaterfall metrics={singleResult.metrics} />
          <CapabilityMatrix capabilities={singleResult.capabilities} />
        </div>
      )}

      {/* 结果区 2：直连 vs 代理对比结果 */}
      {compareResult && (
        <div className="space-y-4">
          <div className="rounded-xl border border-indigo-200 bg-indigo-50/50 p-4">
            <h3 className="mb-2 text-sm font-semibold text-indigo-950">直连 vs 代理差异结论</h3>
            <ul className="list-disc space-y-1 pl-5 text-xs text-indigo-900">
              {compareResult.diff_summary.map((line) => (
                <li key={line}>{line}</li>
              ))}
            </ul>
          </div>

          <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
            {(
              [
                ['直连路线 (Direct)', compareResult.direct],
                ['代理出口 (Proxied)', compareResult.proxied],
              ] as const
            ).map(([title, item]) => (
              <div key={title} className="space-y-3 rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
                <div className="flex items-center justify-between gap-2 border-b border-slate-100 pb-2.5">
                  <div className="flex items-center gap-2">
                    <span className="text-sm font-semibold text-slate-900">{title}</span>
                    <StatusBadge status={item.status} compact />
                  </div>
                  <button
                    type="button"
                    onClick={() => onInspect(item)}
                    className="inline-flex items-center gap-1 rounded border border-slate-200 px-2 py-1 text-xs text-slate-600 hover:bg-slate-50"
                  >
                    <Code2 className="h-3 w-3" />
                    报文
                  </button>
                </div>
                <p className="text-xs text-slate-600">{item.status_reason}</p>
                <div className="grid grid-cols-2 gap-2 rounded-lg bg-slate-50 p-3 text-xs">
                  <div>
                    <div className="text-slate-400">识别网关</div>
                    <div className="mt-0.5 font-medium text-slate-900">{item.fingerprint.gateway_label}</div>
                  </div>
                  <div>
                    <div className="text-slate-400">目标 IP / 出口</div>
                    <div className="mt-0.5 font-mono text-slate-900">
                      {item.network.proxy_used ? item.network.proxy_display : item.network.resolved_ip ?? '—'}
                    </div>
                  </div>
                  <div>
                    <div className="text-slate-400">返回模型</div>
                    <div className="mt-0.5 font-mono text-slate-900">{item.fingerprint.response_model ?? '—'}</div>
                  </div>
                  <div>
                    <div className="text-slate-400">TTFT / 总耗时</div>
                    <div className="mt-0.5 font-mono text-slate-900">
                      {formatMs(item.metrics.ttft_ms)} / {formatMs(item.metrics.total_ms)}
                    </div>
                  </div>
                </div>
                <LatencyWaterfall metrics={item.metrics} />
              </div>
            ))}
          </div>
        </div>
      )}

      {/* 结果区 3：并发压测与多上游混池分析 */}
      {burstResult && (
        <div className="space-y-4">
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
            <div className="rounded-xl border border-slate-200 bg-white p-3.5">
              <div className="text-xs text-slate-500">并发成功率</div>
              <div className="mt-1 font-mono text-lg font-bold text-slate-900">
                {Math.round(burstResult.success_rate * 100)}%
              </div>
              <div className="text-[11px] text-slate-500">
                {burstResult.succeeded}/{burstResult.total_requests} 成功
              </div>
            </div>
            <div className="rounded-xl border border-slate-200 bg-white p-3.5">
              <div className="text-xs text-slate-500">触发 429 限流</div>
              <div
                className={`mt-1 font-mono text-lg font-bold ${
                  burstResult.rate_limited > 0 ? 'text-amber-600' : 'text-slate-900'
                }`}
              >
                {burstResult.rate_limited}
              </div>
              <div className="text-[11px] text-slate-500">失败总计 {burstResult.failed}</div>
            </div>
            <div className="rounded-xl border border-slate-200 bg-white p-3.5">
              <div className="text-xs text-slate-500">P50 / P95 TTFT</div>
              <div className="mt-1 font-mono text-sm font-bold text-slate-900">
                {formatMs(burstResult.p50_ttft_ms)} / {formatMs(burstResult.p95_ttft_ms)}
              </div>
            </div>
            <div className="rounded-xl border border-slate-200 bg-white p-3.5">
              <div className="text-xs text-slate-500">P50 / P95 总耗时</div>
              <div className="mt-1 font-mono text-sm font-bold text-slate-900">
                {formatMs(burstResult.p50_total_ms)} / {formatMs(burstResult.p95_total_ms)}
              </div>
            </div>
            <div className="rounded-xl border border-slate-200 bg-white p-3.5">
              <div className="text-xs text-slate-500">命中不同模型数</div>
              <div
                className={`mt-1 font-mono text-lg font-bold ${
                  burstResult.unique_response_models.length > 1 ? 'text-purple-600' : 'text-slate-900'
                }`}
              >
                {burstResult.unique_response_models.length}
              </div>
              <div className="truncate font-mono text-[11px] text-slate-500" title={burstResult.unique_response_models.join(', ')}>
                {burstResult.unique_response_models.join(', ') || '—'}
              </div>
            </div>
            <div className="rounded-xl border border-slate-200 bg-white p-3.5">
              <div className="text-xs text-slate-500">命中上游网关/IP</div>
              <div className="mt-1 font-mono text-sm font-bold text-slate-900">
                {burstResult.unique_gateways.length} 网关 / {burstResult.unique_ips.length} IP
              </div>
              <div className="truncate text-[11px] text-slate-500" title={burstResult.unique_gateways.join(', ')}>
                {burstResult.unique_gateways.join(', ') || '—'}
              </div>
            </div>
          </div>

          <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xs">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-200 bg-slate-50 text-slate-600">
                <tr>
                  <th className="px-4 py-2.5 font-medium">路号</th>
                  <th className="px-4 py-2.5 font-medium">状态</th>
                  <th className="px-4 py-2.5 font-medium">HTTP</th>
                  <th className="px-4 py-2.5 font-medium">目标 IP</th>
                  <th className="px-4 py-2.5 font-medium">网关指纹</th>
                  <th className="px-4 py-2.5 font-medium">实际返回模型</th>
                  <th className="px-4 py-2.5 font-medium">TTFT</th>
                  <th className="px-4 py-2.5 font-medium">总耗时</th>
                  <th className="px-4 py-2.5 font-medium">操作</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {burstResult.results.map((r) => (
                  <tr key={r.id} className="hover:bg-slate-50">
                    <td className="px-4 py-2.5 font-mono text-slate-600">{r.route_label}</td>
                    <td className="px-4 py-2.5">
                      <StatusBadge status={r.status} compact />
                    </td>
                    <td className="px-4 py-2.5 font-mono text-slate-700">{r.http_status ?? '—'}</td>
                    <td className="px-4 py-2.5 font-mono text-slate-700">{r.network.resolved_ip ?? '—'}</td>
                    <td className="px-4 py-2.5 text-slate-700">{r.fingerprint.gateway_label}</td>
                    <td className="px-4 py-2.5 font-mono text-slate-800">{r.fingerprint.response_model ?? '—'}</td>
                    <td className="px-4 py-2.5 font-mono text-slate-700">{formatMs(r.metrics.ttft_ms)}</td>
                    <td className="px-4 py-2.5 font-mono text-slate-700">{formatMs(r.metrics.total_ms)}</td>
                    <td className="px-4 py-2.5">
                      <button
                        type="button"
                        onClick={() => onInspect(r)}
                        className="text-indigo-600 hover:underline"
                      >
                        详情
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  )
}
