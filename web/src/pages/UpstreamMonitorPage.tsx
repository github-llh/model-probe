import { useCallback, useEffect, useState } from 'react'
import {
  AlertTriangle,
  ArrowRight,
  Clock,
  Download,
  ExternalLink,
  Info,
  Loader2,
  Play,
  Plus,
  RefreshCw,
  Settings2,
  Trash2,
} from 'lucide-react'
import { api } from '@/api/client'
import {
  formatMs,
  formatTimeShort,
  PROTOCOL_OPTIONS,
  type ChannelPublic,
  type MonitorGroupDashboard,
  type MonitorGroupPublic,
  type ProbeResult,
  type ProtocolType,
  type UpstreamRule,
} from '@/types/probe'

interface UpstreamMonitorPageProps {
  channels: ChannelPublic[]
  rules: UpstreamRule[]
  onInspect: (result: ProbeResult) => void
  onOpenRulesConfig: () => void
  onDataChanged: () => void
}

/** 通用多协议上游切换监控看板（支持任意渠道、任意模型与自定义归属规则，不写死特定厂商）。 */
export function UpstreamMonitorPage({
  channels,
  rules,
  onInspect,
  onOpenRulesConfig,
  onDataChanged,
}: UpstreamMonitorPageProps) {
  const [groups, setGroups] = useState<MonitorGroupPublic[]>([])
  const [selectedGroupId, setSelectedGroupId] = useState<string>('')
  const [dashboard, setDashboard] = useState<MonitorGroupDashboard | null>(null)
  const [loadingDash, setLoadingDash] = useState(false)
  const [probingNow, setProbingNow] = useState(false)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)

  // 新建监控组表单
  const [showCreator, setShowCreator] = useState(false)
  const [newName, setNewName] = useState('')
  const [newChannelId, setNewChannelId] = useState('')
  const [newModel, setNewModel] = useState('')
  const [newProtocols, setNewProtocols] = useState<ProtocolType[]>([
    'openai_chat',
    'openai_responses',
    'anthropic_messages',
  ])
  const [newInterval, setNewInterval] = useState(600)
  const [newNotes, setNewNotes] = useState('')
  const [creating, setCreating] = useState(false)

  const loadGroups = useCallback(async () => {
    try {
      const list = await api.listMonitors()
      setGroups(list)
      setSelectedGroupId((prev) => {
        if (prev && list.some((g) => g.id === prev)) return prev
        return list[0]?.id ?? ''
      })
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : '加载监控组失败')
    }
  }, [])

  const loadDashboard = useCallback(async (gid: string) => {
    if (!gid) {
      setDashboard(null)
      return
    }
    setLoadingDash(true)
    setErrorMsg(null)
    try {
      const d = await api.getMonitorDashboard(gid, 24, 10)
      setDashboard(d)
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : '加载监控看板失败')
    } finally {
      setLoadingDash(false)
    }
  }, [])

  useEffect(() => {
    void loadGroups()
  }, [loadGroups])

  useEffect(() => {
    if (selectedGroupId) {
      void loadDashboard(selectedGroupId)
    } else {
      setDashboard(null)
    }
  }, [selectedGroupId, loadDashboard])

  useEffect(() => {
    if (!newChannelId && channels.length > 0) {
      setNewChannelId(channels[0].id)
      if (!newModel && channels[0].default_model) {
        setNewModel(channels[0].default_model)
      }
    }
  }, [channels, newChannelId, newModel])

  function toggleProtocol(p: ProtocolType) {
    setNewProtocols((prev) =>
      prev.includes(p) ? (prev.length > 1 ? prev.filter((x) => x !== p) : prev) : [...prev, p],
    )
  }

  async function handleCreateGroup(e: React.FormEvent) {
    e.preventDefault()
    if (!newName.trim() || !newChannelId || !newModel.trim()) {
      setErrorMsg('请填写监控组名称、绑定渠道与目标模型')
      return
    }
    setCreating(true)
    setErrorMsg(null)
    try {
      const created = await api.createMonitor({
        name: newName.trim(),
        channel_id: newChannelId,
        model: newModel.trim(),
        protocols: newProtocols,
        interval_sec: newInterval,
        enabled: true,
        notes: newNotes.trim(),
      })
      setShowCreator(false)
      setNewName('')
      setNewNotes('')
      await loadGroups()
      setSelectedGroupId(created.id)
      // 创建完成后自动发起首轮全协议探测，立即看到实时归属
      setProbingNow(true)
      try {
        const dash = await api.probeMonitorNow(created.id, 24, 10)
        setDashboard(dash)
        onDataChanged()
      } finally {
        setProbingNow(false)
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : '创建监控组失败')
    } finally {
      setCreating(false)
    }
  }

  async function handleProbeNow() {
    if (!selectedGroupId) return
    setProbingNow(true)
    setErrorMsg(null)
    try {
      const dash = await api.probeMonitorNow(selectedGroupId, 24, 10)
      setDashboard(dash)
      onDataChanged()
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : '立即探测失败')
    } finally {
      setProbingNow(false)
    }
  }

  async function handleDeleteGroup(gid: string) {
    await api.deleteMonitor(gid)
    await loadGroups()
    onDataChanged()
  }

  async function handleOpenProbeById(probeId?: string | null) {
    if (!probeId) return
    try {
      const detail = await api.getProbeDetail(probeId)
      onInspect(detail)
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : '加载探测详情失败')
    }
  }

  const enabledRules = rules.filter((r) => r.enabled)

  return (
    <div className="space-y-5">
      {/* 顶部监控组切换与新建工具栏 */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white px-4 py-3 shadow-xs">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-xs font-semibold text-slate-700">监控目标：</span>
          {groups.length === 0 ? (
            <span className="text-xs text-slate-400">尚未创建上游切换监控组</span>
          ) : (
            <div className="flex flex-wrap gap-1.5">
              {groups.map((g) => (
                <button
                  key={g.id}
                  type="button"
                  onClick={() => setSelectedGroupId(g.id)}
                  className={`rounded-lg px-3 py-1.5 text-xs font-medium transition-colors ${
                    selectedGroupId === g.id
                      ? 'bg-slate-900 text-white'
                      : 'bg-slate-100 text-slate-700 hover:bg-slate-200'
                  }`}
                >
                  {g.name}
                  <span className="ml-1.5 font-mono text-[10px] opacity-75">{g.model}</span>
                </button>
              ))}
            </div>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={onOpenRulesConfig}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <Settings2 className="h-3.5 w-3.5" />
            归属规则 ({enabledRules.length})
          </button>
          <button
            type="button"
            onClick={() => setShowCreator((v) => !v)}
            className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-indigo-700"
          >
            <Plus className="h-3.5 w-3.5" />
            新建监控组
          </button>
        </div>
      </div>

      {errorMsg && (
        <div className="flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-800">
          <AlertTriangle className="h-4 w-4 shrink-0 text-rose-600" />
          <span>{errorMsg}</span>
        </div>
      )}

      {/* 新建监控组表单 */}
      {showCreator && (
        <form
          onSubmit={handleCreateGroup}
          className="space-y-4 rounded-xl border border-indigo-200 bg-white p-5 shadow-xs"
        >
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-semibold text-slate-900">新建多协议上游切换监控组</h3>
            <button
              type="button"
              onClick={() => setShowCreator(false)}
              className="text-xs text-slate-500 hover:text-slate-800"
            >
              收起
            </button>
          </div>

          {channels.length === 0 ? (
            <p className="rounded-lg bg-amber-50 p-3 text-xs text-amber-800">
              请先前往「渠道与规则」添加一个渠道（包含 Base URL 和 API Key），再创建监控组。
            </p>
          ) : (
            <>
              <div className="grid grid-cols-1 gap-3.5 md:grid-cols-12">
                <div className="md:col-span-4">
                  <label className="mb-1 block text-xs font-medium text-slate-700">监控看板名称</label>
                  <input
                    type="text"
                    value={newName}
                    onChange={(e) => setNewName(e.target.value)}
                    placeholder="例如：OpenDesign 上游切换监控"
                    className="w-full rounded-lg border border-slate-200 px-3 py-2 text-xs"
                  />
                </div>
                <div className="md:col-span-3">
                  <label className="mb-1 block text-xs font-medium text-slate-700">绑定渠道</label>
                  <select
                    value={newChannelId}
                    onChange={(e) => {
                      setNewChannelId(e.target.value)
                      const ch = channels.find((c) => c.id === e.target.value)
                      if (ch?.default_model) setNewModel(ch.default_model)
                    }}
                    className="w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs"
                  >
                    {channels.map((ch) => (
                      <option key={ch.id} value={ch.id}>
                        {ch.name}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="md:col-span-3">
                  <label className="mb-1 block text-xs font-medium text-slate-700">目标模型</label>
                  <input
                    type="text"
                    value={newModel}
                    onChange={(e) => setNewModel(e.target.value)}
                    placeholder="如 deepseek-v4.1-flash-1214 / gpt-4o"
                    className="w-full rounded-lg border border-slate-200 px-3 py-2 font-mono text-xs"
                  />
                </div>
                <div className="md:col-span-2">
                  <label className="mb-1 block text-xs font-medium text-slate-700">巡检周期(秒)</label>
                  <input
                    type="number"
                    min={30}
                    max={86400}
                    value={newInterval}
                    onChange={(e) => setNewInterval(Number(e.target.value) || 600)}
                    className="w-full rounded-lg border border-slate-200 px-3 py-2 font-mono text-xs"
                  />
                </div>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-xs font-medium text-slate-700">并行监控协议：</span>
                  {PROTOCOL_OPTIONS.map((opt) => {
                    const checked = newProtocols.includes(opt.value)
                    return (
                      <button
                        key={opt.value}
                        type="button"
                        onClick={() => toggleProtocol(opt.value)}
                        className={`rounded-full px-3 py-1 text-xs transition-colors ${
                          checked
                            ? 'bg-indigo-50 font-medium text-indigo-700 ring-1 ring-indigo-300'
                            : 'bg-slate-100 text-slate-600 hover:bg-slate-200'
                        }`}
                      >
                        {checked ? '✓ ' : '+ '}
                        {opt.label}
                      </button>
                    )
                  })}
                </div>

                <button
                  type="submit"
                  disabled={creating}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-60"
                >
                  {creating ? <Loader2 className="h-4 w-4 animate-spin" /> : <Plus className="h-4 w-4" />}
                  创建并立即探测
                </button>
              </div>
            </>
          )}
        </form>
      )}

      {/* 空态引导 */}
      {!dashboard && !loadingDash && (
        <div className="rounded-2xl border border-dashed border-slate-300 bg-white p-10 text-center">
          <h3 className="text-base font-semibold text-slate-900">开始监控任意中转/网关的上游切换</h3>
          <p className="mx-auto mt-2 max-w-xl text-xs leading-relaxed text-slate-500">
            不写死任何单一厂商。你可以绑定任意渠道和模型，同时探测 Chat Completions、Responses、Anthropic
            Messages 与 Gemini 协议，基于可配置的客户端特征规则自动追踪「当前上游归属」「持续时长」「切换记录
            Changelog」与「近 24 小时多协议时间轴」。
          </p>
          <button
            type="button"
            onClick={() => setShowCreator(true)}
            className="mt-4 inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-700"
          >
            <Plus className="h-4 w-4" />
            立即新建首个监控组
          </button>
        </div>
      )}

      {/* 完整监控大盘 */}
      {dashboard && (
        <div className="space-y-5">
          {/* 顶部看板标题与 24h 汇总 */}
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div>
              <div className="flex flex-wrap items-center gap-2.5">
                <h2 className="text-2xl font-bold tracking-tight text-slate-900">
                  {dashboard.group.name}
                </h2>
                <span className="rounded-md bg-slate-100 px-2 py-0.5 font-mono text-xs text-slate-700">
                  {dashboard.group.model}
                </span>
              </div>
              <p className="mt-1 text-xs text-slate-500">
                每 {Math.round(dashboard.group.interval_sec / 60) || 1} 分钟探测{' '}
                <code className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-slate-700">
                  {dashboard.group.model}
                </code>{' '}
                的 {dashboard.protocol_cards.map((c) => c.protocol_label).join('、')}，依据可配置客户端特征规则自动推断算力上游归属。
              </p>
            </div>

            <div className="flex flex-col items-end gap-2">
              <div className="text-xs text-slate-600">
                近 24 小时：<strong className="font-mono text-slate-900">{dashboard.total_probes_24h}</strong> 次探测 ·{' '}
                <strong className="font-mono text-rose-600">{dashboard.failed_probes_24h}</strong> 次失败 ·{' '}
                <strong className="font-mono text-indigo-700">{dashboard.switch_count_24h}</strong> 次切换
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={handleProbeNow}
                  disabled={probingNow}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-60"
                >
                  {probingNow ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
                  {probingNow ? '多协议并行探测中...' : '立即全协议探测'}
                </button>
                <button
                  type="button"
                  onClick={() => void loadDashboard(dashboard.group.id)}
                  disabled={loadingDash}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-700 hover:bg-slate-50"
                >
                  <RefreshCw className={`h-3.5 w-3.5 ${loadingDash ? 'animate-spin' : ''}`} />
                  刷新
                </button>
                <a
                  href={`/api/monitors/${dashboard.group.id}/export/state`}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-600 hover:bg-slate-50"
                >
                  <Download className="h-3.5 w-3.5" />
                  state.json
                </a>
                <a
                  href={`/api/monitors/${dashboard.group.id}/export/history`}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-600 hover:bg-slate-50"
                >
                  <Download className="h-3.5 w-3.5" />
                  history.json
                </a>
                <button
                  type="button"
                  onClick={() => handleDeleteGroup(dashboard.group.id)}
                  className="rounded-lg border border-rose-200 bg-white p-1.5 text-rose-600 hover:bg-rose-50"
                  title="删除监控组"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </div>
            </div>
          </div>

          {/* 透明判定边界声明条 */}
          <div className="flex items-center gap-2 rounded-xl border border-slate-200 bg-white/80 px-4 py-2.5 text-xs text-slate-500">
            <Info className="h-4 w-4 shrink-0 text-slate-400" />
            <span>
              独立客户端观测：上游归属基于响应 ID 形态、指纹与响应头特征推断，非官方确认；单次探测失败不等于上游故障，失败时保留上次有效归属且不误报切换。
            </span>
          </div>

          {/* 多协议状态卡片（对标图 1 的 3 列高清晰度卡片） */}
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
            {dashboard.protocol_cards.map((card) => (
              <div
                key={card.protocol}
                className={`flex flex-col justify-between rounded-2xl border bg-white p-5 shadow-xs transition-colors ${
                  card.latest_failed ? 'border-rose-300 ring-1 ring-rose-100' : 'border-slate-200'
                }`}
              >
                <div>
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <div className="text-sm font-bold text-slate-900">{card.protocol_label}</div>
                      <div className="font-mono text-xs text-slate-400">{card.endpoint_hint}</div>
                    </div>
                    <span
                      className="inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-xs font-semibold"
                      style={{
                        backgroundColor: `${card.current_provider_color}18`,
                        color: card.current_provider_color,
                      }}
                    >
                      <span
                        className="h-2 w-2 rounded-full"
                        style={{ backgroundColor: card.current_provider_color }}
                      />
                      {card.current_provider_name}
                    </span>
                  </div>

                  {/* 持续时长 */}
                  <div className="mt-3 flex items-center gap-1.5 text-xs text-slate-600">
                    <Clock className="h-3.5 w-3.5 text-slate-400" />
                    {card.since_at ? (
                      <span>
                        自 {formatTimeShort(card.since_at)} 起 ·{' '}
                        <strong className="font-semibold text-slate-800">{card.duration_text}</strong>
                      </span>
                    ) : (
                      <span>尚无有效观测，点击右上角「立即全协议探测」开始采样</span>
                    )}
                  </div>

                  {/* 客户端关键特征行：ID 形态 / 指纹 / tier / 耗时 */}
                  <div className="mt-4 flex flex-wrap items-center gap-x-4 gap-y-1.5 border-t border-slate-100 pt-3 text-xs text-slate-600">
                    <span>
                      ID{' '}
                      <strong className="font-mono text-slate-900">
                        {card.response_id_shape ?? '—'}
                      </strong>
                    </span>
                    {card.system_fingerprint && (
                      <span>
                        指纹{' '}
                        <strong className="font-mono text-slate-900" title={card.system_fingerprint}>
                          {card.system_fingerprint.slice(0, 10)}…
                        </strong>
                      </span>
                    )}
                    {card.service_tier && (
                      <span>
                        tier <strong className="font-mono text-slate-900">{card.service_tier}</strong>
                      </span>
                    )}
                    <span>
                      耗时{' '}
                      <strong className="font-mono text-slate-900">
                        {formatMs(card.latest_latency_ms)}
                      </strong>
                    </span>
                  </div>

                  {card.evidences.length > 0 && (
                    <div className="mt-2 flex flex-wrap gap-1">
                      {card.evidences.slice(0, 3).map((ev) => (
                        <span
                          key={ev}
                          className="rounded bg-slate-100 px-1.5 py-0.5 text-[11px] text-slate-600"
                        >
                          {ev}
                        </span>
                      ))}
                    </div>
                  )}

                  {/* Sticky 失败提醒（不覆盖上次判定） */}
                  {card.latest_failed && (
                    <div className="mt-3 rounded-lg bg-rose-50 px-3 py-2 text-xs leading-relaxed text-rose-700">
                      本次探测失败（不代表上游故障）：{card.latest_error_note ?? '未知异常'}，已保留上次判定
                    </div>
                  )}
                </div>

                {card.latest_probe_id && (
                  <div className="mt-3 flex items-center justify-between border-t border-slate-100 pt-2.5 text-[11px] text-slate-400">
                    <span>最近采样：{card.latest_probe_at ? formatTimeShort(card.latest_probe_at) : '—'}</span>
                    <button
                      type="button"
                      onClick={() => handleOpenProbeById(card.latest_probe_id)}
                      className="inline-flex items-center gap-1 font-medium text-indigo-600 hover:underline"
                    >
                      报文证据
                      <ExternalLink className="h-3 w-3" />
                    </button>
                  </div>
                )}
              </div>
            ))}
          </div>

          {/* 下方双栏：左 Changelog 切换记录 + 右 24h 多协议色块时间轴与判定依据 */}
          <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
            {/* 左栏：切换记录 CHANGELOG */}
            <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs lg:col-span-5">
              <div className="mb-4 flex items-center justify-between">
                <div>
                  <div className="text-[11px] font-semibold tracking-wider text-slate-400 uppercase">
                    CHANGELOG
                  </div>
                  <h3 className="text-base font-bold text-slate-900">上游切换记录</h3>
                </div>
                <span className="font-mono text-xs text-slate-400">
                  {dashboard.changelog.length} 条
                </span>
              </div>

              {dashboard.changelog.length === 0 ? (
                <div className="rounded-xl bg-slate-50 p-6 text-center text-xs text-slate-500">
                  当前监控窗口内暂未检测到上游归属切换。每当某条协议的推断上游发生变化时，会自动记录于此。
                </div>
              ) : (
                <div className="space-y-4">
                  {dashboard.changelog.map((ev) => (
                    <div key={ev.id} className="border-b border-slate-100 pb-3.5 last:border-none last:pb-0">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-mono text-xs text-slate-500">
                          {formatTimeShort(ev.created_at)}
                        </span>
                        <span className="rounded bg-slate-100 px-2 py-0.5 font-mono text-[11px] text-slate-600">
                          {ev.protocol}
                        </span>
                      </div>

                      <div className="mt-2 flex flex-wrap items-center gap-2 text-xs font-semibold">
                        <span
                          className="inline-flex items-center gap-1 rounded-full px-2.5 py-0.5"
                          style={{
                            backgroundColor: `${ev.from_provider_color}18`,
                            color: ev.from_provider_color,
                          }}
                        >
                          <span
                            className="h-1.5 w-1.5 rounded-full"
                            style={{ backgroundColor: ev.from_provider_color }}
                          />
                          {ev.from_provider_name}
                        </span>
                        <ArrowRight className="h-3.5 w-3.5 text-slate-400" />
                        <span
                          className="inline-flex items-center gap-1 rounded-full px-2.5 py-0.5"
                          style={{
                            backgroundColor: `${ev.to_provider_color}18`,
                            color: ev.to_provider_color,
                          }}
                        >
                          <span
                            className="h-1.5 w-1.5 rounded-full"
                            style={{ backgroundColor: ev.to_provider_color }}
                          />
                          {ev.to_provider_name}
                        </span>
                      </div>

                      <p className="mt-1.5 text-xs leading-relaxed text-slate-600">{ev.reason}</p>
                      <button
                        type="button"
                        onClick={() => handleOpenProbeById(ev.probe_id)}
                        className="mt-1 text-[11px] font-medium text-indigo-600 hover:underline"
                      >
                        查看触发切换的原始探测证据 →
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* 右栏：近 24 小时多协议归属热力条 + 透明判定依据 */}
            <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs lg:col-span-7">
              <div className="mb-4 flex flex-wrap items-start justify-between gap-2">
                <div>
                  <div className="text-[11px] font-semibold tracking-wider text-slate-400 uppercase">
                    LAST 24 HOURS
                  </div>
                  <h3 className="text-base font-bold text-slate-900">近 24 小时多协议归属分布</h3>
                </div>

                {/* 动态图例（自动展示本监控组观测到的所有上游颜色） */}
                <div className="flex flex-wrap items-center gap-3 text-xs text-slate-600">
                  {dashboard.legend.map((item) => (
                    <span key={item.provider_id} className="inline-flex items-center gap-1.5">
                      <span
                        className="h-2.5 w-2.5 rounded-xs"
                        style={{ backgroundColor: item.color }}
                      />
                      {item.provider_name}
                    </span>
                  ))}
                  <span className="inline-flex items-center gap-1.5">
                    <span className="h-2.5 w-2.5 rounded-xs bg-red-500" />
                    探测失败
                  </span>
                  <span className="inline-flex items-center gap-1.5">
                    <span className="h-2.5 w-2.5 rounded-xs bg-slate-400" />
                    未判定
                  </span>
                  <span className="inline-flex items-center gap-1.5">
                    <span className="h-2.5 w-2.5 rounded-xs bg-slate-100 ring-1 ring-slate-200" />
                    无观测
                  </span>
                </div>
              </div>

              {/* 多协议对齐热力条 */}
              <div className="space-y-3">
                {dashboard.timeline_rows.map((row) => (
                  <div key={row.protocol} className="grid grid-cols-[120px_1fr] items-center gap-3">
                    <span className="truncate text-xs font-medium text-slate-700" title={row.protocol_label}>
                      {row.protocol_label}
                    </span>
                    <div className="flex h-6 items-stretch overflow-hidden rounded-md bg-slate-100 p-[1px]">
                      {row.slots.map((slot) => {
                        const bg =
                          slot.state === 'attributed'
                            ? slot.provider_color || '#2563eb'
                            : slot.state === 'failed'
                              ? '#ef4444'
                              : slot.state === 'unclassified'
                                ? '#94a3b8'
                                : 'transparent'

                        const tip =
                          slot.state === 'empty'
                            ? `${formatTimeShort(slot.start_at)} ~ ${formatTimeShort(slot.end_at)}\n无观测`
                            : [
                                `${formatTimeShort(slot.start_at)} ~ ${formatTimeShort(slot.end_at)}`,
                                `归属：${slot.provider_name ?? '未知'}`,
                                `采样：${slot.probe_count} 次（失败 ${slot.fail_count} 次）`,
                                `均耗时：${formatMs(slot.avg_latency_ms)}`,
                              ].join('\n')

                        return (
                          <button
                            key={slot.slot_index}
                            type="button"
                            title={tip}
                            disabled={!slot.latest_probe_id}
                            onClick={() => handleOpenProbeById(slot.latest_probe_id)}
                            className="flex-1 transition-opacity hover:opacity-80 disabled:cursor-default"
                            style={{ backgroundColor: bg }}
                          />
                        )
                      })}
                    </div>
                  </div>
                ))}
              </div>

              <div className="mt-2 grid grid-cols-[120px_1fr] gap-3 text-[11px] font-mono text-slate-400">
                <span />
                <div className="flex justify-between">
                  <span>24 小时前</span>
                  <span>12 小时前</span>
                  <span>6 小时前</span>
                  <span>现在</span>
                </div>
              </div>

              <p className="mt-3 text-xs text-slate-500">
                每格 {dashboard.slot_minutes} 分钟，共 {dashboard.total_slots} 格。
                {dashboard.latest_probe_at && `最新采样：${formatTimeShort(dashboard.latest_probe_at)}。`}
                点击任意有色时间格可直接查看该时刻的完整响应头与 Raw 报文。
              </p>

              {/* 透明判定依据区（直接从动态规则表生成，绝不写死） */}
              <div className="mt-4 border-t border-slate-100 pt-4">
                <div className="mb-2 flex items-center justify-between">
                  <h4 className="text-xs font-bold text-slate-900">当前生效的客户端归属判定依据</h4>
                  <button
                    type="button"
                    onClick={onOpenRulesConfig}
                    className="text-xs font-medium text-indigo-600 hover:underline"
                  >
                    自定义/编辑规则 →
                  </button>
                </div>
                <ul className="space-y-1.5 text-xs text-slate-600">
                  {enabledRules.slice(0, 6).map((rule) => (
                    <li key={rule.id} className="flex items-start gap-2">
                      <span
                        className="mt-1.5 h-2 w-2 shrink-0 rounded-full"
                        style={{ backgroundColor: rule.color }}
                      />
                      <span>
                        <strong className="text-slate-800">{rule.name}：</strong>
                        {rule.description || '基于自定义正则与响应头特征匹配'}
                      </span>
                    </li>
                  ))}
                  {enabledRules.length > 6 && (
                    <li className="text-[11px] text-slate-400">
                      另有 {enabledRules.length - 6} 条已启用归属规则，可在「渠道与规则」中查看全部。
                    </li>
                  )}
                </ul>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
