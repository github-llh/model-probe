import { useCallback, useEffect, useState } from 'react'
import {
  AlertTriangle,
  BookOpen,
  Brain,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  CloudDownload,
  GitCompare,
  Loader2,
  Play,
  Plus,
  Swords,
  Trash2,
  X,
  XCircle,
} from 'lucide-react'
import { api } from '@/api/client'
import {
  BenchmarkLeaderboardPanel,
  BenchmarkPkDiffPanel,
} from '@/components/BenchmarkCompareViews'
import {
  BENCHMARK_CATEGORY_OPTIONS,
  formatMs,
  formatTimeShort,
  PROTOCOL_OPTIONS,
  type BenchmarkBankInfo,
  type BenchmarkCaseResult,
  type BenchmarkHistorySummary,
  type BenchmarkPkTargetPayload,
  type BenchmarkRunResult,
  type ChannelPublic,
  type CustomBenchmarkCase,
  type CustomBenchmarkCaseCreate,
  type LeaderboardEntry,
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

const PRESET_FAST = [
  'math_logic',
  'simple_bench',
  'instruction',
  'coding',
  'needle',
  'frontier_reasoning',
]
const PRESET_STANDARD = [
  'math_logic',
  'simple_bench',
  'instruction',
  'coding',
  'hallucination',
  'needle',
  'consistency',
  'frontier_reasoning',
  'agent_tool_use',
  'code_refactor',
]
const PRESET_ALL = BENCHMARK_CATEGORY_OPTIONS.map((c) => c.id)

interface PkRowDraft {
  id: string
  channel_id: string
  protocol: ProtocolType
  base_url: string
  api_key: string
  model: string
}

function makeEmptyPkRow(channels: ChannelPublic[], idx: number): PkRowDraft {
  const ch = channels[idx % Math.max(1, channels.length)]
  if (ch) {
    const modelPick = ch.models[idx % Math.max(1, ch.models.length)] || ch.default_model || 'gpt-4o-mini'
    return {
      id: `pk-${Date.now()}-${idx}-${Math.random().toString(36).slice(2, 6)}`,
      channel_id: ch.id,
      protocol: ch.protocol,
      base_url: ch.base_url,
      api_key: '',
      model: modelPick,
    }
  }
  return {
    id: `pk-${Date.now()}-${idx}-${Math.random().toString(36).slice(2, 6)}`,
    channel_id: '',
    protocol: 'openai_chat',
    base_url: 'https://api.openai.com/v1',
    api_key: '',
    model: 'gpt-4o-mini',
  }
}

/** 模型智力检测、14 维高难防降智题库、实时排行榜与多渠道同题 PK 工作台。 */
export function IntelligenceBenchmarkPage({ channels }: IntelligenceBenchmarkPageProps) {
  const [selectedChannelId, setSelectedChannelId] = useState('')
  const [protocol, setProtocol] = useState<ProtocolType>('openai_chat')
  const [baseUrl, setBaseUrl] = useState('https://api.openai.com/v1')
  const [apiKey, setApiKey] = useState('')
  const [model, setModel] = useState('gpt-4o-mini')
  const [proxyUrl, setProxyUrl] = useState('')
  const [selectedCategories, setSelectedCategories] = useState<string[]>(PRESET_STANDARD)
  const [needleChars, setNeedleChars] = useState(8000)
  const [maxTokens, setMaxTokens] = useState(2048)
  const [includeCustom, setIncludeCustom] = useState(true)

  const [running, setRunning] = useState(false)
  const [currentCaseNote, setCurrentCaseNote] = useState<string>('')
  const [liveCases, setLiveCases] = useState<BenchmarkCaseResult[]>([])
  const [result, setResult] = useState<BenchmarkRunResult | null>(null)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)
  const [expandedCases, setExpandedCases] = useState<Record<string, boolean>>({})

  // 同题并发 PK 竞技场
  const [showPkArena, setShowPkArena] = useState(false)
  const [pkRows, setPkRows] = useState<PkRowDraft[]>([])
  const [runningPk, setRunningPk] = useState(false)
  const [pkResults, setPkResults] = useState<BenchmarkRunResult[] | null>(null)
  const [pkTitle, setPkTitle] = useState<string>('')

  // 实时排行榜
  const [leaderboard, setLeaderboard] = useState<LeaderboardEntry[]>([])
  const [lbSortBy, setLbSortBy] = useState('best_score')
  const [lbFilter, setLbFilter] = useState('')
  const [lbLoading, setLbLoading] = useState(false)

  // 题库版本管理与远程同步更新
  const [bankInfo, setBankInfo] = useState<BenchmarkBankInfo | null>(null)
  const [showBankManager, setShowBankManager] = useState(false)
  const [syncUrl, setSyncUrl] = useState('')
  const [syncJsonText, setSyncJsonText] = useState('')
  const [syncing, setSyncing] = useState(false)
  const [bankFeedback, setBankFeedback] = useState<string | null>(null)

  // 新增单道领域题表单
  const [casePackName, setCasePackName] = useState('行业特定领域题库')
  const [caseTitle, setCaseTitle] = useState('')
  const [casePrompt, setCasePrompt] = useState('')
  const [caseMode, setCaseMode] = useState<CustomBenchmarkCase['check_mode']>('contains_all')
  const [caseExpected, setCaseExpected] = useState('')
  const [caseForbidden, setCaseForbidden] = useState('')

  // 历史记录与多路历史 PK
  const [history, setHistory] = useState<BenchmarkHistorySummary[]>([])
  const [compareIds, setCompareIds] = useState<string[]>([])

  const loadLeaderboard = useCallback(async () => {
    setLbLoading(true)
    try {
      const lb = await api.getBenchmarkLeaderboard({
        sort_by: lbSortBy,
        model_filter: lbFilter.trim() || undefined,
        limit: 50,
      })
      setLeaderboard(lb)
    } catch {
      // 忽略瞬时错误
    } finally {
      setLbLoading(false)
    }
  }, [lbSortBy, lbFilter])

  const loadMeta = useCallback(async () => {
    try {
      const [hist, bank] = await Promise.all([api.listBenchmarkHistory(40), api.getBenchmarkBank()])
      setHistory(hist)
      setBankInfo(bank)
    } catch {
      // 忽略瞬时错误
    }
  }, [])

  useEffect(() => {
    void loadMeta()
  }, [loadMeta])

  useEffect(() => {
    void loadLeaderboard()
  }, [loadLeaderboard])

  useEffect(() => {
    if (pkRows.length === 0 && channels.length > 0) {
      setPkRows([makeEmptyPkRow(channels, 0), makeEmptyPkRow(channels, 1)])
    }
  }, [channels, pkRows.length])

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
    setPkResults(null)
    setLiveCases([])
    setCurrentCaseNote('正在初始化 14 维动态防背诵测试题集...')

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
          max_tokens: maxTokens,
          include_custom_cases: includeCustom,
          timeout_sec: 75,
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
      void loadMeta()
      void loadLeaderboard()
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : '智力检测运行失败')
    } finally {
      setRunning(false)
    }
  }

  async function handleRunLivePk() {
    const validTargets: BenchmarkPkTargetPayload[] = pkRows
      .filter((r) => r.model.trim() && (r.channel_id || r.base_url.trim()))
      .map((r) => ({
        channel_id: r.channel_id || null,
        protocol: r.protocol,
        base_url: r.base_url.trim() || undefined,
        api_key: r.api_key.trim() || undefined,
        model: r.model.trim(),
      }))

    if (validTargets.length < 2) {
      setErrorMsg('同题并发 PK 至少需要配置 2 个有效参赛目标（模型名与渠道/地址）')
      return
    }

    setRunningPk(true)
    setErrorMsg(null)
    setResult(null)
    setPkResults(null)
    try {
      const ranked = await api.runBenchmarkPk({
        targets: validTargets,
        categories: selectedCategories,
        needle_context_chars: needleChars,
        max_tokens: maxTokens,
        timeout_sec: 90,
        save_history: true,
      })
      setPkResults(ranked)
      setPkTitle(`同题并发公平 PK 实时榜单（${ranked.length} 路 · 共享完全一致随机题）`)
      void loadMeta()
      void loadLeaderboard()
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : '同题并发 PK 运行失败')
    } finally {
      setRunningPk(false)
    }
  }

  function handleAddLeaderboardEntryToPk(entry: LeaderboardEntry) {
    setShowPkArena(true)
    const matchedCh = channels.find(
      (c) => c.name === entry.channel_name || c.base_url === entry.base_url,
    )
    setPkRows((prev) => {
      if (prev.length >= 6) return prev
      const nextRow: PkRowDraft = {
        id: `pk-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
        channel_id: matchedCh?.id ?? '',
        protocol: entry.protocol,
        base_url: entry.base_url,
        api_key: '',
        model: entry.model,
      }
      // 避免重复添加同一目标
      if (prev.some((x) => x.base_url === nextRow.base_url && x.model === nextRow.model)) {
        return prev
      }
      return [...prev, nextRow]
    })
  }

  async function handleAddCustomCase(e: React.FormEvent) {
    e.preventDefault()
    if (!caseTitle.trim() || !casePrompt.trim()) {
      setBankFeedback('题目名称与 Prompt 不能为空')
      return
    }
    setBankFeedback(null)
    const tokens = caseExpected
      .split(/[\n,]+/)
      .map((s) => s.trim())
      .filter(Boolean)
    const forbidden = caseForbidden
      .split(/[\n,]+/)
      .map((s) => s.trim())
      .filter(Boolean)

    await api.createBankCase({
      pack_id: 'custom',
      pack_name: casePackName.trim() || '行业特定领域题库',
      category: 'domain_custom',
      category_label: casePackName.trim() || '自定义领域题库',
      title: caseTitle.trim(),
      prompt: casePrompt.trim(),
      expected_summary: tokens.join(', '),
      check_mode: caseMode,
      expected_tokens: caseMode === 'regex' ? [] : tokens,
      forbidden_tokens: forbidden,
      regex_pattern: caseMode === 'regex' ? caseExpected.trim() : null,
      max_tokens: maxTokens,
      enabled: true,
      source_tag: 'user',
    })
    setCaseTitle('')
    setCasePrompt('')
    setCaseExpected('')
    setCaseForbidden('')
    setBankFeedback('自定义领域题已添加，下次评测自动生效')
    void loadMeta()
  }

  async function handleSyncOrImport() {
    setSyncing(true)
    setBankFeedback(null)
    try {
      if (syncUrl.trim()) {
        const res = await api.importBankPack({ url: syncUrl.trim() })
        setBankFeedback(`已从远程 URL 同步更新 ${res.length} 道题`)
        setSyncUrl('')
      } else if (syncJsonText.trim()) {
        const parsed = JSON.parse(syncJsonText) as
          | CustomBenchmarkCaseCreate[]
          | { pack_id?: string; pack_name?: string; cases?: CustomBenchmarkCaseCreate[] }
        const payload = Array.isArray(parsed)
          ? { cases: parsed }
          : { pack_id: parsed.pack_id, pack_name: parsed.pack_name, cases: parsed.cases ?? [] }
        const res = await api.importBankPack(payload)
        setBankFeedback(`已导入 ${res.length} 道题库题目`)
        setSyncJsonText('')
      } else {
        setBankFeedback('请填写远程题库 JSON URL 或粘贴题库 JSON')
      }
      void loadMeta()
    } catch (err) {
      setBankFeedback(err instanceof Error ? err.message : '导入/同步失败')
    } finally {
      setSyncing(false)
    }
  }

  async function handleToggleCustomCase(c: CustomBenchmarkCase) {
    await api.updateBankCase(c.id, { ...c, enabled: !c.enabled })
    void loadMeta()
  }

  async function handleDeleteCustomCase(id: string) {
    await api.deleteBankCase(id)
    void loadMeta()
  }

  async function handleOpenHistoryItem(id: string) {
    setPkResults(null)
    const detail = await api.getBenchmarkDetail(id)
    setResult(detail)
  }

  async function handleDeleteHistoryItem(id: string) {
    await api.deleteBenchmarkRun(id)
    setCompareIds((prev) => prev.filter((x) => x !== id))
    if (result?.id === id) setResult(null)
    void loadMeta()
    void loadLeaderboard()
  }

  function toggleCompareSelect(id: string) {
    setCompareIds((prev) => {
      if (prev.includes(id)) return prev.filter((x) => x !== id)
      if (prev.length >= 6) return [...prev.slice(1), id]
      return [...prev, id]
    })
  }

  async function handleRunHistoryCompare() {
    if (compareIds.length < 2) return
    const details = await Promise.all(compareIds.map((id) => api.getBenchmarkDetail(id)))
    setPkResults(details)
    setPkTitle(`历史评测多路横向 PK 与逐维 Diff（${details.length} 路）`)
  }

  const generalCats = BENCHMARK_CATEGORY_OPTIONS.filter((c) => c.group === '通用基准')
  const frontierCats = BENCHMARK_CATEGORY_OPTIONS.filter((c) => c.group === '前沿高难')
  const domainCats = BENCHMARK_CATEGORY_OPTIONS.filter((c) => c.group === '特定领域')
  const shownCases = result ? result.cases : liveCases

  return (
    <div className="space-y-5">
      {/* 配置与启动卡片 */}
      <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-3">
          <div className="flex items-center gap-2">
            <Brain className="h-4 w-4 text-indigo-600" />
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="text-sm font-semibold text-slate-900">
                  模型智力检测、防降智排行与多模型同题 PK
                </h2>
                {bankInfo && (
                  <span className="rounded-full bg-indigo-50 px-2 py-0.5 font-mono text-[10px] font-medium text-indigo-700">
                    内置题库 {bankInfo.builtin_version} ({BENCHMARK_CATEGORY_OPTIONS.length} 维)
                  </span>
                )}
              </div>
              <p className="text-[11px] text-slate-500">
                融合 LiveBench / SimpleBench / IFEval / SWE+ / GPQA-AIME / BFCL Agent / RULER 双针捞针及行业领域，拉开旗舰与替身差距
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2 text-xs">
            <button
              type="button"
              onClick={() => {
                setShowPkArena((v) => !v)
                if (pkRows.length < 2) {
                  setPkRows([makeEmptyPkRow(channels, 0), makeEmptyPkRow(channels, 1)])
                }
              }}
              className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-semibold transition-colors ${
                showPkArena
                  ? 'border-violet-400 bg-violet-600 text-white'
                  : 'border-violet-200 bg-violet-50 text-violet-700 hover:bg-violet-100'
              }`}
            >
              <Swords className="h-3.5 w-3.5" />
              多模型同题 PK 竞技场
            </button>
            <button
              type="button"
              onClick={() => setShowBankManager((v) => !v)}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              <BookOpen className="h-3.5 w-3.5 text-indigo-600" />
              题库管理 ({bankInfo?.custom_cases_count ?? 0})
            </button>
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

        {/* 难度预设快捷栏 + 三组维度勾选 */}
        <div className="mt-4 space-y-2.5 border-t border-slate-100 pt-3.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-1.5 text-xs">
              <span className="font-semibold text-slate-700">快捷档位：</span>
              <button
                type="button"
                onClick={() => setSelectedCategories(PRESET_FAST)}
                className="rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1 text-[11px] font-medium text-slate-700 hover:bg-slate-100"
              >
                快速验真 (6 维)
              </button>
              <button
                type="button"
                onClick={() => setSelectedCategories(PRESET_STANDARD)}
                className="rounded-lg border border-indigo-200 bg-indigo-50 px-2.5 py-1 text-[11px] font-medium text-indigo-700 hover:bg-indigo-100"
              >
                标准高难 (10 维·推荐)
              </button>
              <button
                type="button"
                onClick={() => setSelectedCategories(PRESET_ALL)}
                className="rounded-lg border border-violet-200 bg-violet-50 px-2.5 py-1 text-[11px] font-medium text-violet-700 hover:bg-violet-100"
              >
                满血全量 (14 维)
              </button>
            </div>
            <span className="font-mono text-[11px] text-slate-500">
              已选 {selectedCategories.length} / {BENCHMARK_CATEGORY_OPTIONS.length} 维
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            <span className="mr-1 text-xs font-semibold text-slate-700">通用前沿基准：</span>
            {generalCats.map((cat) => {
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

          <div className="flex flex-wrap items-center gap-1.5">
            <span className="mr-1 text-xs font-semibold text-violet-800">前沿高难分化：</span>
            {frontierCats.map((cat) => {
              const active = selectedCategories.includes(cat.id)
              return (
                <button
                  key={cat.id}
                  type="button"
                  title={cat.desc}
                  onClick={() => toggleCategory(cat.id)}
                  className={`rounded-full px-2.5 py-1 text-xs transition-colors ${
                    active
                      ? 'bg-violet-50 font-medium text-violet-700 ring-1 ring-violet-300'
                      : 'bg-slate-100 text-slate-600 hover:bg-slate-200'
                  }`}
                >
                  {active ? '✓ ' : '+ '}
                  {cat.label}
                </button>
              )
            })}
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            <span className="mr-1 text-xs font-semibold text-slate-700">特定行业领域：</span>
            {domainCats.map((cat) => {
              const active = selectedCategories.includes(cat.id)
              return (
                <button
                  key={cat.id}
                  type="button"
                  title={cat.desc}
                  onClick={() => toggleCategory(cat.id)}
                  className={`rounded-full px-2.5 py-1 text-xs transition-colors ${
                    active
                      ? 'bg-emerald-50 font-medium text-emerald-700 ring-1 ring-emerald-300'
                      : 'bg-slate-100 text-slate-600 hover:bg-slate-200'
                  }`}
                >
                  {active ? '✓ ' : '+ '}
                  {cat.label}
                </button>
              )
            })}
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
            <div className="flex flex-wrap items-center gap-3 text-xs">
              <div className="flex items-center gap-1.5">
                <span className="text-slate-500">双针捞针长度：</span>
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

              <div className="flex items-center gap-1.5">
                <span className="text-slate-500">单题 Token 预算：</span>
                <select
                  value={maxTokens}
                  onChange={(e) => setMaxTokens(Number(e.target.value))}
                  title="思考型模型（DeepSeek/o3/Claude Thinking）建议 2048 以上，避免思考链耗尽预算"
                  className="rounded-lg border border-slate-200 bg-white px-2 py-1 font-mono text-xs"
                >
                  <option value={1024}>1024</option>
                  <option value={2048}>2048（思考模型推荐）</option>
                  <option value={4096}>4096（深度思考）</option>
                </select>
              </div>

              <label className="flex cursor-pointer items-center gap-1.5 text-slate-700">
                <input
                  type="checkbox"
                  checked={includeCustom}
                  onChange={(e) => setIncludeCustom(e.target.checked)}
                  className="h-3.5 w-3.5 rounded border-slate-300 text-indigo-600"
                />
                含自定义/同步题 ({bankInfo?.enabled_custom_cases_count ?? 0})
              </label>
            </div>

            <div className="flex flex-wrap items-center gap-2">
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
                {running ? '逐题评测中...' : '开始单目标评测'}
              </button>
            </div>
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

      {/* 多模型 / 多渠道同题并发 PK 竞技场 */}
      {showPkArena && (
        <div className="space-y-3.5 rounded-xl border border-violet-200 bg-white p-5 shadow-xs">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Swords className="h-4 w-4 text-violet-600" />
              <div>
                <h3 className="text-sm font-bold text-slate-900">
                  多渠道 / 多模型同题并发 PK 竞技场（2 ~ 6 路）
                </h3>
                <p className="text-[11px] text-slate-500">
                  所有参赛模型并发回答完全一致的动态随机题集（使用上方选中的 {selectedCategories.length} 个维度），100% 公平排出名次与逐题 Diff
                </p>
              </div>
            </div>
            <button
              type="button"
              onClick={() => setShowPkArena(false)}
              className="text-xs text-slate-500 hover:text-slate-800"
            >
              收起
            </button>
          </div>

          <div className="space-y-2">
            {pkRows.map((row, idx) => (
              <div
                key={row.id}
                className="grid grid-cols-1 items-center gap-2 rounded-lg border border-slate-200 bg-slate-50/60 p-2.5 md:grid-cols-12"
              >
                <div className="flex items-center gap-2 md:col-span-3">
                  <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-violet-100 font-mono text-[10px] font-bold text-violet-700">
                    {idx + 1}
                  </span>
                  <select
                    value={row.channel_id}
                    onChange={(e) => {
                      const cid = e.target.value
                      const ch = channels.find((c) => c.id === cid)
                      setPkRows((prev) =>
                        prev.map((x) =>
                          x.id === row.id
                            ? {
                                ...x,
                                channel_id: cid,
                                protocol: ch ? ch.protocol : x.protocol,
                                base_url: ch ? ch.base_url : x.base_url,
                                model: ch?.default_model || x.model,
                              }
                            : x,
                        ),
                      )
                    }}
                    className="w-full rounded-lg border border-slate-200 bg-white px-2 py-1.5 text-xs"
                  >
                    <option value="">临时手填目标</option>
                    {channels.map((ch) => (
                      <option key={ch.id} value={ch.id}>
                        {ch.name}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="md:col-span-3">
                  <input
                    type="text"
                    value={row.model}
                    onChange={(e) =>
                      setPkRows((prev) =>
                        prev.map((x) => (x.id === row.id ? { ...x, model: e.target.value } : x)),
                      )
                    }
                    placeholder="参赛模型名"
                    className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 font-mono text-xs"
                  />
                </div>

                <div className="md:col-span-3">
                  <input
                    type="text"
                    value={row.base_url}
                    onChange={(e) =>
                      setPkRows((prev) =>
                        prev.map((x) => (x.id === row.id ? { ...x, base_url: e.target.value } : x)),
                      )
                    }
                    placeholder="Base URL"
                    className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 font-mono text-xs"
                  />
                </div>

                <div className="flex items-center gap-1.5 md:col-span-3">
                  <input
                    type="password"
                    value={row.api_key}
                    onChange={(e) =>
                      setPkRows((prev) =>
                        prev.map((x) => (x.id === row.id ? { ...x, api_key: e.target.value } : x)),
                      )
                    }
                    placeholder={row.channel_id ? '留空复用渠道 Key' : 'sk-...'}
                    className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 font-mono text-xs"
                  />
                  {pkRows.length > 2 && (
                    <button
                      type="button"
                      onClick={() => setPkRows((prev) => prev.filter((x) => x.id !== row.id))}
                      className="rounded-lg border border-rose-200 p-1.5 text-rose-500 hover:bg-rose-50"
                      title="移除此参赛目标"
                    >
                      <X className="h-3.5 w-3.5" />
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
            <button
              type="button"
              disabled={pkRows.length >= 6}
              onClick={() => setPkRows((prev) => [...prev, makeEmptyPkRow(channels, prev.length)])}
              className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-40"
            >
              <Plus className="h-3.5 w-3.5" />
              增加参赛目标 ({pkRows.length}/6)
            </button>

            <button
              type="button"
              disabled={runningPk}
              onClick={handleRunLivePk}
              className="inline-flex items-center gap-1.5 rounded-lg bg-violet-600 px-4 py-2 text-xs font-semibold text-white hover:bg-violet-700 disabled:opacity-60"
            >
              {runningPk ? <Loader2 className="h-4 w-4 animate-spin" /> : <Swords className="h-4 w-4" />}
              {runningPk ? '多路同题并发评测中...' : `发起 ${pkRows.length} 路同题公平 PK`}
            </button>
          </div>
        </div>
      )}

      {/* 题库管理与远程实时同步更新面板 */}
      {showBankManager && (
        <div className="space-y-4 rounded-xl border border-indigo-200 bg-white p-5 shadow-xs">
          <div className="flex items-center justify-between">
            <div>
              <h3 className="text-sm font-bold text-slate-900">自定义特定领域题库 &amp; 远程 JSON 实时同步</h3>
              <p className="text-xs text-slate-500">
                可填入团队或开源社区维护的题库 JSON URL 一键同步更新，也可手动添加医疗、法务、ERP、代码规范等专属题
              </p>
            </div>
            <button
              type="button"
              onClick={() => setShowBankManager(false)}
              className="text-xs text-slate-500 hover:text-slate-800"
            >
              收起
            </button>
          </div>

          <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
            <div className="space-y-3 rounded-xl border border-slate-200 bg-slate-50/60 p-4 lg:col-span-5">
              <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-800">
                <CloudDownload className="h-4 w-4 text-indigo-600" />
                远程 URL 同步或批量 JSON 导入
              </div>
              <input
                type="text"
                value={syncUrl}
                onChange={(e) => setSyncUrl(e.target.value)}
                placeholder="远程题库 JSON URL（如 https://raw.githubusercontent.com/.../pack.json）"
                className="w-full rounded-lg border border-slate-200 bg-white px-3 py-2 font-mono text-xs"
              />
              <textarea
                rows={4}
                value={syncJsonText}
                onChange={(e) => setSyncJsonText(e.target.value)}
                placeholder={'或直接粘贴 JSON 数组：\n[{"title":"领域题1","prompt":"...","check_mode":"contains_all","expected_tokens":["关键词"]}]'}
                className="w-full rounded-lg border border-slate-200 bg-white px-3 py-2 font-mono text-[11px]"
              />
              <button
                type="button"
                disabled={syncing}
                onClick={handleSyncOrImport}
                className="inline-flex w-full items-center justify-center gap-1.5 rounded-lg bg-slate-900 px-3 py-2 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-60"
              >
                {syncing ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <CloudDownload className="h-3.5 w-3.5" />}
                同步 / 导入题库包
              </button>
            </div>

            <form
              onSubmit={handleAddCustomCase}
              className="space-y-2.5 rounded-xl border border-slate-200 bg-slate-50/60 p-4 lg:col-span-7"
            >
              <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-800">
                <Plus className="h-4 w-4 text-indigo-600" />
                快速添加单道行业/自定义验收题
              </div>
              <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
                <input
                  type="text"
                  value={casePackName}
                  onChange={(e) => setCasePackName(e.target.value)}
                  placeholder="所属题库/领域名"
                  className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs"
                />
                <input
                  type="text"
                  value={caseTitle}
                  onChange={(e) => setCaseTitle(e.target.value)}
                  placeholder="题目标题"
                  className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs"
                />
                <select
                  value={caseMode}
                  onChange={(e) => setCaseMode(e.target.value as CustomBenchmarkCase['check_mode'])}
                  className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs"
                >
                  <option value="contains_all">包含全部关键词</option>
                  <option value="contains_any">包含任一关键词</option>
                  <option value="regex">正则表达式匹配</option>
                  <option value="json_keys">JSON 键结构校验</option>
                  <option value="exact">完全精确匹配</option>
                </select>
              </div>
              <textarea
                rows={2}
                value={casePrompt}
                onChange={(e) => setCasePrompt(e.target.value)}
                placeholder="输入发给模型的测试 Prompt..."
                className="w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs"
              />
              <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                <input
                  type="text"
                  value={caseExpected}
                  onChange={(e) => setCaseExpected(e.target.value)}
                  placeholder="期望关键词（逗号分隔）或正则表达式"
                  className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 font-mono text-xs"
                />
                <input
                  type="text"
                  value={caseForbidden}
                  onChange={(e) => setCaseForbidden(e.target.value)}
                  placeholder="禁止出现的词（可选，逗号分隔）"
                  className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 font-mono text-xs"
                />
              </div>
              <button
                type="submit"
                className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-indigo-700"
              >
                <Plus className="h-3.5 w-3.5" />
                添加到本地题库
              </button>
            </form>
          </div>

          {bankFeedback && <p className="text-xs font-medium text-indigo-700">{bankFeedback}</p>}

          {bankInfo && bankInfo.custom_cases.length > 0 && (
            <div className="space-y-1.5 border-t border-slate-100 pt-3">
              <div className="text-xs font-semibold text-slate-700">
                已安装的自定义 / 远程同步题目 ({bankInfo.custom_cases.length})
              </div>
              <div className="max-h-52 space-y-1.5 overflow-y-auto">
                {bankInfo.custom_cases.map((c) => (
                  <div
                    key={c.id}
                    className={`flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 px-3 py-2 text-xs ${
                      c.enabled ? 'bg-white' : 'bg-slate-50 opacity-60'
                    }`}
                  >
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="rounded bg-emerald-50 px-1.5 py-0.5 text-[10px] font-medium text-emerald-700">
                        {c.pack_name}
                      </span>
                      <span className="font-medium text-slate-900">{c.title}</span>
                      <span className="font-mono text-[10px] text-slate-400">mode:{c.check_mode}</span>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <button
                        type="button"
                        onClick={() => handleToggleCustomCase(c)}
                        className="rounded border border-slate-200 px-2 py-0.5 text-[11px] text-slate-600 hover:bg-slate-50"
                      >
                        {c.enabled ? '停用' : '启用'}
                      </button>
                      <button
                        type="button"
                        onClick={() => handleDeleteCustomCase(c.id)}
                        className="rounded border border-rose-200 p-1 text-rose-600 hover:bg-rose-50"
                      >
                        <Trash2 className="h-3 w-3" />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}

      {/* 多模型 / 多渠道可视化 PK Diff 对比面板 */}
      {pkResults && pkResults.length >= 2 && (
        <BenchmarkPkDiffPanel
          runs={pkResults}
          title={pkTitle}
          onClose={() => setPkResults(null)}
        />
      )}

      {/* 单次评测综合得分与防降智诊断 */}
      {result && (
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

          <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs lg:col-span-8">
            <h3 className="mb-3 text-xs font-semibold text-slate-900">分维度能力画像</h3>
            <div className="space-y-2.5">
              {result.categories.map((cat) => (
                <div key={cat.category} className="grid grid-cols-[175px_1fr_80px] items-center gap-3 text-xs">
                  <span className="truncate font-medium text-slate-700">{cat.category_label}</span>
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
                  诊断风险与调优提示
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
      )}

      {/* 逐题明细 */}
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

      {/* 实时智力排行榜（模型 × 渠道聚合排名） */}
      <BenchmarkLeaderboardPanel
        entries={leaderboard}
        sortBy={lbSortBy}
        modelFilter={lbFilter}
        loading={lbLoading}
        onSortChange={setLbSortBy}
        onFilterChange={setLbFilter}
        onRefresh={() => void loadLeaderboard()}
        onInspectRun={(id) => void handleOpenHistoryItem(id)}
        onAddToPk={handleAddLeaderboardEntryToPk}
      />

      {/* 历史智力评测与多路 PK */}
      <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-4 py-3">
          <div>
            <h3 className="text-xs font-semibold text-slate-900">历史智力评测记录 ({history.length})</h3>
            <p className="text-[11px] text-slate-500">勾选任意 2 ~ 6 次记录可发起可视化多路 PK 与逐维 Diff 对比</p>
          </div>
          <button
            type="button"
            disabled={compareIds.length < 2}
            onClick={handleRunHistoryCompare}
            className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-40"
          >
            <GitCompare className="h-3.5 w-3.5" />
            PK 对比 ({compareIds.length}/6)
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
                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          onClick={() => void handleOpenHistoryItem(h.id)}
                          className="font-medium text-indigo-600 hover:underline"
                        >
                          报告
                        </button>
                        <button
                          type="button"
                          onClick={() => void handleDeleteHistoryItem(h.id)}
                          className="rounded p-1 text-slate-400 hover:bg-rose-50 hover:text-rose-600"
                          title="删除此条评测记录"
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
        )}
      </div>
    </div>
  )
}
