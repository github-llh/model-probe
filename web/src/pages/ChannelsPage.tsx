import { useState } from 'react'
import { Loader2, Plus, RefreshCw, Save, Trash2 } from 'lucide-react'
import { api } from '@/api/client'
import {
  PROTOCOL_OPTIONS,
  type ChannelCreatePayload,
  type ChannelPublic,
  type ProtocolType,
} from '@/types/probe'

interface ChannelsPageProps {
  channels: ChannelPublic[]
  onChanged: () => void
}

const PROTOCOL_PRESETS: Record<ProtocolType, { baseUrl: string; model: string }> = {
  openai_chat: { baseUrl: 'https://api.openai.com/v1', model: 'gpt-4o-mini' },
  openai_responses: { baseUrl: 'https://api.openai.com/v1', model: 'gpt-4.1-mini' },
  anthropic_messages: { baseUrl: 'https://api.anthropic.com', model: 'claude-sonnet-4-5' },
  gemini_native: { baseUrl: 'https://generativelanguage.googleapis.com', model: 'gemini-2.5-flash' },
}

/** 渠道配置管理页：增删改查上游渠道、一键同步 /models 列表与配置定时巡检。 */
export function ChannelsPage({ channels, onChanged }: ChannelsPageProps) {
  const [editingId, setEditingId] = useState<string | null>(null)
  const [name, setName] = useState('')
  const [protocol, setProtocol] = useState<ProtocolType>('openai_chat')
  const [baseUrl, setBaseUrl] = useState(PROTOCOL_PRESETS.openai_chat.baseUrl)
  const [apiKey, setApiKey] = useState('')
  const [defaultModel, setDefaultModel] = useState(PROTOCOL_PRESETS.openai_chat.model)
  const [modelsText, setModelsText] = useState('gpt-4o-mini, gpt-4o')
  const [proxyUrl, setProxyUrl] = useState('')
  const [clearProxy, setClearProxy] = useState(false)
  const [editingHasProxy, setEditingHasProxy] = useState(false)
  const [customHeadersText, setCustomHeadersText] = useState('')
  const [notes, setNotes] = useState('')
  const [monitorEnabled, setMonitorEnabled] = useState(false)
  const [monitorInterval, setMonitorInterval] = useState(300)

  const [saving, setSaving] = useState(false)
  const [refreshingId, setRefreshingId] = useState<string | null>(null)
  const [feedback, setFeedback] = useState<string | null>(null)

  function resetForm() {
    setEditingId(null)
    setName('')
    setProtocol('openai_chat')
    setBaseUrl(PROTOCOL_PRESETS.openai_chat.baseUrl)
    setApiKey('')
    setDefaultModel(PROTOCOL_PRESETS.openai_chat.model)
    setModelsText('gpt-4o-mini, gpt-4o')
    setProxyUrl('')
    setClearProxy(false)
    setEditingHasProxy(false)
    setCustomHeadersText('')
    setNotes('')
    setMonitorEnabled(false)
    setMonitorInterval(300)
  }

  function startEdit(ch: ChannelPublic) {
    setEditingId(ch.id)
    setName(ch.name)
    setProtocol(ch.protocol)
    setBaseUrl(ch.base_url)
    setApiKey('')
    setDefaultModel(ch.default_model)
    setModelsText(ch.models.join(', '))
    setProxyUrl('')
    setClearProxy(false)
    setEditingHasProxy(ch.has_proxy)
    setCustomHeadersText(
      Object.entries(ch.custom_headers ?? {})
        .map(([k, v]) => `${k}: ${v}`)
        .join('\n'),
    )
    setNotes(ch.notes)
    setMonitorEnabled(ch.monitor_enabled)
    setMonitorInterval(ch.monitor_interval_sec)
    setFeedback(null)
  }

  function handleProtocolChange(next: ProtocolType) {
    setProtocol(next)
    if (!editingId) {
      setBaseUrl(PROTOCOL_PRESETS[next].baseUrl)
      setDefaultModel(PROTOCOL_PRESETS[next].model)
      setModelsText(PROTOCOL_PRESETS[next].model)
    }
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    if (!name.trim() || !baseUrl.trim()) {
      setFeedback('渠道名称和 Base URL 不能为空')
      return
    }
    setSaving(true)
    setFeedback(null)
    try {
      const models = modelsText
        .split(/[\n,]+/)
        .map((m) => m.trim())
        .filter(Boolean)

      const customHeaders: Record<string, string> = {}
      for (const line of customHeadersText.split('\n')) {
        const idx = line.indexOf(':')
        if (idx > 0) {
          const k = line.slice(0, idx).trim()
          const v = line.slice(idx + 1).trim()
          if (k) customHeaders[k] = v
        }
      }

      const resolvedProxy = clearProxy ? '' : proxyUrl.trim() ? proxyUrl.trim() : undefined

      const payload: ChannelCreatePayload = {
        name: name.trim(),
        protocol,
        base_url: baseUrl.trim(),
        api_key: apiKey.trim(),
        default_model: defaultModel.trim(),
        models,
        proxy_url: resolvedProxy,
        custom_headers: customHeaders,
        notes: notes.trim(),
        monitor_enabled: monitorEnabled,
        monitor_interval_sec: monitorInterval,
      }

      if (editingId) {
        await api.updateChannel(editingId, payload)
        setFeedback('渠道已更新')
      } else {
        await api.createChannel(payload)
        setFeedback('渠道已保存')
      }
      resetForm()
      onChanged()
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : '保存失败')
    } finally {
      setSaving(false)
    }
  }

  async function handleDelete(id: string) {
    await api.deleteChannel(id)
    if (editingId === id) resetForm()
    onChanged()
  }

  async function handleRefreshModels(id: string) {
    setRefreshingId(id)
    setFeedback(null)
    try {
      const res = await api.refreshChannelModels(id)
      if (res.ok) {
        setFeedback(`成功拉取 ${res.models.length} 个上游模型`)
        onChanged()
      } else {
        setFeedback(`拉取模型失败：${res.error ?? `HTTP ${res.http_status}`}`)
      }
    } finally {
      setRefreshingId(null)
    }
  }

  return (
    <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
      {/* 左侧表单 */}
      <form
        onSubmit={handleSubmit}
        className="space-y-3.5 rounded-xl border border-slate-200 bg-white p-5 shadow-xs lg:col-span-5"
      >
        <div className="flex items-center justify-between">
          <h2 className="text-sm font-semibold text-slate-900">
            {editingId ? '编辑上游渠道' : '新增上游渠道'}
          </h2>
          {editingId && (
            <button
              type="button"
              onClick={resetForm}
              className="text-xs text-slate-500 hover:text-slate-800"
            >
              取消编辑
            </button>
          )}
        </div>

        <div>
          <label className="mb-1 block text-xs font-medium text-slate-700">渠道名称</label>
          <input
            type="text"
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="例如：OpenRouter 主力 / 自建 New-API / Claude 官方"
            className="w-full rounded-lg border border-slate-200 px-3 py-2 text-xs"
          />
        </div>

        <div>
          <label className="mb-1 block text-xs font-medium text-slate-700">协议类型</label>
          <select
            value={protocol}
            onChange={(e) => handleProtocolChange(e.target.value as ProtocolType)}
            className="w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs"
          >
            {PROTOCOL_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label} ({opt.hint})
              </option>
            ))}
          </select>
        </div>

        <div>
          <label className="mb-1 block text-xs font-medium text-slate-700">Base URL</label>
          <input
            type="text"
            value={baseUrl}
            onChange={(e) => setBaseUrl(e.target.value)}
            className="w-full rounded-lg border border-slate-200 px-3 py-2 font-mono text-xs"
          />
        </div>

        <div>
          <label className="mb-1 block text-xs font-medium text-slate-700">
            API Key {editingId && <span className="font-normal text-slate-400">（留空保持原密钥不变）</span>}
          </label>
          <input
            type="password"
            value={apiKey}
            onChange={(e) => setApiKey(e.target.value)}
            placeholder="sk-...（仅存储在本地 SQLite，前端永远脱敏显示）"
            className="w-full rounded-lg border border-slate-200 px-3 py-2 font-mono text-xs"
          />
        </div>

        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-700">默认检测模型</label>
            <input
              type="text"
              value={defaultModel}
              onChange={(e) => setDefaultModel(e.target.value)}
              className="w-full rounded-lg border border-slate-200 px-3 py-2 font-mono text-xs"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-700">
              独立代理（可选）
              {editingId && editingHasProxy && (
                <span className="font-normal text-slate-400">（留空保持原代理）</span>
              )}
            </label>
            <input
              type="text"
              value={proxyUrl}
              disabled={clearProxy}
              onChange={(e) => setProxyUrl(e.target.value)}
              placeholder="http://127.0.0.1:7890"
              className="w-full rounded-lg border border-slate-200 px-3 py-2 font-mono text-xs disabled:bg-slate-100"
            />
            {editingId && editingHasProxy && (
              <label className="mt-1 flex cursor-pointer items-center gap-1.5 text-[11px] text-rose-600">
                <input
                  type="checkbox"
                  checked={clearProxy}
                  onChange={(e) => {
                    setClearProxy(e.target.checked)
                    if (e.target.checked) setProxyUrl('')
                  }}
                  className="h-3 w-3 rounded border-slate-300 text-rose-600"
                />
                清除当前已保存代理（恢复直连）
              </label>
            )}
          </div>
        </div>

        <div>
          <label className="mb-1 block text-xs font-medium text-slate-700">
            自定义请求头（可选，每行一条 Key: Value）
          </label>
          <textarea
            rows={2}
            value={customHeadersText}
            onChange={(e) => setCustomHeadersText(e.target.value)}
            placeholder={'HTTP-Referer: https://your-app.example\nX-Title: ModelProbe'}
            className="w-full rounded-lg border border-slate-200 px-3 py-2 font-mono text-xs"
          />
        </div>

        <div>
          <label className="mb-1 block text-xs font-medium text-slate-700">
            待测模型集合（逗号或换行分隔）
          </label>
          <textarea
            rows={2}
            value={modelsText}
            onChange={(e) => setModelsText(e.target.value)}
            className="w-full rounded-lg border border-slate-200 px-3 py-2 font-mono text-xs"
          />
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-slate-50 px-3 py-2.5 text-xs">
          <label className="flex cursor-pointer items-center gap-2 font-medium text-slate-700">
            <input
              type="checkbox"
              checked={monitorEnabled}
              onChange={(e) => setMonitorEnabled(e.target.checked)}
              className="h-3.5 w-3.5 rounded border-slate-300 text-indigo-600"
            />
            启用后台定时巡检
          </label>
          <div className="flex items-center gap-1.5">
            <span className="text-slate-500">间隔</span>
            <input
              type="number"
              min={30}
              max={86400}
              value={monitorInterval}
              onChange={(e) => setMonitorInterval(Number(e.target.value) || 300)}
              className="w-20 rounded border border-slate-200 bg-white px-2 py-1 font-mono text-xs"
            />
            <span className="text-slate-500">秒</span>
          </div>
        </div>

        <div>
          <label className="mb-1 block text-xs font-medium text-slate-700">备注</label>
          <input
            type="text"
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
            placeholder="例如：供应商来源、套餐限额、预期上游地区"
            className="w-full rounded-lg border border-slate-200 px-3 py-2 text-xs"
          />
        </div>

        {feedback && <p className="text-xs text-indigo-700">{feedback}</p>}

        <button
          type="submit"
          disabled={saving}
          className="inline-flex w-full items-center justify-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-60"
        >
          {saving ? (
            <Loader2 className="h-4 w-4 animate-spin" />
          ) : editingId ? (
            <Save className="h-4 w-4" />
          ) : (
            <Plus className="h-4 w-4" />
          )}
          {editingId ? '保存修改' : '添加渠道'}
        </button>
      </form>

      {/* 右侧已配置列表 */}
      <div className="space-y-3 lg:col-span-7">
        <div className="flex items-center justify-between">
          <h2 className="text-sm font-semibold text-slate-900">已配置渠道 ({channels.length})</h2>
        </div>

        {channels.length === 0 ? (
          <div className="rounded-xl border border-dashed border-slate-300 bg-white p-8 text-center text-xs text-slate-500">
            还没有保存任何渠道。你可以先在左侧添加一个官方或中转渠道，也可以直接在「即时深检」页临时填写测试。
          </div>
        ) : (
          channels.map((ch) => (
            <div key={ch.id} className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-sm font-semibold text-slate-900">{ch.name}</span>
                    <span className="rounded bg-slate-100 px-2 py-0.5 font-mono text-[11px] text-slate-600">
                      {ch.protocol}
                    </span>
                    {ch.monitor_enabled && (
                      <span className="rounded bg-emerald-50 px-2 py-0.5 text-[11px] text-emerald-700">
                        定时巡检 {ch.monitor_interval_sec}s
                      </span>
                    )}
                  </div>
                  <div className="mt-1 font-mono text-xs text-slate-600">{ch.base_url}</div>
                  <div className="mt-1 flex flex-wrap gap-3 text-[11px] text-slate-500">
                    <span>Key：{ch.has_api_key ? ch.api_key_masked : '未配置'}</span>
                    <span>默认模型：{ch.default_model || '—'}</span>
                    {ch.has_proxy && <span>代理：{ch.proxy_url_masked}</span>}
                    {Object.keys(ch.custom_headers ?? {}).length > 0 && (
                      <span>自定义头：{Object.keys(ch.custom_headers).length} 个</span>
                    )}
                  </div>
                  {ch.notes && <div className="mt-1 text-xs text-slate-500">备注：{ch.notes}</div>}
                </div>

                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => handleRefreshModels(ch.id)}
                    disabled={refreshingId === ch.id}
                    className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1 text-xs text-slate-700 hover:bg-slate-50"
                  >
                    <RefreshCw className={`h-3.5 w-3.5 ${refreshingId === ch.id ? 'animate-spin' : ''}`} />
                    同步模型
                  </button>
                  <button
                    type="button"
                    onClick={() => startEdit(ch)}
                    className="rounded-lg border border-slate-200 px-2.5 py-1 text-xs text-slate-700 hover:bg-slate-50"
                  >
                    编辑
                  </button>
                  <button
                    type="button"
                    onClick={() => handleDelete(ch.id)}
                    className="rounded-lg border border-rose-200 p-1.5 text-rose-600 hover:bg-rose-50"
                    title="删除渠道"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>

              {ch.models.length > 0 && (
                <div className="mt-3 flex flex-wrap gap-1 border-t border-slate-100 pt-2.5">
                  {ch.models.slice(0, 12).map((m) => (
                    <span
                      key={m}
                      className="rounded bg-slate-100 px-2 py-0.5 font-mono text-[11px] text-slate-700"
                    >
                      {m}
                    </span>
                  ))}
                  {ch.models.length > 12 && (
                    <span className="text-[11px] text-slate-400">+{ch.models.length - 12} 个模型</span>
                  )}
                </div>
              )}
            </div>
          ))
        )}
      </div>
    </div>
  )
}
