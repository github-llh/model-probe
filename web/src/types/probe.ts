/** 前后端对齐的领域类型、状态展示字典与协议选项常量。 */

export type ProtocolType =
  | 'openai_chat'
  | 'openai_responses'
  | 'anthropic_messages'
  | 'gemini_native'

export type ProbeStatus =
  | 'healthy'
  | 'degraded'
  | 'model_drift'
  | 'auth_failed'
  | 'forbidden'
  | 'quota_exceeded'
  | 'rate_limited'
  | 'model_not_found'
  | 'content_filter'
  | 'upstream_5xx'
  | 'timeout'
  | 'network_error'
  | 'protocol_error'

export type CapabilityName =
  | 'chat'
  | 'stream'
  | 'tools'
  | 'structured_output'
  | 'vision'
  | 'reasoning'
  | 'prompt_cache'

export type CapabilityStatus = 'supported' | 'unsupported' | 'degraded' | 'skipped' | 'error'

export type AlertSeverity = 'info' | 'warning' | 'critical'

export interface RedirectHop {
  status_code: number
  from_url: string
  to_url: string
  server?: string | null
}

export interface NetworkTrace {
  target_url: string
  target_host: string
  target_port: number
  scheme: string
  http_version?: string | null
  dns_ms?: number | null
  dns_records: string[]
  cname_chain: string[]
  resolved_ip?: string | null
  ip_scope: string
  tcp_ms?: number | null
  tls_ms?: number | null
  tls_version?: string | null
  tls_cipher?: string | null
  cert_subject_cn?: string | null
  cert_issuer?: string | null
  cert_san: string[]
  cert_not_after?: string | null
  proxy_used: boolean
  proxy_display?: string | null
  redirect_hops: RedirectHop[]
  final_url?: string | null
  final_host?: string | null
  network_error?: string | null
}

export interface UpstreamFingerprint {
  gateway_kind: string
  gateway_label: string
  confidence: number
  vendor_signals: string[]
  proxy_signals: string[]
  edge_signals: string[]
  key_headers: Record<string, string>
  requested_model: string
  response_model?: string | null
  model_match?: boolean | null
  model_drift_reason?: string | null
  response_id?: string | null
  response_id_shape?: string | null
  system_fingerprint?: string | null
  service_tier?: string | null
  request_id?: string | null
  error_style?: string | null
  inferred_provider_id: string
  inferred_provider_name: string
  inferred_provider_color: string
  attribution_evidences: string[]
  extra_signals: Record<string, unknown>
  verdict_summary: string
}

export interface SseChunkEvent {
  index: number
  elapsed_ms: number
  delta_chars: number
  kind: string
}

export interface LatencyMetrics {
  dns_ms?: number | null
  tcp_ms?: number | null
  tls_ms?: number | null
  ttfb_ms?: number | null
  ttft_ms?: number | null
  reasoning_ttft_ms?: number | null
  total_ms: number
  tps?: number | null
  chunk_count: number
  empty_chunk_count: number
  max_chunk_gap_ms?: number | null
  suspected_fake_stream: boolean
  fake_stream_reason?: string | null
  prompt_tokens?: number | null
  completion_tokens?: number | null
  reasoning_tokens?: number | null
  cached_tokens?: number | null
}

export interface CapabilityResult {
  name: CapabilityName
  label: string
  status: CapabilityStatus
  latency_ms?: number | null
  http_status?: number | null
  detail: string
  evidence: Record<string, unknown>
}

export interface RawEvidence {
  request_method: string
  request_url: string
  request_headers: Record<string, string>
  request_body_preview: string
  response_status?: number | null
  response_headers: Record<string, string>
  response_body_preview: string
  output_preview: string
  reasoning_preview: string
  sse_timeline: SseChunkEvent[]
}

export interface ProbeResult {
  id: string
  created_at: string
  channel_id?: string | null
  channel_name?: string | null
  protocol: ProtocolType
  base_url: string
  model: string
  route_label: string
  status: ProbeStatus
  status_reason: string
  http_status?: number | null
  finish_reason?: string | null
  network: NetworkTrace
  fingerprint: UpstreamFingerprint
  metrics: LatencyMetrics
  capabilities: CapabilityResult[]
  raw: RawEvidence
  alerts_triggered: string[]
}

