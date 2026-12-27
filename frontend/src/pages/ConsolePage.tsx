import FilterListIcon from '@mui/icons-material/FilterList'
import Box from '@mui/material/Box'
import Button from '@mui/material/Button'
import IconButton from '@mui/material/IconButton'
import MenuItem from '@mui/material/MenuItem'
import Popover from '@mui/material/Popover'
import Select from '@mui/material/Select'
import Skeleton from '@mui/material/Skeleton'
import Stack from '@mui/material/Stack'
import TextField from '@mui/material/TextField'
import Typography from '@mui/material/Typography'
import { useEffect, useMemo, useRef, useState } from 'react'

import { api, type Conversation, type Filters } from '../api'
import { MessageBubble } from '../components/MessageBubble'
import { StatusChip } from '../components/StatusChip'
import { usePolling } from '../hooks/usePolling'
import { monoFont, tokens } from '../theme'

const REASONS = [
  'CUSTOMER_NOT_REACHABLE',
  'ADDRESS_ISSUE',
  'FUTURE_DELIVERY_REQUESTED',
  'CUSTOMER_REFUSED',
  'COD_NOT_READY',
]
const STATUSES = ['open', 'needs_human', 'resolved', 'opted_out']
const OUTCOMES = ['reattempt', 'address_update', 'prepaid', 'rto', 'opt_out']
const LANGUAGES = ['en', 'hi', 'hinglish', 'ta', 'tanglish']
const FILTER_KEYS = ['status', 'reason_code', 'outcome', 'language', 'brand', 'q'] as const

function readFilters(): Filters {
  const params = new URLSearchParams(window.location.search)
  const next: Filters = {}
  for (const key of FILTER_KEYS) {
    const value = params.get(key)
    if (value) next[key] = value
  }
  return next
}

/** The numbers, in one quiet line. Nulls are dropped rather than shown as a dash. */
/**
 * One filter dropdown. An empty value shows "Any" through `displayEmpty` and
 * `renderValue`, the placeholder pattern the MUI Select docs use - the label
 * then floats up as usual instead of sitting inside the box mis-aligned.
 */
function FilterSelect({
  label,
  value,
  options,
  onChange,
}: {
  label: string
  value: string
  options: [string, string][]
  onChange: (value: string) => void
}) {
  const labelOf = (selected: string) =>
    (options.find(([option]) => option === selected) ?? [selected, selected])[1]
  const any = `Any ${label.toLowerCase()}`

  return (
    <Select
      displayEmpty
      value={value}
      onChange={(event) => onChange(event.target.value)}
      inputProps={{ 'aria-label': label }}
      renderValue={(selected) =>
        selected ? (
          labelOf(String(selected))
        ) : (
          <Box component="span" sx={{ color: 'text.disabled' }}>
            {any}
          </Box>
        )
      }
      sx={{ width: '100%' }}
    >
      <MenuItem value="">{any}</MenuItem>
      {options.map(([optionValue, optionLabel]) => (
        <MenuItem key={optionValue} value={optionValue}>
          {optionLabel}
        </MenuItem>
      ))}
    </Select>
  )
}

function Row({
  conversation,
  selected,
  onSelect,
}: {
  conversation: Conversation
  selected: boolean
  onSelect: () => void
}) {
  const meta = [
    conversation.brand,
    conversation.reason_code?.replaceAll('_', ' ').toLowerCase(),
  ]
    .filter(Boolean)
    .join(' · ')

  return (
    <Box
      role="button"
      tabIndex={0}
      aria-current={selected ? 'true' : undefined}
      onClick={onSelect}
      onKeyDown={(event) => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault()
          onSelect()
        }
      }}
      sx={{
        px: 1.5,
        py: 0.75,
        cursor: 'pointer',
        bgcolor: selected ? 'rgba(47, 125, 92, 0.10)' : 'transparent',
        boxShadow: selected ? 'inset 2px 0 0 0 #2f7d5c' : 'none',
        '&:hover': { bgcolor: selected ? 'rgba(47, 125, 92, 0.14)' : tokens.hover },
        '&:focus-visible': { outline: '2px solid', outlineColor: 'primary.main', outlineOffset: -2 },
      }}
    >
      <Stack direction="row" spacing={1} sx={{ alignItems: 'center' }}>
        <Typography sx={{ fontFamily: monoFont, fontSize: 12.5, fontWeight: 500 }} noWrap>
          {conversation.awb}
        </Typography>
        <Box sx={{ flex: 1 }} />
        <StatusChip status={conversation.status} dotOnly />
      </Stack>
      <Typography sx={{ fontSize: 11.5, color: 'text.secondary' }} noWrap>
        {meta || '—'}
        {conversation.language ? ` · ${conversation.language}` : ''}
      </Typography>
    </Box>
  )
}

