import Box from '@mui/material/Box'
import Button from '@mui/material/Button'
import Divider from '@mui/material/Divider'
import MenuItem from '@mui/material/MenuItem'
import Select from '@mui/material/Select'
import Stack from '@mui/material/Stack'
import TextField from '@mui/material/TextField'
import Typography from '@mui/material/Typography'
import { useEffect, useRef, useState } from 'react'

import { api } from '../api'
import { MessageBubble } from '../components/MessageBubble'
import { StatusChip } from '../components/StatusChip'
import { usePolling } from '../hooks/usePolling'
import { monoFont } from '../theme'

function without(map: Record<string, string>, key: string): Record<string, string> {
  const next = { ...map }
  delete next[key]
  return next
}

export function ChatPage() {
  const conversations = usePolling(() => api.conversations({}), 3000)
  const [selected, setSelected] = useState('')
  // Drafts and errors are keyed by conversation, exactly like the ops console:
  // switching thread never carries text or a message from the previous one.
  const [drafts, setDrafts] = useState<Record<string, string>>({})
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [sending, setSending] = useState(false)
  const threadBox = useRef<HTMLDivElement | null>(null)

  const rows = conversations.data?.conversations ?? []
  const selectedId =
    selected && rows.some((row) => row.id === selected) ? selected : (rows[0]?.id ?? '')

  const thread = usePolling(
    () => (selectedId ? api.conversation(selectedId) : Promise.resolve(null)),
    3000,
    selectedId,
  )

  const messages = thread.data?.messages ?? []
  const conversation = thread.data?.conversation ?? null
  const draft = drafts[selectedId] ?? ''
  const error = errors[selectedId] ?? ''

  // keep the newest message in view
  useEffect(() => {
    const box = threadBox.current
    if (box) box.scrollTop = box.scrollHeight
  }, [messages.length, selectedId])

  const send = async () => {
    const idAtSend = selectedId
    const body = (drafts[idAtSend] ?? '').trim()
    if (!body || !idAtSend) return
    setSending(true)
    setErrors((current) => without(current, idAtSend))
    try {
      await api.sendCustomerMessage(idAtSend, body)
      // clear only the draft we actually sent, never the one now on screen
      setDrafts((current) => ({ ...current, [idAtSend]: '' }))
      await thread.refresh()
    } catch (exc) {
      setErrors((current) => ({
        ...current,
        [idAtSend]: exc instanceof Error ? exc.message : 'Could not send the message.',
      }))
    } finally {
      setSending(false)
    }
  }

  return (
    <Box sx={{ maxWidth: 680, mx: 'auto', px: 2, py: 2, height: { md: '100%' } }}>
      <Box
        sx={{
          border: '1px solid',
          borderColor: 'divider',
          bgcolor: 'background.paper',
          borderRadius: 2,
          display: 'flex',
          flexDirection: 'column',
          minHeight: 0,
          height: { md: '100%' },
        }}
      >
        <Stack
          direction="row"
          spacing={1.25}
          sx={{ px: 1.5, py: 1, alignItems: 'center', borderBottom: '1px solid', borderColor: 'divider' }}
        >
          <Select
            value={selectedId}
            onChange={(event) => setSelected(event.target.value)}
            displayEmpty
            aria-label="Conversation"
            sx={{
              width: 230,
              fontSize: 13.5,
              fontFamily: monoFont,
              '& .MuiSelect-select': { py: 1.25 },
            }}
          >
            {rows.map((row) => (
              <MenuItem key={row.id} value={row.id} sx={{ fontFamily: monoFont, fontSize: 12.5 }}>
                {row.awb}
              </MenuItem>
            ))}
          </Select>
          {conversation && <StatusChip status={conversation.status} />}
          {conversation?.human_takeover === 1 && (
            <Typography sx={{ fontSize: 11.5, color: 'text.secondary' }}>
              operator has taken over
            </Typography>
          )}
          {(conversations.stale || thread.stale) && (
            <Typography sx={{ fontSize: 11.5, color: 'warning.main', ml: 'auto' }}>
              reconnecting
            </Typography>
          )}
        </Stack>

        <Box
          ref={threadBox}
          sx={{
            flex: { md: 1 },
            minHeight: 0,
            maxHeight: { xs: '58vh', md: 'none' },
            overflowY: 'auto',
            px: 2,
            py: 2,
          }}
        >
          {messages.length === 0 ? (
            <Typography sx={{ fontSize: 12.5, color: 'text.secondary' }}>
              {selectedId
                ? 'No messages yet.'
                : 'No conversations yet — create one through the eval hook.'}
            </Typography>
          ) : (
            <Stack spacing={1.25}>
              {messages.map((message, index) => (
                <MessageBubble key={`${message.at}-${index}`} message={message} />
              ))}
            </Stack>
          )}
        </Box>

        <Divider />

        {error && (
          <Typography sx={{ px: 1.5, pt: 1, fontSize: 12, color: 'error.main' }}>{error}</Typography>
        )}

        <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1} sx={{ p: 1.25 }}>
          <TextField
            fullWidth
            placeholder="Type a message…"
            value={draft}
            onChange={(event) =>
              setDrafts((current) => ({ ...current, [selectedId]: event.target.value }))
            }
            onKeyDown={(event) => {
              if (event.key === 'Enter' && !event.shiftKey) {
                event.preventDefault()
                void send()
              }
            }}
            sx={{ '& .MuiOutlinedInput-input': { py: '12px', fontSize: 14 } }}
          />
          <Button
            variant="contained"
            onClick={send}
            disabled={sending || !draft.trim() || !selectedId}
            sx={{ minHeight: 46, px: 3 }}
          >
            Send
          </Button>
        </Stack>
      </Box>
    </Box>
  )
}
