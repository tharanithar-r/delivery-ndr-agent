import Box from '@mui/material/Box'
import Typography from '@mui/material/Typography'

const TONE: Record<string, { dot: string; label: string }> = {
  open: { dot: '#4a6b8a', label: 'Open' },
  resolved: { dot: '#2f7d5c', label: 'Resolved' },
  needs_human: { dot: '#b07d2b', label: 'Needs human' },
  opted_out: { dot: '#9aa0a6', label: 'Opted out' },
}

/** Linear's status: a small glyph and a word, never a coloured pill. */
export function StatusChip({ status, dotOnly = false }: { status: string; dotOnly?: boolean }) {
  const tone = TONE[status] ?? { dot: '#9aa0a6', label: status }

  return (
    <Box
      component="span"
      sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.75, whiteSpace: 'nowrap' }}
    >
      <Box
        aria-hidden
        sx={{ width: 6, height: 6, borderRadius: '50%', backgroundColor: tone.dot, flex: 'none' }}
      />
      {dotOnly ? (
        <Box component="span" sx={{ position: 'absolute', width: 1, height: 1, overflow: 'hidden', clip: 'rect(0 0 0 0)' }}>
          {tone.label}
        </Box>
      ) : (
        <Typography component="span" sx={{ fontSize: 11.5, color: 'text.secondary', fontWeight: 500 }}>
          {tone.label}
        </Typography>
      )}
    </Box>
  )
}
