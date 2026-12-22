import { formatMs, formatTimeShort, STATUS_META, type HistorySummaryItem } from '@/types/probe'

interface UptimeStripProps {
  /** 从旧到新排列的历史探测点 */
  points: HistorySummaryItem[]
  /** 固定展示槽位数，默认 30 格 */
  slots?: number
  /** 点击某个历史块时打开详情回调 */
  onSelectProbe?: (probeId: string) => void
}

/** 仿 Status Page 风格的历史可用率色块条，支持悬停查看摘要与点击下钻。 */
export function UptimeStrip({ points, slots = 30, onSelectProbe }: UptimeStripProps) {
  const emptyCount = Math.max(0, slots - points.length)
  const visible = points.slice(-slots)

  return (
    <div className="flex items-center gap-1">
      {Array.from({ length: emptyCount }).map((_, idx) => (
        <div
          key={`empty-${idx}`}
          className="h-7 flex-1 rounded-xs bg-slate-100"
          title="暂无记录"
        />
      ))}
      {visible.map((pt) => {
        const meta = STATUS_META[pt.status] ?? STATUS_META.protocol_error
        const tip = [
          `${formatTimeShort(pt.created_at)}`,
          `状态：${meta.label} (HTTP ${pt.http_status ?? '—'})`,
          `模型：${pt.model}${pt.response_model ? ` → ${pt.response_model}` : ''}`,
          `网关：${pt.gateway_label}`,
          `TTFT：${formatMs(pt.ttft_ms)} / 总耗时：${formatMs(pt.total_ms)}`,
        ].join('\n')

        return (
          <button
            key={pt.id}
            type="button"
            title={tip}
            onClick={() => onSelectProbe?.(pt.id)}
            className={`h-7 flex-1 cursor-pointer rounded-xs transition-transform hover:scale-y-110 ${meta.barClass}`}
          />
        )
      })}
    </div>
  )
}
