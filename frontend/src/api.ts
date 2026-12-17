export const API_BASE = (
  import.meta.env.VITE_API_URL || 'http://localhost:7777'
).replace(/\/$/, '')

export const AGENT_ID = import.meta.env.VITE_AGENT_ID || 'chef-personal-ia'

export interface User {
  id: string
  email: string
}

export interface AuthResponse {
  access_token: string
  token_type: 'bearer'
  user: User
}

export interface ChatSession {
  session_id: string
  session_name?: string | null
  created_at?: string | null
  updated_at?: string | null
}

export interface SessionRun {
  run_input?: string | { content?: string } | null
  content?: string | null
  messages?: Array<{ role?: string; content?: string | { text?: string } }>
}

export interface UploadedDocument {
  id: string
  filename: string
  uploaded_at: string
}

interface ApiError {
  detail?: string
  message?: string
}

export async function apiRequest<T>(
  path: string,
  token?: string,
  init: RequestInit = {},
): Promise<T> {
  const headers = new Headers(init.headers)
  if (token) headers.set('Authorization', `Bearer ${token}`)
  if (init.body && !(init.body instanceof FormData)) {
    headers.set('Content-Type', 'application/json')
  }

  const response = await fetch(`${API_BASE}${path}`, { ...init, headers })
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as ApiError
    throw new Error(body.detail || body.message || `Error HTTP ${response.status}`)
  }
  if (response.status === 204) return undefined as T
  return (await response.json()) as T
}

export async function listSessions(
  token: string,
  userId: string,
): Promise<ChatSession[]> {
  const query = new URLSearchParams({
    type: 'agent',
    component_id: AGENT_ID,
    user_id: userId,
    limit: '100',
  })
  const result = await apiRequest<{ data?: ChatSession[] }>(
    `/sessions?${query}`,
    token,
  )
  return result.data || []
}

export async function createSession(
  token: string,
  userId: string,
  name = 'Nueva conversación',
): Promise<ChatSession> {
  return apiRequest<ChatSession>('/sessions?type=agent', token, {
    method: 'POST',
    body: JSON.stringify({
      session_name: name,
      user_id: userId,
      agent_id: AGENT_ID,
    }),
  })
}

export async function getSessionRuns(
  token: string,
  userId: string,
  sessionId: string,
): Promise<SessionRun[]> {
  const query = new URLSearchParams({
    type: 'agent',
    user_id: userId,
    limit: '100',
  })
  const result = await apiRequest<SessionRun[] | { data?: SessionRun[] }>(
    `/sessions/${encodeURIComponent(sessionId)}/runs?${query}`,
    token,
  )
  return Array.isArray(result) ? result : result.data || []
}

export async function renameSession(
  token: string,
  userId: string,
  sessionId: string,
  name: string,
): Promise<void> {
  const query = new URLSearchParams({ type: 'agent', user_id: userId })
  await apiRequest(
    `/sessions/${encodeURIComponent(sessionId)}/rename?${query}`,
    token,
    {
      method: 'POST',
      body: JSON.stringify({ session_name: name }),
    },
  )
}

export async function deleteSession(
  token: string,
  userId: string,
  sessionId: string,
): Promise<void> {
  const query = new URLSearchParams({ type: 'agent', user_id: userId })
  await apiRequest(
    `/sessions/${encodeURIComponent(sessionId)}?${query}`,
    token,
    { method: 'DELETE' },
  )
}
