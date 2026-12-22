import { STATUS_META, type ProbeStatus } from '@/types/probe'

interface StatusBadgeProps {
  /** 探测状态枚举值 */
  status: ProbeStatus
  /** 是否显示紧凑尺寸 */
  compact?: boolean
}

/** 细粒度探测状态徽章，用语义色清晰区分健康、降级、漂移与各类错误。 */
export function StatusBadge({ status, compact = false }: StatusBadgeProps) {
  const meta = STATUS_META[status] ?? STATUS_META.protocol_error
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full font-medium whitespace-nowrap ${
        compact ? 'px-2 py-0.5 text-xs' : 'px-2.5 py-1 text-xs'
      } ${meta.badgeClass}`}
    >
      <span className={`h-1.5 w-1.5 rounded-full ${meta.dotClass}`} />
      {meta.label}
    </span>
  )
}
