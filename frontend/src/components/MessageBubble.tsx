import Box from '@mui/material/Box'
import Typography from '@mui/material/Typography'
import type { Message } from '../api'
import { monoFont } from '../theme'

const WHO: Record<string, string> = { agent: 'Agent', customer: 'Customer', ops: 'Ops desk' }

function timeOf(at: string): string {
  const date = new Date(at)
  return Number.isNaN(date.getTime())
    ? at
    : date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
}

/** Customer on the right in the accent tint, agent on the left, ops desk warm. */
export function MessageBubble({ message }: { message: Message }) {
  const mine = message.role === 'customer'
  const ops = message.role === 'ops'

  const surface = mine
    ? { background: 'rgba(47, 125, 92, 0.09)', border: 'rgba(47, 125, 92, 0.22)' }
    : ops
      ? { background: '#fbf6ea', border: '#eadfc2' }
      : { background: '#ffffff', border: 'rgba(0, 0, 0, 0.08)' }

  return (
    <Box sx={{ display: 'flex', justifyContent: mine ? 'flex-end' : 'flex-start' }}>
      <Box sx={{ maxWidth: { xs: '88%', sm: '74%' } }}>
        <Typography
          sx={{
            display: 'block',
            mb: 0.25,
            px: 0.25,
            fontSize: 11,
            color: 'text.disabled',
            textAlign: mine ? 'right' : 'left',
          }}
        >
          <Box component="span" sx={{ fontFamily: monoFont }}>
            {WHO[message.role] ?? message.role}
          </Box>{' '}
          · {timeOf(message.at)}
        </Typography>
        <Box
          sx={{
            px: 1.25,
            py: 0.9,
            borderRadius: 1.25,
            background: surface.background,
            border: `1px solid ${surface.border}`,
          }}
        >
          <Typography sx={{ fontSize: 13, lineHeight: 1.5, whiteSpace: 'pre-wrap' }}>
            {message.text}
          </Typography>
        </Box>
      </Box>
    </Box>
  )
}
