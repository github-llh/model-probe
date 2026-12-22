import { useMemo, useState } from 'react'
import {
  AlertTriangle,
  Award,
  CheckCircle2,
  GitCompare,
  Plus,
  RefreshCw,
  Search,
  Trophy,
  XCircle,
} from 'lucide-react'
import {
  BENCHMARK_CATEGORY_OPTIONS,
  formatMs,
  formatTimeShort,
  type BenchmarkRunResult,
  type LeaderboardEntry,
} from '@/types/probe'

const GRADE_STYLE: Record<string, string> = {
  S: 'bg-emerald-600 text-white',
  A: 'bg-sky-600 text-white',
  B: 'bg-indigo-600 text-white',
  C: 'bg-amber-500 text-white',
  D: 'bg-rose-600 text-white',
}

const RANK_BADGE: Record<number, string> = {
  1: 'bg-amber-100 text-amber-800 ring-1 ring-amber-300',
  2: 'bg-slate-200 text-slate-800 ring-1 ring-slate-300',
  3: 'bg-orange-100 text-orange-800 ring-1 ring-orange-300',
}

const SHORT_CAT_LABELS: Record<string, string> = {
  math_logic: '数学逻辑',
  simple_bench: '常识陷阱',
  instruction: '严格指令',
  coding: '代码除错',
  hallucination: '抗幻觉',
  needle: '双针捞针',
  consistency: '链式推理',
  frontier_reasoning: '前沿数论/逻辑',
  agent_tool_use: 'Agent工具',
  code_refactor: '高阶并发',
  domain_fin_legal: '金融法务',
  domain_sql_data: 'SQL分析',
  domain_sec_ops: '安全运维',
  domain_zh_nuance: '中文消歧',
}

interface BenchmarkLeaderboardPanelProps {
  entries: LeaderboardEntry[]
  sortBy: string
  modelFilter: string
  loading: boolean
  onSortChange: (sortBy: string) => void
  onFilterChange: (filter: string) => void
  onRefresh: () => void
  onInspectRun: (runId: string) => void
  onAddToPk: (entry: LeaderboardEntry) => void
}

