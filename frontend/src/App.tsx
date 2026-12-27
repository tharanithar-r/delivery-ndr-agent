import MenuIcon from '@mui/icons-material/Menu'
import SearchOutlinedIcon from '@mui/icons-material/SearchOutlined'
import AppBar from '@mui/material/AppBar'
import Box from '@mui/material/Box'
import Button from '@mui/material/Button'
import Drawer from '@mui/material/Drawer'
import IconButton from '@mui/material/IconButton'
import Toolbar from '@mui/material/Toolbar'
import Typography from '@mui/material/Typography'
import { useEffect, useState } from 'react'

import { CommandMenu } from './components/CommandMenu'
import { HeaderMetrics } from './components/HeaderMetrics'
import { Sidebar } from './components/Sidebar'
import { ChatPage } from './pages/ChatPage'
import { ConsolePage } from './pages/ConsolePage'
import { GuardrailsPage } from './pages/GuardrailsPage'
import { monoFont } from './theme'

/** Two pages, no router: FastAPI serves the same index.html for / and /chat. */
function currentPath(): string {
  return window.location.pathname
}

export default function App() {
  const pathname = currentPath()
  const chat = pathname.startsWith('/chat')
  const guardrails = pathname.startsWith('/guardrails')
  const [drawerOpen, setDrawerOpen] = useState(false)
  const [commandOpen, setCommandOpen] = useState(false)

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault()
        setCommandOpen(true)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  return (
    <Box sx={{ display: 'flex', height: '100vh', overflow: 'hidden', bgcolor: 'background.default' }}>
      <Box
        component="a"
        href="#main-content"
        sx={{
          position: 'absolute',
          left: -9999,
          top: 8,
          zIndex: 1400,
          px: 1.5,
          py: 0.75,
          borderRadius: 1,
          bgcolor: 'background.paper',
          border: '1px solid',
          borderColor: 'divider',
          fontSize: 13,
          '&:focus': { left: 8 },
        }}
      >
        Skip to content
      </Box>

      {/* the sidebar is dimmer than the content, and gone on small screens */}
      <Box component="nav" aria-label="Primary" sx={{ display: { xs: 'none', md: 'block' } }}>
        <Sidebar pathname={pathname} />
      </Box>

      <Drawer open={drawerOpen} onClose={() => setDrawerOpen(false)}>
        <Sidebar pathname={pathname} onNavigate={() => setDrawerOpen(false)} />
      </Drawer>

      <Box sx={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column' }}>
        <AppBar position="sticky" sx={{ zIndex: (theme) => theme.zIndex.drawer + 1 }}>
          <Toolbar sx={{ gap: 1 }}>
            <IconButton
              aria-label="Open navigation"
              onClick={() => setDrawerOpen(true)}
              sx={{ display: { xs: 'inline-flex', md: 'none' } }}
            >
              <MenuIcon sx={{ fontSize: 18 }} />
            </IconButton>

            <Typography sx={{ fontSize: 13.5, fontWeight: 600, letterSpacing: -0.1 }}>
              {guardrails ? 'Guardrails' : chat ? 'Customer chat' : 'Conversations'}
            </Typography>

            {!chat && !guardrails && <HeaderMetrics />}

            <Box sx={{ flex: 1 }} />

            <Button
              variant="outlined"
              color="inherit"
              onClick={() => setCommandOpen(true)}
              startIcon={<SearchOutlinedIcon sx={{ fontSize: 15 }} />}
              sx={{
                color: 'primary.main',
                borderColor: 'primary.main',
                fontSize: 12.5,
                display: { xs: 'none', sm: 'inline-flex' },
              }}
            >
              Quick find
              <Box
                component="kbd"
                sx={{ ml: 1, fontFamily: monoFont, fontSize: 10.5, color: 'text.disabled' }}
              >
                ⌘K
              </Box>
            </Button>
          </Toolbar>
        </AppBar>

        <Box
          id="main-content"
          component="main"
          sx={{ flex: 1, minHeight: 0, overflowY: 'auto', overflowX: 'hidden' }}
        >
          {guardrails ? <GuardrailsPage /> : chat ? <ChatPage /> : <ConsolePage />}
        </Box>
      </Box>

      <CommandMenu open={commandOpen} onClose={() => setCommandOpen(false)} />
    </Box>
  )
}