export interface ChannelPublic {
  id: string
  name: string
  protocol: ProtocolType
  base_url: string
  api_key_masked: string
  has_api_key: boolean
  default_model: string
  models: string[]
  proxy_url_masked?: string | null
  has_proxy: boolean
  custom_headers: Record<string, string>
  notes: string
  monitor_enabled: boolean
  monitor_interval_sec: number
  created_at: string
  updated_at: string
}

export interface ChannelCreatePayload {
  name: string
  protocol: ProtocolType
  base_url: string
  api_key: string
  default_model: string
  models: string[]
  proxy_url?: string | null
  custom_headers: Record<string, string>
  notes: string
  monitor_enabled: boolean
  monitor_interval_sec: number
}

export interface ChannelModelsResponse {
  ok: boolean
  models: string[]
  http_status?: number | null
  latency_ms: number
  error?: string | null
  endpoint_url: string
}

export interface ProxyCompareResponse {
  direct: ProbeResult
  proxied: ProbeResult
  diff_summary: string[]
}

export interface ConcurrencyProbeResponse {
  total_requests: number
  succeeded: number
  rate_limited: number
  failed: number
  success_rate: number
  p50_total_ms?: number | null
  p95_total_ms?: number | null
  p50_ttft_ms?: number | null
  p95_ttft_ms?: number | null
  unique_ips: string[]
  unique_response_models: string[]
  unique_gateways: string[]
  results: ProbeResult[]
}

export interface BatchMatrixResponse {
  run_id: string
  total: number
  healthy: number
  degraded_or_drift: number
  failed: number
  results: ProbeResult[]
}

export interface HistorySummaryItem {
  id: string
  created_at: string
  channel_id?: string | null
  channel_name?: string | null
  protocol: ProtocolType
  base_url: string
  model: string
  route_label: string
  status: ProbeStatus
  status_reason: string
  http_status?: number | null
  resolved_ip?: string | null
  gateway_kind: string
  gateway_label: string
  response_model?: string | null
  model_match?: boolean | null
  ttft_ms?: number | null
  total_ms: number
  tps?: number | null
  suspected_fake_stream: boolean
}

export interface DriftAlertItem {
  id: string
  created_at: string
  channel_id?: string | null
  channel_name?: string | null
  model: string
  severity: AlertSeverity
  alert_type: string
  message: string
  previous_value?: string | null
  current_value?: string | null
  probe_id: string
  acknowledged: boolean
}

export interface ChannelStatusOverview {
  channel: ChannelPublic
  latest_probe?: HistorySummaryItem | null
  uptime_ratio?: number | null
  avg_ttft_ms?: number | null
  avg_total_ms?: number | null
  recent_points: HistorySummaryItem[]
  unacked_alerts: number
}

export interface UpstreamRule {
  id: string
  name: string
  color: string
  priority: number
  enabled: boolean
  is_builtin: boolean
  protocols: ProtocolType[]
  response_id_patterns: string[]
  request_id_patterns: string[]
  header_patterns: Record<string, string>
  host_patterns: string[]
  body_field_names: string[]
  fingerprint_patterns: string[]
  service_tier_values: string[]
  description: string
}

export type UpstreamRuleUpsert = Omit<UpstreamRule, 'id' | 'is_builtin'>

export interface MonitorGroupPublic {
  id: string
  name: string
  channel_id: string
  channel_name: string
  base_url: string
  model: string
  protocols: ProtocolType[]
  interval_sec: number
  enabled: boolean
  notes: string
  created_at: string
  updated_at: string
}

export interface MonitorGroupCreatePayload {
  name: string
  channel_id: string
  model: string
  protocols: ProtocolType[]
  interval_sec: number
  enabled: boolean
  notes: string
}

export interface ProtocolMonitorCard {
  protocol: ProtocolType
  protocol_label: string
  endpoint_hint: string
  current_provider_id: string
  current_provider_name: string
  current_provider_color: string
  since_at?: string | null
  duration_text: string
  response_id?: string | null
  response_id_shape?: string | null
  system_fingerprint?: string | null
  service_tier?: string | null
  evidences: string[]
  latest_status?: ProbeStatus | null
  latest_http_status?: number | null
  latest_latency_ms?: number | null
  latest_probe_id?: string | null
  latest_probe_at?: string | null
  latest_failed: boolean
  latest_error_note?: string | null
}

