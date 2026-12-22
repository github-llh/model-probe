import { useCallback, useEffect, useState } from 'react'
import {
  AlertTriangle,
  Brain,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  GitCompare,
  Loader2,
  Play,
  XCircle,
} from 'lucide-react'
import { api } from '@/api/client'
import {
  BENCHMARK_CATEGORY_OPTIONS,
  formatMs,
  formatTimeShort,
  PROTOCOL_OPTIONS,
  type BenchmarkCaseResult,
  type BenchmarkHistorySummary,
  type BenchmarkRunResult,
  type ChannelPublic,
  type ProtocolType,
} from '@/types/probe'

interface IntelligenceBenchmarkPageProps {
  channels: ChannelPublic[]
}

const GRADE_STYLE: Record<string, string> = {
  S: 'bg-emerald-600 text-white',
  A: 'bg-sky-600 text-white',
  B: 'bg-indigo-600 text-white',
  C: 'bg-amber-500 text-white',
  D: 'bg-rose-600 text-white',
}

/** 模型智力检测、防降智与长上下文大海捞针自动评测工作台。 */
export function IntelligenceBenchmarkPage({ channels }: IntelligenceBenchmarkPageProps) {
  const [selectedChannelId, setSelectedChannelId] = useState('')
  const [protocol, setProtocol] = useState<ProtocolType>('openai_chat')
  const [baseUrl, setBaseUrl] = useState('https://api.openai.com/v1')
  const [apiKey, setApiKey] = useState('')
  const [model, setModel] = useState('gpt-4o-mini')
  const [proxyUrl, setProxyUrl] = useState('')
  const [selectedCategories, setSelectedCategories] = useState<string[]>(
    BENCHMARK_CATEGORY_OPTIONS.map((c) => c.id),
  )
  const [needleChars, setNeedleChars] = useState(8000)

  const [running, setRunning] = useState(false)
  const [currentCaseNote, setCurrentCaseNote] = useState<string>('')
  const [liveCases, setLiveCases] = useState<BenchmarkCaseResult[]>([])
  const [result, setResult] = useState<BenchmarkRunResult | null>(null)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)
  const [expandedCases, setExpandedCases] = useState<Record<string, boolean>>({})

  // 历史记录与双渠道 PK
  const [history, setHistory] = useState<BenchmarkHistorySummary[]>([])
  const [compareIds, setCompareIds] = useState<string[]>([])
  const [comparePair, setComparePair] = useState<[BenchmarkRunResult, BenchmarkRunResult] | null>(null)

  const loadHistory = useCallback(async () => {
    try {
      const list = await api.listBenchmarkHistory(30)
      setHistory(list)
    } catch {
      // 忽略瞬时错误
    }
  }, [])

  useEffect(() => {
    void loadHistory()
  }, [loadHistory])

  function handleSelectChannel(cid: string) {
    setSelectedChannelId(cid)
    const ch = channels.find((c) => c.id === cid)
    if (!ch) return
    setProtocol(ch.protocol)
    setBaseUrl(ch.base_url)
    setApiKey('')
    if (ch.default_model) setModel(ch.default_model)
  }

  function toggleCategory(id: string) {
    setSelectedCategories((prev) =>
      prev.includes(id) ? (prev.length > 1 ? prev.filter((x) => x !== id) : prev) : [...prev, id],
    )
  }

  async function handleRunBenchmark() {
    if (!model.trim()) {
      setErrorMsg('请输入待评测的模型名')
      return
    }
    if (!selectedChannelId && !baseUrl.trim()) {
      setErrorMsg('请填写 Base URL 或选择已保存渠道')
      return
    }
    setRunning(true)
    setErrorMsg(null)
    setResult(null)
    setComparePair(null)
    setLiveCases([])
    setCurrentCaseNote('正在初始化动态防背诵测试题集...')

    try {
      const finalRes = await api.runBenchmarkStream(
        {
          channel_id: selectedChannelId || null,
          protocol,
          base_url: baseUrl.trim() || undefined,
          api_key: apiKey.trim() || undefined,
          model: model.trim(),
          proxy_url: proxyUrl.trim() || undefined,
          categories: selectedCategories,
          needle_context_chars: needleChars,
          timeout_sec: 45,
          save_history: true,
        },
        {
          onCaseStart: (info) => {
            setCurrentCaseNote(`(${info.index}/${info.total}) 正在测试 [${info.category_label}] ${info.title}...`)
          },
          onCaseDone: (item) => {
            setLiveCases((prev) => [...prev, item])
          },
        },
      )
      setResult(finalRes)
      setCurrentCaseNote('')
      void loadHistory()
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : '智力检测运行失败')
    } finally {
      setRunning(false)
    }
  }

  async function handleOpenHistoryItem(id: string) {
    setComparePair(null)
    const detail = await api.getBenchmarkDetail(id)
    setResult(detail)
  }

  function toggleCompareSelect(id: string) {
    setCompareIds((prev) => {
      if (prev.includes(id)) return prev.filter((x) => x !== id)
      if (prev.length >= 2) return [prev[1], id]
      return [...prev, id]
    })
  }

  async function handleRunCompare() {
    if (compareIds.length !== 2) return
    const [a, b] = await Promise.all([
      api.getBenchmarkDetail(compareIds[0]),
      api.getBenchmarkDetail(compareIds[1]),
    ])
    setComparePair([a, b])
  }

  const shownCases = result ? result.cases : liveCases

  return (
    <div className="space-y-5">
      {/* 配置与启动卡片 */}
      <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-3">
          <div className="flex items-center gap-2">
            <Brain className="h-4 w-4 text-indigo-600" />
            <div>
              <h2 className="text-sm font-semibold text-slate-900">模型智力检测 &amp; 防降智验真套件</h2>
              <p className="text-[11px] text-slate-500">
                动态随机参数防背题 · 自动客观判分 · 同步监控每题返回模型与算力上游，识破小模型替身与上下文截断
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2 text-xs">
            <span className="text-slate-500">载入渠道：</span>
            <select
              value={selectedChannelId}
              onChange={(e) => handleSelectChannel(e.target.value)}
              className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs"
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

        <div className="grid grid-cols-1 gap-3.5 md:grid-cols-12">
          <div className="md:col-span-3">
            <label className="mb-1 block text-xs font-medium text-slate-700">接口协议</label>
            <select
              value={protocol}
              onChange={(e) => setProtocol(e.target.value as ProtocolType)}
              className="w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs"
            >
              {PROTOCOL_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </div>
          <div className="md:col-span-4">
            <label className="mb-1 block text-xs font-medium text-slate-700">Base URL</label>
            <input
              type="text"
              value={baseUrl}
              onChange={(e) => setBaseUrl(e.target.value)}
              className="w-full rounded-lg border border-slate-200 px-3 py-2 font-mono text-xs"
            />
          </div>
          <div className="md:col-span-3">
            <label className="mb-1 block text-xs font-medium text-slate-700">
              API Key {selectedChannelId && <span className="font-normal text-slate-400">(留空复用)</span>}
            </label>
            <input
              type="password"
              value={apiKey}
              onChange={(e) => setApiKey(e.target.value)}
              placeholder={selectedChannelId ? '已绑定渠道密钥' : 'sk-...'}
              className="w-full rounded-lg border border-slate-200 px-3 py-2 font-mono text-xs"
            />
          </div>
          <div className="md:col-span-2">
            <label className="mb-1 block text-xs font-medium text-slate-700">目标模型</label>
            <input
              type="text"
              value={model}
              onChange={(e) => setModel(e.target.value)}
              className="w-full rounded-lg border border-slate-200 px-3 py-2 font-mono text-xs"
            />
          </div>
        </div>

        {/* 维度勾选与大海捞针深度 */}
        <div className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 pt-3.5">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs font-medium text-slate-600">评测维度：</span>
            {BENCHMARK_CATEGORY_OPTIONS.map((cat) => {
              const active = selectedCategories.includes(cat.id)
              return (
                <button
                  key={cat.id}
                  type="button"
                  title={cat.desc}
                  onClick={() => toggleCategory(cat.id)}
                  className={`rounded-full px-2.5 py-1 text-xs transition-colors ${
                    active
                      ? 'bg-indigo-50 font-medium text-indigo-700 ring-1 ring-indigo-300'
                      : 'bg-slate-100 text-slate-600 hover:bg-slate-200'
                  }`}
                >
                  {active ? '✓ ' : '+ '}
                  {cat.label}
                </button>
              )
            })}
          </div>

          <div className="flex flex-wrap items-center gap-3">
            <div className="flex items-center gap-1.5 text-xs">
              <span className="text-slate-500">大海捞针长度：</span>
              <select
                value={needleChars}
                onChange={(e) => setNeedleChars(Number(e.target.value))}
                className="rounded-lg border border-slate-200 bg-white px-2 py-1 font-mono text-xs"
              >
                <option value={4000}>4K 字符</option>
                <option value={8000}>8K 字符（推荐）</option>
                <option value={16000}>16K 字符</option>
                <option value={32000}>32K 字符</option>
              </select>
            </div>

            <input
              type="text"
              value={proxyUrl}
              onChange={(e) => setProxyUrl(e.target.value)}
              placeholder="可选代理 http://..."
              className="w-40 rounded-lg border border-slate-200 px-2.5 py-1.5 font-mono text-xs"
            />

            <button
              type="button"
              onClick={handleRunBenchmark}
              disabled={running}
              className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-60"
            >
              {running ? <Loader2 className="h-4 w-4 animate-spin" /> : <Play className="h-4 w-4" />}
              {running ? '逐题评测中...' : '开始智力与验真检测'}
            </button>
          </div>
        </div>

        {errorMsg && (
          <div className="mt-3 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800">
            {errorMsg}
          </div>
        )}

        {running && currentCaseNote && (
          <div className="mt-3 flex items-center gap-2 rounded-lg border border-indigo-100 bg-indigo-50/60 px-3 py-2 text-xs text-indigo-900">
            <Loader2 className="h-3.5 w-3.5 animate-spin text-indigo-600" />
            <span>{currentCaseNote}</span>
          </div>
        )}
      </div>

      {/* 双次评测横向 PK 对比 */}
      {comparePair && (
        <div className="rounded-xl border border-indigo-200 bg-white p-5 shadow-xs">
          <div className="mb-3 flex items-center justify-between">
            <div className="flex items-center gap-2">
              <GitCompare className="h-4 w-4 text-indigo-600" />
              <h3 className="text-sm font-bold text-slate-900">双渠道/双模型智力横向 PK 对比</h3>
            </div>
            <button
              type="button"
              onClick={() => setComparePair(null)}
              className="text-xs text-slate-500 hover:text-slate-800"
            >
              关闭对比
            </button>
          </div>

          <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
            {comparePair.map((item, idx) => (
              <div key={item.id} className="rounded-xl border border-slate-200 bg-slate-50/70 p-4">
                <div className="flex items-center justify-between">
                  <div>
                    <div className="text-xs font-semibold text-slate-900">
                      #{idx + 1} {item.channel_name ?? item.base_url}
                    </div>
                    <div className="font-mono text-xs text-slate-500">{item.model}</div>
                  </div>
                  <div className="flex items-center gap-2">
                    <span className="font-mono text-xl font-bold text-slate-900">{item.overall_score}</span>
                    <span className={`rounded-lg px-2 py-0.5 font-mono text-xs font-bold ${GRADE_STYLE[item.grade] ?? 'bg-slate-600 text-white'}`}>
                      {item.grade}
                    </span>
                  </div>
                </div>
                <div className="mt-2 text-[11px] text-slate-500">
                  均耗时 {formatMs(item.avg_latency_ms)} · 上游：{item.providers_seen.join(', ') || '未判定'}
                </div>
                <div className="mt-3 space-y-1.5">
                  {item.categories.map((c) => (
                    <div key={c.category} className="grid grid-cols-[110px_1fr_42px] items-center gap-2 text-xs">
                      <span className="text-slate-600">{c.category_label}</span>
                      <div className="h-2 overflow-hidden rounded-full bg-slate-200">
                        <div className="h-full rounded-full bg-indigo-600" style={{ width: `${c.score}%` }} />
                      </div>
                      <span className="text-right font-mono font-semibold text-slate-800">{c.score}</span>
                    </div>
                  ))}
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* 综合得分与防降智诊断 */}
      {result && (
        <div className="space-y-4">
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
            <div className="flex flex-col justify-between rounded-xl border border-slate-200 bg-white p-5 shadow-xs lg:col-span-4">
              <div className="flex items-start justify-between">
                <div>
                  <div className="text-xs text-slate-500">综合智力与验真评分</div>
                  <div className="mt-1 flex items-baseline gap-2">
                    <span className="font-mono text-4xl font-extrabold text-slate-900">
                      {result.overall_score}
                    </span>
                    <span className="text-xs text-slate-400">/ 100</span>
                  </div>
                </div>
                <span
                  className={`flex h-11 w-11 items-center justify-center rounded-xl font-mono text-xl font-bold shadow-xs ${
                    GRADE_STYLE[result.grade] ?? 'bg-slate-600 text-white'
                  }`}
                >
                  {result.grade}
                </span>
              </div>

              <div className="mt-4 space-y-1 border-t border-slate-100 pt-3 text-xs text-slate-600">
                <div>
                  通过题数：
                  <strong className="font-mono text-slate-900">
                    {result.passed_cases} / {result.total_cases}
                  </strong>{' '}
                  · 单题均耗时 <strong className="font-mono text-slate-900">{formatMs(result.avg_latency_ms)}</strong>
                </div>
                <div>
                  观测返回模型：
                  <strong className="font-mono text-slate-900">
                    {result.response_models_seen.join(', ') || '—'}
                  </strong>
                </div>
                <div>
                  推断算力上游：
                  <strong className="text-slate-900">{result.providers_seen.join(', ') || '未判定'}</strong>
                </div>
              </div>
            </div>

            {/* 6 大维度得分条 */}
            <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs lg:col-span-8">
              <h3 className="mb-3 text-xs font-semibold text-slate-900">分维度能力画像</h3>
              <div className="space-y-2.5">
                {result.categories.map((cat) => (
                  <div key={cat.category} className="grid grid-cols-[130px_1fr_80px] items-center gap-3 text-xs">
                    <span className="font-medium text-slate-700">{cat.category_label}</span>
                    <div className="h-2.5 overflow-hidden rounded-full bg-slate-100">
                      <div
                        className={`h-full rounded-full ${
                          cat.score >= 85
                            ? 'bg-emerald-500'
                            : cat.score >= 60
                              ? 'bg-amber-500'
                              : 'bg-rose-500'
                        }`}
                        style={{ width: `${Math.max(3, cat.score)}%` }}
                      />
                    </div>
                    <span className="text-right font-mono font-semibold text-slate-800">
                      {cat.score} ({cat.passed}/{cat.total})
                    </span>
                  </div>
                ))}
              </div>

              {result.downgrade_signals.length > 0 ? (
                <div className="mt-4 rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs text-amber-950">
                  <div className="mb-1 flex items-center gap-1.5 font-semibold text-amber-900">
                    <AlertTriangle className="h-4 w-4 text-amber-600" />
                    疑似降智 / 混池 / 截断风险信号
                  </div>
                  <ul className="list-disc space-y-0.5 pl-5">
                    {result.downgrade_signals.map((sig) => (
                      <li key={sig}>{sig}</li>
                    ))}
                  </ul>
                </div>
              ) : (
                <div className="mt-4 flex items-center gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-800">
                  <CheckCircle2 className="h-4 w-4 text-emerald-600" />
                  <span>未检测到明显的降智、混池切模型或上下文截断风险。</span>
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* 逐题实时/完成明细 */}
      {shownCases.length > 0 && (
        <div className="space-y-2.5">
          <h3 className="text-xs font-semibold text-slate-700">逐题客观验收明细 ({shownCases.length})</h3>
          {shownCases.map((c) => {
            const open = !!expandedCases[c.case_id]
            return (
              <div key={c.case_id} className="rounded-xl border border-slate-200 bg-white shadow-xs">
                <button
                  type="button"
                  onClick={() =>
                    setExpandedCases((prev) => ({ ...prev, [c.case_id]: !prev[c.case_id] }))
                  }
                  className="flex w-full flex-wrap items-center justify-between gap-2 px-4 py-3 text-left text-xs hover:bg-slate-50"
                >
                  <div className="flex flex-wrap items-center gap-2.5">
                    {c.passed ? (
                      <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-600" />
                    ) : (
                      <XCircle className="h-4 w-4 shrink-0 text-rose-600" />
                    )}
                    <span className="rounded bg-slate-100 px-2 py-0.5 text-[11px] text-slate-600">
                      {c.category_label}
                    </span>
                    <span className="font-semibold text-slate-900">{c.title}</span>
                    <span className="text-slate-500">— {c.verdict_note}</span>
                  </div>

                  <div className="flex items-center gap-3 font-mono text-xs">
                    {c.inferred_provider_name && (
                      <span className="rounded bg-indigo-50 px-1.5 py-0.5 text-[11px] text-indigo-700">
                        {c.inferred_provider_name}
                      </span>
                    )}
                    <span className="text-slate-500">{formatMs(c.latency_ms)}</span>
                    <span
                      className={`font-bold ${
                        c.score >= 85 ? 'text-emerald-700' : c.score >= 50 ? 'text-amber-700' : 'text-rose-700'
                      }`}
                    >
                      {c.score} 分
                    </span>
                    {open ? (
                      <ChevronUp className="h-4 w-4 text-slate-400" />
                    ) : (
                      <ChevronDown className="h-4 w-4 text-slate-400" />
                    )}
                  </div>
                </button>

                {open && (
                  <div className="space-y-3 border-t border-slate-100 bg-slate-50/50 p-4 text-xs">
                    <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                      <div>
                        <div className="mb-1 font-semibold text-slate-700">题目摘要</div>
                        <pre className="max-h-40 overflow-auto whitespace-pre-wrap rounded-lg border border-slate-200 bg-white p-2.5 font-mono text-[11px] text-slate-700">
                          {c.prompt_preview}
                        </pre>
                      </div>
                      <div>
                        <div className="mb-1 font-semibold text-slate-700">
                          模型实际输出（期望：{c.expected_summary}）
                        </div>
                        <pre className="max-h-40 overflow-auto whitespace-pre-wrap rounded-lg bg-slate-900 p-2.5 font-mono text-[11px] text-slate-100">
                          {c.actual_output || c.error || '（空输出）'}
                        </pre>
                      </div>
                    </div>

                    {c.reasoning_preview && (
                      <div>
                        <div className="mb-1 font-semibold text-violet-800">
                          思考过程预览（reasoning_tokens={c.reasoning_tokens ?? '—'}）
                        </div>
                        <pre className="max-h-32 overflow-auto whitespace-pre-wrap rounded-lg bg-violet-950 p-2.5 font-mono text-[11px] text-violet-100">
                          {c.reasoning_preview}
                        </pre>
                      </div>
                    )}

                    <div className="flex flex-wrap gap-4 font-mono text-[11px] text-slate-500">
                      <span>响应模型：{c.response_model ?? '—'}</span>
                      <span>响应 ID：{c.response_id ?? '—'}</span>
                      <span>Prompt/Comp Tokens：{c.prompt_tokens ?? '—'} / {c.completion_tokens ?? '—'}</span>
                    </div>
                  </div>
                )}
              </div>
            )
          })}
        </div>
      )}

      {/* 历史智力评测与双渠道 PK */}
      <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-4 py-3">
          <div>
            <h3 className="text-xs font-semibold text-slate-900">历史智力评测记录</h3>
            <p className="text-[11px] text-slate-500">勾选任意 2 次记录可发起双渠道/同模型横向智力 PK</p>
          </div>
          <button
            type="button"
            disabled={compareIds.length !== 2}
            onClick={handleRunCompare}
            className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-40"
          >
            <GitCompare className="h-3.5 w-3.5" />
            PK 对比 ({compareIds.length}/2)
          </button>
        </div>

        {history.length === 0 ? (
          <div className="p-6 text-center text-xs text-slate-500">尚无历史智力评测记录。</div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-200 bg-slate-50 text-slate-600">
                <tr>
                  <th className="w-10 px-4 py-2 font-medium">PK</th>
                  <th className="px-4 py-2 font-medium">时间</th>
                  <th className="px-4 py-2 font-medium">渠道 / 地址</th>
                  <th className="px-4 py-2 font-medium">模型</th>
                  <th className="px-4 py-2 font-medium">评级 / 总分</th>
                  <th className="px-4 py-2 font-medium">通过率</th>
                  <th className="px-4 py-2 font-medium">上游归属</th>
                  <th className="px-4 py-2 font-medium">均耗时</th>
                  <th className="px-4 py-2 font-medium">操作</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {history.map((h) => (
                  <tr key={h.id} className="hover:bg-slate-50">
                    <td className="px-4 py-2">
                      <input
                        type="checkbox"
                        checked={compareIds.includes(h.id)}
                        onChange={() => toggleCompareSelect(h.id)}
                        className="h-3.5 w-3.5 rounded border-slate-300 text-indigo-600"
                      />
                    </td>
                    <td className="px-4 py-2 font-mono text-[11px] text-slate-500">
                      {formatTimeShort(h.created_at)}
                    </td>
                    <td className="px-4 py-2">
                      <div className="font-medium text-slate-900">{h.channel_name ?? '临时目标'}</div>
                      <div className="max-w-[180px] truncate font-mono text-[11px] text-slate-400">
                        {h.base_url}
                      </div>
                    </td>
                    <td className="px-4 py-2 font-mono text-slate-800">{h.model}</td>
                    <td className="px-4 py-2">
                      <span
                        className={`mr-1.5 inline-block rounded px-1.5 py-0.5 font-mono text-[11px] font-bold ${
                          GRADE_STYLE[h.grade] ?? 'bg-slate-600 text-white'
                        }`}
                      >
                        {h.grade}
                      </span>
                      <span className="font-mono font-semibold text-slate-900">{h.overall_score}</span>
                    </td>
                    <td className="px-4 py-2 font-mono text-slate-700">
                      {h.passed_cases}/{h.total_cases}
                    </td>
                    <td className="px-4 py-2 text-slate-700">{h.providers_seen.join(', ') || '未判定'}</td>
                    <td className="px-4 py-2 font-mono text-slate-700">{formatMs(h.avg_latency_ms)}</td>
                    <td className="px-4 py-2">
                      <button
                        type="button"
                        onClick={() => handleOpenHistoryItem(h.id)}
                        className="font-medium text-indigo-600 hover:underline"
                      >
                        报告
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  )
}
