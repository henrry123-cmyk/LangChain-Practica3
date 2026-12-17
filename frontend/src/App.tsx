import { useEffect, useRef, useState } from 'react'
import type { FormEvent, KeyboardEvent } from 'react'
import ReactMarkdown from 'react-markdown'
import {
  ChefHat,
  FileText,
  LogOut,
  Menu,
  Moon,
  MoreHorizontal,
  Pencil,
  Plus,
  Send,
  Sparkles,
  Sun,
  Trash2,
  Upload,
  X,
} from 'lucide-react'

import {
  AGENT_ID,
  API_BASE,
  apiRequest,
  createSession,
  deleteSession,
  getSessionRuns,
  listSessions,
  renameSession,
} from './api'
import type {
  AuthResponse,
  ChatSession,
  UploadedDocument,
  User,
} from './api'

type Message = {
  role: 'user' | 'assistant'
  content: string
}

type AuthMode = 'login' | 'register'

function getErrorMessage(error: unknown): string {
  return error instanceof Error ? error.message : 'Ocurrió un error inesperado.'
}

function sessionTitle(session: ChatSession): string {
  return session.session_name?.trim() || 'Nueva conversación'
}

function runText(value: SessionRunText): string {
  if (typeof value === 'string') return value
  if (value && typeof value.content === 'string') return value.content
  return ''
}

type SessionRunText = string | { content?: string } | null | undefined

function AuthScreen({
  onAuthenticated,
}: {
  onAuthenticated: (result: AuthResponse) => void
}) {
  const [mode, setMode] = useState<AuthMode>('login')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setBusy(true)
    setError('')
    try {
      const result = await apiRequest<AuthResponse>(
        `/api/auth/${mode === 'register' ? 'register' : 'login'}`,
        undefined,
        {
          method: 'POST',
          body: JSON.stringify({ email, password }),
        },
      )
      onAuthenticated(result)
    } catch (requestError) {
      setError(getErrorMessage(requestError))
    } finally {
      setBusy(false)
    }
  }

  return (
    <main className="auth-shell min-h-screen">
      <section className="auth-card">
        <div className="brand-mark">
          <ChefHat size={23} strokeWidth={2.2} />
        </div>
        <p className="eyebrow">TU COCINA, A TU MANERA</p>
        <h1>{mode === 'login' ? 'Qué bueno verte.' : 'Tu cocina empieza aquí.'}</h1>
        <p className="auth-copy">
          Recetas sencillas, ideas para sustituir ingredientes y tus recetarios
          siempre a mano.
        </p>

        <form className="auth-form" onSubmit={submit}>
          <label htmlFor="email">Correo electrónico</label>
          <input
            autoComplete="email"
            id="email"
            onChange={(event) => setEmail(event.target.value)}
            placeholder="tu@correo.com"
            required
            type="email"
            value={email}
          />
          <label htmlFor="password">Contraseña</label>
          <input
            autoComplete={mode === 'register' ? 'new-password' : 'current-password'}
            id="password"
            minLength={8}
            onChange={(event) => setPassword(event.target.value)}
            placeholder="Mínimo 8 caracteres"
            required
            type="password"
            value={password}
          />
          {error && <p className="form-error">{error}</p>}
          <button className="primary-button auth-submit" disabled={busy} type="submit">
            {busy
              ? 'Un momento…'
              : mode === 'login'
                ? 'Iniciar sesión'
                : 'Crear cuenta'}
          </button>
        </form>

        <p className="auth-switch">
          {mode === 'login' ? '¿Primera vez por aquí?' : '¿Ya tienes una cuenta?'}{' '}
          <button
            onClick={() => {
              setMode(mode === 'login' ? 'register' : 'login')
              setError('')
            }}
            type="button"
          >
            {mode === 'login' ? 'Regístrate' : 'Inicia sesión'}
          </button>
        </p>
        <div className="auth-footnote">
          <span className="status-dot" />
          Tus conversaciones se guardan en privado
        </div>
      </section>
      <aside className="auth-art">
        <div className="art-glow" />
        <div className="art-content">
          <div className="art-icon"><Sparkles size={18} /></div>
          <p className="eyebrow">CHEF PERSONAL IA</p>
          <h2>Una buena receta empieza con lo que ya tienes.</h2>
          <p>
            Cuéntame qué hay en tu cocina. Juntos encontraremos algo delicioso.
          </p>
          <div className="art-pills">
            <span>Recetas caseras</span>
            <span>Sustituciones útiles</span>
            <span>Tu propio recetario</span>
          </div>
        </div>
        <div className="art-decoration art-decoration-one" />
        <div className="art-decoration art-decoration-two" />
      </aside>
    </main>
  )
}

