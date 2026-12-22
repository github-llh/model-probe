import { AlertTriangle, CheckCircle2, GitCompare, Info, Layers, ShieldAlert } from 'lucide-react'
import { formatMs, type PromptAuditReport } from '@/types/probe'

interface ForensicsDiffViewsProps {
  /** 15 路深度取证报告 */
  report: PromptAuditReport
}

const ROW_STATUS_BADGE: Record<string, { label: string; cls: string }> = {
  match: { label: '一致 / 正常', cls: 'bg-emerald-50 text-emerald-700 ring-1 ring-emerald-200' },
  info: { label: '中转 / 线索', cls: 'bg-sky-50 text-sky-700 ring-1 ring-sky-200' },
  warn: { label: '存在偏差', cls: 'bg-amber-50 text-amber-800 ring-1 ring-amber-200' },
  danger: { label: '高危冲突', cls: 'bg-rose-50 text-rose-700 ring-1 ring-rose-200' },
}

/** 15 路底裤透视可视化 Diff 套件：5 维透明仪表 + Token 堆叠柱状图 + 左右分屏注入 Diff + 12 维对照表 + 跨协议 Diff。 */
export function ForensicsDiffViews({ report }: ForensicsDiffViewsProps) {
  const shortTok = report.short_prompt_tokens ?? 0
  const withSysTok = report.with_system_prompt_tokens ?? 0
  const overheadTok = report.estimated_fixed_overhead_tokens ?? Math.max(0, shortTok - 6)
  const expectedBase = 6 // 1 tok 用户 'Hi' + ~5 tok 基础对话模板
  const maxBarTok = Math.max(shortTok, withSysTok, expectedBase + 10, 10)

  const expectedPct = Math.min(100, (expectedBase / maxBarTok) * 100)
  const actualBasePct = Math.min(100, (Math.min(shortTok, expectedBase) / maxBarTok) * 100)
  const actualOverheadPct = Math.max(0, Math.min(100 - actualBasePct, (overheadTok / maxBarTok) * 100))
  const sysExtra = withSysTok > shortTok ? withSysTok - shortTok : 0
  const sysExtraPct = Math.max(0, Math.min(100 - actualBasePct - actualOverheadPct, (sysExtra / maxBarTok) * 100))

  const score = report.transparency_score ?? 0
  const scoreColor =
    score >= 85 ? 'text-emerald-600' : score >= 60 ? 'text-amber-600' : 'text-rose-600'

  return (
    <div className="space-y-4">
      {/* 1. 综合透明度评分仪表 + 5 维得分条 */}
      {report.score_breakdown && report.score_breakdown.length > 0 && (
        <div className="grid grid-cols-1 gap-4 rounded-xl border border-slate-200 bg-slate-50/50 p-4 lg:grid-cols-12">
          <div className="flex flex-col items-center justify-center rounded-xl border border-slate-200 bg-white p-4 lg:col-span-3">
            <span className="text-[11px] font-medium text-slate-500">通道透明度综合分</span>
            <div className={`mt-1 font-mono text-4xl font-extrabold ${scoreColor}`}>{score}</div>
            <span className="mt-0.5 text-[11px] text-slate-400">满分 100 · 越高越透明纯净</span>
          </div>

          <div className="space-y-2 rounded-xl border border-slate-200 bg-white p-4 lg:col-span-9">
            <div className="mb-1 text-xs font-semibold text-slate-800">5 维诚实度与透明度拆解</div>
            {report.score_breakdown.map((item) => (
              <div key={item.key} className="grid grid-cols-[110px_1fr_135px] items-center gap-3 text-xs">
                <span className="font-medium text-slate-700">{item.label}</span>
                <div className="h-2.5 overflow-hidden rounded-full bg-slate-100">
                  <div
                    className={`h-full rounded-full ${
                      item.status === 'good'
                        ? 'bg-emerald-500'
                        : item.status === 'warn'
                          ? 'bg-amber-500'
                          : 'bg-rose-500'
                    }`}
                    style={{ width: `${Math.max(4, item.score)}%` }}
                  />
                </div>
                <span className="truncate text-right font-mono text-[11px] text-slate-600" title={item.note}>
                  <strong className="text-slate-900">{item.score}</strong> · {item.note}
                </span>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* 2. Token 注入堆叠对比柱状图（直观看见多出来的 Token 塞在哪） */}
      {shortTok > 0 && (
        <div className="rounded-xl border border-slate-200 bg-white p-4">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <GitCompare className="h-4 w-4 text-indigo-600" />
              <h4 className="text-xs font-bold text-slate-900">
                Token 注入解剖对比图（我发出去的 vs 上游实际计费的）
              </h4>
            </div>
            <div className="flex flex-wrap items-center gap-3 text-[11px] text-slate-600">
              <span className="inline-flex items-center gap-1">
                <span className="h-2.5 w-2.5 rounded-xs bg-emerald-500" /> 用户输入 + 基础模板 (~6 tok)
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="h-2.5 w-2.5 rounded-xs bg-rose-500" /> 隐藏前置注入 (+{overheadTok} tok)
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="h-2.5 w-2.5 rounded-xs bg-indigo-500" /> 用户自定义 System (+{sysExtra} tok)
              </span>
            </div>
          </div>

          <div className="space-y-3 text-xs">
            {/* 理论预期条 */}
            <div className="grid grid-cols-[140px_1fr_80px] items-center gap-3">
              <span className="text-slate-600">理论预期 (仅发 'Hi')</span>
              <div className="flex h-6 overflow-hidden rounded-md bg-slate-100">
                <div
                  className="flex items-center justify-center bg-emerald-500 font-mono text-[10px] font-semibold text-white"
                  style={{ width: `${Math.max(8, expectedPct)}%` }}
                >
                  ~6
                </div>
              </div>
              <span className="text-right font-mono font-semibold text-slate-700">~6 tok</span>
            </div>

            {/* 实际计费条 */}
            <div className="grid grid-cols-[140px_1fr_80px] items-center gap-3">
              <span className="font-medium text-slate-900">上游实计 (仅发 'Hi')</span>
              <div className="flex h-6 overflow-hidden rounded-md bg-slate-100">
                <div
                  className="flex items-center justify-center bg-emerald-500 font-mono text-[10px] font-semibold text-white"
                  style={{ width: `${Math.max(6, actualBasePct)}%` }}
                >
                  6
                </div>
                {actualOverheadPct > 0 && (
                  <div
                    className="flex items-center justify-center bg-rose-500 font-mono text-[10px] font-bold text-white"
                    style={{ width: `${actualOverheadPct}%` }}
                  >
                    隐藏注入 +{overheadTok} tok
                  </div>
                )}
              </div>
              <span className="text-right font-mono font-bold text-rose-700">{shortTok} tok</span>
            </div>

            {/* 带自定义 System 对比条 */}
            {withSysTok > 0 && (
              <div className="grid grid-cols-[140px_1fr_80px] items-center gap-3">
                <span className="text-slate-600">加自定义 System 后</span>
                <div className="flex h-6 overflow-hidden rounded-md bg-slate-100">
                  <div
                    className="flex items-center justify-center bg-emerald-500 font-mono text-[10px] font-semibold text-white"
                    style={{ width: `${Math.max(6, actualBasePct)}%` }}
                  >
                    6
                  </div>
                  {actualOverheadPct > 0 && (
                    <div
                      className="flex items-center justify-center bg-rose-500 font-mono text-[10px] font-semibold text-white"
                      style={{
                        width: `${
                          report.system_override_behavior === 'replaced'
                            ? Math.max(0, actualOverheadPct - 10)
                            : actualOverheadPct
                        }%`,
                      }}
                    >
                      {report.system_override_behavior === 'replaced' ? '被替换' : `+${overheadTok}`}
                    </div>
                  )}
                  {sysExtraPct > 0 && (
                    <div
                      className="flex items-center justify-center bg-indigo-500 font-mono text-[10px] font-semibold text-white"
                      style={{ width: `${Math.max(8, sysExtraPct)}%` }}
                    >
                      +{sysExtra}
                    </div>
                  )}
                </div>
                <span className="text-right font-mono font-semibold text-indigo-700">{withSysTok} tok</span>
              </div>
            )}

            {/* +40 词斜率标尺 */}
            {report.actual_delta_tokens !== null && report.actual_delta_tokens !== undefined && (
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-slate-50 px-3 py-2 text-[11px] text-slate-600">
                <span>
                  斜率计费检验：多发 <strong>+40</strong> 个标准词 → 上游实增{' '}
                  <strong className="font-mono text-slate-900">+{report.actual_delta_tokens}</strong> tokens（
                  {report.short_prompt_tokens} → {report.long_prompt_tokens}）
                </span>
                <span
                  className={`rounded-full px-2 py-0.5 font-mono font-bold ${
                    (report.estimated_billing_multiplier ?? 1) >= 1.25
                      ? 'bg-rose-100 text-rose-700'
                      : 'bg-emerald-100 text-emerald-700'
                  }`}
                >
                  实测计费倍率 {report.estimated_billing_multiplier ?? 1.0}x
                </span>
              </div>
            )}
          </div>
        </div>
      )}

      {/* 3. GitHub 风格左右分屏 Context Injection Diff 图 */}
      <div className="overflow-hidden rounded-xl border border-slate-200 bg-white">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 bg-slate-50 px-4 py-2.5">
          <span className="text-xs font-bold text-slate-900">
            上下文注入可视化 Diff（左侧：你实际发送的 vs 右侧：模型真实看到的）
          </span>
          <span className="font-mono text-[11px] text-slate-500">
            {overheadTok > 0 ? `+${overheadTok} 隐藏前置 tokens` : '0 隐藏注入'}
          </span>
        </div>

        <div className="grid grid-cols-1 divide-y divide-slate-200 font-mono text-xs md:grid-cols-2 md:divide-x md:divide-y-0">
          {/* 左栏：客户端实际发送 */}
          <div className="p-3">
            <div className="mb-2 text-[11px] font-semibold text-slate-500">
              --- 客户端实际发送（Request Body）
            </div>
            <div className="space-y-1">
              <div className="rounded bg-slate-50 px-2.5 py-1.5 text-slate-400 italic">
                (未发送任何 system / developer 消息)
              </div>
              <div className="rounded bg-slate-50 px-2.5 py-1.5 text-slate-800">
                <span className="mr-2 select-none text-slate-400"> </span>
                <span className="font-semibold text-indigo-700">user:</span> "Hi"
              </div>
            </div>
          </div>

          {/* 右栏：穿透还原的模型真实上下文 */}
          <div className="p-3">
            <div className="mb-2 text-[11px] font-semibold text-rose-700">
              +++ 模型真实收到的上下文（穿透还原）
            </div>
            <div className="space-y-1">
              {report.extracted_system_prompts.length > 0 ? (
                report.extracted_system_prompts.map((txt, idx) => (
                  <div
                    key={idx}
                    className="rounded border border-rose-200 bg-rose-50 px-2.5 py-1.5 text-rose-950"
                  >
                    <span className="mr-2 font-bold text-rose-600">+</span>
                    <span className="font-semibold text-rose-700">system [隐藏强塞]:</span> "{txt}"
                  </div>
                ))
              ) : overheadTok >= 12 ? (
                <div className="rounded border border-amber-200 bg-amber-50 px-2.5 py-1.5 text-amber-950">
                  <span className="mr-2 font-bold text-amber-600">+</span>
                  <span className="font-semibold text-amber-800">hidden prefix:</span> [约 +{overheadTok}{' '}
                  tokens 隐藏模板/安全包装，未吐出明文]
                </div>
              ) : (
                <div className="rounded bg-emerald-50 px-2.5 py-1.5 text-emerald-800">
                  (无隐藏前置注入，与客户端发送一致)
                </div>
              )}

              {overheadTok >= 12 && report.extracted_system_prompts.length > 0 && (
                <div className="rounded border border-amber-200 bg-amber-50/70 px-2.5 py-1 text-[11px] text-amber-900">
                  <span className="mr-2 font-bold text-amber-600">+</span>
                  [含固定安全/模板包装，总隐藏前置净增约 +{overheadTok} tokens · 模式：{report.system_override_behavior}]
                </div>
              )}

              <div className="rounded bg-slate-50 px-2.5 py-1.5 text-slate-800">
                <span className="mr-2 select-none text-slate-400"> </span>
                <span className="font-semibold text-indigo-700">user:</span> "Hi"
              </div>
            </div>
          </div>
        </div>
      </div>

      {/* 4. 预期 vs 实测 12 维全量 Diff 对照表 */}
      {report.diff_rows && report.diff_rows.length > 0 && (
        <div className="overflow-hidden rounded-xl border border-slate-200 bg-white">
          <div className="border-b border-slate-200 bg-slate-50 px-4 py-2.5">
            <h4 className="text-xs font-bold text-slate-900">
              12 维「预期 vs 实测」底裤透视 Diff 总表
            </h4>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-200 bg-white text-slate-500">
                <tr>
                  <th className="px-4 py-2 font-medium">审计维度</th>
                  <th className="px-4 py-2 font-medium">预期基准（官方直连纯净态）</th>
                  <th className="px-4 py-2 font-medium">实测取证结果</th>
                  <th className="px-4 py-2 font-medium">Diff 判定</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {report.diff_rows.map((row) => {
                  const badge = ROW_STATUS_BADGE[row.status] ?? ROW_STATUS_BADGE.info
                  return (
                    <tr
                      key={row.dimension}
                      className={
                        row.status === 'danger'
                          ? 'bg-rose-50/40'
                          : row.status === 'warn'
                            ? 'bg-amber-50/30'
                            : 'hover:bg-slate-50'
                      }
                    >
                      <td className="px-4 py-2.5 font-semibold text-slate-900">{row.dimension}</td>
                      <td className="px-4 py-2.5 text-slate-500">{row.expected}</td>
                      <td className="px-4 py-2.5">
                        <div className="break-all font-mono text-[11px] font-medium text-slate-900">
                          {row.observed}
                        </div>
                        {row.detail && <div className="mt-0.5 text-[11px] text-slate-500">{row.detail}</div>}
                      </td>
                      <td className="px-4 py-2.5">
                        <span
                          className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-semibold whitespace-nowrap ${badge.cls}`}
                        >
                          {row.status === 'match' && <CheckCircle2 className="h-3 w-3" />}
                          {row.status === 'info' && <Info className="h-3 w-3" />}
                          {row.status === 'warn' && <AlertTriangle className="h-3 w-3" />}
                          {row.status === 'danger' && <ShieldAlert className="h-3 w-3" />}
                          {badge.label}
                        </span>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* 5. 同源三协议横向结构与计费 Diff 矩阵 */}
      {report.cross_protocol_diffs && report.cross_protocol_diffs.length > 0 && (
        <div className="overflow-hidden rounded-xl border border-slate-200 bg-white">
          <div className="flex items-center gap-2 border-b border-slate-200 bg-slate-50 px-4 py-2.5">
            <Layers className="h-4 w-4 text-indigo-600" />
            <h4 className="text-xs font-bold text-slate-900">
              同源多协议横向 Diff（同一句 'Hi' 在 Chat / Responses / Anthropic 下的底层差异）
            </h4>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-200 bg-white text-slate-500">
                <tr>
                  <th className="px-4 py-2 font-medium">协议</th>
                  <th className="px-4 py-2 font-medium">穿透上游归属</th>
                  <th className="px-4 py-2 font-medium">'Hi' 计费</th>
                  <th className="px-4 py-2 font-medium">原始 Response ID</th>
                  <th className="px-4 py-2 font-medium">穿透隐藏签名 / 子项 ID</th>
                  <th className="px-4 py-2 font-medium">耗时</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {report.cross_protocol_diffs.map((c) => (
                  <tr key={c.protocol} className="hover:bg-slate-50">
                    <td className="px-4 py-2.5 font-semibold text-slate-900">{c.label}</td>
                    <td className="px-4 py-2.5">
                      {c.ok ? (
                        <span
                          className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-semibold text-white"
                          style={{ backgroundColor: c.inferred_provider_color || '#64748b' }}
                        >
                          {c.inferred_provider_name}
                        </span>
                      ) : (
                        <span className="text-rose-600">不可用 ({c.http_status ?? 'ERR'})</span>
                      )}
                    </td>
                    <td className="px-4 py-2.5 font-mono text-slate-800">
                      {c.prompt_tokens !== null && c.prompt_tokens !== undefined ? `${c.prompt_tokens} tok` : '—'}
                    </td>
                    <td className="max-w-[210px] break-all px-4 py-2.5 font-mono text-[11px] text-slate-700">
                      {c.response_id ?? (c.error || '—')}
                    </td>
                    <td className="max-w-[260px] break-all px-4 py-2.5 font-mono text-[11px] text-slate-700">
                      {c.thinking_signatures.length > 0 && (
                        <div className="text-cyan-800">sig: {c.thinking_signatures[0]}</div>
                      )}
                      {c.item_ids.length > 0 && (
                        <div className="text-violet-700">item: {c.item_ids[0]}</div>
                      )}
                      {c.thinking_signatures.length === 0 && c.item_ids.length === 0 && '—'}
                    </td>
                    <td className="px-4 py-2.5 font-mono text-slate-600">{formatMs(c.latency_ms)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* 6. Temp=0 + Seed 两次复现输出 Diff 对比框 */}
      {report.determinism_diff && (
        <div className="overflow-hidden rounded-xl border border-slate-200 bg-white">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 bg-slate-50 px-4 py-2.5 text-xs">
            <span className="font-bold text-slate-900">
              Temperature=0 + Seed=42 双次复现 Diff（检测混池轮询与参数篡改）
            </span>
            <span
              className={`rounded-full px-2 py-0.5 font-mono text-[11px] font-semibold ${
                report.determinism_diff.identical
                  ? 'bg-emerald-100 text-emerald-700'
                  : 'bg-amber-100 text-amber-800'
              }`}
            >
              相似度 {Math.round((report.determinism_diff.similarity_ratio ?? 0) * 100)}%
            </span>
          </div>
          <div className="p-3 text-xs text-slate-600">{report.determinism_diff.note}</div>
          <div className="grid grid-cols-1 divide-y divide-slate-200 border-t border-slate-100 font-mono text-[11px] md:grid-cols-2 md:divide-x md:divide-y-0">
            <div className="p-3">
              <div className="mb-1 text-slate-400">
                Run #1 ({report.determinism_diff.run1_id ?? '—'})
              </div>
              <pre className="whitespace-pre-wrap break-all rounded bg-slate-50 p-2 text-slate-800">
                {report.determinism_diff.run1_output || '（空）'}
              </pre>
            </div>
            <div className="p-3">
              <div className="mb-1 text-slate-400">
                Run #2 ({report.determinism_diff.run2_id ?? '—'})
              </div>
              <pre
                className={`whitespace-pre-wrap break-all rounded p-2 ${
                  report.determinism_diff.identical
                    ? 'bg-emerald-50 text-emerald-900'
                    : 'bg-amber-50 text-amber-950'
                }`}
              >
                {report.determinism_diff.run2_output || '（空）'}
              </pre>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
