export type Role = 'agent' | 'customer' | 'ops'

export interface Conversation {
  id: string
  awb: string
  status: string
  language: string | null
  reason_code: string | null
  outcome: string | null
  brand: string | null
  needs_human: number
  human_takeover: number
  handoff_reason?: string | null
  opted_out: number
  reminder_sent: number
  opened_at: string
  resolved_at: string | null
}

export interface Message {
  role: Role
  text: string
  at: string
  language?: string | null
}

export interface TimelineEvent {
  at: string
  event: string
  detail: string
}

export interface Metrics {
  contacted: number
  resolved: number
  rescued: number
  rescued_pct: number
  median_time_to_resolve_s: number | null
  cost_inr: number
  cost_per_rescue_inr: number | null
}

export interface Filters {
  status?: string
  reason_code?: string
  outcome?: string
  language?: string
  brand?: string
  q?: string
}

/**
 * FastAPI answers with {"detail": "..."} on 4xx and 5xx. Show that sentence,
 * not the raw body - and never a bare JSON blob in the UI.
 */
async function failure(response: Response): Promise<Error> {
  const body = await response.text()
  try {
    const parsed = JSON.parse(body) as { detail?: unknown }
    if (typeof parsed.detail === 'string' && parsed.detail.trim()) {
      return new Error(parsed.detail)
    }
    // FastAPI's validation errors are a list of {msg} objects
    if (Array.isArray(parsed.detail)) {
      const messages = parsed.detail
        .map((item) => (item as { msg?: string })?.msg)
        .filter(Boolean)
      if (messages.length) return new Error(messages.join('; '))
    }
  } catch {
    // not JSON - fall through to the raw text
  }
  return new Error(body.trim() || `${response.status} ${response.statusText}`)
}

async function get<T>(path: string): Promise<T> {
  const response = await fetch(path)
  if (!response.ok) throw await failure(response)
  return (await response.json()) as T
}

async function post<T>(path: string, body?: unknown): Promise<T> {
  const response = await fetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (!response.ok) throw await failure(response)
  return (await response.json()) as T
}

function query(filters: Filters): string {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(filters)) {
    if (value) params.set(key, value)
  }
  const text = params.toString()
  return text ? `?${text}` : ''
}

export const api = {
  conversations: (filters: Filters) =>
    get<{ conversations: Conversation[] }>(`/api/conversations${query(filters)}`),

  conversation: (id: string) =>
    get<{ conversation: Conversation; messages: Message[]; timeline: TimelineEvent[] }>(
      `/api/conversations/${id}`,
    ),

  takeover: (id: string) => post<{ conversation: Conversation }>(`/api/conversations/${id}/takeover`),

  release: (id: string) => post<{ conversation: Conversation }>(`/api/conversations/${id}/release`),

  reply: (id: string, text: string) =>
    post<{ messages: Message[] }>(`/api/conversations/${id}/reply`, { text }),

  metrics: () => get<Metrics>('/api/metrics'),

  brands: () => get<{ brands: string[] }>('/api/brands'),

  sendCustomerMessage: (id: string, text: string) =>
    post<{ messages: { text: string }[] }>(`/api/eval/conversations/${id}/messages`, { text }),
}
