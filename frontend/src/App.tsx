import { useCallback, useEffect, useRef, useState } from 'react';
import {
  API_BASE_URL, DEMO_API_KEY, api, getStoredApiKey, storeApiKey, streamChat,
  type ApprovalItem, type ChatResponse, type Citation, type ConversationSummary,
  type DocumentItem, type EvaluationItem, type Health, type TimelineEvent,
} from './api';
import {
  Badge, EmptyState, ErrorBanner, GenericTable, JsonView, NoticeBanner, ObjectCards,
  Spinner, StatCard, formatBytes, formatDate, formatValue, isLocalProvider, statusTone,
} from './components/ui';

type Tab = 'chat' | 'conversations' | 'documents' | 'approvals' | 'evaluations' | 'observability';
interface ChatMessage { role: 'user' | 'assistant'; content: string; meta?: ChatResponse; }

const TABS: { id: Tab; label: string; hint: string }[] = [
  { id: 'chat', label: 'Chat', hint: 'Ask the multi-agent assistant' },
  { id: 'conversations', label: 'Conversations', hint: 'History and transcripts' },
  { id: 'documents', label: 'Documents', hint: 'Knowledge base sources' },
  { id: 'approvals', label: 'Approvals', hint: 'Human in the loop queue' },
  { id: 'evaluations', label: 'Evaluations', hint: 'Quality runs and review' },
  { id: 'observability', label: 'Observability', hint: 'Traces, cost and drift' },
];
const EXAMPLES = [
  'Summarise the key policies in the knowledge base with citations.',
  'What should I check before approving a vendor payment?',
  'Draft a short incident update based on the uploaded documents.',
];

function errText(e: unknown): string { return e instanceof Error ? e.message : 'Unexpected error.'; }

export default function App() {
  const [tab, setTab] = useState<Tab>('chat');
  const [apiKey, setApiKey] = useState(getStoredApiKey());
  const [apiKeyDraft, setApiKeyDraft] = useState(getStoredApiKey());
  const [health, setHealth] = useState<Health | null>(null);
  const [healthError, setHealthError] = useState('');

  const checkHealth = useCallback(async (key: string) => {
    try { setHealth(await api.health(key)); setHealthError(''); }
    catch (e) { setHealth(null); setHealthError(errText(e)); }
  }, []);
  useEffect(() => { void checkHealth(apiKey); }, [apiKey, checkHealth]);

  const saveApiKey = () => { storeApiKey(apiKeyDraft.trim()); setApiKey(apiKeyDraft.trim()); };

  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-mark" aria-hidden="true">MA</div>
          <div>
            <div className="brand-name">Multi-Agent Assistant</div>
            <div className="brand-sub">Enterprise AI workspace</div>
          </div>
        </div>

        <nav className="nav" aria-label="Main">
          {TABS.map((t) => (
            <button key={t.id} className={`nav-item${tab === t.id ? ' active' : ''}`} onClick={() => setTab(t.id)}>
              <span className="nav-label">{t.label}</span>
              <span className="nav-hint">{t.hint}</span>
            </button>
          ))}
        </nav>

        <div className="sidebar-card">
          <div className="sidebar-card-title">Service status</div>
          {health ? (
            <>
              <div className="row-gap"><Badge tone={statusTone(health.status)}>{health.status || 'unknown'}</Badge>
                {isLocalProvider(health.provider, health.model)
                  ? <Badge tone="violet">Local extractive mode</Badge>
                  : <Badge tone="blue">{health.provider || 'provider n/a'}</Badge>}
              </div>
              <p className="muted small">Model: {health.model || 'not reported'}<br />API: {API_BASE_URL}</p>
            </>
          ) : <p className="muted small">{healthError || 'Checking health…'}</p>}
          <button className="btn btn-ghost btn-small" onClick={() => void checkHealth(apiKey)}>Re-check</button>
        </div>

        <div className="sidebar-card">
          <label className="field-label" htmlFor="api-key">API key (X-API-Key)</label>
          <input id="api-key" className="input input-dark" type="password" value={apiKeyDraft}
            onChange={(e) => setApiKeyDraft(e.target.value)} autoComplete="off" />
          <p className="muted small">
            Stored only in this browser (localStorage). The prefilled value
            {' '}<code>{DEMO_API_KEY}</code> is a local demo placeholder, not a real secret.
          </p>
          <button className="btn btn-primary btn-small" onClick={saveApiKey}>Save key</button>
        </div>
      </aside>

      <main className="main">
        <header className="page-head">
          <div>
            <h1>{TABS.find((t) => t.id === tab)?.label}</h1>
            <p className="muted">{TABS.find((t) => t.id === tab)?.hint}</p>
          </div>
          {health && (
            <div className="row-gap">
              <Badge tone={isLocalProvider(health.provider, health.model) ? 'violet' : 'blue'}>
                {isLocalProvider(health.provider, health.model)
                  ? 'Local extractive mode · no external model call'
                  : `${health.provider || 'Provider'} · ${health.model || 'model n/a'}`}
              </Badge>
            </div>
          )}
        </header>

        {tab === 'chat' && <ChatView apiKey={apiKey} onOpenApprovals={() => setTab('approvals')} />}
        {tab === 'conversations' && <ConversationsView apiKey={apiKey} />}
        {tab === 'documents' && <DocumentsView apiKey={apiKey} />}
        {tab === 'approvals' && <ApprovalsView apiKey={apiKey} />}
        {tab === 'evaluations' && <EvaluationsView apiKey={apiKey} />}
        {tab === 'observability' && <ObservabilityView apiKey={apiKey} />}
      </main>
    </div>
  );
}

