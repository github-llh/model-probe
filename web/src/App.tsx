import { useCallback, useEffect, useState } from 'react'
import { Activity, Brain, Grid, Radar, Server, ShieldCheck } from 'lucide-react'
import { api } from '@/api/client'
import { RawInspectorDrawer } from '@/components/RawInspectorDrawer'
import { UpstreamRulesPanel } from '@/components/UpstreamRulesPanel'
import { BatchMatrixPage } from '@/pages/BatchMatrixPage'
import { ChannelsPage } from '@/pages/ChannelsPage'
import { IntelligenceBenchmarkPage } from '@/pages/IntelligenceBenchmarkPage'
import { QuickProbePage } from '@/pages/QuickProbePage'
import { StatusMonitorPage } from '@/pages/StatusMonitorPage'
import { UpstreamMonitorPage } from '@/pages/UpstreamMonitorPage'
import type {
  ChannelPublic,
  ChannelStatusOverview,
  DriftAlertItem,
  HistorySummaryItem,
  ProbeResult,
  UpstreamRule,
} from '@/types/probe'

type NavTab = 'monitor' | 'quick' | 'benchmark' | 'batch' | 'config'
type MonitorSubTab = 'switch' | 'status'
type ConfigSubTab = 'channels' | 'rules'

/** Model Probe 主控制台应用：统一导航、共享数据同步与原始报文抽屉。 */
export function App() {
  const [tab, setTab] = useState<NavTab>('monitor')
  const [monitorSub, setMonitorSub] = useState<MonitorSubTab>('switch')
  const [configSub, setConfigSub] = useState<ConfigSubTab>('channels')

  const [channels, setChannels] = useState<ChannelPublic[]>([])
  const [rules, setRules] = useState<UpstreamRule[]>([])
  const [overviews, setOverviews] = useState<ChannelStatusOverview[]>([])
  const [alerts, setAlerts] = useState<DriftAlertItem[]>([])
  const [history, setHistory] = useState<HistorySummaryItem[]>([])
  const [inspected, setInspected] = useState<ProbeResult | null>(null)

  const refreshAll = useCallback(async () => {
    try {
      const [chs, rls, ovs, als, hist] = await Promise.all([
        api.listChannels(),
        api.listRules(),
        api.getStatusOverview(30),
        api.listAlerts(false),
        api.listHistory({ limit: 80 }),
      ])
      setChannels(chs)
      setRules(rls)
      setOverviews(ovs)
      setAlerts(als)
      setHistory(hist)
    } catch {
      // 后端重启瞬间允许静默等待下次刷新
    }
  }, [])

  useEffect(() => {
    void refreshAll()
  }, [refreshAll])

  const unackedCount = alerts.filter((a) => !a.acknowledged).length

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      {/* 顶部导航栏 */}
      <header className="sticky top-0 z-30 border-b border-slate-200 bg-white/95 backdrop-blur-xs">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-indigo-600 text-white shadow-xs">
              <Radar className="h-5 w-5" />
            </div>
            <div>
              <h1 className="text-sm font-bold tracking-tight text-slate-900">Model Probe</h1>
              <p className="text-[11px] text-slate-500">上游切换监控 · 链路透视 · 模型智力与防降智检测台</p>
            </div>
          </div>

          <nav className="flex flex-wrap items-center gap-1">
            {(
              [
                ['monitor', '上游监控', ShieldCheck],
                ['quick', '即时深检', Activity],
                ['benchmark', '智力与验真', Brain],
                ['batch', '横向对比', Grid],
                ['config', '渠道与规则', Server],
              ] as const
            ).map(([key, label, Icon]) => (
              <button
                key={key}
                type="button"
                onClick={() => setTab(key)}
                className={`relative inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition-colors ${
                  tab === key
                    ? 'bg-indigo-50 text-indigo-700 ring-1 ring-indigo-200'
                    : 'text-slate-600 hover:bg-slate-100 hover:text-slate-900'
                }`}
              >
                <Icon className="h-3.5 w-3.5" />
                {label}
                {key === 'monitor' && unackedCount > 0 && (
                  <span className="ml-0.5 rounded-full bg-rose-500 px-1.5 py-0.2 text-[10px] font-semibold text-white">
                    {unackedCount}
                  </span>
                )}
              </button>
            ))}
          </nav>
        </div>
      </header>

      {/* 主体内容 */}
      <main className="mx-auto max-w-7xl px-4 py-5 sm:px-6">
        {tab === 'monitor' && (
          <div className="space-y-4">
            <div className="inline-flex rounded-xl border border-slate-200 bg-white p-1 shadow-xs">
              <button
                type="button"
                onClick={() => setMonitorSub('switch')}
                className={`rounded-lg px-3.5 py-1.5 text-xs font-medium transition-colors ${
                  monitorSub === 'switch'
                    ? 'bg-slate-900 text-white'
                    : 'text-slate-600 hover:text-slate-900'
                }`}
              >
                多协议上游切换看板
              </button>
              <button
                type="button"
                onClick={() => setMonitorSub('status')}
                className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-xs font-medium transition-colors ${
                  monitorSub === 'status'
                    ? 'bg-slate-900 text-white'
                    : 'text-slate-600 hover:text-slate-900'
                }`}
              >
                渠道可用率与历史告警
                {unackedCount > 0 && (
                  <span className="rounded-full bg-rose-500 px-1.5 text-[10px] text-white">
                    {unackedCount}
                  </span>
                )}
              </button>
            </div>

            {monitorSub === 'switch' ? (
              <UpstreamMonitorPage
                channels={channels}
                rules={rules}
                onInspect={setInspected}
                onOpenRulesConfig={() => {
                  setConfigSub('rules')
                  setTab('config')
                }}
                onDataChanged={() => void refreshAll()}
              />
            ) : (
              <StatusMonitorPage
                overviews={overviews}
                alerts={alerts}
                history={history}
                onRefresh={() => void refreshAll()}
                onInspect={setInspected}
              />
            )}
          </div>
        )}

        {tab === 'quick' && (
          <QuickProbePage
            channels={channels}
            onInspect={setInspected}
            onProbeCompleted={() => void refreshAll()}
          />
        )}

        {tab === 'benchmark' && <IntelligenceBenchmarkPage channels={channels} />}

        {tab === 'batch' && (
          <BatchMatrixPage
            channels={channels}
            onInspect={setInspected}
            onProbeCompleted={() => void refreshAll()}
          />
        )}

        {tab === 'config' && (
          <div className="space-y-4">
            <div className="inline-flex rounded-xl border border-slate-200 bg-white p-1 shadow-xs">
              <button
                type="button"
                onClick={() => setConfigSub('channels')}
                className={`rounded-lg px-3.5 py-1.5 text-xs font-medium transition-colors ${
                  configSub === 'channels'
                    ? 'bg-slate-900 text-white'
                    : 'text-slate-600 hover:text-slate-900'
                }`}
              >
                渠道配置 ({channels.length})
              </button>
              <button
                type="button"
                onClick={() => setConfigSub('rules')}
                className={`rounded-lg px-3.5 py-1.5 text-xs font-medium transition-colors ${
                  configSub === 'rules'
                    ? 'bg-slate-900 text-white'
                    : 'text-slate-600 hover:text-slate-900'
                }`}
              >
                上游归属特征规则 ({rules.length})
              </button>
            </div>

            {configSub === 'channels' ? (
              <ChannelsPage channels={channels} onChanged={() => void refreshAll()} />
            ) : (
              <UpstreamRulesPanel rules={rules} onChanged={() => void refreshAll()} />
            )}
          </div>
        )}
      </main>

      <RawInspectorDrawer result={inspected} onClose={() => setInspected(null)} />
    </div>
  )
}