export interface SwitchChangelogItem {
  id: string
  created_at: string
  group_id: string
  protocol: ProtocolType
  from_provider_id: string
  from_provider_name: string
  from_provider_color: string
  to_provider_id: string
  to_provider_name: string
  to_provider_color: string
  reason: string
  probe_id: string
}

export interface TimelineSlot {
  slot_index: number
  start_at: string
  end_at: string
  state: 'attributed' | 'failed' | 'unclassified' | 'empty'
  provider_id?: string | null
  provider_name?: string | null
  provider_color?: string | null
  probe_count: number
  fail_count: number
  latest_probe_id?: string | null
  avg_latency_ms?: number | null
}

export interface ProtocolTimelineRow {
  protocol: ProtocolType
  protocol_label: string
  slots: TimelineSlot[]
}

export interface LegendEntry {
  provider_id: string
  provider_name: string
  color: string
}

export interface MonitorGroupDashboard {
  group: MonitorGroupPublic
  total_probes_24h: number
  failed_probes_24h: number
  switch_count_24h: number
  latest_probe_at?: string | null
  protocol_cards: ProtocolMonitorCard[]
  changelog: SwitchChangelogItem[]
  timeline_rows: ProtocolTimelineRow[]
  legend: LegendEntry[]
  slot_minutes: number
  total_slots: number
}

export interface BenchmarkCaseResult {
  case_id: string
  category: string
  category_label: string
  title: string
  prompt_preview: string
  expected_summary: string
  actual_output: string
  reasoning_preview: string
  passed: boolean
  score: number
  max_score: number
  verdict_note: string
  latency_ms: number
  ttft_ms?: number | null
  prompt_tokens?: number | null
  completion_tokens?: number | null
  reasoning_tokens?: number | null
  response_model?: string | null
  response_id?: string | null
  inferred_provider_name?: string | null
  http_status?: number | null
  error?: string | null
}

export interface BenchmarkCategorySummary {
  category: string
  category_label: string
  passed: number
  total: number
  score: number
}

export interface BenchmarkRunResult {
  id: string
  created_at: string
  channel_id?: string | null
  channel_name?: string | null
  protocol: ProtocolType
  base_url: string
  model: string
  response_models_seen: string[]
  providers_seen: string[]
  overall_score: number
  grade: string
  passed_cases: number
  total_cases: number
  avg_latency_ms: number
  downgrade_signals: string[]
  categories: BenchmarkCategorySummary[]
  cases: BenchmarkCaseResult[]
}

export interface BenchmarkHistorySummary {
  id: string
  created_at: string
  channel_name?: string | null
  base_url: string
  model: string
  protocol: ProtocolType
  overall_score: number
  grade: string
  passed_cases: number
  total_cases: number
  avg_latency_ms: number
  providers_seen: string[]
  downgrade_signals: string[]
}

export const BENCHMARK_CATEGORY_OPTIONS = [
  { id: 'math_logic', label: '数学与逻辑推理', desc: '小数比较、动态算术与高频字母计数' },
  { id: 'instruction', label: '严格指令遵循', desc: '多约束裸 JSON 与禁词格式校验' },
  { id: 'coding', label: '代码追踪与除错', desc: 'Python 隐蔽陷阱追踪与二分死循环诊断' },
  { id: 'hallucination', label: '抗幻觉与忠实度', desc: '资料提取与未知问题拒绝编造' },
  { id: 'needle', label: '长上下文大海捞针', desc: '动态验证码检测中转截断上下文' },
  { id: 'consistency', label: '链式推理与稳定性', desc: '多步唯一解逻辑排座推理' },
] as const

export const PROTOCOL_OPTIONS: { value: ProtocolType; label: string; hint: string }[] = [
  { value: 'openai_chat', label: 'OpenAI Chat Completions', hint: '/v1/chat/completions' },
  { value: 'openai_responses', label: 'OpenAI Responses API', hint: '/v1/responses' },
  { value: 'anthropic_messages', label: 'Anthropic Messages', hint: '/v1/messages' },
  { value: 'gemini_native', label: 'Google Gemini 原生', hint: '/v1beta/models/:generateContent' },
]