/* ---------------- Chat ---------------- */

function ChatView({ apiKey, onOpenApprovals }: { apiKey: string; onOpenApprovals: () => void }) {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState('');
  const [conversationId, setConversationId] = useState<string | undefined>();
  const [timeline, setTimeline] = useState<TimelineEvent[]>([]);
  const [citations, setCitations] = useState<Citation[]>([]);
  const [lastResponse, setLastResponse] = useState<ChatResponse | null>(null);
  const [sending, setSending] = useState(false);
  const [streaming, setStreaming] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const scrollRef = useRef<HTMLDivElement>(null);

  useEffect(() => { scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight, behavior: 'smooth' }); }, [messages, timeline]);

  const applyFinal = (res: ChatResponse) => {
    setConversationId(res.conversation_id);
    setTimeline(res.timeline || []);
    setCitations(res.citations || []);
    setLastResponse(res);
    setMessages((prev) => {
      const next = [...prev];
      for (let i = next.length - 1; i >= 0; i--) {
        if (next[i].role === 'assistant') { next[i] = { role: 'assistant', content: res.answer, meta: res }; break; }
      }
      return next;
    });
  };

  const send = async (raw?: string) => {
    const message = (raw ?? input).trim();
    if (!message || sending) return;
    setInput(''); setError(''); setNotice('');
    setTimeline([]); setCitations([]); setLastResponse(null);
    setMessages((prev) => [...prev, { role: 'user', content: message }, { role: 'assistant', content: '' }]);
    setSending(true); setStreaming(true);
    let receivedTokens = false;
    try {
      const res = await streamChat(apiKey, message, conversationId, {
        onTimeline: (event) => setTimeline((prev) => {
          const idx = prev.findIndex((p) => p.agent === event.agent && p.action === event.action);
          if (idx >= 0) { const next = [...prev]; next[idx] = event; return next; }
          return [...prev, event];
        }),
        onToken: (token) => {
          receivedTokens = true;
          setMessages((prev) => {
            const next = [...prev];
            const last = next[next.length - 1];
            if (last?.role === 'assistant') next[next.length - 1] = { ...last, content: last.content + token };
            return next;
          });
        },
        onDone: applyFinal,
      });
      applyFinal(res);
    } catch (streamError) {
      if (!receivedTokens) {
        try {
          setNotice('Streaming was unavailable, so the standard chat request was used instead.');
          applyFinal(await api.chat(apiKey, message, conversationId));
        } catch (e) {
          setError(errText(e));
          setMessages((prev) => prev.slice(0, -1));
        }
      } else {
        setError(`Stream interrupted: ${errText(streamError)}`);
      }
    } finally { setSending(false); setStreaming(false); }
  };

  const newConversation = () => {
    setMessages([]); setConversationId(undefined); setTimeline([]); setCitations([]);
    setLastResponse(null); setError(''); setNotice('');
  };

  const usage = lastResponse?.usage;

  return (
    <div className="chat-layout">
      <section className="card chat-card">
        <div className="card-head">
          <h2>Assistant</h2>
          <div className="row-gap">
            {conversationId && <Badge>Conversation {conversationId.slice(0, 8)}…</Badge>}
            <button className="btn btn-ghost btn-small" onClick={newConversation} disabled={sending}>New conversation</button>
          </div>
        </div>
        {error && <ErrorBanner message={error} />}
        {notice && <NoticeBanner message={notice} />}

        <div className="messages" ref={scrollRef}>
          {messages.length === 0 && (
            <div className="welcome">
              <h3>Ask a question grounded in your documents</h3>
              <p className="muted">Specialist agents plan, retrieve evidence, use tools and draft an answer with citations. Watch their activity on the right while the answer streams in.</p>
              <div className="chips">
                {EXAMPLES.map((ex) => <button key={ex} className="chip" onClick={() => void send(ex)}>{ex}</button>)}
              </div>
            </div>
          )}
          {messages.map((m, i) => (
            <div key={i} className={`message message-${m.role}`}>
              <div className="message-role">{m.role === 'user' ? 'You' : 'Assistant'}</div>
              <div className="message-body">
                {m.content || (sending && i === messages.length - 1 ? <span className="typing">Agents are working<span className="dots" /></span> : '')}
                {streaming && m.role === 'assistant' && i === messages.length - 1 && m.content && <span className="cursor" aria-hidden="true" />}
              </div>
              {m.meta && (
                <div className="message-meta">
                  <Badge tone={isLocalProvider(m.meta.provider, m.meta.model) ? 'violet' : 'blue'}>
                    {isLocalProvider(m.meta.provider, m.meta.model) ? 'Local extractive mode' : m.meta.provider || 'Provider n/a'}
                  </Badge>
                  <span className="muted small">{m.meta.model || ''}</span>
                  {m.meta.approval && (
                    <button className="btn btn-warn btn-small" onClick={onOpenApprovals}>
                      Approval {m.meta.approval.status}: {m.meta.approval.action} — review
                    </button>
                  )}
                </div>
              )}
            </div>
          ))}
        </div>

        <form className="composer" onSubmit={(e) => { e.preventDefault(); void send(); }}>
          <textarea className="input composer-input" rows={3} value={input} disabled={sending}
            placeholder="Ask about your documents, policies or workflows…"
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); void send(); } }} />
          <button className="btn btn-primary" type="submit" disabled={sending || !input.trim()}>
            {sending ? 'Working…' : 'Send'}
          </button>
        </form>
        <p className="muted small">Enter to send, Shift+Enter for a new line. Answers stream over Server-Sent Events with a standard request fallback.</p>
      </section>

      <aside className="inspector">
        <section className="card">
          <div className="card-head"><h2>Agent activity</h2>{sending && <Badge tone="amber">Live</Badge>}</div>
          {timeline.length === 0
            ? <EmptyState title="No agent activity yet" hint="The planner, retriever and tool steps for your next question will appear here." />
            : (
              <ol className="timeline">
                {timeline.map((event, i) => (
                  <li key={`${event.agent}-${event.action}-${i}`} className="timeline-item">
                    <span className={`timeline-dot dot-${statusTone(event.status)}`} aria-hidden="true" />
                    <div className="timeline-body">
                      <div className="row-gap wrap">
                        <strong>{event.agent}</strong>
                        <Badge tone={statusTone(event.status)}>{event.status}</Badge>
                        {event.duration_ms !== undefined && <span className="muted small">{Math.round(event.duration_ms)} ms</span>}
                      </div>
                      <div>{event.action}</div>
                      {event.detail && <div className="muted small detail">{event.detail}</div>}
                    </div>
                  </li>
                ))}
              </ol>
            )}
        </section>

        <section className="card">
          <div className="card-head"><h2>Citations</h2><Badge>{citations.length}</Badge></div>
          {citations.length === 0
            ? <EmptyState title="No citations yet" hint="Retrieved sources with relevance scores will be listed here." />
            : citations.map((c, i) => (
              <article key={`${c.source}-${c.chunk_id || i}`} className="citation">
                <div className="row-gap wrap">
                  <strong>[{i + 1}] {c.source}</strong>
                  {c.chunk_id && <span className="muted small">chunk {c.chunk_id}</span>}
                </div>
                {c.score !== undefined && (
                  <div className="score-row">
                    <div className="score-bar"><span style={{ width: `${Math.max(0, Math.min(100, c.score <= 1 ? c.score * 100 : c.score))}%` }} /></div>
                    <span className="small">{formatValue(c.score)}</span>
                  </div>
                )}
                {c.excerpt && <p className="muted small excerpt">{c.excerpt}</p>}
              </article>
            ))}
        </section>

        <section className="card">
          <div className="card-head"><h2>Usage</h2></div>
          {usage || lastResponse ? (
            <div className="stat-grid stat-grid-3">
              <StatCard label="Latency" value={usage?.latency_ms !== undefined ? `${Math.round(usage.latency_ms)} ms` : '—'} />
              <StatCard label="Tokens (est.)" value={formatValue(usage?.tokens_estimated)} />
              <StatCard label="Cost (est.)" value={usage?.cost_estimated_usd !== undefined ? `$${usage.cost_estimated_usd.toFixed(6)}` : '—'} />
            </div>
          ) : <EmptyState title="No usage data yet" hint="Latency, token and cost estimates appear after a response." />}
          {lastResponse && (
            <p className="muted small">
              Provider: {lastResponse.provider || 'n/a'} · Model: {lastResponse.model || 'n/a'}
              {isLocalProvider(lastResponse.provider, lastResponse.model) && ' · Local extractive mode, so no external model was called.'}
            </p>
          )}
        </section>
      </aside>
    </div>
  );
}