function readRunEvent(event: Record<string, unknown>): {
  content?: string
  type: string
  toolName?: string
} {
  let payload: Record<string, unknown> = event
  if (typeof event.data === 'string') {
    try {
      const parsed: unknown = JSON.parse(event.data)
      if (parsed && typeof parsed === 'object') {
        payload = parsed as Record<string, unknown>
      }
    } catch {
      return { type: String(event.event || ''), content: event.data }
    }
  } else if (event.data && typeof event.data === 'object') {
    payload = event.data as Record<string, unknown>
  }

  const type = String(payload.event || event.event || payload.type || '')
  const content =
    typeof payload.content === 'string'
      ? payload.content
      : typeof payload.delta === 'string'
        ? payload.delta
        : undefined
  const tool =
    payload.tool && typeof payload.tool === 'object'
      ? (payload.tool as Record<string, unknown>)
      : undefined
  const toolName =
    typeof payload.tool_name === 'string'
      ? payload.tool_name
      : typeof tool?.tool_name === 'string'
        ? tool.tool_name
        : undefined

  return { type, content, toolName }
}

function extractJsonObjects(buffer: string): {
  events: Record<string, unknown>[]
  remainder: string
} {
  const events: Record<string, unknown>[] = []
  let start = -1
  let depth = 0
  let inString = false
  let escaped = false

  for (let index = 0; index < buffer.length; index += 1) {
    const character = buffer[index]
    if (start < 0) {
      if (character === '{') {
        start = index
        depth = 1
      }
      continue
    }

    if (inString) {
      if (escaped) escaped = false
      else if (character === '\\') escaped = true
      else if (character === '"') inString = false
      continue
    }

    if (character === '"') inString = true
    else if (character === '{') depth += 1
    else if (character === '}') {
      depth -= 1
      if (depth === 0) {
        const parsed: unknown = JSON.parse(buffer.slice(start, index + 1))
        if (parsed && typeof parsed === 'object') {
          events.push(parsed as Record<string, unknown>)
        }
        start = -1
      }
    }
  }

  return {
    events,
    remainder: start < 0 ? '' : buffer.slice(start),
  }
}