const LANGUAGE_NAMES: Record<string, string> = {
  en: 'English',
  hi: 'Hindi',
  hinglish: 'Hinglish',
  ta: 'Tamil',
  tanglish: 'Tanglish',
}

const OUTCOME_NAMES: Record<string, string> = {
  reattempt: 'Re-attempt',
  address_update: 'Address update',
  prepaid: 'Prepaid',
  rto: 'Return to origin',
  opt_out: 'Opted out',
}

function sentence(value: string | null | undefined): string {
  if (!value) return '—'
  const text = value.replaceAll('_', ' ').toLowerCase()
  return text.charAt(0).toUpperCase() + text.slice(1)
}

function Meta({ label, value }: { label: string; value: string }) {
  return (
    <Stack direction="row" spacing={0.75} sx={{ alignItems: 'baseline', whiteSpace: 'nowrap' }}>
      <Typography
        component="span"
        sx={{
          fontSize: 10.5,
          fontWeight: 700,
          letterSpacing: '0.04em',
          textTransform: 'uppercase',
          color: 'text.disabled',
        }}
      >
        {label}
      </Typography>
      <Typography component="span" sx={{ fontSize: 12.5, fontWeight: 500 }}>
        {value}
      </Typography>
    </Stack>
  )
}

function Detail({
  id,
  draft,
  onDraft,
  onChanged,
  onBack,
}: {
  id: string
  draft: string
  onDraft: (text: string) => void
  onChanged: () => void
  onBack: () => void
}) {
  const { data, stale, refresh } = usePolling(() => api.conversation(id), 3000, id)
  const [sending, setSending] = useState(false)
  const [error, setError] = useState('')
  const [takingOver, setTakingOver] = useState(false)
  const [takeOverError, setTakeOverError] = useState('')
  const threadBox = useRef<HTMLDivElement | null>(null)

  // a new message or a new thread scrolls to the newest message
  useEffect(() => {
    const box = threadBox.current
    if (box) box.scrollTop = box.scrollHeight
  }, [data?.messages.length, id])

  const send = async () => {
    const text = draft.trim()
    if (!text) return
    setSending(true)
    setError('')
    try {
      await api.reply(id, text)
      onDraft('')
      await refresh()
      onChanged()
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : 'Could not send the reply.')
    } finally {
      setSending(false)
    }
  }

  const takeOver = async () => {
    if (takingOver) return
    setTakingOver(true)
    setTakeOverError('')
    try {
      await api.takeover(id)
      await refresh()
      onChanged()
    } catch (exc) {
      setTakeOverError(exc instanceof Error ? exc.message : 'Could not take this over.')
    } finally {
      setTakingOver(false)
    }
  }

  const releaseToAgent = async () => {
    await api.release(id)
    await refresh()
    onChanged()
  }

  if (!data) {
    return (
      <Box sx={{ p: 2 }}>
        <Stack spacing={1.5}>
          <Skeleton variant="text" width="26%" height={22} />
          <Skeleton variant="rounded" height={110} />
          <Skeleton variant="rounded" height={34} />
        </Stack>
      </Box>
    )
  }

  const { conversation, messages, timeline } = data

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', minHeight: 0, height: { lg: '100%' } }}>
      <Stack
        direction="row"
        spacing={1}
        sx={{ px: 2, py: 1, alignItems: 'center', borderBottom: '1px solid', borderColor: 'divider' }}
      >
        <Button
          onClick={onBack}
          variant="text"
          sx={{ display: { lg: 'none' }, flex: 'none', color: 'text.secondary', mt: -0.25 }}
        >
          ‹ List
        </Button>
        <Box sx={{ minWidth: 0 }}>
          <Stack direction="row" spacing={1.25} sx={{ alignItems: 'center' }}>
            <Typography
              sx={{ fontFamily: monoFont, fontSize: 13.5, fontWeight: 700, color: 'primary.main' }}
            >
              {conversation.awb}
            </Typography>
            <StatusChip status={conversation.status} />
            {stale && (
              <Typography sx={{ fontSize: 11, color: 'warning.main' }}>reconnecting</Typography>
            )}
          </Stack>
          <Stack direction="row" spacing={2} sx={{ mt: 0.5, flexWrap: 'wrap', rowGap: 0.5 }}>
            <Meta label="Brand" value={conversation.brand ?? '—'} />
            <Meta
              label="Language"
              value={
                conversation.language
                  ? (LANGUAGE_NAMES[conversation.language] ?? conversation.language)
                  : '—'
              }
            />
            <Meta label="Reason" value={sentence(conversation.reason_code)} />
            <Meta
              label="Outcome"
              value={
                conversation.outcome
                  ? (OUTCOME_NAMES[conversation.outcome] ?? sentence(conversation.outcome))
                  : '—'
              }
            />
          </Stack>
        </Box>
        <Box sx={{ flex: 1 }} />
        {takeOverError && (
          <Typography sx={{ fontSize: 11.5, color: 'error.main', flex: 'none' }}>
            {takeOverError}
          </Typography>
        )}
        {conversation.opted_out !== 1 &&
          (conversation.human_takeover === 1 || Boolean(conversation.handoff_reason)) && (
          <Button
            variant="contained"
            onClick={releaseToAgent}
            sx={{ flex: 'none', minHeight: 40, px: 2.5, fontSize: 13.5 }}
          >
            Return to agent
          </Button>
        )}
        {conversation.opted_out !== 1 && !conversation.human_takeover && (
          <Button
            variant="contained"
            onClick={takeOver}
            disabled={takingOver}
            sx={{ flex: 'none', minHeight: 40, px: 2.5, fontSize: 13.5 }}
          >
            {takingOver ? 'Taking over…' : 'Take over'}
          </Button>
        )}
      </Stack>

      <Box
        ref={threadBox}
        sx={{ flex: { lg: 1 }, minHeight: 0, maxHeight: { xs: '52vh', lg: 'none' }, overflowY: 'auto' }}
      >
        <Box sx={{ maxWidth: 760, mx: 'auto', px: 2, py: 2 }}>
          <Stack spacing={1.25}>
            {messages.length === 0 ? (
              <Typography sx={{ fontSize: 12.5, color: 'text.secondary' }}>
                No messages yet — the opening message goes out when a conversation starts.
              </Typography>
            ) : (
              messages.map((message, index) => (
                <MessageBubble key={`${message.at}-${index}`} message={message} />
              ))
            )}
          </Stack>
        </Box>
      </Box>

      <Box sx={{ borderTop: '1px solid', borderColor: 'divider', flex: 'none', bgcolor: tokens.pane }}>
        <Box sx={{ maxWidth: 760, mx: 'auto', px: 2, py: 1.25 }}>
          <Typography sx={{ fontSize: 11.5, fontWeight: 500, color: 'text.disabled', mb: 0.75 }}>
            Activity
          </Typography>
          <Stack spacing={0.5} sx={{ maxHeight: 108, overflowY: 'auto' }}>
            {timeline.map((event, index) => (
              <Stack
                key={`${event.at}-${index}`}
                direction="row"
                spacing={1.5}
                sx={{ alignItems: 'baseline' }}
              >
                <Typography
                  sx={{ fontFamily: monoFont, fontSize: 11, color: 'text.disabled', flex: 'none' }}
                >
                  {event.at.slice(11, 19)}
                </Typography>
                <Typography sx={{ fontSize: 11.5, fontWeight: 500 }} noWrap>
                  {event.event}
                </Typography>
                <Typography sx={{ fontSize: 11.5, color: 'text.secondary' }} noWrap>
                  {event.detail}
                </Typography>
              </Stack>
            ))}
          </Stack>
        </Box>
      </Box>

      {error && (
        <Typography sx={{ px: 2, pb: 1, fontSize: 12, color: 'error.main' }}>{error}</Typography>
      )}
      {conversation.human_takeover === 1 && (
        <Typography sx={{ px: 2, pb: 1, fontSize: 11.5, color: 'text.secondary' }}>
          You have taken over — the agent is paused on this thread.
        </Typography>
      )}

      <Box sx={{ borderTop: '1px solid', borderColor: 'divider', bgcolor: 'background.paper' }}>
        {conversation.opted_out === 1 ? (
          <Typography sx={{ px: 2, py: 1.5, fontSize: 12, color: 'text.secondary' }}>
            This customer opted out — no messages can be sent on this thread.
          </Typography>
        ) : (
        <Stack
          direction={{ xs: 'column', sm: 'row' }}
          spacing={1}
          sx={{ maxWidth: 760, mx: 'auto', px: 2, py: 1.25 }}
        >
          <TextField
            fullWidth
            placeholder="Reply as the ops desk…"
            value={draft}
            onChange={(event) => onDraft(event.target.value)}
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
            disabled={sending || !draft.trim()}
            sx={{ minHeight: 46, px: 3 }}
          >
            Send
          </Button>
        </Stack>
        )}
      </Box>
    </Box>
  )
}