/* ---------------- Conversations ---------------- */

function ConversationsView({ apiKey }: { apiKey: string }) {
  const [items, setItems] = useState<ConversationSummary[]>([]);
  const [selected, setSelected] = useState<{ id: string; title?: string; messages: { role: string; content: string; created_at?: string }[] } | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    setLoading(true); setError('');
    try { setItems(await api.conversations(apiKey)); } catch (e) { setError(errText(e)); }
    finally { setLoading(false); }
  }, [apiKey]);
  useEffect(() => { void load(); }, [load]);

  const open = async (id: string) => {
    setLoadingDetail(true); setError('');
    try { setSelected(await api.conversation(apiKey, id)); } catch (e) { setError(errText(e)); }
    finally { setLoadingDetail(false); }
  };

  return (
    <div className="split-layout">
      <section className="card">
        <div className="card-head"><h2>History</h2><button className="btn btn-ghost btn-small" onClick={() => void load()}>Refresh</button></div>
        {error && <ErrorBanner message={error} />}
        {loading ? <Spinner label="Loading conversations…" /> : items.length === 0
          ? <EmptyState title="No conversations yet" hint="Start a chat and it will be saved here." />
          : (
            <ul className="list">
              {items.map((c) => (
                <li key={c.id}>
                  <button className={`list-item${selected?.id === c.id ? ' active' : ''}`} onClick={() => void open(c.id)}>
                    <span className="list-title">{c.title || 'Untitled conversation'}</span>
                    <span className="muted small">{c.message_count ?? 0} messages · updated {formatDate(c.updated_at || c.created_at)}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
      </section>
      <section className="card">
        <div className="card-head"><h2>{selected?.title || 'Transcript'}</h2></div>
        {loadingDetail ? <Spinner label="Loading transcript…" /> : !selected
          ? <EmptyState title="Select a conversation" hint="Click a conversation on the left to read its messages." />
          : selected.messages.length === 0
            ? <EmptyState title="No messages in this conversation" />
            : selected.messages.map((m, i) => (
              <div key={i} className={`message message-${m.role === 'user' ? 'user' : 'assistant'}`}>
                <div className="message-role">{m.role}{m.created_at ? ` · ${formatDate(m.created_at)}` : ''}</div>
                <div className="message-body">{m.content}</div>
              </div>
            ))}
      </section>
    </div>
  );
}

/* ---------------- Documents ---------------- */

function DocumentsView({ apiKey }: { apiKey: string }) {
  const [items, setItems] = useState<DocumentItem[]>([]);
  const [file, setFile] = useState<File | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const fileRef = useRef<HTMLInputElement>(null);

  const load = useCallback(async () => {
    setLoading(true); setError('');
    try { setItems(await api.documents(apiKey)); } catch (e) { setError(errText(e)); }
    finally { setLoading(false); }
  }, [apiKey]);
  useEffect(() => { void load(); }, [load]);

  const upload = async () => {
    if (!file) return;
    setBusy('upload'); setError(''); setNotice('');
    try {
      await api.uploadDocument(apiKey, file);
      setNotice(`Uploaded ${file.name}. It should now be searchable.`); setFile(null);
      if (fileRef.current) fileRef.current.value = '';
      await load();
    } catch (e) { setError(errText(e)); } finally { setBusy(''); }
  };
  const reindex = async () => {
    setBusy('reindex'); setError(''); setNotice('');
    try { await api.reindex(apiKey); setNotice('Reindex complete.'); await load(); }
    catch (e) { setError(errText(e)); } finally { setBusy(''); }
  };

  const totalChunks = items.reduce((sum, d) => sum + (d.chunks || 0), 0);
  return (
    <>
      <div className="stat-grid">
        <StatCard label="Documents" value={items.length} />
        <StatCard label="Indexed chunks" value={totalChunks.toLocaleString()} />
        <StatCard label="Total size" value={formatBytes(items.reduce((s, d) => s + (d.size_bytes || 0), 0))} />
      </div>
      <section className="card">
        <div className="card-head">
          <h2>Knowledge base</h2>
          <div className="row-gap">
            <button className="btn btn-ghost btn-small" onClick={() => void load()} disabled={loading}>Refresh</button>
            <button className="btn btn-secondary btn-small" onClick={() => void reindex()} disabled={busy !== ''}>
              {busy === 'reindex' ? 'Reindexing…' : 'Reindex all'}
            </button>
          </div>
        </div>
        {error && <ErrorBanner message={error} />}
        {notice && <NoticeBanner message={notice} />}
        <div className="upload-row">
          <input ref={fileRef} type="file" aria-label="Choose a document to upload"
            onChange={(e) => setFile(e.target.files?.[0] || null)} />
          <button className="btn btn-primary" onClick={() => void upload()} disabled={!file || busy !== ''}>
            {busy === 'upload' ? 'Uploading…' : 'Upload document'}
          </button>
          {file && <span className="muted small">{file.name} · {formatBytes(file.size)}</span>}
        </div>
        {loading ? <Spinner label="Loading documents…" /> : items.length === 0
          ? <EmptyState title="No documents indexed yet" hint="Upload a policy, handbook or report to ground answers in it." />
          : (
            <div className="table-wrap"><table>
              <thead><tr><th>Name</th><th>Chunks</th><th>Size</th><th>Updated</th></tr></thead>
              <tbody>{items.map((d) => (
                <tr key={d.name}><td><strong>{d.name}</strong></td><td>{d.chunks ?? '—'}</td><td>{formatBytes(d.size_bytes)}</td><td>{formatDate(d.updated_at)}</td></tr>
              ))}</tbody>
            </table></div>
          )}
      </section>
    </>
  );
}

/* ---------------- Approvals ---------------- */

function ApprovalsView({ apiKey }: { apiKey: string }) {
  const [items, setItems] = useState<ApprovalItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  const load = useCallback(async () => {
    setLoading(true); setError('');
    try {
      const data = await api.approvals(apiKey);
      setItems([...data].sort((a, b) => Number(/pending/i.test(b.status)) - Number(/pending/i.test(a.status))));
    } catch (e) { setError(errText(e)); } finally { setLoading(false); }
  }, [apiKey]);
  useEffect(() => { void load(); }, [load]);

  const act = async (id: string, kind: 'approve' | 'reject') => {
    setBusyId(id); setError(''); setNotice('');
    try {
      if (kind === 'approve') await api.approve(apiKey, id); else await api.reject(apiKey, id);
      setNotice(`Approval ${id.slice(0, 8)}… ${kind === 'approve' ? 'approved' : 'rejected'}.`);
      await load();
    } catch (e) { setError(errText(e)); } finally { setBusyId(''); }
  };

  const pending = items.filter((a) => /pending/i.test(a.status)).length;
  return (
    <>
      <div className="stat-grid">
        <StatCard label="Pending review" value={pending} sub="Actions waiting for a human decision" />
        <StatCard label="Total requests" value={items.length} />
      </div>
      <section className="card">
        <div className="card-head"><h2>Approval queue</h2><button className="btn btn-ghost btn-small" onClick={() => void load()}>Refresh</button></div>
        {error && <ErrorBanner message={error} />}
        {notice && <NoticeBanner message={notice} />}
        {loading ? <Spinner label="Loading approvals…" /> : items.length === 0
          ? <EmptyState title="No approval requests" hint="When an agent wants to perform a sensitive action, it will ask here first." />
          : items.map((a) => (
            <article key={a.id} className="approval">
              <div className="row-gap wrap">
                <strong>{a.action}</strong>
                <Badge tone={statusTone(a.status)}>{a.status}</Badge>
                <span className="muted small">Requested by {a.requested_by || 'agent'} · {formatDate(a.created_at)} · id {a.id.slice(0, 8)}…</span>
              </div>
              {a.details !== undefined && a.details !== null && (
                typeof a.details === 'object' ? <JsonView value={a.details} /> : <p className="muted">{String(a.details)}</p>
              )}
              {/pending/i.test(a.status) && (
                <div className="row-gap">
                  <button className="btn btn-primary btn-small" disabled={busyId === a.id} onClick={() => void act(a.id, 'approve')}>
                    {busyId === a.id ? 'Working…' : 'Approve'}
                  </button>
                  <button className="btn btn-danger btn-small" disabled={busyId === a.id} onClick={() => void act(a.id, 'reject')}>Reject</button>
                </div>
              )}
            </article>
          ))}
      </section>
    </>
  );
}

/* ---------------- Evaluations ---------------- */

function EvaluationsView({ apiKey }: { apiKey: string }) {
  const [items, setItems] = useState<EvaluationItem[]>([]);
  const [selected, setSelected] = useState<EvaluationItem | null>(null);
  const [configName, setConfigName] = useState('');
  const [loading, setLoading] = useState(true);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [reviewer, setReviewer] = useState('');
  const [score, setScore] = useState(5);
  const [comment, setComment] = useState('');
  const [reviewBusy, setReviewBusy] = useState(false);

  const load = useCallback(async () => {
    setLoading(true); setError('');
    try { setItems(await api.evaluations(apiKey)); } catch (e) { setError(errText(e)); }
    finally { setLoading(false); }
  }, [apiKey]);
  useEffect(() => { void load(); }, [load]);

  const run = async () => {
    setRunning(true); setError(''); setNotice('');
    try {
      const result = await api.runEvaluation(apiKey, configName.trim() || undefined);
      setNotice('Evaluation run finished. Metrics are shown below.');
      if (result?.id) setSelected(result);
      await load();
    } catch (e) { setError(errText(e)); } finally { setRunning(false); }
  };
  const open = async (id: string) => {
    setError('');
    try { setSelected(await api.evaluation(apiKey, id)); } catch (e) { setError(errText(e)); }
  };
  const submitReview = async () => {
    if (!selected) { setError('Select an evaluation run before submitting a human review.'); return; }
    if (!reviewer.trim()) { setError('Please enter the reviewer name.'); return; }
    setReviewBusy(true); setError(''); setNotice('');
    try {
      await api.humanReview(apiKey, { evaluation_id: selected.id, reviewer: reviewer.trim(), score, comment: comment.trim() });
      setNotice('Human review recorded. Thank you.'); setComment('');
    } catch (e) { setError(errText(e)); } finally { setReviewBusy(false); }
  };

  const metricKeys = Array.from(new Set(items.flatMap((e) => Object.keys(e.metrics || {}))));

  return (
    <>
      <section className="card">
        <div className="card-head"><h2>Run an evaluation</h2></div>
        {error && <ErrorBanner message={error} />}
        {notice && <NoticeBanner message={notice} />}
        <div className="form-row">
          <label className="field grow">
            <span className="field-label">Configuration name (optional)</span>
            <input className="input" value={configName} onChange={(e) => setConfigName(e.target.value)} placeholder="e.g. baseline" />
          </label>
          <button className="btn btn-primary" onClick={() => void run()} disabled={running}>
            {running ? 'Running evaluation…' : 'Run evaluation'}
          </button>
          <button className="btn btn-ghost" onClick={() => void load()} disabled={loading}>Refresh</button>
        </div>
        {running && <Spinner label="Scoring answers against the evaluation set…" />}
      </section>

      <section className="card">
        <div className="card-head"><h2>Evaluation history</h2><Badge>{items.length} runs</Badge></div>
        {loading ? <Spinner label="Loading evaluations…" /> : items.length === 0
          ? <EmptyState title="No evaluation runs yet" hint="Run your first evaluation above to see quality metrics here." />
          : (
            <div className="table-wrap"><table>
              <thead><tr><th>Run</th><th>Configuration</th><th>Created</th>{metricKeys.map((k) => <th key={k}>{k.replace(/_/g, ' ')}</th>)}<th /></tr></thead>
              <tbody>{items.map((e) => (
                <tr key={e.id} className={selected?.id === e.id ? 'row-active' : ''}>
                  <td><code>{e.id.slice(0, 8)}…</code></td>
                  <td>{e.config_name || 'default'}</td>
                  <td>{formatDate(e.created_at)}</td>
                  {metricKeys.map((k) => <td key={k}>{formatValue(e.metrics?.[k])}</td>)}
                  <td><button className="btn btn-ghost btn-small" onClick={() => void open(e.id)}>View</button></td>
                </tr>
              ))}</tbody>
            </table></div>
          )}
      </section>

      <div className="split-layout">
        <section className="card">
          <div className="card-head"><h2>Run detail</h2></div>
          {!selected ? <EmptyState title="No run selected" hint="Choose View on a run, or run a new evaluation." />
            : selected.metrics && Object.keys(selected.metrics).length
              ? <ObjectCards data={selected.metrics} />
              : <JsonView value={selected} />}
        </section>
        <section className="card">
          <div className="card-head"><h2>Human review</h2></div>
          <p className="muted small">{selected ? `Reviewing run ${selected.id.slice(0, 8)}… (${selected.config_name || 'default'})` : 'Select a run first, then record a reviewer score.'}</p>
          <label className="field"><span className="field-label">Reviewer</span>
            <input className="input" value={reviewer} onChange={(e) => setReviewer(e.target.value)} placeholder="Your name" /></label>
          <label className="field"><span className="field-label">Score (1 to 5)</span>
            <select className="input" value={score} onChange={(e) => setScore(Number(e.target.value))}>
              {[1, 2, 3, 4, 5].map((n) => <option key={n} value={n}>{n}</option>)}
            </select></label>
          <label className="field"><span className="field-label">Comment</span>
            <textarea className="input" rows={3} value={comment} onChange={(e) => setComment(e.target.value)} placeholder="What worked, what should improve?" /></label>
          <button className="btn btn-primary" onClick={() => void submitReview()} disabled={reviewBusy || !selected}>
            {reviewBusy ? 'Saving…' : 'Submit review'}
          </button>
        </section>
      </div>
    </>
  );
}

/* ---------------- Observability ---------------- */

function ObservabilityView({ apiKey }: { apiKey: string }) {
  const [summary, setSummary] = useState<Record<string, unknown> | null>(null);
  const [traces, setTraces] = useState<unknown>(null);
  const [drift, setDrift] = useState<Record<string, unknown> | null>(null);
  const [loading, setLoading] = useState(true);
  const [errors, setErrors] = useState<string[]>([]);

  const load = useCallback(async () => {
    setLoading(true); setErrors([]);
    const [s, t, d] = await Promise.allSettled([api.obsSummary(apiKey), api.obsTraces(apiKey), api.obsDrift(apiKey)]);
    const errs: string[] = [];
    if (s.status === 'fulfilled') setSummary(s.value); else errs.push(`Summary: ${errText(s.reason)}`);
    if (t.status === 'fulfilled') setTraces(t.value); else errs.push(`Traces: ${errText(t.reason)}`);
    if (d.status === 'fulfilled') setDrift(d.value); else errs.push(`Drift: ${errText(d.reason)}`);
    setErrors(errs); setLoading(false);
  }, [apiKey]);
  useEffect(() => { void load(); }, [load]);

  const traceRows: Record<string, unknown>[] = Array.isArray(traces)
    ? (traces as Record<string, unknown>[])
    : traces && typeof traces === 'object' && Array.isArray((traces as Record<string, unknown>).traces)
      ? ((traces as Record<string, unknown>).traces as Record<string, unknown>[])
      : [];
  const driftStatus = drift ? String(drift.status ?? drift.drift_status ?? drift.state ?? 'reported') : '';

  return (
    <>
      <div className="row-gap end"><button className="btn btn-ghost btn-small" onClick={() => void load()} disabled={loading}>Refresh</button></div>
      {errors.map((e) => <ErrorBanner key={e} message={e} />)}
      {loading ? <section className="card"><Spinner label="Loading observability data…" /></section> : (
        <>
          <section className="card">
            <div className="card-head"><h2>Summary</h2></div>
            {summary ? <ObjectCards data={summary} /> : <EmptyState title="Summary unavailable" />}
          </section>
          <div className="split-layout">
            <section className="card">
              <div className="card-head"><h2>Recent traces</h2><Badge>{traceRows.length}</Badge></div>
              {traceRows.length ? <GenericTable rows={traceRows} />
                : traces ? <JsonView value={traces} /> : <EmptyState title="No traces yet" hint="Chat requests will produce traces here." />}
            </section>
            <section className="card">
              <div className="card-head">
                <h2>Drift status</h2>
                {drift && <Badge tone={statusTone(driftStatus)}>{driftStatus}</Badge>}
              </div>
              {drift ? <ObjectCards data={drift} /> : <EmptyState title="Drift data unavailable" />}
            </section>
          </div>
        </>
      )}
    </>
  );
}
