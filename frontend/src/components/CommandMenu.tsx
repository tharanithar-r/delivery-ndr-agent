import Autocomplete from '@mui/material/Autocomplete'
import Box from '@mui/material/Box'
import Dialog from '@mui/material/Dialog'
import TextField from '@mui/material/TextField'
import Typography from '@mui/material/Typography'
import { useEffect, useState } from 'react'

import { api } from '../api'

interface Command {
  label: string
  hint: string
  href: string
}

const VIEWS: Command[] = [
  { label: 'Console', hint: 'view', href: '/' },
  { label: 'Customer chat', hint: 'view', href: '/chat' },
  { label: 'Guardrails', hint: 'view', href: '/guardrails' },
]

/** The Cmd-K jump list, and the keyboard path to any conversation. */
export function CommandMenu({ open, onClose }: { open: boolean; onClose: () => void }) {
  const [options, setOptions] = useState<Command[]>(VIEWS)

  useEffect(() => {
    if (!open) return
    let cancelled = false
    api
      .conversations({})
      .then((data) => {
        if (cancelled) return
        setOptions([
          ...VIEWS,
          ...data.conversations.map((conversation) => ({
            label: conversation.awb,
            hint: [conversation.status.replace('_', ' '), conversation.brand, conversation.language]
              .filter(Boolean)
              .join(' · '),
            href: `/?c=${conversation.id}`,
          })),
        ])
      })
      .catch(() => setOptions(VIEWS))
    return () => {
      cancelled = true
    }
  }, [open])

  return (
    <Dialog open={open} onClose={onClose} maxWidth="sm" fullWidth>
      <Autocomplete
        open
        autoHighlight
        options={options}
        getOptionLabel={(option) => option.label}
        isOptionEqualToValue={(option, value) => option.href === value.href}
        onChange={(_, value) => {
          if (!value) return
          onClose()
          window.location.href = value.href
        }}
        renderOption={(props, option) => (
          <Box component="li" {...props} key={option.href}>
            <Box sx={{ flex: 1, minWidth: 0 }}>
              <Typography sx={{ fontSize: 13, fontWeight: 500 }} noWrap>
                {option.label}
              </Typography>
              <Typography sx={{ fontSize: 11.5, color: 'text.secondary' }} noWrap>
                {option.hint}
              </Typography>
            </Box>
          </Box>
        )}
        renderInput={(params) => (
          <TextField {...params} autoFocus placeholder="Jump to a conversation or view…" sx={{ p: 1.5 }} />
        )}
      />
    </Dialog>
  )
}