export function ConsolePage() {
  const [filters, setFilters] = useState<Filters>(readFilters)
  const [selected, setSelected] = useState<string | null>(
    () => new URLSearchParams(window.location.search).get('c'),
  )
  // Drafts are keyed by conversation: typing in one thread can never leak into
  // the next one an operator opens.
  const [drafts, setDrafts] = useState<Record<string, string>>({})
  const [anchor, setAnchor] = useState<HTMLElement | null>(null)
  // Below the large breakpoint the panes are shown one at a time: the list,
  // then the thread you picked, with a way back.
  const [mobileDetail, setMobileDetail] = useState(
    () => Boolean(new URLSearchParams(window.location.search).get('c')),
  )

  const filterKey = useMemo(() => JSON.stringify(filters), [filters])
  const conversations = usePolling(() => api.conversations(filters), 3000, filterKey)
  const brands = usePolling(() => api.brands(), 60000)

  const rows = conversations.data?.conversations ?? []
  const selectedId =
    selected && rows.some((row) => row.id === selected) ? selected : (rows[0]?.id ?? null)

  // Filters and the open conversation both live in the URL, so sidebar views,
  // quick-find links, refreshes and shares all land on the same screen. The id
  // written is the one on screen, so a search that filters the open thread out
  // cannot leave the old id behind in the address bar.
  useEffect(() => {
    const params = new URLSearchParams()
    for (const key of FILTER_KEYS) {
      const value = filters[key]
      if (value) params.set(key, value)
    }
    if (selectedId) params.set('c', selectedId)
    const query = params.toString()
    window.history.replaceState(null, '', query ? `/?${query}` : '/')
  }, [filters, selectedId])

  const set = (key: keyof Filters) => (value: string) => setFilters({ ...filters, [key]: value })
  const activeCount = FILTER_KEYS.filter((key) => key !== 'status' && filters[key]).length

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', height: { lg: '100%' }, minHeight: 0 }}>
      {conversations.stale && (
        <Box sx={{ px: 2, py: 0.75, borderBottom: '1px solid', borderColor: 'divider', bgcolor: '#fdf8ec' }}>
          <Typography sx={{ fontSize: 12, color: 'warning.main' }}>
            Cannot reach the server — showing the last data it sent. Retrying…
          </Typography>
        </Box>
      )}

      <Box
        sx={{
          display: 'grid',
          gridTemplateColumns: { xs: '1fr', lg: '340px 1fr' },
          flex: { lg: 1 },
          minHeight: 0,
          overflow: 'hidden',
          bgcolor: 'background.paper',
        }}
      >
        <Box
          sx={{
            display: { xs: mobileDetail ? 'none' : 'flex', lg: 'flex' },
            flexDirection: 'column',
            minHeight: 0,
            borderRight: { lg: '1px solid rgba(0, 0, 0, 0.07)' },
            borderBottom: { xs: '1px solid rgba(0, 0, 0, 0.07)', lg: 'none' },
            bgcolor: tokens.pane,
          }}
        >
          <Stack
            direction="row"
            spacing={1}
            sx={{
              px: 1.5,
              py: 1,
              alignItems: 'center',
              borderBottom: '1px solid rgba(0, 0, 0, 0.07)',
              bgcolor: 'background.paper',
            }}
          >
            <TextField
              placeholder="Search AWB"
              value={filters.q ?? ''}
              onChange={(event) => set('q')(event.target.value)}
              sx={{ flex: 1 }}
            />
            <IconButton
              aria-label="Filters"
              onClick={(event) => setAnchor(event.currentTarget)}
              sx={{ border: '1px solid', borderColor: activeCount ? 'primary.main' : 'divider', color: activeCount ? 'primary.main' : 'text.secondary' }}
            >
              <FilterListIcon sx={{ fontSize: 16 }} />
            </IconButton>
          </Stack>

          <Box sx={{ overflowY: 'auto', flex: { lg: 1 }, maxHeight: { xs: 220, lg: 'none' }, minHeight: 0, py: 0.5 }}>
            {rows.length === 0 ? (
              <Typography sx={{ p: 1.5, fontSize: 12.5, color: 'text.secondary' }}>
                No conversations match these filters.
              </Typography>
            ) : (
              rows.map((conversation) => (
                <Row
                  key={conversation.id}
                  conversation={conversation}
                  selected={conversation.id === selectedId}
                  onSelect={() => {
                  setSelected(conversation.id)
                  setMobileDetail(true)
                }}
                />
              ))
            )}
          </Box>

          <Popover
            open={Boolean(anchor)}
            anchorEl={anchor}
            onClose={() => setAnchor(null)}
            anchorOrigin={{ vertical: 'bottom', horizontal: 'left' }}
            transformOrigin={{ vertical: 'top', horizontal: 'left' }}
          >
            <Stack spacing={1.5} sx={{ p: 1.5, width: 260 }}>
              <FilterSelect
                label="Status"
                value={filters.status ?? ''}
                options={STATUSES.map((value) => [value, value.replace('_', ' ')])}
                onChange={set('status')}
              />
              <FilterSelect
                label="Reason"
                value={filters.reason_code ?? ''}
                options={REASONS.map((value) => [
                  value,
                  value.replaceAll('_', ' ').toLowerCase(),
                ])}
                onChange={set('reason_code')}
              />
              <FilterSelect
                label="Outcome"
                value={filters.outcome ?? ''}
                options={OUTCOMES.map((value) => [value, value])}
                onChange={set('outcome')}
              />
              <FilterSelect
                label="Language"
                value={filters.language ?? ''}
                options={LANGUAGES.map((value) => [value, value])}
                onChange={set('language')}
              />
              <FilterSelect
                label="Brand"
                value={filters.brand ?? ''}
                options={(brands.data?.brands ?? []).map((value) => [value, value])}
                onChange={set('brand')}
              />
              <Button
                variant="outlined"
                color="primary"
                fullWidth
                onClick={() => setFilters({})}
                disabled={activeCount === 0}
              >
                Clear filters
              </Button>
            </Stack>
          </Popover>
        </Box>

        <Box
          sx={{
            display: { xs: mobileDetail ? 'flex' : 'none', lg: 'flex' },
            flexDirection: 'column',
            minHeight: 0,
            minWidth: 0,
          }}
        >
          {selectedId ? (
            <Detail
              // remount per conversation: a pending send, an error from the last
              // thread, or its takeover failure must not follow the operator
              key={selectedId}
              id={selectedId}
              draft={drafts[selectedId] ?? ''}
              onDraft={(text) => setDrafts((current) => ({ ...current, [selectedId]: text }))}
              onChanged={() => {
                void conversations.refresh()
              }}
              onBack={() => setMobileDetail(false)}
            />
          ) : (
            <Box sx={{ p: 2 }}>
              <Typography sx={{ fontSize: 12.5, color: 'text.secondary' }}>
                Pick a conversation to see the transcript.
              </Typography>
            </Box>
          )}
        </Box>
      </Box>
    </Box>
  )
}