export const EXTRA_CAPABILITY_OPTIONS: { value: CapabilityName; label: string; desc: string }[] = [
  { value: 'tools', label: 'Tool Calling', desc: '函数调用与参数结构' },
  { value: 'structured_output', label: 'JSON Schema', desc: '严格结构化 JSON 输出' },
  { value: 'vision', label: '多模态 Vision', desc: '发送 1×1 PNG 验证识图' },
  { value: 'reasoning', label: 'Reasoning / 思考', desc: '思考内容与推理 Token' },
  { value: 'prompt_cache', label: 'Prompt Caching', desc: '二次长前缀缓存命中' },
]

export const STATUS_META: Record<
  ProbeStatus,
  { label: string; badgeClass: string; dotClass: string; barClass: string }
> = {
  healthy: {
    label: '健康',
    badgeClass: 'bg-emerald-50 text-emerald-700 ring-1 ring-emerald-200',
    dotClass: 'bg-emerald-500',
    barClass: 'bg-emerald-500 hover:bg-emerald-600',
  },
  degraded: {
    label: '降级 / 慢',
    badgeClass: 'bg-amber-50 text-amber-700 ring-1 ring-amber-200',
    dotClass: 'bg-amber-500',
    barClass: 'bg-amber-400 hover:bg-amber-500',
  },
  model_drift: {
    label: '模型漂移',
    badgeClass: 'bg-purple-50 text-purple-700 ring-1 ring-purple-200',
    dotClass: 'bg-purple-500',
    barClass: 'bg-purple-500 hover:bg-purple-600',
  },
  auth_failed: {
    label: '鉴权失败 401',
    badgeClass: 'bg-rose-50 text-rose-700 ring-1 ring-rose-200',
    dotClass: 'bg-rose-500',
    barClass: 'bg-rose-500 hover:bg-rose-600',
  },
  forbidden: {
    label: '无权限/风控 403',
    badgeClass: 'bg-rose-50 text-rose-700 ring-1 ring-rose-200',
    dotClass: 'bg-rose-500',
    barClass: 'bg-rose-500 hover:bg-rose-600',
  },
  quota_exceeded: {
    label: '余额/额度耗尽',
    badgeClass: 'bg-orange-50 text-orange-700 ring-1 ring-orange-200',
    dotClass: 'bg-orange-500',
    barClass: 'bg-orange-500 hover:bg-orange-600',
  },
  rate_limited: {
    label: '限流 429',
    badgeClass: 'bg-amber-50 text-amber-800 ring-1 ring-amber-300',
    dotClass: 'bg-amber-600',
    barClass: 'bg-amber-500 hover:bg-amber-600',
  },
  model_not_found: {
    label: '模型不存在 404',
    badgeClass: 'bg-rose-50 text-rose-700 ring-1 ring-rose-200',
    dotClass: 'bg-rose-500',
    barClass: 'bg-rose-400 hover:bg-rose-500',
  },
  content_filter: {
    label: '内容审查拦截',
    badgeClass: 'bg-fuchsia-50 text-fuchsia-700 ring-1 ring-fuchsia-200',
    dotClass: 'bg-fuchsia-500',
    barClass: 'bg-fuchsia-500 hover:bg-fuchsia-600',
  },
  upstream_5xx: {
    label: '上游故障 5xx',
    badgeClass: 'bg-red-50 text-red-700 ring-1 ring-red-200',
    dotClass: 'bg-red-600',
    barClass: 'bg-red-600 hover:bg-red-700',
  },
  timeout: {
    label: '请求超时',
    badgeClass: 'bg-red-50 text-red-700 ring-1 ring-red-200',
    dotClass: 'bg-red-500',
    barClass: 'bg-red-500 hover:bg-red-600',
  },
  network_error: {
    label: '网络/TLS 失败',
    badgeClass: 'bg-slate-100 text-slate-700 ring-1 ring-slate-300',
    dotClass: 'bg-slate-500',
    barClass: 'bg-slate-500 hover:bg-slate-600',
  },
  protocol_error: {
    label: '协议不兼容',
    badgeClass: 'bg-rose-50 text-rose-700 ring-1 ring-rose-200',
    dotClass: 'bg-rose-500',
    barClass: 'bg-rose-500 hover:bg-rose-600',
  },
}

export function formatMs(value?: number | null): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—'
  if (value >= 1000) return `${(value / 1000).toFixed(2)}s`
  return `${Math.round(value)}ms`
}

export function formatTimeShort(iso: string): string {
  try {
    const d = new Date(iso)
    return d.toLocaleString('zh-CN', {
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
      hour12: false,
    })
  } catch {
    return iso
  }
}