/** 智力评测实时排行榜：按（渠道 + 模型）聚合最高分、均分、速度与分维度画像，支持多维排序与一键拉入 PK。 */
export function BenchmarkLeaderboardPanel({
  entries,
  sortBy,
  modelFilter,
  loading,
  onSortChange,
  onFilterChange,
  onRefresh,
  onInspectRun,
  onAddToPk,
}: BenchmarkLeaderboardPanelProps) {
  const maxLatency = useMemo(
    () => Math.max(1, ...entries.map((e) => e.avg_latency_ms || 0)),
    [entries],
  )

  return (
    <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xs">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 bg-gradient-to-r from-amber-50/60 via-white to-indigo-50/40 px-4 py-3">
        <div className="flex items-center gap-2">
          <Trophy className="h-4 w-4 text-amber-500" />
          <div>
            <h3 className="text-xs font-bold text-slate-900">
              模型与渠道智力排行榜 ({entries.length})
            </h3>
            <p className="text-[11px] text-slate-500">
              自动聚合各渠道 × 模型历史评测，支持按总分、均分、响应速度及任意单项能力维度实时排名
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2 text-xs">
          <div className="relative">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
            <input
              type="text"
              value={modelFilter}
              onChange={(e) => onFilterChange(e.target.value)}
              placeholder="筛选模型或渠道..."
              className="w-40 rounded-lg border border-slate-200 bg-white py-1.5 pl-7 pr-2.5 text-xs"
            />
          </div>

          <select
            value={sortBy}
            onChange={(e) => onSortChange(e.target.value)}
            className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-700"
          >
            <option value="best_score">排序：最高总分</option>
            <option value="latest_score">排序：最近得分</option>
            <option value="avg_score">排序：历史均分</option>
            <option value="pass_rate">排序：总通过率</option>
            <option value="speed">排序：响应最快</option>
            <optgroup label="按单项能力维度排名">
              {BENCHMARK_CATEGORY_OPTIONS.map((c) => (
                <option key={c.id} value={`cat:${c.id}`}>
                  维度：{c.label}
                </option>
              ))}
            </optgroup>
          </select>

          <button
            type="button"
            onClick={onRefresh}
            className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-600 hover:bg-slate-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
            刷新
          </button>
        </div>
      </div>

      {entries.length === 0 ? (
        <div className="p-6 text-center text-xs text-slate-500">
          暂无可排名的评测记录。运行至少一次智力评测后，此处会自动生成模型与渠道实时榜单。
        </div>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-slate-200 bg-slate-50 text-slate-600">
              <tr>
                <th className="w-14 px-3 py-2 font-medium">排名</th>
                <th className="px-3 py-2 font-medium">渠道 &amp; 模型</th>
                <th className="w-44 px-3 py-2 font-medium">最高 / 最近 / 均分</th>
                <th className="px-3 py-2 font-medium">核心维度画像</th>
                <th className="w-32 px-3 py-2 font-medium">均耗时</th>
                <th className="px-3 py-2 font-medium">上游 / 稳定性</th>
                <th className="px-3 py-2 font-medium">操作</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {entries.map((entry) => {
                const rankCls =
                  RANK_BADGE[entry.rank] ?? 'bg-slate-100 text-slate-600 ring-1 ring-slate-200'
                const speedPct = Math.max(
                  6,
                  Math.min(100, Math.round((entry.avg_latency_ms / maxLatency) * 100)),
                )
                const catEntries = Object.entries(entry.category_scores).slice(0, 6)

                return (
                  <tr key={`${entry.channel_name}-${entry.model}-${entry.protocol}`} className="hover:bg-slate-50/80">
                    <td className="px-3 py-2.5">
                      <span
                        className={`inline-flex h-6 min-w-6 items-center justify-center rounded-full px-1.5 font-mono text-[11px] font-bold ${rankCls}`}
                      >
                        #{entry.rank}
                      </span>
                    </td>
                    <td className="px-3 py-2.5">
                      <div className="flex items-center gap-1.5">
                        <span className="font-semibold text-slate-900">{entry.model}</span>
                        <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[10px] text-slate-500">
                          {entry.protocol}
                        </span>
                      </div>
                      <div className="mt-0.5 text-[11px] text-slate-500">
                        {entry.channel_name} · 测 {entry.runs_count} 次 · 通过率{' '}
                        <span className="font-mono font-medium text-slate-700">{entry.pass_rate}%</span>
                      </div>
                    </td>
                    <td className="px-3 py-2.5">
                      <div className="flex items-center gap-1.5">
                        <span
                          className={`rounded px-1.5 py-0.5 font-mono text-[11px] font-bold ${
                            GRADE_STYLE[entry.latest_grade] ?? 'bg-slate-600 text-white'
                          }`}
                        >
                          {entry.latest_grade}
                        </span>
                        <span className="font-mono text-sm font-bold text-slate-900">
                          {entry.best_score}
                        </span>
                        <span className="font-mono text-[11px] text-slate-400">
                          / 新 {entry.latest_score} / 均 {entry.avg_score}
                        </span>
                      </div>
                      <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-slate-100">
                        <div
                          className={`h-full rounded-full ${
                            entry.best_score >= 90
                              ? 'bg-emerald-500'
                              : entry.best_score >= 70
                                ? 'bg-indigo-500'
                                : 'bg-amber-500'
                          }`}
                          style={{ width: `${Math.max(4, entry.best_score)}%` }}
                        />
                      </div>
                    </td>
                    <td className="px-3 py-2.5">
                      <div className="flex max-w-[260px] flex-wrap gap-1">
                        {catEntries.map(([cid, score]) => (
                          <span
                            key={cid}
                            className={`rounded px-1.5 py-0.5 font-mono text-[10px] font-medium ${
                              score >= 90
                                ? 'bg-emerald-50 text-emerald-700'
                                : score >= 60
                                  ? 'bg-amber-50 text-amber-700'
                                  : 'bg-rose-50 text-rose-700'
                            }`}
                          >
                            {SHORT_CAT_LABELS[cid] ?? cid} {score}
                          </span>
                        ))}
                        {Object.keys(entry.category_scores).length > 6 && (
                          <span className="text-[10px] text-slate-400">
                            +{Object.keys(entry.category_scores).length - 6} 维
                          </span>
                        )}
                      </div>
                    </td>
                    <td className="px-3 py-2.5">
                      <div className="font-mono font-medium text-slate-800">
                        {formatMs(entry.avg_latency_ms)}
                      </div>
                      <div className="mt-1 h-1.5 w-24 overflow-hidden rounded-full bg-slate-100">
                        <div
                          className="h-full rounded-full bg-sky-500"
                          style={{ width: `${speedPct}%` }}
                        />
                      </div>
                    </td>
                    <td className="px-3 py-2.5">
                      <div className="text-[11px] text-slate-700">
                        {entry.providers_seen.join(', ') || '未暴露/未判定'}
                      </div>
                      {entry.downgrade_count > 0 ? (
                        <span className="mt-0.5 inline-flex items-center gap-0.5 rounded bg-amber-50 px-1.5 py-0.5 text-[10px] text-amber-700">
                          <AlertTriangle className="h-2.5 w-2.5" />
                          曾有 {entry.downgrade_count} 次风险告警
                        </span>
                      ) : (
                        <span className="mt-0.5 inline-flex items-center gap-0.5 text-[10px] text-emerald-600">
                          <CheckCircle2 className="h-2.5 w-2.5" />
                          无异常降智记录
                        </span>
                      )}
                    </td>
                    <td className="px-3 py-2.5">
                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          onClick={() => onInspectRun(entry.latest_run_id)}
                          className="font-medium text-indigo-600 hover:underline"
                        >
                          报告
                        </button>
                        <button
                          type="button"
                          onClick={() => onAddToPk(entry)}
                          className="inline-flex items-center gap-0.5 rounded border border-indigo-200 bg-indigo-50 px-1.5 py-0.5 text-[11px] font-medium text-indigo-700 hover:bg-indigo-100"
                          title="将此渠道+模型加入同题 PK 队列"
                        >
                          <Plus className="h-3 w-3" />
                          PK
                        </button>
                      </div>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}

interface BenchmarkPkDiffPanelProps {
  runs: BenchmarkRunResult[]
  title?: string
  onClose: () => void
}

const SERIES_COLORS = [
  'bg-indigo-600',
  'bg-emerald-600',
  'bg-amber-500',
  'bg-rose-500',
  'bg-sky-600',
  'bg-violet-600',
]

/** 可视化多模型/多渠道 PK 对比与逐维/逐题 Diff 面板（支持 2~6 个参赛目标）。 */
export function BenchmarkPkDiffPanel({ runs, title, onClose }: BenchmarkPkDiffPanelProps) {
  const [onlyDiffCases, setOnlyDiffCases] = useState(false)

  const ranked = useMemo(
    () => [...runs].sort((a, b) => b.overall_score - a.overall_score || a.avg_latency_ms - b.avg_latency_ms),
    [runs],
  )

  const leaderScore = ranked[0]?.overall_score ?? 0

  // 合并全部参与评测的维度列表
  const allCategories = useMemo(() => {
    const map = new Map<string, string>()
    for (const r of ranked) {
      for (const c of r.categories) {
        if (!map.has(c.category)) map.set(c.category, c.category_label)
      }
    }
    return Array.from(map.entries()).map(([id, label]) => ({ id, label }))
  }, [ranked])

  // 合并逐题矩阵（按 case_id 对齐，同题 PK 时可精确逐题对比）
  const caseMatrix = useMemo(() => {
    const map = new Map<
      string,
      { case_id: string; title: string; category_label: string; byRun: Record<string, BenchmarkRunResult['cases'][number]> }
    >()
    for (const r of ranked) {
      for (const c of r.cases) {
        if (!map.has(c.case_id)) {
          map.set(c.case_id, {
            case_id: c.case_id,
            title: c.title,
            category_label: c.category_label,
            byRun: {},
          })
        }
        map.get(c.case_id)!.byRun[r.id] = c
      }
    }
    const rows = Array.from(map.values())
    if (!onlyDiffCases) return rows
    return rows.filter((row) => {
      const scores = ranked.map((r) => row.byRun[r.id]?.score).filter((v) => v !== undefined)
      return new Set(scores).size > 1
    })
  }, [ranked, onlyDiffCases])

  if (ranked.length < 2) return null

  return (
    <div className="space-y-5 rounded-xl border border-indigo-200 bg-white p-5 shadow-xs">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
        <div className="flex items-center gap-2">
          <GitCompare className="h-4 w-4 text-indigo-600" />
          <h3 className="text-sm font-bold text-slate-900">
            {title ?? `多模型/多渠道智力横向 PK 与逐维 Diff（${ranked.length} 路）`}
          </h3>
        </div>
        <button
          type="button"
          onClick={onClose}
          className="text-xs text-slate-500 hover:text-slate-800"
        >
          关闭对比
        </button>
      </div>

      {/* 1. 领奖台排名卡片 */}
      <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
        {ranked.map((item, idx) => {
          const rank = idx + 1
          const gap = Number((item.overall_score - leaderScore).toFixed(1))
          return (
            <div
              key={item.id}
              className={`rounded-xl border p-4 ${
                rank === 1
                  ? 'border-amber-300 bg-amber-50/40 ring-1 ring-amber-200/70'
                  : 'border-slate-200 bg-slate-50/60'
              }`}
            >
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <div className="flex items-center gap-1.5">
                    <span
                      className={`inline-flex items-center gap-0.5 rounded-full px-2 py-0.5 font-mono text-[11px] font-bold ${
                        RANK_BADGE[rank] ?? 'bg-slate-200 text-slate-700'
                      }`}
                    >
                      {rank === 1 && <Award className="h-3 w-3" />}#{rank}
                    </span>
                    <span className="truncate text-xs font-semibold text-slate-900">
                      {item.channel_name ?? item.base_url}
                    </span>
                  </div>
                  <div className="mt-1 truncate font-mono text-xs font-medium text-indigo-700">
                    {item.model}
                  </div>
                </div>
                <div className="flex items-center gap-1.5">
                  <span className="font-mono text-2xl font-extrabold text-slate-900">
                    {item.overall_score}
                  </span>
                  <span
                    className={`rounded-lg px-2 py-0.5 font-mono text-xs font-bold ${
                      GRADE_STYLE[item.grade] ?? 'bg-slate-600 text-white'
                    }`}
                  >
                    {item.grade}
                  </span>
                </div>
              </div>

              <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 border-t border-slate-200/70 pt-2 text-[11px] text-slate-600">
                <span>
                  通过 <strong className="font-mono text-slate-900">{item.passed_cases}/{item.total_cases}</strong> ·
                  均耗 <strong className="font-mono text-slate-900">{formatMs(item.avg_latency_ms)}</strong>
                </span>
                <span
                  className={`rounded px-1.5 py-0.5 font-mono font-semibold ${
                    rank === 1
                      ? 'bg-emerald-100 text-emerald-800'
                      : gap === 0
                        ? 'bg-sky-100 text-sky-800'
                        : 'bg-rose-100 text-rose-700'
                  }`}
                >
                  {rank === 1 ? '本轮榜首' : gap === 0 ? '同分（稍慢）' : `${gap} 分`}
                </span>
              </div>
              <div className="mt-1 flex items-center justify-between text-[10px] text-slate-400">
                <span className="truncate">上游：{item.providers_seen.join(', ') || '未判定'}</span>
                <span>{formatTimeShort(item.created_at)}</span>
              </div>
            </div>
          )
        })}
      </div>

      {/* 2. 分维度可视化 Diff 对比条形图 */}
      <div className="rounded-xl border border-slate-200 bg-slate-50/40 p-4">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <h4 className="text-xs font-bold text-slate-900">分维度得分横向对比 &amp; Diff 差值</h4>
          <div className="flex flex-wrap items-center gap-3 text-[11px] text-slate-600">
            {ranked.map((r, idx) => (
              <span key={r.id} className="inline-flex items-center gap-1.5">
                <span className={`h-2.5 w-2.5 rounded-xs ${SERIES_COLORS[idx % SERIES_COLORS.length]}`} />
                <span className="font-mono">
                  #{idx + 1} {r.model}
                </span>
              </span>
            ))}
          </div>
        </div>

        <div className="space-y-3">
          {allCategories.map((cat) => {
            const scores = ranked.map(
              (r) => r.categories.find((c) => c.category === cat.id)?.score ?? null,
            )
            const validScores = scores.filter((s): s is number => s !== null)
            const maxScore = validScores.length > 0 ? Math.max(...validScores) : 0
            const headDiff =
              ranked.length === 2 && scores[0] !== null && scores[1] !== null
                ? Number((scores[0] - scores[1]).toFixed(1))
                : null

            return (
              <div key={cat.id} className="rounded-lg border border-slate-200/80 bg-white p-3">
                <div className="mb-2 flex items-center justify-between gap-2 text-xs">
                  <span className="font-semibold text-slate-800">{cat.label}</span>
                  {headDiff !== null && (
                    <span
                      className={`rounded-full px-2 py-0.5 font-mono text-[11px] font-semibold ${
                        headDiff > 0
                          ? 'bg-emerald-50 text-emerald-700'
                          : headDiff < 0
                            ? 'bg-rose-50 text-rose-700'
                            : 'bg-slate-100 text-slate-500'
                      }`}
                    >
                      {headDiff > 0 ? `#1 领先 +${headDiff}` : headDiff < 0 ? `#1 落后 ${headDiff}` : '两方持平'}
                    </span>
                  )}
                </div>

                <div className="space-y-1.5">
                  {ranked.map((r, idx) => {
                    const val = scores[idx]
                    const isBest = val !== null && val === maxScore && validScores.some((s) => s !== maxScore)
                    return (
                      <div key={r.id} className="grid grid-cols-[150px_1fr_56px] items-center gap-2 text-[11px]">
                        <span className="truncate font-mono text-slate-600" title={`${r.channel_name ?? ''} ${r.model}`}>
                          #{idx + 1} {r.model}
                        </span>
                        <div className="h-2.5 overflow-hidden rounded-full bg-slate-100">
                          {val !== null && (
                            <div
                              className={`h-full rounded-full transition-all ${SERIES_COLORS[idx % SERIES_COLORS.length]}`}
                              style={{ width: `${Math.max(3, val)}%` }}
                            />
                          )}
                        </div>
                        <span
                          className={`text-right font-mono font-semibold ${
                            isBest ? 'text-emerald-700' : 'text-slate-700'
                          }`}
                        >
                          {val !== null ? `${val} 分` : '未测'}
                        </span>
                      </div>
                    )
                  })}
                </div>
              </div>
            )
          })}
        </div>
      </div>

      {/* 3. 逐题正面对决矩阵 */}
      <div className="overflow-hidden rounded-xl border border-slate-200">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 bg-slate-50 px-3.5 py-2.5">
          <h4 className="text-xs font-bold text-slate-900">
            逐题胜负 Diff 矩阵 ({caseMatrix.length} 题)
          </h4>
          <label className="flex cursor-pointer items-center gap-1.5 text-[11px] font-medium text-slate-700">
            <input
              type="checkbox"
              checked={onlyDiffCases}
              onChange={(e) => setOnlyDiffCases(e.target.checked)}
              className="h-3.5 w-3.5 rounded border-slate-300 text-indigo-600"
            />
            仅看有分差题目
          </label>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-slate-200 bg-white text-slate-600">
              <tr>
                <th className="px-3 py-2 font-medium">维度 / 题目</th>
                {ranked.map((r, idx) => (
                  <th key={r.id} className="px-3 py-2 font-mono font-medium">
                    #{idx + 1} {r.model}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {caseMatrix.map((row) => {
                const rowScores = ranked
                  .map((r) => row.byRun[r.id]?.score)
                  .filter((v): v is number => v !== undefined)
                const hasDiff = new Set(rowScores).size > 1
                return (
                  <tr key={row.case_id} className={hasDiff ? 'bg-amber-50/30' : 'bg-white'}>
                    <td className="px-3 py-2">
                      <div className="text-[10px] text-slate-400">{row.category_label}</div>
                      <div className="font-medium text-slate-800">{row.title}</div>
                    </td>
                    {ranked.map((r) => {
                      const c = row.byRun[r.id]
                      if (!c) {
                        return (
                          <td key={r.id} className="px-3 py-2 text-[11px] text-slate-400">
                            未测
                          </td>
                        )
                      }
                      return (
                        <td key={r.id} className="px-3 py-2" title={c.verdict_note}>
                          <div className="flex items-center gap-1 font-mono">
                            {c.passed ? (
                              <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-emerald-600" />
                            ) : (
                              <XCircle className="h-3.5 w-3.5 shrink-0 text-rose-600" />
                            )}
                            <span
                              className={`font-bold ${
                                c.score >= 85
                                  ? 'text-emerald-700'
                                  : c.score >= 50
                                    ? 'text-amber-700'
                                    : 'text-rose-700'
                              }`}
                            >
                              {c.score}
                            </span>
                            <span className="text-[10px] text-slate-400">{formatMs(c.latency_ms)}</span>
                          </div>
                          <div className="mt-0.5 max-w-[200px] truncate text-[10px] text-slate-500">
                            {c.verdict_note}
                          </div>
                        </td>
                      )
                    })}
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  )
}
