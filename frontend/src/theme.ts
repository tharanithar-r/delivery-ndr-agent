import { createTheme } from '@mui/material/styles'

/**
 * Linear-style light tokens: near-white canvas, a dimmer sidebar, tonal grey
 * steps instead of shadows, hairline borders, one muted green accent.
 * Density follows Linear's 4px grid: 36px rows, 13px body, tight line-height.
 */
export const tokens = {
  canvas: '#ffffff',
  // Four tonal steps so a section can be told from its neighbour without a
  // heavy line: page behind panels, pane inside a panel, white content, hover.
  page: '#eef0f3',
  sidebar: '#f8f8fa',
  pane: '#fbfbfc',
  surface: '#ffffff',
  subtle: '#f4f5f6',
  hover: '#f2f3f4',
  selected: '#eceef0',
  border: 'rgba(0, 0, 0, 0.07)',
  borderSoft: 'rgba(0, 0, 0, 0.05)',
  borderStrong: 'rgba(0, 0, 0, 0.12)',
  text: '#282a30',
  textSecondary: '#6b6f76',
  textMuted: '#8a8f98',
  accent: '#2f7d5c',
  accentHover: '#276a4e',
  accentSoft: 'rgba(47, 125, 92, 0.10)',
} as const

export const monoFont =
  'ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas, "Liberation Mono", monospace'

export const theme = createTheme({
  cssVariables: true,
  palette: {
    mode: 'light',
    contrastThreshold: 4.5,
    primary: { main: tokens.accent, light: '#4c9a76', dark: '#1f5c43', contrastText: '#ffffff' },
    secondary: { main: '#4a6b8a' },
    success: { main: tokens.accent },
    warning: { main: '#9a6a1f' },
    error: { main: '#b4402f' },
    info: { main: '#4a6b8a' },
    background: { default: tokens.page, paper: tokens.surface },
    text: { primary: tokens.text, secondary: tokens.textSecondary, disabled: tokens.textMuted },
    divider: tokens.border,
  },
  shape: { borderRadius: 6 },
  typography: {
    fontFamily:
      '"Inter Variable", Inter, system-ui, -apple-system, "Segoe UI", Roboto, Arial, sans-serif',
    fontSize: 13,
    h6: { fontSize: 15, fontWeight: 600, letterSpacing: -0.2 },
    subtitle1: { fontSize: 14, fontWeight: 600, letterSpacing: -0.1 },
    subtitle2: { fontSize: 13, fontWeight: 600 },
    body1: { fontSize: 13, lineHeight: 1.5 },
    body2: { fontSize: 13, lineHeight: 1.5 },
    caption: { fontSize: 11.5, letterSpacing: 0.1 },
    button: { fontSize: 13, fontWeight: 500, textTransform: 'none' },
  },
  components: {
    MuiCssBaseline: {
      styleOverrides: {
        body: {
          fontFeatureSettings: '"cv01" 1, "ss03" 1, "tnum" 1',
          WebkitFontSmoothing: 'antialiased',
          backgroundColor: tokens.page,
        },
        '*': { scrollbarWidth: 'thin' },
        '*::-webkit-scrollbar': { width: 10, height: 10 },
        '*::-webkit-scrollbar-thumb': {
          backgroundColor: '#d7d8dc',
          borderRadius: 8,
          border: '3px solid transparent',
          backgroundClip: 'content-box',
        },
        '*::-webkit-scrollbar-track': { background: 'transparent' },
      },
    },
    MuiButton: {
      defaultProps: { disableElevation: true, size: 'small' },
      styleOverrides: {
        root: { borderRadius: 6, minHeight: 28, fontWeight: 500, transition: 'background-color 120ms ease' },
        sizeSmall: { paddingInline: 10 },
      },
    },
    MuiIconButton: {
      defaultProps: { size: 'small' },
      styleOverrides: { root: { borderRadius: 6, color: tokens.textSecondary } },
    },
    MuiChip: {
      styleOverrides: {
        root: { height: 22, borderRadius: 5, fontSize: 11.5, fontWeight: 500 },
        label: { paddingLeft: 7, paddingRight: 7 },
      },
    },
    MuiPaper: {
      defaultProps: { elevation: 0 },
      styleOverrides: {
        rounded: { borderRadius: 8 },
        outlined: { borderColor: tokens.border, backgroundImage: 'none' },
      },
    },
    MuiCard: {
      defaultProps: { elevation: 0 },
      styleOverrides: {
        root: { borderRadius: 8, border: `1px solid ${tokens.border}`, boxShadow: 'none' },
      },
    },
    MuiAppBar: {
      defaultProps: { elevation: 0, color: 'transparent' },
      styleOverrides: {
        root: { backgroundColor: tokens.canvas, borderBottom: `1px solid ${tokens.border}` },
      },
    },
    MuiToolbar: { styleOverrides: { root: { minHeight: 48, paddingInline: 12 } } },
    MuiTextField: { defaultProps: { size: 'small' } },
    MuiSelect: { defaultProps: { size: 'small' } },
    MuiFormControl: { defaultProps: { size: 'small' } },
    MuiOutlinedInput: {
      styleOverrides: {
        root: { borderRadius: 6, fontSize: 13, backgroundColor: tokens.canvas },
        input: { padding: '6px 10px' },
        notchedOutline: { borderColor: tokens.border },
      },
    },
    MuiListItemButton: {
      styleOverrides: {
        root: {
          minHeight: 32,
          borderRadius: 6,
          paddingInline: 10,
          alignItems: 'center',
          color: tokens.textSecondary,
          '&.Mui-selected': {
            backgroundColor: tokens.selected,
            color: tokens.text,
            '& .MuiListItemIcon-root': { color: tokens.text },
          },
          '&.Mui-selected:hover': { backgroundColor: tokens.selected },
          '&:hover': { backgroundColor: tokens.hover },
        },
      },
    },
    MuiListItemIcon: { styleOverrides: { root: { minWidth: 22, color: tokens.textMuted } } },
    MuiMenu: {
      styleOverrides: {
        paper: {
          borderRadius: 8,
          border: `1px solid ${tokens.border}`,
          boxShadow: '0 8px 24px rgba(16, 18, 22, 0.10)',
          marginTop: 4,
        },
      },
    },
    MuiMenuItem: {
      styleOverrides: { root: { fontSize: 13, minHeight: 30, paddingBlock: 4 } },
    },
    MuiPopover: {
      styleOverrides: {
        paper: {
          borderRadius: 8,
          border: `1px solid ${tokens.border}`,
          boxShadow: '0 8px 24px rgba(16, 18, 22, 0.10)',
        },
      },
    },
    MuiDialog: {
      styleOverrides: {
        paper: {
          borderRadius: 10,
          border: `1px solid ${tokens.border}`,
          boxShadow: '0 16px 48px rgba(16, 18, 22, 0.18)',
        },
      },
    },
    MuiDrawer: {
      styleOverrides: { paper: { backgroundColor: tokens.sidebar, borderRight: `1px solid ${tokens.border}` } },
    },
    MuiAlert: { styleOverrides: { root: { borderRadius: 6, fontSize: 12.5, paddingBlock: 4 } } },
    MuiSkeleton: { styleOverrides: { rounded: { borderRadius: 6 } } },
    MuiTooltip: {
      styleOverrides: {
        tooltip: { borderRadius: 5, fontSize: 11.5, backgroundColor: '#2a2d33' },
      },
    },
    MuiDivider: { styleOverrides: { root: { borderColor: tokens.border } } },
  },
})
