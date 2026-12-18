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
  apiRequest,
  createSession,
  deleteSession,
  getSessionMessages,
  listSessions,
  renameSession,
  sendChatMessage,
} from './api'
import type {
  AuthResponse,
  ChatMessage,
  ChatSession,
  UploadedDocument,
  User,
} from './api'

type Message = ChatMessage

type AuthMode = 'login' | 'register'

function getErrorMessage(error: unknown): string {
  return error instanceof Error ? error.message : 'Ocurrió un error inesperado.'
}

function sessionTitle(session: ChatSession): string {
  return session.name?.trim() || 'Nueva conversación'
}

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
      listSessions(token),
      apiRequest<{ documents: UploadedDocument[] }>('/api/documents', token),
    ])
      .then(([nextSessions, documentResult]) => {
        if (!active) return
        setSessions(nextSessions)
        setDocuments(documentResult.documents)
        setActiveSessionId((current) => current || nextSessions[0]?.thread_id || '')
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
    getSessionMessages(token, activeSessionId)
      .then((history) => {
        if (!active) return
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
      const created = await createSession(token)
      skipHistorySession.current = created.thread_id
      setSessions((current) => [created, ...current])
      setActiveSessionId(created.thread_id)
      setMessages([])
      setLoadingHistory(false)
      setSidebarOpen(false)
    } catch (requestError) {
      setError(getErrorMessage(requestError))
    }
  }

  async function selectConversation(sessionId: string) {
    if (sessionId !== activeSessionId) {
      setActiveSessionId(sessionId)
      setMessages([])
    }
    setSidebarOpen(false)
    setSessionMenuId('')
  }

  async function handleRename(session: ChatSession) {
    if (!token) return
    const value = window.prompt('Nuevo nombre para la conversación:', sessionTitle(session))
    const name = value?.trim()
    if (!name || name === sessionTitle(session)) return
    try {
      await renameSession(token, session.thread_id, name)
      setSessions((current) =>
        current.map((item) =>
          item.thread_id === session.thread_id
            ? { ...item, name }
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
    if (!token) return
    if (!window.confirm(`¿Eliminar «${sessionTitle(session)}» y su historial?`)) return
    try {
      await deleteSession(token, session.thread_id)
      const remaining = sessions.filter((item) => item.thread_id !== session.thread_id)
      setSessions(remaining)
      if (activeSessionId === session.thread_id) {
        setActiveSessionId(remaining[0]?.thread_id || '')
        setMessages([])
      }
    } catch (requestError) {
      setError(getErrorMessage(requestError))
    } finally {
      setSessionMenuId('')
    }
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
        const created = await createSession(token, name)
        sessionId = created.thread_id
        skipHistorySession.current = sessionId
        setSessions((current) => [created, ...current])
        setActiveSessionId(sessionId)
        setLoadingHistory(false)
      }

      setMessages((current) => [
        ...current,
        { role: 'user', content: message },
        { role: 'assistant', content: '' },
      ])

      setActivity('El chef está preparando la respuesta…')
      const result = await sendChatMessage(token, sessionId, message)
      setMessages((current) => {
        const next = [...current]
        const last = next[next.length - 1]
        if (last?.role === 'assistant') {
          next[next.length - 1] = {
            ...last,
            content: result.answer,
            sources: result.sources,
          }
        }
        return next
      })

      try {
        const updatedSessions = await listSessions(token)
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
                className={`session-row ${activeSessionId === session.thread_id ? 'session-active' : ''}`}
                key={session.thread_id}
              >
                <button className="session-select" onClick={() => void selectConversation(session.thread_id)}>
                  <span className="session-bullet" />
                  <span className="session-title">{sessionTitle(session)}</span>
                </button>
                <button
                  aria-label="Opciones de conversación"
                  className="session-more"
                  onClick={() => setSessionMenuId(sessionMenuId === session.thread_id ? '' : session.thread_id)}
                >
                  <MoreHorizontal size={17} />
                </button>
                {sessionMenuId === session.thread_id && (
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
                {sessions.find((session) => session.thread_id === activeSessionId)
                  ? sessionTitle(sessions.find((session) => session.thread_id === activeSessionId)!)
                  : 'Nueva conversación'}
              </span>
            </div>
          </div>
          <div className="topbar-actions">
            <span className="api-status"><span className="status-dot" /> LangChain conectado</span>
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
                        <>
                          <div className="markdown-content">
                            <ReactMarkdown>{message.content}</ReactMarkdown>
                          </div>
                          {message.sources && message.sources.length > 0 && (
                            <div className="message-citations">
                              <strong>Fuentes</strong>
                              {message.sources.map((source) => (
                                <span key={`${source.name}-${source.url || ''}`}>
                                  {source.url ? (
                                    <a href={source.url} rel="noreferrer" target="_blank">
                                      {source.name}
                                    </a>
                                  ) : source.name}
                                </span>
                              ))}
                            </div>
                          )}
                        </>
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
