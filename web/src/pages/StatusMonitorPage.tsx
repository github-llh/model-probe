import { useState } from 'react'
import {
  AlertTriangle,
  Bell,
  Check,
  Download,
  Loader2,
  Play,
  RefreshCw,
} from 'lucide-react'
import { api } from '@/api/client'
import { StatusBadge } from '@/components/StatusBadge'
import { UptimeStrip } from '@/components/UptimeStrip'
import {
  formatMs,
  formatTimeShort,
  type ChannelStatusOverview,
  type DriftAlertItem,
  type HistorySummaryItem,
  type ProbeResult,
} from '@/types/probe'

interface StatusMonitorPageProps {
  overviews: ChannelStatusOverview[]
  alerts: DriftAlertItem[]
  history: HistorySummaryItem[]
  onRefresh: () => void
  onInspect: (result: ProbeResult) => void
}

/** 渠道状态大盘：Status Page 风格可用率时间轴、上游突变告警与探测历史。 */
export function StatusMonitorPage({
  overviews,
  alerts,
  history,
  onRefresh,
  onInspect,
}: StatusMonitorPageProps) {
  const [runningChannelId, setRunningChannelId] = useState<string | null>(null)
  const [loadingProbeId, setLoadingProbeId] = useState<string | null>(null)
  const [alertFilter, setAlertFilter] = useState<'unacked' | 'all'>('unacked')

  async function handleOpenProbe(probeId: string) {
    setLoadingProbeId(probeId)
    try {
      const detail = await api.getProbeDetail(probeId)
      onInspect(detail)
    } finally {
      setLoadingProbeId(null)
    }
  }

  async function handleProbeChannelNow(ov: ChannelStatusOverview) {
    const model = ov.channel.default_model || ov.channel.models[0]
    if (!model) return
    setRunningChannelId(ov.channel.id)
    try {
      const res = await api.quickProbe({
        channel_id: ov.channel.id,
        model,
        stream: true,
        save_history: true,
      })
      onRefresh()
      onInspect(res)
    } finally {
      setRunningChannelId(null)
    }
  }

  async function handleAckAlert(id: string) {
    await api.ackAlert(id)
    onRefresh()
  }

  async function handleAckAllAlerts() {
    await api.ackAllAlerts()
    onRefresh()
  }

  const unackedAlerts = alerts.filter((a) => !a.acknowledged)
  const shownAlerts = alertFilter === 'unacked' ? unackedAlerts : alerts
  const ALERT_TYPE_LABELS: Record<string, string> = {
    upstream_switched: '上游切换',
    model_drift: '模型漂移',
    ip_changed: '跨网段 IP 变更',
    gateway_changed: '网关类型变更',
  }

  return (
    <div className="space-y-5">
      {/* 顶部工具条 */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-sm font-semibold text-slate-900">渠道健康大盘与上游变更告警</h2>
          <p className="text-xs text-slate-500">
            点击色块或历史行可下钻完整上游链路、证书、完整响应头与原始报文
          </p>
        </div>
        <div className="flex items-center gap-2">
          <a
            href="/api/history/export/csv"
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <Download className="h-3.5 w-3.5" />
            导出 CSV
          </a>
          <button
            type="button"
            onClick={onRefresh}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <RefreshCw className="h-3.5 w-3.5" />
            刷新数据
          </button>
        </div>
      </div>

      {/* 上游突变告警区（支持未确认 / 全部历史切换） */}
      {alerts.length > 0 && (
        <div
          className={`rounded-xl border p-4 ${
            unackedAlerts.length > 0
              ? 'border-amber-200 bg-amber-50/70'
              : 'border-slate-200 bg-white'
          }`}
        >
          <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2 text-xs font-semibold text-amber-950">
            <div className="flex flex-wrap items-center gap-2">
              <Bell className={`h-4 w-4 ${unackedAlerts.length > 0 ? 'text-amber-600' : 'text-slate-400'}`} />
              <span className={unackedAlerts.length > 0 ? 'text-amber-950' : 'text-slate-800'}>
                上游指纹 / 模型突变告警（{unackedAlerts.length} 条待确认 / 共 {alerts.length} 条）
              </span>
              <div className="inline-flex rounded-lg border border-slate-200 bg-white p-0.5 text-[11px] font-medium">
                <button
                  type="button"
                  onClick={() => setAlertFilter('unacked')}
                  className={`rounded px-2 py-0.5 ${
                    alertFilter === 'unacked' ? 'bg-slate-900 text-white' : 'text-slate-600 hover:bg-slate-50'
                  }`}
                >
                  仅未确认 ({unackedAlerts.length})
                </button>
                <button
                  type="button"
                  onClick={() => setAlertFilter('all')}
                  className={`rounded px-2 py-0.5 ${
                    alertFilter === 'all' ? 'bg-slate-900 text-white' : 'text-slate-600 hover:bg-slate-50'
                  }`}
                >
                  全部历史 ({alerts.length})
                </button>
              </div>
            </div>
            {unackedAlerts.length > 0 && (
              <button
                type="button"
                onClick={() => void handleAckAllAlerts()}
                className="inline-flex items-center gap-1 rounded-lg border border-amber-300 bg-white px-2.5 py-1 text-[11px] font-medium text-amber-900 hover:bg-amber-100"
              >
                <Check className="h-3 w-3" />
                全部确认
              </button>
            )}
          </div>
          {shownAlerts.length === 0 ? (
            <div className="rounded-lg bg-white/80 px-3 py-2 text-xs text-slate-500">
              所有告警均已确认，可切换到「全部历史」回看记录。
            </div>
          ) : (
            <div className="space-y-2">
              {shownAlerts.slice(0, 12).map((al) => (
                <div
                  key={al.id}
                  className={`flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3 py-2 text-xs ${
                    al.acknowledged
                      ? 'border-slate-200 bg-slate-50/70 opacity-75'
                      : 'border-amber-200/80 bg-white'
                  }`}
                >
                  <div className="flex flex-wrap items-center gap-2">
                    <AlertTriangle
                      className={`h-3.5 w-3.5 ${
                        al.severity === 'critical' ? 'text-rose-600' : 'text-amber-600'
                      }`}
                    />
                    <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-medium text-slate-600">
                      {ALERT_TYPE_LABELS[al.alert_type] ?? al.alert_type}
                    </span>
                    <span className="font-medium text-slate-900">
                      {al.channel_name ?? '临时目标'} / <span className="font-mono">{al.model}</span>
                    </span>
                    <span className="text-slate-700">{al.message}</span>
                    <span className="text-[11px] text-slate-400">{formatTimeShort(al.created_at)}</span>
                  </div>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => handleOpenProbe(al.probe_id)}
                      className="text-indigo-600 hover:underline"
                    >
                      查看证据
                    </button>
                    {!al.acknowledged && (
                      <button
                        type="button"
                        onClick={() => handleAckAlert(al.id)}
                        className="inline-flex items-center gap-1 rounded border border-slate-200 px-2 py-0.5 text-[11px] text-slate-600 hover:bg-slate-50"
                      >
                        <Check className="h-3 w-3" />
                        确认
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* 渠道 Status Page 卡片网格 */}
      {overviews.length === 0 ? (
        <div className="rounded-xl border border-dashed border-slate-300 bg-white p-8 text-center text-xs text-slate-500">
          暂无已配置的监控渠道，可在「渠道配置管理」中添加并开启定时巡检。
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          {overviews.map((ov) => (
            <div key={ov.channel.id} className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
              <div className="mb-3 flex flex-wrap items-start justify-between gap-2">
                <div>
                  <div className="flex items-center gap-2">
                    <h3 className="text-sm font-semibold text-slate-900">{ov.channel.name}</h3>
                    {ov.latest_probe ? (
                      <StatusBadge status={ov.latest_probe.status} compact />
                    ) : (
                      <span className="rounded-full bg-slate-100 px-2 py-0.5 text-xs text-slate-500">
                        待探测
                      </span>
                    )}
                    {ov.channel.monitor_enabled && (
                      <span className="rounded bg-indigo-50 px-1.5 py-0.5 text-[10px] font-medium text-indigo-700">
                        每 {ov.channel.monitor_interval_sec}s 巡检
                      </span>
                    )}
                  </div>
                  <div className="mt-1 font-mono text-[11px] text-slate-500">
                    {ov.channel.base_url} · 默认模型 {ov.channel.default_model || '未指定'}
                  </div>
                </div>

                <button
                  type="button"
                  disabled={runningChannelId === ov.channel.id || !ov.channel.default_model}
                  onClick={() => handleProbeChannelNow(ov)}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50"
                >
                  {runningChannelId === ov.channel.id ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Play className="h-3.5 w-3.5" />
                  )}
                  立即巡检
                </button>
              </div>

              <UptimeStrip points={ov.recent_points} slots={30} onSelectProbe={handleOpenProbe} />

              <div className="mt-3 flex flex-wrap items-center justify-between gap-2 text-xs text-slate-600">
                <div className="flex flex-wrap items-center gap-3">
                  <span>
                    可用率{' '}
                    <strong className="font-mono text-slate-900">
                      {ov.uptime_ratio !== null && ov.uptime_ratio !== undefined
                        ? `${(ov.uptime_ratio * 100).toFixed(1)}%`
                        : '—'}
                    </strong>
                  </span>
                  <span>
                    均 TTFT <strong className="font-mono text-slate-900">{formatMs(ov.avg_ttft_ms)}</strong>
                  </span>
                  <span>
                    均总耗 <strong className="font-mono text-slate-900">{formatMs(ov.avg_total_ms)}</strong>
                  </span>
                </div>
                <div className="text-[11px] text-slate-500">
                  {ov.latest_probe
                    ? `${ov.latest_probe.gateway_label} · ${ov.latest_probe.resolved_ip ?? '代理出口'}`
                    : '尚无历史数据'}
                </div>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* 最近探测历史表 */}
      <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xs">
        <div className="flex items-center justify-between border-b border-slate-200 px-4 py-3">
          <h3 className="text-xs font-semibold text-slate-900">最近探测记录（最新 50 条）</h3>
          {loadingProbeId && <Loader2 className="h-3.5 w-3.5 animate-spin text-indigo-600" />}
        </div>
        {history.length === 0 ? (
          <div className="p-6 text-center text-xs text-slate-500">尚无探测历史，先在「即时深检」跑一次试试。</div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-200 bg-slate-50 text-slate-600">
                <tr>
                  <th className="px-4 py-2 font-medium">时间</th>
                  <th className="px-4 py-2 font-medium">渠道 / 地址</th>
                  <th className="px-4 py-2 font-medium">模型 → 返回</th>
                  <th className="px-4 py-2 font-medium">路线</th>
                  <th className="px-4 py-2 font-medium">状态</th>
                  <th className="px-4 py-2 font-medium">识别上游网关 &amp; IP</th>
                  <th className="px-4 py-2 font-medium">TTFT / 总耗时</th>
                  <th className="px-4 py-2 font-medium">操作</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {history.slice(0, 50).map((item) => (
                  <tr key={item.id} className="hover:bg-slate-50">
                    <td className="px-4 py-2 font-mono text-[11px] text-slate-500">
                      {formatTimeShort(item.created_at)}
                    </td>
                    <td className="px-4 py-2">
                      <div className="font-medium text-slate-900">{item.channel_name ?? '临时目标'}</div>
                      <div className="max-w-[200px] truncate font-mono text-[11px] text-slate-400">
                        {item.base_url}
                      </div>
                    </td>
                    <td className="px-4 py-2 font-mono">
                      <div className="text-slate-900">{item.model}</div>
                      <div
                        className={`text-[11px] ${
                          item.model_match === false ? 'font-semibold text-purple-700' : 'text-slate-400'
                        }`}
                      >
                        {item.response_model ?? '—'}
                      </div>
                    </td>
                    <td className="px-4 py-2">
                      <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[11px] text-slate-600">
                        {item.route_label}
                      </span>
                    </td>
                    <td className="px-4 py-2">
                      <StatusBadge status={item.status} compact />
                    </td>
                    <td className="px-4 py-2">
                      <div className="text-slate-800">{item.gateway_label}</div>
                      <div className="font-mono text-[11px] text-slate-400">{item.resolved_ip ?? '—'}</div>
                    </td>
                    <td className="px-4 py-2 font-mono text-slate-700">
                      {formatMs(item.ttft_ms)} / {formatMs(item.total_ms)}
                    </td>
                    <td className="px-4 py-2">
                      <button
                        type="button"
                        onClick={() => handleOpenProbe(item.id)}
                        className="font-medium text-indigo-600 hover:underline"
                      >
                        查看
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  )
}
