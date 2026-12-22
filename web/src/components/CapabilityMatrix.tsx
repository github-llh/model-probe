import { CheckCircle2, HelpCircle, MinusCircle, Sparkles, XCircle } from 'lucide-react'
import { formatMs, type CapabilityResult, type CapabilityStatus } from '@/types/probe'

interface CapabilityMatrixProps {
  /** 本次探测执行的所有能力探针结果 */
  capabilities: CapabilityResult[]
}

const CAP_STYLE: Record<CapabilityStatus, { label: string; cls: string }> = {
  supported: { label: '支持', cls: 'border-emerald-200 bg-emerald-50/50 text-emerald-800' },
  degraded: { label: '部分/降级', cls: 'border-amber-200 bg-amber-50/60 text-amber-800' },
  unsupported: { label: '不支持', cls: 'border-slate-200 bg-slate-50 text-slate-600' },
  skipped: { label: '跳过', cls: 'border-slate-200 bg-slate-50/50 text-slate-400' },
  error: { label: '异常', cls: 'border-rose-200 bg-rose-50/60 text-rose-800' },
}

function CapIcon({ status }: { status: CapabilityStatus }) {
  if (status === 'supported') return <CheckCircle2 className="h-4 w-4 text-emerald-600" />
  if (status === 'degraded') return <HelpCircle className="h-4 w-4 text-amber-600" />
  if (status === 'error') return <XCircle className="h-4 w-4 text-rose-600" />
  return <MinusCircle className="h-4 w-4 text-slate-400" />
}

/** 能力探针矩阵：展示基础对话、SSE 流式与高阶能力探针结果。 */
export function CapabilityMatrix({ capabilities }: CapabilityMatrixProps) {
  if (capabilities.length === 0) return null

  return (
    <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
      <div className="mb-3 flex items-center gap-2">
        <Sparkles className="h-4 w-4 text-indigo-600" />
        <h3 className="text-sm font-semibold text-slate-900">协议与模型能力矩阵</h3>
      </div>

      <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
        {capabilities.map((cap) => {
          const style = CAP_STYLE[cap.status] ?? CAP_STYLE.error
          return (
            <div key={cap.name} className={`rounded-lg border p-3 ${style.cls}`}>
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-1.5 font-medium text-xs">
                  <CapIcon status={cap.status} />
                  <span>{cap.label}</span>
                </div>
                <div className="flex items-center gap-1.5 text-[11px]">
                  <span className="font-mono opacity-75">{formatMs(cap.latency_ms)}</span>
                  <span className="rounded bg-white/70 px-1.5 py-0.5 font-medium">{style.label}</span>
                </div>
              </div>
              <p className="mt-1.5 text-[11px] leading-relaxed opacity-90">{cap.detail}</p>
            </div>
          )
        })}
      </div>
    </div>
  )
}
