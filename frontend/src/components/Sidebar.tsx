import ChatBubbleOutlineOutlinedIcon from '@mui/icons-material/ChatBubbleOutlineOutlined'
import InboxOutlinedIcon from '@mui/icons-material/InboxOutlined'
import ShieldOutlinedIcon from '@mui/icons-material/ShieldOutlined'
import Box from '@mui/material/Box'
import List from '@mui/material/List'
import ListItemButton from '@mui/material/ListItemButton'
import ListItemIcon from '@mui/material/ListItemIcon'
import ListItemText from '@mui/material/ListItemText'
import Typography from '@mui/material/Typography'

import { tokens } from '../theme'

const VIEWS = [
  { label: 'Console', href: '/', icon: InboxOutlinedIcon },
  { label: 'Chat', href: '/chat', icon: ChatBubbleOutlineOutlinedIcon },
  { label: 'Guardrails', href: '/guardrails', icon: ShieldOutlinedIcon },
]

const STATUS_VIEWS = [
  { label: 'All conversations', href: '/' },
  { label: 'Open', href: '/?status=open' },
  { label: 'Needs human', href: '/?status=needs_human' },
  { label: 'Resolved', href: '/?status=resolved' },
  { label: 'Opted out', href: '/?status=opted_out' },
]

function SectionLabel({ children }: { children: string }) {
  return (
    <Typography sx={{ px: 1.5, pt: 2, pb: 0.5, fontSize: 11.5, fontWeight: 500, color: 'text.disabled' }}>
      {children}
    </Typography>
  )
}

function NavRow({
  label,
  href,
  icon: Icon,
  active,
  onNavigate,
}: {
  label: string
  href: string
  icon?: React.ComponentType<{ sx?: object }>
  active: boolean
  onNavigate?: () => void
}) {
  return (
    <ListItemButton
      component="a"
      href={href}
      selected={active}
      aria-current={active ? 'page' : undefined}
      onClick={onNavigate}
      sx={{ py: 0.5, pl: Icon ? 1 : 3 }}
    >
      {Icon && (
        <ListItemIcon sx={{ minWidth: 22 }}>
          <Icon sx={{ fontSize: 16 }} />
        </ListItemIcon>
      )}
      <ListItemText
        disableTypography
        primary={
          <Typography sx={{ fontSize: 13, fontWeight: active ? 550 : 450, color: active ? 'text.primary' : undefined }} noWrap>
            {label}
          </Typography>
        }
      />
    </ListItemButton>
  )
}

/** Linear's sidebar: dimmer than the content, 32px rows, views as navigation. */
export function Sidebar({ pathname, onNavigate }: { pathname: string; onNavigate?: () => void }) {
  const isChat = pathname.startsWith('/chat')
  // the Console view stays selected whatever status filter is applied - the
  // view and the filter are two independent things
  const isConsole = !isChat && !pathname.startsWith('/guardrails')
  const query = new URLSearchParams(window.location.search)
  const status = query.get('status') ?? ''

  return (
    <Box
      sx={{
        width: 216,
        flex: 'none',
        display: 'flex',
        flexDirection: 'column',
        bgcolor: tokens.sidebar,
        borderRight: '1px solid',
        borderColor: 'divider',
        height: '100%',
        overflowY: 'auto',
      }}
    >
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, px: 1.5, height: 48 }}>
        <Box
          aria-hidden
          sx={{
            width: 18,
            height: 18,
            borderRadius: 0.75,
            bgcolor: 'primary.main',
            color: '#fff',
            fontSize: 11,
            fontWeight: 700,
            display: 'grid',
            placeItems: 'center',
          }}
        >
          D
        </Box>
        <Typography sx={{ fontSize: 13, fontWeight: 600, letterSpacing: -0.1 }}>NDR rescue</Typography>
      </Box>

      <SectionLabel>Views</SectionLabel>
      <List disablePadding sx={{ px: 0.75 }}>
        {VIEWS.map(({ label, href, icon }) => {
          const active = href === '/' ? isConsole : pathname.startsWith(href)
          return (
            <NavRow
              key={href}
              label={label}
              href={href}
              icon={icon}
              active={active}
              onNavigate={onNavigate}
            />
          )
        })}
      </List>

      {!isChat && (
        <>
          <SectionLabel>Status</SectionLabel>
          <List disablePadding sx={{ px: 0.75 }}>
            {STATUS_VIEWS.map(({ label, href }) => {
              const value = new URLSearchParams(href.split('?')[1] ?? '').get('status') ?? ''
              return (
                <NavRow
                  key={href}
                  label={label}
                  href={href}
                  active={isConsole && status === value}
                  onNavigate={onNavigate}
                />
              )
            })}
          </List>
        </>
      )}
    </Box>
  )
}
