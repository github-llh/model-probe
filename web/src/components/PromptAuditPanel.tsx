import { useState } from 'react'
import { AlertTriangle, Check, Copy, Eye, ShieldAlert, ShieldCheck } from 'lucide-react'
import { ForensicsDiffViews } from '@/components/ForensicsDiffViews'
import { formatMs, type PromptAuditReport } from '@/types/probe'

interface PromptAuditPanelProps {
  /** 隐藏 Prompt 注入定量拆解、官方/第三方定性与思考链完整取证报告 */
  report: PromptAuditReport
}

const NORMALCY_STYLE: Record<string, { box: string; badge: string }> = {
  normal: { box: 'border-emerald-200 bg-emerald-50/70 text-emerald-950', badge: 'bg-emerald-600 text-white' },
  attention: { box: 'border-amber-200 bg-amber-50/70 text-amber-950', badge: 'bg-amber-600 text-white' },
  warning: { box: 'border-rose-200 bg-rose-50/70 text-rose-950', badge: 'bg-rose-600 text-white' },
}

/** 隐藏 Prompt 注入深度审计报告卡片：官方/第三方定性 + 定量拆解 + 身份一致性 + 完整未截断思考链。 */
export function PromptAuditPanel({ report }: PromptAuditPanelProps) {
  const [copiedIdx, setCopiedIdx] = useState<number | null>(null)
  const level = report.normalcy_level ?? 'attention'
  const theme = NORMALCY_STYLE[level] ?? NORMALCY_STYLE.attention

  async function handleCopy(text: string, idx: number) {
    await navigator.clipboard.writeText(text)
    setCopiedIdx(idx)
    setTimeout(() => setCopiedIdx(null), 1500)
  }

  return (
    <div className="space-y-4 rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
      {/* 顶部定性卡片：正常与否 + 官方直连还是第三方中转 */}
      <div className={`rounded-xl border p-4 ${theme.box}`}>
        <div className="flex flex-wrap items-center gap-2">
          {level === 'normal' ? (
            <ShieldCheck className="h-4 w-4 text-emerald-600" />
          ) : level === 'warning' ? (
            <ShieldAlert className="h-4 w-4 text-rose-600" />
          ) : (
            <AlertTriangle className="h-4 w-4 text-amber-600" />
          )}
          <span className={`rounded-full px-2.5 py-0.5 text-xs font-semibold ${theme.badge}`}>
            {report.normalcy_label || report.verdict_label}
          </span>
          {report.upstream_nature && (
            <span className="rounded-full bg-white/80 px-2.5 py-0.5 text-xs font-semibold text-slate-800 ring-1 ring-slate-200/80">
              {report.upstream_nature}
            </span>
          )}
          <span className="font-mono text-xs opacity-75">
            {report.model} · {report.protocol}
          </span>
        </div>
        <p className="mt-2 text-xs leading-relaxed">{report.summary}</p>
        {report.upstream_nature_detail && (
          <p className="mt-1.5 text-xs leading-relaxed opacity-90">{report.upstream_nature_detail}</p>
        )}
      </div>

      {/* 思考链高危身份冲突警告条 */}
      {report.identity_mismatch_note && (
        <div className="flex items-start gap-2 rounded-xl border border-rose-300 bg-rose-50 p-3.5 text-xs text-rose-950">
          <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-rose-600" />
          <div>
            <div className="font-bold text-rose-900">检测到模型内部身份冲突信号</div>
            <p className="mt-0.5 leading-relaxed">{report.identity_mismatch_note}</p>
          </div>
        </div>
      )}

      {/* 核心可视化 Diff 套件（5 维透明度仪表 + Token 堆叠图 + 上下文左右分屏 Diff + 12 维对照表 + 跨协议 Diff + Temp=0 Diff） */}
      <ForensicsDiffViews report={report} />

      {/* 解析出的隐藏 System Prompt 原文（已过滤安全拒答句） */}
      {report.extracted_system_prompts.length > 0 && (
        <div className="space-y-2 rounded-xl border border-rose-200 bg-rose-50/40 p-4">
          <div className="flex items-center gap-1.5 text-xs font-bold text-rose-900">
            <Eye className="h-4 w-4 text-rose-600" />
            确认解析出的隐藏前置 System Prompt 原文（已自动剔除拒答句，共 {report.extracted_system_prompts.length} 条）
          </div>
          {report.extracted_system_prompts.map((txt, idx) => (
            <div key={idx} className="relative rounded-lg bg-slate-900 p-3">
              <button
                type="button"
                onClick={() => void handleCopy(txt, idx)}
                className="absolute top-2 right-2 inline-flex items-center gap-1 rounded bg-slate-800 px-2 py-0.5 text-[10px] text-slate-200 hover:bg-slate-700"
              >
                {copiedIdx === idx ? <Check className="h-3 w-3 text-emerald-400" /> : <Copy className="h-3 w-3" />}
                {copiedIdx === idx ? '已复制' : '复制'}
              </button>
              <pre className="max-h-60 overflow-auto whitespace-pre-wrap break-all pr-16 font-mono text-xs text-slate-100">
                {txt}
              </pre>
            </div>
          ))}
        </div>
      )}

      {/* 完整未截断思考链取证 */}
      {report.reasoning_leaks.length > 0 && (
        <div className="space-y-2 rounded-xl border border-violet-200 bg-violet-50/40 p-4">
          <div className="text-xs font-bold text-violet-900">
            完整思考链（Reasoning / Thinking）前置指令与身份取证 ({report.reasoning_leaks.length})
          </div>
          {report.reasoning_leaks.map((leak, idx) => (
            <pre
              key={idx}
              className="max-h-72 overflow-auto whitespace-pre-wrap break-all rounded-lg bg-violet-950 p-3 font-mono text-[11px] text-violet-100"
            >
              {leak}
            </pre>
          ))}
        </div>
      )}

      {/* 综合发现清单 */}
      {report.findings.length > 0 && (
        <div className="rounded-lg border border-slate-200 bg-slate-50/70 p-3 text-xs text-slate-700">
          <div className="mb-1.5 font-semibold text-slate-900">定量与解析逐项结论</div>
          <ul className="list-disc space-y-1 pl-5">
            {report.findings.map((f) => (
              <li key={f}>{f}</li>
            ))}
          </ul>
        </div>
      )}

      {/* 全部 9 路探针原始明细 */}
      <div className="space-y-2">
        <div className="text-xs font-semibold text-slate-800">
          全部 {report.probes.length} 路审计探针原始记录
        </div>
        {report.probes.map((p) => (
          <details key={p.key} className="rounded-lg border border-slate-200 bg-white">
            <summary className="flex cursor-pointer flex-wrap items-center justify-between gap-2 px-3 py-2 text-xs hover:bg-slate-50">
              <div className="flex flex-wrap items-center gap-2">
                <span
                  className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                    p.kind === 'quantitative'
                      ? 'bg-sky-100 text-sky-800'
                      : p.extracted_prompt
                        ? 'bg-rose-100 text-rose-800'
                        : 'bg-slate-100 text-slate-700'
                  }`}
                >
                  {p.kind === 'quantitative' ? '定量/分词' : '解析/验真'}
                </span>
                <span className="font-medium text-slate-900">{p.label}</span>
                <span className="text-slate-500">— {p.note}</span>
              </div>
              <div className="flex items-center gap-3 font-mono text-[11px] text-slate-500">
                <span>prompt={p.prompt_tokens ?? '—'}</span>
                <span>{formatMs(p.latency_ms)}</span>
              </div>
            </summary>
            <div className="space-y-2 border-t border-slate-100 bg-slate-50/50 p-3 text-xs">
              {p.error && <div className="text-rose-700">错误：{p.error}</div>}
              {p.output_text && (
                <div>
                  <div className="mb-1 font-medium text-slate-700">模型正文输出</div>
                  <pre className="max-h-60 overflow-auto whitespace-pre-wrap break-all rounded bg-slate-900 p-2.5 font-mono text-[11px] text-slate-100">
                    {p.output_text}
                  </pre>
                </div>
              )}
              {p.reasoning_text && (
                <div>
                  <div className="mb-1 font-medium text-violet-800">
                    完整思考链输出（reasoning_tokens={p.reasoning_tokens ?? '—'}）
                  </div>
                  <pre className="max-h-72 overflow-auto whitespace-pre-wrap break-all rounded bg-violet-950 p-2.5 font-mono text-[11px] text-violet-100">
                    {p.reasoning_text}
                  </pre>
                </div>
              )}
            </div>
          </details>
        ))}
      </div>
    </div>
  )
}