function App() {
  const [token, setToken] = useState(() => sessionStorage.getItem('chef_token') || '')
  const [user, setUser] = useState<User | null>(null)
  const userId = user?.id
  const [authLoading, setAuthLoading] = useState(() =>
    Boolean(sessionStorage.getItem('chef_token')),
  )
  const [sessions, setSessions] = useState<ChatSession[]>([])
  const [documents, setDocuments] = useState<UploadedDocument[]>([])
  const [activeSessionId, setActiveSessionId] = useState('')
  const [messages, setMessages] = useState<Message[]>([])
  const [draft, setDraft] = useState('')
  const [busy, setBusy] = useState(false)
  const [loadingHistory, setLoadingHistory] = useState(false)
  const [uploading, setUploading] = useState(false)
  const [activity, setActivity] = useState('')
  const [error, setError] = useState('')
  const [theme, setTheme] = useState<'light' | 'dark'>(() =>
    localStorage.getItem('chef_theme') === 'dark' ? 'dark' : 'light',
  )
  const [sidebarOpen, setSidebarOpen] = useState(false)
  const [sessionMenuId, setSessionMenuId] = useState('')
  const fileInput = useRef<HTMLInputElement>(null)
  const messagesEnd = useRef<HTMLDivElement>(null)
  const skipHistorySession = useRef('')

  useEffect(() => {
    document.documentElement.classList.toggle('dark', theme === 'dark')
    localStorage.setItem('chef_theme', theme)
  }, [theme])

  useEffect(() => {
    if (!token) return
    let active = true
    apiRequest<User>('/api/auth/me', token)
      .then((currentUser) => {
        if (active) setUser(currentUser)
      })
      .catch(() => {
        sessionStorage.removeItem('chef_token')
        if (active) {
          setToken('')
          setUser(null)
        }
      })
      .finally(() => {
        if (active) setAuthLoading(false)
      })
    return () => {
      active = false
    }
  }, [token])

  useEffect(() => {
    if (!token || !userId) return
    let active = true
    Promise.all([
      listSessions(token, userId),
      apiRequest<{ documents: UploadedDocument[] }>('/api/documents', token),
    ])
      .then(([nextSessions, documentResult]) => {
        if (!active) return
        setSessions(nextSessions)
        setDocuments(documentResult.documents)
        setActiveSessionId((current) => current || nextSessions[0]?.session_id || '')
      })
      .catch((requestError: unknown) => {
        if (active) setError(getErrorMessage(requestError))
      })
    return () => {
      active = false
    }
  }, [token, userId])

  useEffect(() => {
    if (!token || !userId || !activeSessionId) return
    if (skipHistorySession.current === activeSessionId) {
      skipHistorySession.current = ''
      return
    }
    let active = true
    setLoadingHistory(true)
    getSessionRuns(token, userId, activeSessionId)
      .then((runs) => {
        if (!active) return
        const history: Message[] = []
        for (const run of runs) {
          const prompt = runText(run.run_input)
          if (prompt) history.push({ role: 'user', content: prompt })
          if (typeof run.content === 'string' && run.content) {
            history.push({ role: 'assistant', content: run.content })
          }
        }
        setMessages(history)
      })
      .catch((requestError: unknown) => {
        if (active) setError(getErrorMessage(requestError))
      })
      .finally(() => {
        if (active) setLoadingHistory(false)
      })
    return () => {
      active = false
    }
  }, [token, userId, activeSessionId])

  useEffect(() => {
    messagesEnd.current?.scrollIntoView({ behavior: 'smooth', block: 'end' })
  }, [messages, activity])

  function acceptAuthentication(result: AuthResponse) {
    sessionStorage.setItem('chef_token', result.access_token)
    setError('')
    setToken(result.access_token)
    setUser(result.user)
    setSessions([])
    setDocuments([])
    setActiveSessionId('')
    setMessages([])
  }

  function logout() {
    sessionStorage.removeItem('chef_token')
    setToken('')
    setUser(null)
    setSessions([])
    setDocuments([])
    setActiveSessionId('')
    setMessages([])
    setError('')
  }

  async function startConversation() {
    if (!token || !user) return
    setError('')
    try {
      const created = await createSession(token, user.id)
      setSessions((current) => [created, ...current])
      setActiveSessionId(created.session_id)
      setMessages([])
      setSidebarOpen(false)
    } catch (requestError) {
      setError(getErrorMessage(requestError))
    }
  }

  async function selectConversation(sessionId: string) {
    setActiveSessionId(sessionId)
    setMessages([])
    setSidebarOpen(false)
    setSessionMenuId('')
  }

  async function handleRename(session: ChatSession) {
    if (!token || !user) return
    const value = window.prompt('Nuevo nombre para la conversación:', sessionTitle(session))
    const name = value?.trim()
    if (!name || name === sessionTitle(session)) return
    try {
      await renameSession(token, user.id, session.session_id, name)
      setSessions((current) =>
        current.map((item) =>
          item.session_id === session.session_id
            ? { ...item, session_name: name }
            : item,
        ),
      )
    } catch (requestError) {
      setError(getErrorMessage(requestError))
    } finally {
      setSessionMenuId('')
    }
  }

  async function handleDelete(session: ChatSession) {
    if (!token || !user) return
    if (!window.confirm(`¿Eliminar «${sessionTitle(session)}» y su historial?`)) return
    try {
      await deleteSession(token, user.id, session.session_id)
      const remaining = sessions.filter((item) => item.session_id !== session.session_id)
      setSessions(remaining)
      if (activeSessionId === session.session_id) {
        setActiveSessionId(remaining[0]?.session_id || '')
        setMessages([])
      }
    } catch (requestError) {
      setError(getErrorMessage(requestError))
    } finally {
      setSessionMenuId('')
    }
  }

  function updateAssistantMessage(content: string) {
    setMessages((current) => {
      const next = [...current]
      const last = next[next.length - 1]
      if (last?.role === 'assistant') {
        next[next.length - 1] = { ...last, content }
      } else {
        next.push({ role: 'assistant', content })
      }
      return next
    })
  }

  async function sendMessage(value = draft) {
    const message = value.trim()
    if (!message || !token || !user || busy) return
    setError('')
    setDraft('')
    setBusy(true)
    setActivity('Consultando tus recetas y preparando una respuesta…')

    let sessionId = activeSessionId
    try {
      if (!sessionId) {
        const name = message.replace(/\s+/g, ' ').slice(0, 56)
        const created = await createSession(token, user.id, name)
        sessionId = created.session_id
        skipHistorySession.current = sessionId
        setSessions((current) => [created, ...current])
        setActiveSessionId(sessionId)
      }

      setMessages((current) => [
        ...current,
        { role: 'user', content: message },
        { role: 'assistant', content: '' },
      ])

      const form = new FormData()
      form.set('message', message)
      form.set('stream', 'true')
      form.set('session_id', sessionId)
      form.set('user_id', user.id)

      const response = await fetch(`${API_BASE}/agents/${AGENT_ID}/runs`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${token}` },
        body: form,
      })
      if (!response.ok) {
        const body = (await response.json().catch(() => ({}))) as { detail?: string }
        throw new Error(body.detail || `No se pudo enviar el mensaje (${response.status}).`)
      }
      if (!response.body) throw new Error('El servidor no inició la respuesta en streaming.')

      const reader = response.body.getReader()
      const decoder = new TextDecoder()
      let buffer = ''
      let streamedContent = ''
      let completedContent = ''

      function processBuffer(final = false) {
        const extracted = extractJsonObjects(buffer)
        buffer = extracted.remainder
        for (const event of extracted.events) {
          const parsed = readRunEvent(event)
          if (parsed.type.includes('ToolCallStarted')) {
            setActivity(
              parsed.toolName?.toLowerCase().includes('duck')
                ? 'Buscando equivalencias e información nutricional…'
                : 'Consultando el recetario y las herramientas disponibles…',
            )
          } else if (parsed.type.includes('ToolCallCompleted')) {
            setActivity('Organizando la respuesta…')
          }
          if (parsed.type === 'RunContent' && parsed.content) {
            streamedContent += parsed.content
            updateAssistantMessage(streamedContent)
          } else if (parsed.type === 'RunCompleted' && parsed.content) {
            completedContent = parsed.content
          }
        }
        if (final && !streamedContent && completedContent) {
          updateAssistantMessage(completedContent)
        }
      }

      while (true) {
        const { done, value: chunk } = await reader.read()
        if (done) break
        buffer += decoder.decode(chunk, { stream: true })
        processBuffer()
      }
      buffer += decoder.decode()
      processBuffer(true)
      setActivity('')

      try {
        const updatedSessions = await listSessions(token, user.id)
        setSessions(updatedSessions)
      } catch (requestError) {
        setError(getErrorMessage(requestError))
      }
    } catch (requestError) {
      setActivity('')
      setError(getErrorMessage(requestError))
      setMessages((current) => {
        const next = [...current]
        if (next[next.length - 1]?.role === 'assistant') {
          next[next.length - 1] = {
            role: 'assistant',
            content: 'No pude completar la respuesta. Revisa la conexión e inténtalo otra vez.',
          }
        }
        return next
      })
    } finally {
      setBusy(false)
      setActivity('')
    }
  }

  function submitMessage(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    void sendMessage()
  }

  function onComposerKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault()
      void sendMessage()
    }
  }

  async function uploadPdf(file?: File) {
    if (!file || !token) return
    setError('')
    setUploading(true)
    const form = new FormData()
    form.append('file', file)
    try {
      const result = await apiRequest<{ id: string; filename: string }>(
        '/api/documents/upload',
        token,
        { method: 'POST', body: form },
      )
      setDocuments((current) => [
        { id: result.id, filename: result.filename, uploaded_at: new Date().toISOString() },
        ...current,
      ])
    } catch (requestError) {
      setError(getErrorMessage(requestError))
    } finally {
      setUploading(false)
      if (fileInput.current) fileInput.current.value = ''
    }
  }

  if (authLoading) {
    return <div className="boot-screen"><span className="loading-orb" />Preparando tu cocina…</div>
  }
  if (!token || !user) return <AuthScreen onAuthenticated={acceptAuthentication} />

  return (
    <main className="app-shell flex h-screen w-full overflow-hidden">
      <div className={`sidebar-backdrop ${sidebarOpen ? 'visible' : ''}`} onClick={() => setSidebarOpen(false)} />
      <aside className={`sidebar ${sidebarOpen ? 'sidebar-open' : ''}`}>
        <div className="sidebar-brand">
          <div className="brand-mark small"><ChefHat size={19} /></div>
          <div>
            <strong>Casa y Sazón</strong>
            <span>Tu chef personal</span>
          </div>
          <button aria-label="Cerrar menú" className="icon-button mobile-close" onClick={() => setSidebarOpen(false)}>
            <X size={18} />
          </button>
        </div>

        <button className="new-chat-button transition-colors duration-200" onClick={() => void startConversation()}>
          <Plus size={18} />
          <span>Nueva conversación</span>
        </button>

        <div className="sidebar-section-heading">
          <span>CONVERSACIONES</span>
          <span className="count-pill">{sessions.length}</span>
        </div>
        <div className="session-list">
          {sessions.length === 0 ? (
            <div className="sidebar-empty">Tus conversaciones aparecerán aquí.</div>
          ) : (
            sessions.map((session) => (
              <div
                className={`session-row ${activeSessionId === session.session_id ? 'session-active' : ''}`}
                key={session.session_id}
              >
                <button className="session-select" onClick={() => void selectConversation(session.session_id)}>
                  <span className="session-bullet" />
                  <span className="session-title">{sessionTitle(session)}</span>
                </button>
                <button
                  aria-label="Opciones de conversación"
                  className="session-more"
                  onClick={() => setSessionMenuId(sessionMenuId === session.session_id ? '' : session.session_id)}
                >
                  <MoreHorizontal size={17} />
                </button>
                {sessionMenuId === session.session_id && (
                  <div className="session-menu">
                    <button onClick={() => void handleRename(session)}><Pencil size={14} />Renombrar</button>
                    <button className="danger-action" onClick={() => void handleDelete(session)}><Trash2 size={14} />Eliminar</button>
                  </div>
                )}
              </div>
            ))
          )}
        </div>

        <div className="documents-panel">
          <div className="documents-heading">
            <div>
              <div className="sidebar-section-heading no-margin">MI RECETARIO</div>
              <span className="documents-subtitle">PDFs privados para tus consultas</span>
            </div>
            <FileText size={17} />
          </div>
          <input
            accept=".pdf,application/pdf"
            className="visually-hidden"
            onChange={(event) => void uploadPdf(event.target.files?.[0])}
            ref={fileInput}
            type="file"
          />
          <button className="upload-button" disabled={uploading} onClick={() => fileInput.current?.click()}>
            <Upload size={15} />
            {uploading ? 'Procesando PDF…' : 'Subir recetario PDF'}
          </button>
          <div className="document-list">
            {documents.length === 0 ? (
              <span className="document-empty">Aún no has subido documentos.</span>
            ) : (
              documents.map((document) => (
                <div className="document-item" key={document.id}>
                  <FileText size={14} />
                  <span title={document.filename}>{document.filename}</span>
                </div>
              ))
            )}
          </div>
        </div>

        <div className="sidebar-user">
          <div className="avatar">{user.email.slice(0, 1).toUpperCase()}</div>
          <div className="user-copy">
            <strong>{user.email}</strong>
            <span>Cuenta personal</span>
          </div>
          <button aria-label="Cerrar sesión" className="icon-button" onClick={logout} title="Cerrar sesión">
            <LogOut size={17} />
          </button>
        </div>
      </aside>

      <section className="chat-panel">
        <header className="topbar">
          <div className="topbar-left">
            <button aria-label="Abrir menú" className="icon-button mobile-menu" onClick={() => setSidebarOpen(true)}>
              <Menu size={19} />
            </button>
            <div className="chef-status">
              <span className="status-dot" />
              <span>Chef Personal IA</span>
              <span className="topbar-divider">/</span>
              <span className="topbar-context">
                {sessions.find((session) => session.session_id === activeSessionId)
                  ? sessionTitle(sessions.find((session) => session.session_id === activeSessionId)!)
                  : 'Nueva conversación'}
              </span>
            </div>
          </div>
          <div className="topbar-actions">
            <span className="api-status"><span className="status-dot" /> AgentOS conectado</span>
            <button
              aria-label={theme === 'light' ? 'Activar tema oscuro' : 'Activar tema claro'}
              className="icon-button theme-toggle"
              onClick={() => setTheme(theme === 'light' ? 'dark' : 'light')}
            >
              {theme === 'light' ? <Moon size={18} /> : <Sun size={18} />}
            </button>
          </div>
        </header>

        {error && (
          <div className="error-banner">
            <span>{error}</span>
            <button aria-label="Cerrar aviso" onClick={() => setError('')}><X size={16} /></button>
          </div>
        )}

        <div className="conversation">
          <div className="conversation-inner">
            {loadingHistory ? (
              <div className="history-loading"><span className="loading-orb" />Cargando conversación…</div>
            ) : messages.length === 0 ? (
              <div className="welcome">
                <div className="welcome-symbol"><ChefHat size={29} /></div>
                <p className="eyebrow">BUENAS IDEAS, BUENOS INGREDIENTES</p>
                <h1>¿Qué cocinamos hoy?</h1>
                <p className="welcome-copy">
                  Pregúntame por una receta, comparte lo que tienes en la despensa
                  o sube un recetario para consultarlo.
                </p>
                <div className="suggestion-grid">
                  {[
                    'Dame una receta fácil con pollo y arroz',
                    '¿Con qué puedo sustituir la crema?',
                    'Ideas rápidas para una cena vegetariana',
                  ].map((suggestion) => (
                    <button key={suggestion} onClick={() => void sendMessage(suggestion)}>
                      <Sparkles size={15} />
                      {suggestion}
                    </button>
                  ))}
                </div>
              </div>
            ) : (
              <div className="message-list">
                {messages.map((message, index) => (
                  <article className={`message message-${message.role}`} key={`${index}-${message.role}`}>
                    {message.role === 'assistant' && (
                      <div className="message-avatar"><ChefHat size={16} /></div>
                    )}
                    <div className={`message-body ${message.role === 'user' ? 'user-bubble' : ''}`}>
                      {message.role === 'assistant' && !message.content ? (
                        <div className="thinking"><span /><span /><span /></div>
                      ) : message.role === 'assistant' ? (
                        <div className="markdown-content">
                          <ReactMarkdown>{message.content}</ReactMarkdown>
                        </div>
                      ) : (
                        <p>{message.content}</p>
                      )}
                    </div>
                  </article>
                ))}
                {busy && activity && (
                  <div className="activity-label"><span className="activity-pulse" />{activity}</div>
                )}
                <div ref={messagesEnd} />
              </div>
            )}
          </div>
        </div>

        <div className="composer-wrap">
          <form className="composer" onSubmit={submitMessage}>
            <textarea
              aria-label="Escribe tu mensaje"
              disabled={busy}
              onChange={(event) => setDraft(event.target.value)}
              onKeyDown={onComposerKeyDown}
              placeholder="Escribe tu pregunta sobre cocina…"
              rows={1}
              value={draft}
            />
            <div className="composer-footer">
              <span><Sparkles size={14} /> Respuestas en español, siempre</span>
              <button aria-label="Enviar mensaje" className="send-button" disabled={!draft.trim() || busy} type="submit">
                <Send size={17} />
              </button>
            </div>
          </form>
          <p className="composer-note">El Chef Personal IA puede equivocarse. Verifica siempre la información importante.</p>
        </div>
      </section>
    </main>
  )
}

export default App
