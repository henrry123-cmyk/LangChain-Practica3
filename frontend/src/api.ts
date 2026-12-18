export const API_BASE = (
  import.meta.env.VITE_API_URL || 'http://localhost:7777'
).replace(/\/$/, '')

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
  thread_id: string
  name: string
  created_at?: string | null
  updated_at?: string | null
}

export interface Citation {
  name: string
  url?: string
}

export interface ChatMessage {
  role: 'user' | 'assistant'
  content: string
  sources?: Citation[]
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

export async function listSessions(token: string): Promise<ChatSession[]> {
  const result = await apiRequest<{ conversations: ChatSession[] }>(
    '/api/conversations',
    token,
  )
  return result.conversations
}

export async function createSession(
  token: string,
  name = 'Nueva conversación',
): Promise<ChatSession> {
  return apiRequest<ChatSession>('/api/conversations', token, {
    method: 'POST',
    body: JSON.stringify({ name }),
  })
}

export async function getSessionMessages(
  token: string,
  threadId: string,
): Promise<ChatMessage[]> {
  const result = await apiRequest<{ messages: ChatMessage[] }>(
    `/api/conversations/${encodeURIComponent(threadId)}/messages`,
    token,
  )
  return result.messages
}

export async function sendChatMessage(
  token: string,
  threadId: string,
  message: string,
): Promise<{ answer: string; sources: Citation[] }> {
  return apiRequest('/api/chat', token, {
    method: 'POST',
    body: JSON.stringify({ thread_id: threadId, message }),
  })
}

export async function renameSession(
  token: string,
  threadId: string,
  name: string,
): Promise<void> {
  await apiRequest(`/api/conversations/${encodeURIComponent(threadId)}`, token, {
    method: 'PATCH',
    body: JSON.stringify({ name }),
  })
}

export async function deleteSession(
  token: string,
  threadId: string,
): Promise<void> {
  await apiRequest(
    `/api/conversations/${encodeURIComponent(threadId)}`,
    token,
    { method: 'DELETE' },
  )
}
