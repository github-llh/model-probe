import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Cpu,
  Globe,
  Laptop,
  Lock,
  Route,
  Server,
  ShieldAlert,
} from 'lucide-react'
import { formatMs, type ProbeResult } from '@/types/probe'

interface UpstreamTraceBarProps {
  /** 完整探测结果，用于渲染逐跳上游去向拓扑与指纹信号 */
  result: ProbeResult
}

/** 上游去向透视拓扑条：逐跳展示 本地 -> 代理 -> DNS/IP -> TLS 证书 -> 重定向 -> 网关指纹 -> 实际模型。 */
export function UpstreamTraceBar({ result }: UpstreamTraceBarProps) {
  const { network, fingerprint } = result
  const hasDrift = fingerprint.model_match === false

  return (
    <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Route className="h-4 w-4 text-indigo-600" />
          <h3 className="text-sm font-semibold text-slate-900">上游去向与链路透视</h3>
          <span className="rounded-md bg-slate-100 px-2 py-0.5 font-mono text-xs text-slate-600">
            置信度 {Math.round(fingerprint.confidence * 100)}%
          </span>
        </div>
        <span className="text-xs text-slate-500">{fingerprint.verdict_summary}</span>
      </div>

      {/* 横向链路拓扑节点 */}
      <div className="flex flex-wrap items-stretch gap-2">
        {/* 节点 1：本地入口 / 代理出口 */}
        <div className="flex min-w-[140px] flex-1 flex-col justify-between rounded-lg border border-slate-200 bg-slate-50/70 p-2.5">
          <div className="flex items-center gap-1.5 text-xs font-medium text-slate-600">
            <Laptop className="h-3.5 w-3.5 text-slate-500" />
            <span>{network.proxy_used ? '代理出口' : '本地直连'}</span>
          </div>
          <div className="mt-1.5 truncate font-mono text-xs font-semibold text-slate-900" title={network.proxy_display ?? '直连'}>
            {network.proxy_used ? network.proxy_display : 'Direct Egress'}
          </div>
          <div className="mt-1 text-[11px] text-slate-500">
            协议：{network.http_version ?? network.scheme.toUpperCase()}
          </div>
        </div>

        <div className="hidden items-center text-slate-300 md:flex">
          <ArrowRight className="h-4 w-4" />
        </div>

        {/* 节点 2：DNS / CNAME / 目标 IP */}
        <div className="flex min-w-[175px] flex-1 flex-col justify-between rounded-lg border border-slate-200 bg-slate-50/70 p-2.5">
          <div className="flex items-center justify-between text-xs font-medium text-slate-600">
            <span className="flex items-center gap-1.5">
              <Globe className="h-3.5 w-3.5 text-sky-600" />
              DNS &amp; 目标 IP
            </span>
            <span className="font-mono text-[11px] text-slate-400">{formatMs(network.dns_ms)}</span>
          </div>
          <div className="mt-1.5 truncate font-mono text-xs font-semibold text-slate-900" title={network.resolved_ip ?? network.target_host}>
            {network.proxy_used ? '由代理端解析' : network.resolved_ip ?? '解析失败'}
          </div>
          <div className="mt-1 truncate text-[11px] text-slate-500" title={network.cname_chain.join(' → ') || network.target_host}>
            {network.cname_chain.length > 0
              ? `CNAME: ${network.cname_chain[0]}`
              : `${network.target_host}:${network.target_port} (${network.ip_scope})`}
          </div>
        </div>

        <div className="hidden items-center text-slate-300 md:flex">
          <ArrowRight className="h-4 w-4" />
        </div>

        {/* 节点 3：TLS 证书与重定向 */}
        <div className="flex min-w-[175px] flex-1 flex-col justify-between rounded-lg border border-slate-200 bg-slate-50/70 p-2.5">
          <div className="flex items-center justify-between text-xs font-medium text-slate-600">
            <span className="flex items-center gap-1.5">
              <Lock className="h-3.5 w-3.5 text-emerald-600" />
              TLS / 证书线索
            </span>
            <span className="font-mono text-[11px] text-slate-400">{formatMs(network.tls_ms)}</span>
          </div>
          <div className="mt-1.5 truncate font-mono text-xs font-semibold text-slate-900" title={network.cert_subject_cn ?? ''}>
            {network.scheme === 'https'
              ? network.cert_subject_cn ?? (network.proxy_used ? '代理隧道加密' : '无证书摘要')
              : '明文 HTTP'}
          </div>
          <div className="mt-1 truncate text-[11px] text-slate-500" title={network.cert_issuer ?? ''}>
            {network.redirect_hops.length > 0
              ? `重定向 ${network.redirect_hops.length} 跳 → ${network.final_host ?? ''}`
              : network.cert_issuer ?? (network.tls_version ?? '未获取 TLS 版本')}
          </div>
        </div>

        <div className="hidden items-center text-slate-300 md:flex">
          <ArrowRight className="h-4 w-4" />
        </div>

        {/* 节点 4：上游网关与推断算力归属 */}
        <div className="flex min-w-[200px] flex-1 flex-col justify-between rounded-lg border border-indigo-200 bg-indigo-50/40 p-2.5">
          <div className="flex items-center justify-between gap-1 text-xs font-medium text-indigo-700">
            <span className="flex items-center gap-1.5">
              <Server className="h-3.5 w-3.5" />
              网关 / 推断算力上游
            </span>
          </div>
          <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
            <span
              className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-semibold text-white"
              style={{ backgroundColor: fingerprint.inferred_provider_color || '#64748b' }}
            >
              {fingerprint.inferred_provider_name || '未判定'}
            </span>
            <span className="text-[11px] text-slate-600">{fingerprint.gateway_label}</span>
          </div>
          <div className="mt-1 truncate font-mono text-[11px] text-slate-500" title={fingerprint.response_id ?? fingerprint.request_id ?? ''}>
            {fingerprint.response_id_shape
              ? `ID ${fingerprint.response_id_shape}${fingerprint.service_tier ? ` · tier ${fingerprint.service_tier}` : ''}`
              : fingerprint.request_id
                ? `req: ${fingerprint.request_id}`
                : '无 ID 形态线索'}
          </div>
        </div>

        <div className="hidden items-center text-slate-300 md:flex">
          <ArrowRight className="h-4 w-4" />
        </div>

        {/* 节点 5：实际命中模型一致性 */}
        <div
          className={`flex min-w-[185px] flex-1 flex-col justify-between rounded-lg border p-2.5 ${
            hasDrift
              ? 'border-purple-300 bg-purple-50/60'
              : fingerprint.model_match
                ? 'border-emerald-200 bg-emerald-50/40'
                : 'border-slate-200 bg-slate-50/70'
          }`}
        >
          <div className="flex items-center justify-between text-xs font-medium text-slate-700">
            <span className="flex items-center gap-1.5">
              <Cpu className="h-3.5 w-3.5 text-slate-600" />
              实际返回模型
            </span>
            {hasDrift ? (
              <ShieldAlert className="h-3.5 w-3.5 text-purple-600" />
            ) : fingerprint.model_match ? (
              <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600" />
            ) : null}
          </div>
          <div className="mt-1.5 truncate font-mono text-xs font-semibold text-slate-900" title={fingerprint.response_model ?? ''}>
            {fingerprint.response_model ?? '未返回 model 字段'}
          </div>
          <div className="mt-1 truncate text-[11px] text-slate-600" title={fingerprint.model_drift_reason ?? ''}>
            {hasDrift
              ? `漂移！请求 ${fingerprint.requested_model}`
              : fingerprint.system_fingerprint
                ? `fp: ${fingerprint.system_fingerprint}`
                : `请求: ${fingerprint.requested_model}`}
          </div>
        </div>
      </div>

      {/* 信号标签与重定向详情 */}
      {(fingerprint.attribution_evidences.length > 0 ||
        fingerprint.vendor_signals.length > 0 ||
        fingerprint.proxy_signals.length > 0 ||
        fingerprint.edge_signals.length > 0 ||
        fingerprint.error_style ||
        network.redirect_hops.length > 0) && (
        <div className="mt-3 flex flex-wrap gap-1.5 border-t border-slate-100 pt-3">
          {fingerprint.attribution_evidences.map((sig) => (
            <span
              key={`a-${sig}`}
              className="rounded-md bg-indigo-50 px-2 py-0.5 text-[11px] font-medium text-indigo-700 ring-1 ring-indigo-200/80"
            >
              归属依据：{sig}
            </span>
          ))}
          {fingerprint.vendor_signals.map((sig) => (
            <span
              key={`v-${sig}`}
              className="rounded-md bg-emerald-50 px-2 py-0.5 text-[11px] text-emerald-700 ring-1 ring-emerald-200/70"
            >
              厂商特征：{sig}
            </span>
          ))}
          {fingerprint.proxy_signals.map((sig) => (
            <span
              key={`p-${sig}`}
              className="rounded-md bg-amber-50 px-2 py-0.5 text-[11px] text-amber-800 ring-1 ring-amber-200/70"
            >
              中转线索：{sig}
            </span>
          ))}
          {fingerprint.edge_signals.map((sig) => (
            <span
              key={`e-${sig}`}
              className="rounded-md bg-sky-50 px-2 py-0.5 text-[11px] text-sky-700 ring-1 ring-sky-200/70"
            >
              边缘节点：{sig}
            </span>
          ))}
          {fingerprint.error_style && (
            <span className="rounded-md bg-rose-50 px-2 py-0.5 text-[11px] text-rose-700 ring-1 ring-rose-200/70">
              错误格式：{fingerprint.error_style}
            </span>
          )}
        </div>
      )}

      {/* 模型漂移 / 突变告警高亮条 */}
      {(hasDrift || result.alerts_triggered.length > 0) && (
        <div className="mt-3 flex items-start gap-2 rounded-lg border border-purple-200 bg-purple-50 px-3 py-2 text-xs text-purple-900">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-purple-600" />
          <div className="space-y-0.5">
            {hasDrift && fingerprint.model_drift_reason && (
              <p className="font-medium">{fingerprint.model_drift_reason}</p>
            )}
            {result.alerts_triggered.map((alert) => (
              <p key={alert}>触发告警：{alert}</p>
            ))}
          </div>
        </div>
      )}

      {/* 关键指纹响应头速览 */}
      {Object.keys(fingerprint.key_headers).length > 0 && (
        <div className="mt-3 border-t border-slate-100 pt-2.5">
          <div className="mb-1.5 text-[11px] font-medium text-slate-500">命中的关键上游响应头</div>
          <div className="flex flex-wrap gap-1.5">
            {Object.entries(fingerprint.key_headers).map(([k, v]) => (
              <span
                key={k}
                className="inline-flex max-w-full items-center gap-1 rounded bg-slate-100 px-2 py-0.5 font-mono text-[11px] text-slate-700"
              >
                <span className="font-semibold text-slate-900">{k}:</span>
                <span className="truncate max-w-[260px]" title={v}>
                  {v}
                </span>
              </span>
            ))}
          </div>
        </div>
      )}
    </div>
  )
}
