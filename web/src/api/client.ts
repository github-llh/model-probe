/** 后端 REST 与 SSE 实时流式探测 API 客户端。 */

import type {
  BatchMatrixResponse,
  BenchmarkBankInfo,
  BenchmarkCaseResult,
  BenchmarkHistorySummary,
  BenchmarkPkTargetPayload,
  BenchmarkRunResult,
  CapabilityName,
  ChannelCreatePayload,
  ChannelModelsResponse,
  ChannelPublic,
  ChannelStatusOverview,
  ConcurrencyProbeResponse,
  CustomBenchmarkCase,
  CustomBenchmarkCaseCreate,
  DriftAlertItem,
  HistorySummaryItem,
  LeaderboardEntry,
  MonitorGroupCreatePayload,
  MonitorGroupDashboard,
  MonitorGroupPublic,
  ProbeResult,
  PromptAuditHistorySummary,
  PromptAuditReport,
  ProtocolType,
  ProxyCompareResponse,
  SwitchChangelogItem,
  UpstreamRule,
  UpstreamRuleUpsert,
} from '@/types/probe'

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(url, {
    ...init,
    headers: {
      'Content-Type': 'application/json',
      ...(init?.headers ?? {}),
    },
  })
  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`
    try {
      const errData = (await resp.json()) as { detail?: string }
      if (errData.detail) detail = errData.detail
    } catch {
      const txt = await resp.text()
      if (txt) detail = txt.slice(0, 200)
    }
    throw new Error(detail)
  }
  return (await resp.json()) as T
}

export const api = {
  listChannels: () => requestJson<ChannelPublic[]>('/api/channels'),

  createChannel: (payload: ChannelCreatePayload) =>
    requestJson<ChannelPublic>('/api/channels', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  updateChannel: (id: string, payload: Partial<ChannelCreatePayload>) =>
    requestJson<ChannelPublic>(`/api/channels/${id}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),

  deleteChannel: (id: string) =>
    requestJson<{ ok: boolean }>(`/api/channels/${id}`, { method: 'DELETE' }),

  refreshChannelModels: (id: string) =>
    requestJson<ChannelModelsResponse>(`/api/channels/${id}/models`, { method: 'POST' }),

  fetchAdhocModels: (payload: {
    channel_id?: string | null
    protocol?: ProtocolType
    base_url?: string
    api_key?: string
    proxy_url?: string | null
    custom_headers?: Record<string, string>
  }) =>
    requestJson<ChannelModelsResponse>('/api/probes/models', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  quickProbe: (payload: {
    channel_id?: string | null
    protocol?: ProtocolType
    base_url?: string
    api_key?: string
    model: string
    proxy_url?: string | null
    custom_headers?: Record<string, string>
    timeout_sec?: number
    stream?: boolean
    deep_penetrate?: boolean
    capabilities?: CapabilityName[]
    save_history?: boolean
  }) =>
    requestJson<ProbeResult>('/api/probes/quick', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  /** 通过 SSE 实时消费单点深检进度事件，并在结束后返回完整 ProbeResult。 */
  async quickProbeStream(
    payload: {
      channel_id?: string | null
      protocol?: ProtocolType
      base_url?: string
      api_key?: string
      model: string
      proxy_url?: string | null
      custom_headers?: Record<string, string>
      timeout_sec?: number
      stream?: boolean
      deep_penetrate?: boolean
      capabilities?: CapabilityName[]
      save_history?: boolean
    },
    onStage: (stage: string, data: Record<string, unknown>) => void,
    signal?: AbortSignal,
  ): Promise<ProbeResult> {
    const resp = await fetch('/api/probes/quick/stream', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      signal,
    })
    if (!resp.ok || !resp.body) {
      let msg = `HTTP ${resp.status}`
      try {
        const err = (await resp.json()) as { detail?: string }
        if (err.detail) msg = err.detail
      } catch {
        // 保持默认状态码文本
      }
      throw new Error(msg)
    }

    const reader = resp.body.getReader()
    const decoder = new TextDecoder()
    let buffer = ''
    let finalResult: ProbeResult | null = null

    while (true) {
      const { value, done } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      const blocks = buffer.split('\n\n')
      buffer = blocks.pop() ?? ''

      for (const block of blocks) {
        let evName = 'message'
        let dataLine = ''
        for (const line of block.split('\n')) {
          if (line.startsWith('event:')) evName = line.slice(6).trim()
          else if (line.startsWith('data:')) dataLine += line.slice(5).trim()
        }
        if (!dataLine) continue
        const parsed = JSON.parse(dataLine) as Record<string, unknown>
        if (evName === 'result') {
          finalResult = parsed as unknown as ProbeResult
        } else if (evName === 'error') {
          throw new Error(String(parsed.message ?? '探测异常'))
        } else {
          onStage(evName, parsed)
        }
      }
    }

    if (!finalResult) {
      throw new Error('探测流意外结束，未返回最终结果')
    }
    return finalResult
  },

  compareProxy: (payload: {
    channel_id?: string | null
    protocol?: ProtocolType
    base_url?: string
    api_key?: string
    model: string
    proxy_url: string
    custom_headers?: Record<string, string>
    timeout_sec?: number
    stream?: boolean
    deep_penetrate?: boolean
    capabilities?: CapabilityName[]
  }) =>
    requestJson<ProxyCompareResponse>('/api/probes/compare-proxy', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  concurrencyProbe: (payload: {
    channel_id?: string | null
    protocol?: ProtocolType
    base_url?: string
    api_key?: string
    model: string
    proxy_url?: string | null
    custom_headers?: Record<string, string>
    concurrency: number
    timeout_sec?: number
    stream?: boolean
  }) =>
    requestJson<ConcurrencyProbeResponse>('/api/probes/concurrency', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  batchMatrix: (payload: {
    targets: {
      channel_id?: string | null
      channel_name?: string | null
      protocol?: ProtocolType
      base_url?: string
      api_key?: string
      model: string
      proxy_url?: string | null
      custom_headers?: Record<string, string>
    }[]
    concurrency: number
    timeout_sec?: number
    stream?: boolean
    deep_penetrate?: boolean
    capabilities?: CapabilityName[]
    save_history?: boolean
  }) =>
    requestJson<BatchMatrixResponse>('/api/probes/batch', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  auditHiddenPrompt: (payload: {
    channel_id?: string | null
    protocol?: ProtocolType
    base_url?: string
    api_key?: string
    model: string
    proxy_url?: string | null
    custom_headers?: Record<string, string>
    timeout_sec?: number
  }) =>
    requestJson<PromptAuditReport>('/api/probes/audit-prompt', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  listPromptAuditHistory: (limit = 30) =>
    requestJson<PromptAuditHistorySummary[]>(`/api/probes/audit-prompt/history?limit=${limit}`),

  getPromptAuditDetail: (id: string) =>
    requestJson<PromptAuditReport>(`/api/probes/audit-prompt/${id}`),

  deletePromptAudit: (id: string) =>
    requestJson<{ ok: boolean }>(`/api/probes/audit-prompt/${id}`, { method: 'DELETE' }),

  listHistory: (params?: { channel_id?: string; limit?: number }) => {
    const qs = new URLSearchParams()
    if (params?.channel_id) qs.set('channel_id', params.channel_id)
    if (params?.limit) qs.set('limit', String(params.limit))
    const suffix = qs.toString() ? `?${qs.toString()}` : ''
    return requestJson<HistorySummaryItem[]>(`/api/history${suffix}`)
  },

  getProbeDetail: (probeId: string) => requestJson<ProbeResult>(`/api/history/${probeId}`),

  getStatusOverview: (points = 30) =>
    requestJson<ChannelStatusOverview[]>(`/api/status/overview?points=${points}`),

  listAlerts: (onlyUnacked = false) =>
    requestJson<DriftAlertItem[]>(`/api/alerts?only_unacked=${onlyUnacked}`),

  ackAlert: (alertId: string) =>
    requestJson<{ ok: boolean }>(`/api/alerts/${alertId}/ack`, { method: 'POST' }),

  ackAllAlerts: () => requestJson<{ acknowledged: number }>('/api/alerts/ack-all', { method: 'POST' }),

  // 上游归属规则
  listRules: () => requestJson<UpstreamRule[]>('/api/rules'),
  createRule: (payload: UpstreamRuleUpsert) =>
    requestJson<UpstreamRule>('/api/rules', { method: 'POST', body: JSON.stringify(payload) }),
  updateRule: (id: string, payload: UpstreamRuleUpsert) =>
    requestJson<UpstreamRule>(`/api/rules/${id}`, { method: 'PUT', body: JSON.stringify(payload) }),
  deleteRule: (id: string) =>
    requestJson<{ ok: boolean }>(`/api/rules/${id}`, { method: 'DELETE' }),
  resetBuiltinRules: () =>
    requestJson<UpstreamRule[]>('/api/rules/reset-builtin', { method: 'POST' }),

  // 通用多协议上游切换监控组
  listMonitors: () => requestJson<MonitorGroupPublic[]>('/api/monitors'),
  createMonitor: (payload: MonitorGroupCreatePayload) =>
    requestJson<MonitorGroupPublic>('/api/monitors', { method: 'POST', body: JSON.stringify(payload) }),
  updateMonitor: (id: string, payload: Partial<MonitorGroupCreatePayload>) =>
    requestJson<MonitorGroupPublic>(`/api/monitors/${id}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),
  deleteMonitor: (id: string) =>
    requestJson<{ ok: boolean }>(`/api/monitors/${id}`, { method: 'DELETE' }),
  getMonitorDashboard: (id: string, hours = 24, slotMinutes = 10) =>
    requestJson<MonitorGroupDashboard>(
      `/api/monitors/${id}/dashboard?hours=${hours}&slot_minutes=${slotMinutes}`,
    ),
  probeMonitorNow: (id: string, hours = 24, slotMinutes = 10) =>
    requestJson<MonitorGroupDashboard>(
      `/api/monitors/${id}/probe-now?hours=${hours}&slot_minutes=${slotMinutes}`,
      { method: 'POST' },
    ),
  recomputeMonitor: (id: string, hours = 24, slotMinutes = 10) =>
    requestJson<MonitorGroupDashboard>(
      `/api/monitors/${id}/recompute?hours=${hours}&slot_minutes=${slotMinutes}`,
      { method: 'POST' },
    ),
  patchSwitchEvent: (eventId: string, userNote: string) =>
    requestJson<SwitchChangelogItem>(`/api/monitors/switches/${eventId}`, {
      method: 'PATCH',
      body: JSON.stringify({ user_note: userNote }),
    }),
  deleteSwitchEvent: (eventId: string) =>
    requestJson<{ ok: boolean }>(`/api/monitors/switches/${eventId}`, { method: 'DELETE' }),

  // 模型智力检测、可扩展多领域题库与远程同步
  getBenchmarkBank: () => requestJson<BenchmarkBankInfo>('/api/benchmarks/bank'),
  createBankCase: (payload: CustomBenchmarkCaseCreate) =>
    requestJson<CustomBenchmarkCase>('/api/benchmarks/bank/cases', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  updateBankCase: (id: string, payload: CustomBenchmarkCaseCreate) =>
    requestJson<CustomBenchmarkCase>(`/api/benchmarks/bank/cases/${id}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),
  deleteBankCase: (id: string) =>
    requestJson<{ ok: boolean }>(`/api/benchmarks/bank/cases/${id}`, { method: 'DELETE' }),
  importBankPack: (payload: {
    url?: string
    pack_id?: string
    pack_name?: string
    cases?: CustomBenchmarkCaseCreate[]
  }) =>
    requestJson<CustomBenchmarkCase[]>('/api/benchmarks/bank/import', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  listBenchmarkHistory: (limit = 40) =>
    requestJson<BenchmarkHistorySummary[]>(`/api/benchmarks/history?limit=${limit}`),
  getBenchmarkLeaderboard: (params?: { sort_by?: string; model_filter?: string; limit?: number }) => {
    const qs = new URLSearchParams()
    if (params?.sort_by) qs.set('sort_by', params.sort_by)
    if (params?.model_filter) qs.set('model_filter', params.model_filter)
    if (params?.limit) qs.set('limit', String(params.limit))
    const suffix = qs.toString() ? `?${qs.toString()}` : ''
    return requestJson<LeaderboardEntry[]>(`/api/benchmarks/leaderboard${suffix}`)
  },
  runBenchmarkPk: (payload: {
    targets: BenchmarkPkTargetPayload[]
    categories: string[]
    needle_context_chars?: number
    max_tokens?: number
    timeout_sec?: number
    save_history?: boolean
  }) =>
    requestJson<BenchmarkRunResult[]>('/api/benchmarks/pk', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  getBenchmarkDetail: (id: string) => requestJson<BenchmarkRunResult>(`/api/benchmarks/${id}`),
  deleteBenchmarkRun: (id: string) =>
    requestJson<{ ok: boolean }>(`/api/benchmarks/${id}`, { method: 'DELETE' }),

  async runBenchmarkStream(
    payload: {
      channel_id?: string | null
      protocol?: ProtocolType
      base_url?: string
      api_key?: string
      model: string
      proxy_url?: string | null
      categories: string[]
      needle_context_chars: number
      max_tokens?: number
      include_custom_cases?: boolean
      timeout_sec?: number
      save_history?: boolean
    },
    callbacks: {
      onCaseStart?: (info: { index: number; total: number; title: string; category_label: string }) => void
      onCaseDone?: (item: BenchmarkCaseResult) => void
    },
    signal?: AbortSignal,
  ): Promise<BenchmarkRunResult> {
    const resp = await fetch('/api/benchmarks/run/stream', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      signal,
    })
    if (!resp.ok || !resp.body) {
      let msg = `HTTP ${resp.status}`
      try {
        const err = (await resp.json()) as { detail?: string }
        if (err.detail) msg = err.detail
      } catch {
        // 保持默认错误文本
      }
      throw new Error(msg)
    }
    const reader = resp.body.getReader()
    const decoder = new TextDecoder()
    let buffer = ''
    let finalRes: BenchmarkRunResult | null = null

    while (true) {
      const { value, done } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      const blocks = buffer.split('\n\n')
      buffer = blocks.pop() ?? ''
      for (const block of blocks) {
        let evName = 'message'
        let dataLine = ''
        for (const line of block.split('\n')) {
          if (line.startsWith('event:')) evName = line.slice(6).trim()
          else if (line.startsWith('data:')) dataLine += line.slice(5).trim()
        }
        if (!dataLine) continue
        const parsed = JSON.parse(dataLine) as Record<string, unknown>
        if (evName === 'case_start') {
          callbacks.onCaseStart?.(
            parsed as { index: number; total: number; title: string; category_label: string },
          )
        } else if (evName === 'case_done') {
          callbacks.onCaseDone?.(parsed as unknown as BenchmarkCaseResult)
        } else if (evName === 'result') {
          finalRes = parsed as unknown as BenchmarkRunResult
        } else if (evName === 'error') {
          throw new Error(String(parsed.message ?? '评测异常'))
        }
      }
    }
    if (!finalRes) throw new Error('智力评测流意外中断，未返回最终结果')
    return finalRes
  },
}
