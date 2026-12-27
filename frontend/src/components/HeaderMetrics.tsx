import Typography from '@mui/material/Typography'

import { api } from '../api'
import { usePolling } from '../hooks/usePolling'

function duration(seconds: number | null): string {
  if (seconds === null || seconds === undefined) return ''
  if (seconds < 90) return `${Math.round(seconds)}s`
  if (seconds < 5400) return `${Math.round(seconds / 60)}m`
  return `${(seconds / 3600).toFixed(1)}h`
}

/** The FR-5.5 numbers, in the header row beside the view title. */
export function HeaderMetrics() {
  const { data } = usePolling(() => api.metrics(), 5000)
  if (!data) return null

  const parts = [
    `${data.contacted} contacted`,
    `${data.resolved} resolved`,
    `${data.rescued_pct}% rescued`,
    data.median_time_to_resolve_s === null
      ? null
      : `median ${duration(data.median_time_to_resolve_s)}`,
    `₹${data.cost_inr.toFixed(2)} spent`,
    data.cost_per_rescue_inr === null
      ? null
      : `₹${data.cost_per_rescue_inr.toFixed(2)} per rescue`,
  ].filter(Boolean)

  return (
    <Typography
      sx={{
        display: { xs: 'none', md: 'block' },
        fontSize: 12,
        color: 'text.secondary',
        whiteSpace: 'nowrap',
        overflow: 'hidden',
        textOverflow: 'ellipsis',
      }}
    >
      {parts.join('  ·  ')}
    </Typography>
  )
}
