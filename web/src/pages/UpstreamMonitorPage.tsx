import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  AlertTriangle,
  ArrowRight,
  Check,
  Clock,
  Download,
  Edit3,
  ExternalLink,
  Info,
  Loader2,
  MessageSquarePlus,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  Save,
  Settings2,
  Trash2,
  X,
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

const WINDOW_PRESETS = [
  { key: '6h', label: '近 6 小时', hours: 6, slotMinutes: 5, ticks: ['6 小时前', '3 小时前', '1.5 小时前', '现在'] },
  { key: '24h', label: '近 24 小时', hours: 24, slotMinutes: 10, ticks: ['24 小时前', '12 小时前', '6 小时前', '现在'] },
  { key: '7d', label: '近 7 天', hours: 168, slotMinutes: 60, ticks: ['7 天前', '3.5 天前', '1.5 天前', '现在'] },
] as const

/** 通用多协议上游切换监控看板（支持时间窗切换、监控组编辑、历史重算、失败区间汇总与切换备注管理）。 */
export function UpstreamMonitorPage({
  channels,
  rules,
  onInspect,
  onOpenRulesConfig,
  onDataChanged,
}: UpstreamMonitorPageProps) {
  const [groups, setGroups] = useState<MonitorGroupPublic[]>([])
  const [selectedGroupId, setSelectedGroupId] = useState<string>('')
  const [windowKey, setWindowKey] = useState<(typeof WINDOW_PRESETS)[number]['key']>('24h')
  const [dashboard, setDashboard] = useState<MonitorGroupDashboard | null>(null)
  const [loadingDash, setLoadingDash] = useState(false)
  const [probingNow, setProbingNow] = useState(false)
  const [recomputing, setRecomputing] = useState(false)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)
  const [statusToast, setStatusToast] = useState<string | null>(null)

  // 新建 / 编辑监控组表单（复用同一套字段状态）
  const [showForm, setShowForm] = useState(false)
  const [editingGroupId, setEditingGroupId] = useState<string | null>(null)
  const [formName, setFormName] = useState('')
  const [formChannelId, setFormChannelId] = useState('')
  const [formModel, setFormModel] = useState('')
  const [formProtocols, setFormProtocols] = useState<ProtocolType[]>([
    'openai_chat',
    'openai_responses',
    'anthropic_messages',
  ])
  const [formInterval, setFormInterval] = useState(600)
  const [formEnabled, setFormEnabled] = useState(true)
  const [formNotes, setFormNotes] = useState('')
  const [savingGroup, setSavingGroup] = useState(false)

  // Changelog 协议过滤与人工备注内联编辑
  const [changelogProtoFilter, setChangelogProtoFilter] = useState<string>('all')
  const [editingNoteId, setEditingNoteId] = useState<string | null>(null)
  const [noteDraft, setNoteDraft] = useState('')

  const activeWindow = useMemo(
    () => WINDOW_PRESETS.find((w) => w.key === windowKey) ?? WINDOW_PRESETS[1],
    [windowKey],
  )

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

  const loadDashboard = useCallback(
    async (gid: string, hours = activeWindow.hours, slotMinutes = activeWindow.slotMinutes) => {
      if (!gid) {
        setDashboard(null)
        return
      }
      setLoadingDash(true)
      setErrorMsg(null)
      try {
        const d = await api.getMonitorDashboard(gid, hours, slotMinutes)
        setDashboard(d)
      } catch (err) {
        setErrorMsg(err instanceof Error ? err.message : '加载监控看板失败')
      } finally {
        setLoadingDash(false)
      }
    },
    [activeWindow.hours, activeWindow.slotMinutes],
  )

  useEffect(() => {
    void loadGroups()
  }, [loadGroups])

  useEffect(() => {
    if (selectedGroupId) {
      void loadDashboard(selectedGroupId, activeWindow.hours, activeWindow.slotMinutes)
    } else {
      setDashboard(null)
    }
  }, [selectedGroupId, activeWindow, loadDashboard])

  useEffect(() => {
    if (!formChannelId && channels.length > 0) {
      setFormChannelId(channels[0].id)
      if (!formModel && channels[0].default_model) {
        setFormModel(channels[0].default_model)
      }
    }
  }, [channels, formChannelId, formModel])

  function openCreateForm() {
    setEditingGroupId(null)
    setFormName('')
    setFormChannelId(channels[0]?.id ?? '')
    setFormModel(channels[0]?.default_model ?? '')
    setFormProtocols(['openai_chat', 'openai_responses', 'anthropic_messages'])
    setFormInterval(600)
    setFormEnabled(true)
    setFormNotes('')
    setShowForm(true)
  }

  function openEditForm(g: MonitorGroupPublic) {
    setEditingGroupId(g.id)
    setFormName(g.name)
    setFormChannelId(g.channel_id)
    setFormModel(g.model)
    setFormProtocols(g.protocols)
    setFormInterval(g.interval_sec)
    setFormEnabled(g.enabled)
    setFormNotes(g.notes)
    setShowForm(true)
  }

  function toggleProtocol(p: ProtocolType) {
    setFormProtocols((prev) =>
      prev.includes(p) ? (prev.length > 1 ? prev.filter((x) => x !== p) : prev) : [...prev, p],
    )
  }

  async function handleSaveGroup(e: React.FormEvent) {
    e.preventDefault()
    if (!formName.trim() || !formChannelId || !formModel.trim()) {
      setErrorMsg('请填写监控组名称、绑定渠道与目标模型')
      return
    }
    setSavingGroup(true)
    setErrorMsg(null)
    setStatusToast(null)
    try {
      if (editingGroupId) {
        await api.updateMonitor(editingGroupId, {
          name: formName.trim(),
          channel_id: formChannelId,
          model: formModel.trim(),
          protocols: formProtocols,
          interval_sec: formInterval,
          enabled: formEnabled,
          notes: formNotes.trim(),
        })
        setShowForm(false)
        setEditingGroupId(null)
        await loadGroups()
        await loadDashboard(editingGroupId, activeWindow.hours, activeWindow.slotMinutes)
        setStatusToast('监控组配置已更新')
      } else {
        const created = await api.createMonitor({
          name: formName.trim(),
          channel_id: formChannelId,
          model: formModel.trim(),
          protocols: formProtocols,
          interval_sec: formInterval,
          enabled: formEnabled,
          notes: formNotes.trim(),
        })
        setShowForm(false)
        await loadGroups()
        setSelectedGroupId(created.id)
        setProbingNow(true)
        try {
          const dash = await api.probeMonitorNow(created.id, activeWindow.hours, activeWindow.slotMinutes)
          setDashboard(dash)
          onDataChanged()
        } finally {
          setProbingNow(false)
        }
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : '保存监控组失败')
    } finally {
      setSavingGroup(false)
    }
  }

  async function handleProbeNow() {
    if (!selectedGroupId) return
    setProbingNow(true)
    setErrorMsg(null)
    setStatusToast(null)
    try {
      const dash = await api.probeMonitorNow(
        selectedGroupId,
        activeWindow.hours,
        activeWindow.slotMinutes,
      )
      setDashboard(dash)
      onDataChanged()
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : '立即探测失败')
    } finally {
      setProbingNow(false)
    }
  }

  async function handleRecomputeHistory() {
    if (!selectedGroupId) return
    setRecomputing(true)
    setErrorMsg(null)
    setStatusToast(null)
    try {
      const dash = await api.recomputeMonitor(
        selectedGroupId,
        activeWindow.hours,
        activeWindow.slotMinutes,
      )
      setDashboard(dash)
      onDataChanged()
      setStatusToast('已按现行归属规则重算全部历史观测并重建真实切换记录')
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : '重算历史归属失败')
    } finally {
      setRecomputing(false)
    }
  }

  async function handleDeleteGroup(gid: string) {
    await api.deleteMonitor(gid)
    await loadGroups()
    onDataChanged()
  }

  async function handleSaveSwitchNote(eventId: string) {
    try {
      await api.patchSwitchEvent(eventId, noteDraft)
      setEditingNoteId(null)
      setNoteDraft('')
      if (selectedGroupId) {
        await loadDashboard(selectedGroupId, activeWindow.hours, activeWindow.slotMinutes)
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : '保存切换备注失败')
    }
  }

  async function handleDeleteSwitchEvent(eventId: string) {
    try {
      await api.deleteSwitchEvent(eventId)
      if (selectedGroupId) {
        await loadDashboard(selectedGroupId, activeWindow.hours, activeWindow.slotMinutes)
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : '删除切换记录失败')
    }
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

  const filteredChangelog = useMemo(() => {
    if (!dashboard) return []
    if (changelogProtoFilter === 'all') return dashboard.changelog
    return dashboard.changelog.filter((ev) => ev.protocol === changelogProtoFilter)
  }, [dashboard, changelogProtoFilter])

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
                  onClick={() => {
                    setSelectedGroupId(g.id)
                    setChangelogProtoFilter('all')
                  }}
                  className={`rounded-lg px-3 py-1.5 text-xs font-medium transition-colors ${
                    selectedGroupId === g.id
                      ? 'bg-slate-900 text-white'
                      : 'bg-slate-100 text-slate-700 hover:bg-slate-200'
                  }`}
                >
                  {!g.enabled && <span className="mr-1 text-amber-400">⏸</span>}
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
            onClick={openCreateForm}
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

      {statusToast && (
        <div className="flex items-center justify-between rounded-lg border border-emerald-200 bg-emerald-50 px-3.5 py-2 text-xs text-emerald-800">
          <span>{statusToast}</span>
          <button type="button" onClick={() => setStatusToast(null)} className="text-emerald-700 hover:text-emerald-950">
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {/* 新建 / 编辑监控组表单 */}
      {showForm && (
        <form
          onSubmit={handleSaveGroup}
          className="space-y-4 rounded-xl border border-indigo-200 bg-white p-5 shadow-xs"
        >
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-semibold text-slate-900">
              {editingGroupId ? '编辑多协议上游切换监控组' : '新建多协议上游切换监控组'}
            </h3>
            <button
              type="button"
              onClick={() => {
                setShowForm(false)
                setEditingGroupId(null)
              }}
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
                    value={formName}
                    onChange={(e) => setFormName(e.target.value)}
                    placeholder="例如：OpenDesign 上游切换监控"
                    className="w-full rounded-lg border border-slate-200 px-3 py-2 text-xs"
                  />
                </div>
                <div className="md:col-span-3">
                  <label className="mb-1 block text-xs font-medium text-slate-700">绑定渠道</label>
                  <select
                    value={formChannelId}
                    onChange={(e) => {
                      setFormChannelId(e.target.value)
                      const ch = channels.find((c) => c.id === e.target.value)
                      if (!editingGroupId && ch?.default_model) setFormModel(ch.default_model)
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
                    value={formModel}
                    onChange={(e) => setFormModel(e.target.value)}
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
                    value={formInterval}
                    onChange={(e) => setFormInterval(Number(e.target.value) || 600)}
                    className="w-full rounded-lg border border-slate-200 px-3 py-2 font-mono text-xs"
                  />
                </div>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-xs font-medium text-slate-700">并行监控协议：</span>
                  {PROTOCOL_OPTIONS.map((opt) => {
                    const checked = formProtocols.includes(opt.value)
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
                  <label className="ml-2 flex cursor-pointer items-center gap-1.5 text-xs text-slate-700">
                    <input
                      type="checkbox"
                      checked={formEnabled}
                      onChange={(e) => setFormEnabled(e.target.checked)}
                      className="h-3.5 w-3.5 rounded border-slate-300 text-indigo-600"
                    />
                    启用后台定时探测
                  </label>
                </div>

                <button
                  type="submit"
                  disabled={savingGroup}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-60"
                >
                  {savingGroup ? (
                    <Loader2 className="h-4 w-4 animate-spin" />
                  ) : editingGroupId ? (
                    <Save className="h-4 w-4" />
                  ) : (
                    <Plus className="h-4 w-4" />
                  )}
                  {editingGroupId ? '保存修改' : '创建并立即探测'}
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
            Changelog」与「多协议热力时间轴」。
          </p>
          <button
            type="button"
            onClick={openCreateForm}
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
          {/* 顶部看板标题与时间窗汇总 */}
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div>
              <div className="flex flex-wrap items-center gap-2.5">
                <h2 className="text-2xl font-bold tracking-tight text-slate-900">
                  {dashboard.group.name}
                </h2>
                <span className="rounded-md bg-slate-100 px-2 py-0.5 font-mono text-xs text-slate-700">
                  {dashboard.group.model}
                </span>
                {!dashboard.group.enabled && (
                  <span className="rounded-full bg-amber-100 px-2 py-0.5 text-[11px] font-medium text-amber-800">
                    定时巡检已暂停
                  </span>
                )}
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
              <div className="flex flex-wrap items-center gap-3 text-xs text-slate-600">
                <span>
                  {activeWindow.label}：
                  <strong className="font-mono text-slate-900">{dashboard.total_probes_24h}</strong> 次探测 ·{' '}
                  <strong className="font-mono text-rose-600">{dashboard.failed_probes_24h}</strong> 次失败 ·{' '}
                  <strong className="font-mono text-indigo-700">{dashboard.switch_count_24h}</strong> 次切换
                </span>
                <div className="inline-flex rounded-lg border border-slate-200 bg-white p-0.5">
                  {WINDOW_PRESETS.map((w) => (
                    <button
                      key={w.key}
                      type="button"
                      onClick={() => setWindowKey(w.key)}
                      className={`rounded-md px-2 py-0.5 text-[11px] font-medium transition-colors ${
                        windowKey === w.key
                          ? 'bg-slate-900 text-white'
                          : 'text-slate-600 hover:bg-slate-100'
                      }`}
                    >
                      {w.label}
                    </button>
                  ))}
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-1.5">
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
                  onClick={handleRecomputeHistory}
                  disabled={recomputing}
                  title="修改归属规则后，点击可按现行规则重新计算全部历史观测并清理旧规则假切换"
                  className="inline-flex items-center gap-1 rounded-lg border border-indigo-200 bg-indigo-50 px-2.5 py-1.5 text-xs font-medium text-indigo-700 hover:bg-indigo-100 disabled:opacity-60"
                >
                  {recomputing ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <RotateCcw className="h-3.5 w-3.5" />
                  )}
                  重算历史归属
                </button>
                <button
                  type="button"
                  onClick={() => openEditForm(dashboard.group)}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-700 hover:bg-slate-50"
                >
                  <Edit3 className="h-3.5 w-3.5" />
                  编辑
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
              独立客户端观测：上游归属基于响应 ID 形态、推理签名、子项 ID 与响应头特征推断，非官方确认；单次探测失败不等于上游故障，失败时保留上次有效归属且不误报切换。
            </span>
          </div>

          {/* 多协议状态卡片 */}
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
            {dashboard.protocol_cards.map((card) => {
              const peerMatches = dashboard.protocol_cards.filter(
                (other) =>
                  other.protocol !== card.protocol &&
                  other.current_provider_id !== 'unclassified',
              )
              return (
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

                    <div className="mt-4 space-y-1.5 border-t border-slate-100 pt-3 text-xs text-slate-600">
                      <div className="break-all font-mono text-[11px] text-slate-700">
                        <span className="font-sans text-slate-500">原始 ID：</span>
                        {card.response_id ?? '—'}
                      </div>
                      <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
                        {card.system_fingerprint && (
                          <span>
                            指纹{' '}
                            <strong className="font-mono text-slate-900">
                              {card.system_fingerprint}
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
                    </div>

                    {card.evidences.length > 0 && (
                      <div className="mt-2 flex flex-wrap gap-1">
                        {card.evidences.slice(0, 4).map((ev) => (
                          <span
                            key={ev}
                            className="break-all rounded bg-slate-100 px-1.5 py-0.5 text-[11px] text-slate-600"
                          >
                            {ev}
                          </span>
                        ))}
                      </div>
                    )}

                    {card.current_provider_id === 'unclassified' && peerMatches.length > 0 && (
                      <div className="mt-2.5 rounded-lg border border-sky-200 bg-sky-50/70 px-2.5 py-1.5 text-[11px] text-sky-900">
                        同源协议穿透参考：
                        {peerMatches.map((p) => `${p.protocol_label} → ${p.current_provider_name}`).join('；')}
                      </div>
                    )}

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
                        完整原始报文
                        <ExternalLink className="h-3 w-3" />
                      </button>
                    </div>
                  )}
                </div>
              )
            })}
          </div>

          {/* 下方双栏：左 Changelog 切换记录 + 右多协议色块时间轴与失败区间汇总 */}
          <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
            {/* 左栏：切换记录 CHANGELOG */}
            <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs lg:col-span-5">
              <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                <div>
                  <div className="text-[11px] font-semibold tracking-wider text-slate-400 uppercase">
                    CHANGELOG
                  </div>
                  <h3 className="text-base font-bold text-slate-900">上游切换记录</h3>
                </div>
                <span className="font-mono text-xs text-slate-400">
                  {filteredChangelog.length} / {dashboard.changelog.length} 条
                </span>
              </div>

              {/* 协议过滤胶囊 */}
              {dashboard.protocol_cards.length > 1 && (
                <div className="mb-3 flex flex-wrap gap-1">
                  <button
                    type="button"
                    onClick={() => setChangelogProtoFilter('all')}
                    className={`rounded-full px-2.5 py-0.5 text-[11px] font-medium ${
                      changelogProtoFilter === 'all'
                        ? 'bg-slate-900 text-white'
                        : 'bg-slate-100 text-slate-600 hover:bg-slate-200'
                    }`}
                  >
                    全部协议
                  </button>
                  {dashboard.protocol_cards.map((c) => (
                    <button
                      key={c.protocol}
                      type="button"
                      onClick={() => setChangelogProtoFilter(c.protocol)}
                      className={`rounded-full px-2.5 py-0.5 text-[11px] font-medium ${
                        changelogProtoFilter === c.protocol
                          ? 'bg-slate-900 text-white'
                          : 'bg-slate-100 text-slate-600 hover:bg-slate-200'
                      }`}
                    >
                      {c.protocol_label}
                    </button>
                  ))}
                </div>
              )}

              {filteredChangelog.length === 0 ? (
                <div className="rounded-xl bg-slate-50 p-6 text-center text-xs text-slate-500">
                  当前过滤条件下暂未检测到真实上游归属切换。每当某条协议的底层算力归属发生变化时，会自动记录于此（含切换前后 ID 形态 Diff 与原始证据）。
                </div>
              ) : (
                <div className="max-h-[540px] space-y-4 overflow-y-auto pr-1">
                  {filteredChangelog.map((ev) => {
                    const isEditingNote = editingNoteId === ev.id
                    return (
                      <div key={ev.id} className="border-b border-slate-100 pb-3.5 last:border-none last:pb-0">
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-mono text-xs text-slate-500">
                            {formatTimeShort(ev.created_at)}
                          </span>
                          <div className="flex items-center gap-1.5">
                            <span className="rounded bg-slate-100 px-2 py-0.5 font-mono text-[11px] text-slate-600">
                              {ev.protocol}
                            </span>
                            <button
                              type="button"
                              onClick={() => {
                                setEditingNoteId(ev.id)
                                setNoteDraft(ev.user_note ?? '')
                              }}
                              title="添加或编辑人工备注"
                              className="rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-indigo-600"
                            >
                              <MessageSquarePlus className="h-3.5 w-3.5" />
                            </button>
                            <button
                              type="button"
                              onClick={() => void handleDeleteSwitchEvent(ev.id)}
                              title="删除此条切换记录"
                              className="rounded p-1 text-slate-400 hover:bg-rose-50 hover:text-rose-600"
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </button>
                          </div>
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

                        {(ev.from_id_shape || ev.to_id_shape) && (
                          <div className="mt-1.5 inline-flex flex-wrap items-center gap-1.5 rounded-md bg-slate-50 px-2 py-1 font-mono text-[10px] text-slate-600 ring-1 ring-slate-200/80">
                            <span className="text-rose-600 line-through">{ev.from_id_shape ?? '无'}</span>
                            <ArrowRight className="h-3 w-3 text-slate-400" />
                            <span className="font-semibold text-emerald-700">{ev.to_id_shape ?? '无'}</span>
                          </div>
                        )}

                        <p className="mt-1.5 text-xs leading-relaxed text-slate-600">{ev.reason}</p>

                        {ev.user_note && !isEditingNote && (
                          <div className="mt-1.5 rounded-lg border border-indigo-100 bg-indigo-50/50 px-2.5 py-1.5 text-[11px] text-indigo-900">
                            人工备注：{ev.user_note}
                          </div>
                        )}

                        {isEditingNote && (
                          <div className="mt-2 flex items-center gap-1.5">
                            <input
                              type="text"
                              value={noteDraft}
                              onChange={(e) => setNoteDraft(e.target.value)}
                              placeholder="补充人工确认备注（如官方公告切回直连）..."
                              className="flex-1 rounded-lg border border-indigo-300 px-2.5 py-1 text-xs"
                            />
                            <button
                              type="button"
                              onClick={() => void handleSaveSwitchNote(ev.id)}
                              className="inline-flex items-center gap-1 rounded-lg bg-indigo-600 px-2.5 py-1 text-[11px] font-medium text-white hover:bg-indigo-700"
                            >
                              <Check className="h-3 w-3" />
                              保存
                            </button>
                            <button
                              type="button"
                              onClick={() => setEditingNoteId(null)}
                              className="rounded-lg border border-slate-200 px-2 py-1 text-[11px] text-slate-500 hover:bg-slate-50"
                            >
                              取消
                            </button>
                          </div>
                        )}

                        <button
                          type="button"
                          onClick={() => handleOpenProbeById(ev.probe_id)}
                          className="mt-1.5 text-[11px] font-medium text-indigo-600 hover:underline"
                        >
                          查看触发切换的原始探测证据 →
                        </button>
                      </div>
                    )
                  })}
                </div>
              )}
            </div>

            {/* 右栏：多协议归属热力条 + 失败区间统计 + 透明判定依据 */}
            <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs lg:col-span-7">
              <div className="mb-4 flex flex-wrap items-start justify-between gap-2">
                <div>
                  <div className="text-[11px] font-semibold tracking-wider text-slate-400 uppercase">
                    LAST {dashboard.window_hours} HOURS
                  </div>
                  <h3 className="text-base font-bold text-slate-900">
                    {activeWindow.label}多协议归属分布
                  </h3>
                </div>

                {/* 动态图例 */}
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
                  {activeWindow.ticks.map((t) => (
                    <span key={t}>{t}</span>
                  ))}
                </div>
              </div>

              <p className="mt-3 text-xs text-slate-500">
                每格 {dashboard.slot_minutes} 分钟，共 {dashboard.total_slots} 格。
                {dashboard.latest_probe_at && `最新采样：${formatTimeShort(dashboard.latest_probe_at)}。`}
                点击任意有色时间格可直接查看该时刻的完整响应头与 Raw 报文。
              </p>

              {/* 最近一段连续探测失败区间汇总 */}
              {dashboard.failure_windows && dashboard.failure_windows.length > 0 && (
                <div className="mt-3 rounded-xl border border-rose-200/80 bg-rose-50/50 px-3.5 py-2.5 text-xs text-rose-900">
                  <div className="mb-1 flex items-center gap-1.5 font-semibold text-rose-800">
                    <AlertTriangle className="h-3.5 w-3.5 text-rose-600" />
                    窗口内探测失败区间汇总（共 {dashboard.failure_windows.length} 段，不改判上游）
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {dashboard.failure_windows.slice(0, 8).map((fw, idx) => (
                      <span
                        key={`${fw.protocol}-${fw.start_at}-${idx}`}
                        className="rounded-md bg-white px-2 py-0.5 font-mono text-[11px] text-rose-700 ring-1 ring-rose-200"
                      >
                        {fw.protocol_label} {formatTimeShort(fw.start_at)}–{formatTimeShort(fw.end_at)} (
                        {fw.duration_minutes} 分钟 / {fw.fail_count} 次失败)
                      </span>
                    ))}
                  </div>
                </div>
              )}

              {/* 透明判定依据区 */}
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
