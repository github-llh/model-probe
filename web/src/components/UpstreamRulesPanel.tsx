import { useState } from 'react'
import { Loader2, Plus, RotateCcw, Save, Trash2 } from 'lucide-react'
import { api } from '@/api/client'
import type { UpstreamRule, UpstreamRuleUpsert } from '@/types/probe'

interface UpstreamRulesPanelProps {
  rules: UpstreamRule[]
  onChanged: () => void
}

function splitLines(text: string): string[] {
  return text
    .split(/[\n,]+/)
    .map((s) => s.trim())
    .filter(Boolean)
}

function parseHeaderLines(text: string): Record<string, string> {
  const out: Record<string, string> = {}
  for (const line of text.split('\n')) {
    const trimmed = line.trim()
    if (!trimmed) continue
    const idx = trimmed.indexOf(':')
    if (idx > 0) {
      out[trimmed.slice(0, idx).trim()] = trimmed.slice(idx + 1).trim() || '.+'
    } else {
      out[trimmed] = '.+'
    }
  }
  return out
}

/** 可配置的上游算力归属规则管理器，支持自定义新增/编辑任意云厂商与中转特征规则。 */
export function UpstreamRulesPanel({ rules, onChanged }: UpstreamRulesPanelProps) {
  const [editingId, setEditingId] = useState<string | null>(null)
  const [editingOrigin, setEditingOrigin] = useState<UpstreamRule | null>(null)
  const [name, setName] = useState('')
  const [color, setColor] = useState('#2563eb')
  const [priority, setPriority] = useState(80)
  const [enabled, setEnabled] = useState(true)
  const [respIdPats, setRespIdPats] = useState('')
  const [sigPats, setSigPats] = useState('')
  const [itemIdPats, setItemIdPats] = useState('')
  const [headerPats, setHeaderPats] = useState('')
  const [hostPats, setHostPats] = useState('')
  const [bodyFields, setBodyFields] = useState('')
  const [usageFields, setUsageFields] = useState('')
  const [fpPats, setFpPats] = useState('')
  const [description, setDescription] = useState('')

  const [saving, setSaving] = useState(false)
  const [resetting, setResetting] = useState(false)
  const [msg, setMsg] = useState<string | null>(null)

  function resetForm() {
    setEditingId(null)
    setEditingOrigin(null)
    setName('')
    setColor('#2563eb')
    setPriority(80)
    setEnabled(true)
    setRespIdPats('')
    setSigPats('')
    setItemIdPats('')
    setHeaderPats('')
    setHostPats('')
    setBodyFields('')
    setUsageFields('')
    setFpPats('')
    setDescription('')
  }

  function startEdit(r: UpstreamRule) {
    setEditingId(r.id)
    setEditingOrigin(r)
    setName(r.name)
    setColor(r.color)
    setPriority(r.priority)
    setEnabled(r.enabled)
    setRespIdPats(r.response_id_patterns.join('\n'))
    setSigPats((r.signature_patterns ?? []).join('\n'))
    setItemIdPats((r.item_id_patterns ?? []).join('\n'))
    setHeaderPats(
      Object.entries(r.header_patterns)
        .map(([k, v]) => `${k}: ${v}`)
        .join('\n'),
    )
    setHostPats(r.host_patterns.join('\n'))
    setBodyFields(r.body_field_names.join(', '))
    setUsageFields((r.usage_field_names ?? []).join(', '))
    setFpPats(r.fingerprint_patterns.join('\n'))
    setDescription(r.description)
    setMsg(null)
  }

  async function handleSave(e: React.FormEvent) {
    e.preventDefault()
    if (!name.trim()) {
      setMsg('请输入归属名称（例如：火山方舟 / DeepSeek 官方 / 自建集群 A）')
      return
    }
    setSaving(true)
    setMsg(null)
    try {
      const payload: UpstreamRuleUpsert = {
        name: name.trim(),
        color,
        priority,
        enabled,
        protocols: editingOrigin?.protocols ?? [],
        response_id_patterns: splitLines(respIdPats),
        request_id_patterns: editingOrigin?.request_id_patterns ?? [],
        item_id_patterns: splitLines(itemIdPats),
        signature_patterns: splitLines(sigPats),
        header_patterns: parseHeaderLines(headerPats),
        host_patterns: splitLines(hostPats),
        body_field_names: splitLines(bodyFields),
        usage_field_names: splitLines(usageFields),
        fingerprint_patterns: splitLines(fpPats),
        service_tier_values: editingOrigin?.service_tier_values ?? [],
        description: description.trim(),
      }
      if (editingId) {
        await api.updateRule(editingId, payload)
        setMsg('归属规则已更新')
      } else {
        await api.createRule(payload)
        setMsg('自定义归属规则已添加')
      }
      resetForm()
      onChanged()
    } catch (err) {
      setMsg(err instanceof Error ? err.message : '保存失败')
    } finally {
      setSaving(false)
    }
  }

  async function handleToggle(r: UpstreamRule) {
    await api.updateRule(r.id, { ...r, enabled: !r.enabled })
    onChanged()
  }

  async function handleDelete(id: string) {
    await api.deleteRule(id)
    if (editingId === id) resetForm()
    onChanged()
  }

  async function handleResetBuiltin() {
    setResetting(true)
    try {
      await api.resetBuiltinRules()
      setMsg('已恢复默认内置归属规则（自定义规则已保留）')
      onChanged()
    } finally {
      setResetting(false)
    }
  }

  return (
    <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
      <form
        onSubmit={handleSave}
        className="space-y-3 rounded-xl border border-slate-200 bg-white p-5 shadow-xs lg:col-span-5"
      >
        <div className="flex items-center justify-between">
          <h3 className="text-sm font-semibold text-slate-900">
            {editingId ? '编辑上游归属规则' : '新增自定义上游归属规则'}
          </h3>
          {editingId && (
            <button type="button" onClick={resetForm} className="text-xs text-slate-500 hover:text-slate-800">
              取消编辑
            </button>
          )}
        </div>

        <div className="grid grid-cols-12 gap-2.5">
          <div className="col-span-6">
            <label className="mb-1 block text-xs font-medium text-slate-700">上游归属名称</label>
            <input
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="如：火山方舟 / 百炼 / 内部集群"
              className="w-full rounded-lg border border-slate-200 px-3 py-2 text-xs"
            />
          </div>
          <div className="col-span-3">
            <label className="mb-1 block text-xs font-medium text-slate-700">标识色</label>
            <input
              type="color"
              value={color}
              onChange={(e) => setColor(e.target.value)}
              className="h-[34px] w-full cursor-pointer rounded-lg border border-slate-200 p-0.5"
            />
          </div>
          <div className="col-span-3">
            <label className="mb-1 block text-xs font-medium text-slate-700">优先级</label>
            <input
              type="number"
              min={1}
              max={200}
              value={priority}
              onChange={(e) => setPriority(Number(e.target.value) || 60)}
              className="w-full rounded-lg border border-slate-200 px-2.5 py-2 font-mono text-xs"
            />
          </div>
        </div>

        <div>
          <label className="mb-1 block text-xs font-medium text-slate-700">
            响应体 ID 正则（每行一个，如 <code className="font-mono">^resp_0[23]</code>）
          </label>
          <textarea
            rows={2}
            value={respIdPats}
            onChange={(e) => setRespIdPats(e.target.value)}
            placeholder="^resp_0[23]&#10;^[0-9a-f]{8}-..."
            className="w-full rounded-lg border border-slate-200 px-3 py-2 font-mono text-xs"
          />
        </div>

        <div className="grid grid-cols-2 gap-2.5">
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-700">
              穿透推理签名正则（signature / encrypted_content）
            </label>
            <input
              type="text"
              value={sigPats}
              onChange={(e) => setSigPats(e.target.value)}
              placeholder="^[0-9a-f-]{36}-\d+$"
              className="w-full rounded-lg border border-slate-200 px-3 py-2 font-mono text-xs"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-700">
              Responses 子项 item_id 正则
            </label>
            <input
              type="text"
              value={itemIdPats}
              onChange={(e) => setItemIdPats(e.target.value)}
              placeholder="^rs_0[23]"
              className="w-full rounded-lg border border-slate-200 px-3 py-2 font-mono text-xs"
            />
          </div>
        </div>

        <div>
          <label className="mb-1 block text-xs font-medium text-slate-700">
            usage 专有字段名（逗号分隔，如 prompt_cache_hit_tokens）
          </label>
          <input
            type="text"
            value={usageFields}
            onChange={(e) => setUsageFields(e.target.value)}
            placeholder="prompt_cache_hit_tokens, thoughtsTokenCount"
            className="w-full rounded-lg border border-slate-200 px-3 py-2 font-mono text-xs"
          />
        </div>

        <div>
          <label className="mb-1 block text-xs font-medium text-slate-700">
            响应头特征（每行一条 <code className="font-mono">header-name: regex</code>）
          </label>
          <textarea
            rows={2}
            value={headerPats}
            onChange={(e) => setHeaderPats(e.target.value)}
            placeholder="x-tt-logid: .+&#10;x-ds-trace-id: .+"
            className="w-full rounded-lg border border-slate-200 px-3 py-2 font-mono text-xs"
          />
        </div>

        <div className="grid grid-cols-2 gap-2.5">
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-700">域名/证书正则</label>
            <input
              type="text"
              value={hostPats}
              onChange={(e) => setHostPats(e.target.value)}
              placeholder="volces\.com"
              className="w-full rounded-lg border border-slate-200 px-3 py-2 font-mono text-xs"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-700">响应体特殊字段名</label>
            <input
              type="text"
              value={bodyFields}
              onChange={(e) => setBodyFields(e.target.value)}
              placeholder="service_status, timings"
              className="w-full rounded-lg border border-slate-200 px-3 py-2 font-mono text-xs"
            />
          </div>
        </div>

        <div>
          <label className="mb-1 block text-xs font-medium text-slate-700">system_fingerprint 正则</label>
          <input
            type="text"
            value={fpPats}
            onChange={(e) => setFpPats(e.target.value)}
            placeholder="^fp_[0-9a-f]+_prod"
            className="w-full rounded-lg border border-slate-200 px-3 py-2 font-mono text-xs"
          />
        </div>

        <div>
          <label className="mb-1 block text-xs font-medium text-slate-700">判定依据说明（展示在监控看板）</label>
          <input
            type="text"
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            placeholder="说明为何命中该特征归类到此上游"
            className="w-full rounded-lg border border-slate-200 px-3 py-2 text-xs"
          />
        </div>

        {msg && <p className="text-xs text-indigo-700">{msg}</p>}

        <button
          type="submit"
          disabled={saving}
          className="inline-flex w-full items-center justify-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-60"
        >
          {saving ? <Loader2 className="h-4 w-4 animate-spin" /> : editingId ? <Save className="h-4 w-4" /> : <Plus className="h-4 w-4" />}
          {editingId ? '保存规则修改' : '添加自定义归属规则'}
        </button>
      </form>

      <div className="space-y-3 lg:col-span-7">
        <div className="flex items-center justify-between">
          <h3 className="text-sm font-semibold text-slate-900">
            上游归属特征规则库 ({rules.length} 条，按优先级降序匹配)
          </h3>
          <button
            type="button"
            onClick={handleResetBuiltin}
            disabled={resetting}
            className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-xs text-slate-700 hover:bg-slate-50"
          >
            <RotateCcw className={`h-3.5 w-3.5 ${resetting ? 'animate-spin' : ''}`} />
            恢复内置规则
          </button>
        </div>

        <div className="space-y-2.5">
          {rules.map((r) => (
            <div
              key={r.id}
              className={`rounded-xl border bg-white p-3.5 shadow-xs ${
                r.enabled ? 'border-slate-200' : 'border-slate-200 opacity-55'
              }`}
            >
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <span
                      className="inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-semibold"
                      style={{ backgroundColor: `${r.color}1a`, color: r.color }}
                    >
                      <span className="h-2 w-2 rounded-full" style={{ backgroundColor: r.color }} />
                      {r.name}
                    </span>
                    <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[11px] text-slate-600">
                      P{r.priority}
                    </span>
                    <span className="text-[11px] text-slate-400">{r.is_builtin ? '内置预置' : '自定义'}</span>
                  </div>
                  {r.description && <p className="mt-1.5 text-xs text-slate-600">{r.description}</p>}
                  <div className="mt-1.5 flex flex-wrap gap-1.5 font-mono text-[10px] text-slate-500">
                    {r.response_id_patterns.slice(0, 2).map((p) => (
                      <span key={p} className="rounded bg-slate-100 px-1.5 py-0.5">
                        id:/{p}/
                      </span>
                    ))}
                    {(r.signature_patterns ?? []).slice(0, 2).map((p) => (
                      <span key={p} className="rounded bg-cyan-50 px-1.5 py-0.5 text-cyan-800">
                        sig:/{p}/
                      </span>
                    ))}
                    {(r.item_id_patterns ?? []).slice(0, 2).map((p) => (
                      <span key={p} className="rounded bg-violet-50 px-1.5 py-0.5 text-violet-700">
                        item:/{p}/
                      </span>
                    ))}
                    {(r.usage_field_names ?? []).map((u) => (
                      <span key={u} className="rounded bg-emerald-50 px-1.5 py-0.5 text-emerald-700">
                        usage:{u}
                      </span>
                    ))}
                    {Object.keys(r.header_patterns).map((h) => (
                      <span key={h} className="rounded bg-indigo-50 px-1.5 py-0.5 text-indigo-700">
                        hdr:{h}
                      </span>
                    ))}
                    {r.body_field_names.map((b) => (
                      <span key={b} className="rounded bg-amber-50 px-1.5 py-0.5 text-amber-800">
                        field:{b}
                      </span>
                    ))}
                  </div>
                </div>

                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => handleToggle(r)}
                    className="rounded-lg border border-slate-200 px-2.5 py-1 text-xs text-slate-700 hover:bg-slate-50"
                  >
                    {r.enabled ? '停用' : '启用'}
                  </button>
                  <button
                    type="button"
                    onClick={() => startEdit(r)}
                    className="rounded-lg border border-slate-200 px-2.5 py-1 text-xs text-slate-700 hover:bg-slate-50"
                  >
                    编辑
                  </button>
                  <button
                    type="button"
                    onClick={() => handleDelete(r.id)}
                    className="rounded-lg border border-rose-200 p-1.5 text-rose-600 hover:bg-rose-50"
                    title="删除规则"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}
