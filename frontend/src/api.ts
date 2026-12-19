export const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000').replace(/\/$/, '');
export const DEMO_API_KEY = 'demo-operator-key-change-me';
const API_KEY_STORAGE = 'ema-api-key';

export function getStoredApiKey(): string {
  try { return localStorage.getItem(API_KEY_STORAGE) || DEMO_API_KEY; } catch { return DEMO_API_KEY; }
}
export function storeApiKey(key: string) {
  try { localStorage.setItem(API_KEY_STORAGE, key); } catch { /* storage unavailable */ }
}

export interface Health { status?: string; provider?: string; model?: string; [k: string]: unknown; }
export interface Citation { source: string; chunk_id?: string; score?: number; excerpt?: string; }
export interface TimelineEvent { agent: string; action: string; status: string; detail?: string; duration_ms?: number; }
export interface Usage { latency_ms?: number; tokens_estimated?: number; cost_estimated_usd?: number; }
export interface ApprovalRef { id: string; status: string; action: string; }
export interface ChatResponse {
  conversation_id: string; answer: string; citations?: Citation[]; timeline?: TimelineEvent[];
  provider?: string; model?: string; usage?: Usage; approval?: ApprovalRef | null;
}
export interface ConversationSummary { id: string; title?: string; created_at?: string; updated_at?: string; message_count?: number; }
export interface ConversationDetail { id: string; title?: string; messages: { role: string; content: string; created_at?: string }[]; }
export interface DocumentItem { name: string; chunks?: number; size_bytes?: number; updated_at?: string; }
export interface ApprovalItem { id: string; action: string; status: string; requested_by?: string; created_at?: string; details?: unknown; }
export interface EvaluationItem { id: string; config_name?: string; created_at?: string; metrics?: Record<string, unknown>; [k: string]: unknown; }

export class ApiError extends Error {
  status?: number;
  constructor(message: string, status?: number) { super(message); this.status = status; }
}

async function parseError(res: Response): Promise<ApiError> {
  let detail = '';
  try {
    const text = await res.text();
    try { const j = JSON.parse(text); detail = j.detail || j.message || j.error || text; }
    catch { detail = text; }
  } catch { /* ignore */ }
  return new ApiError(`Request failed (${res.status})${detail ? `: ${typeof detail === 'string' ? detail : JSON.stringify(detail)}` : ''}`, res.status);
}

export async function apiFetch<T>(path: string, apiKey: string, init: RequestInit = {}): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${API_BASE_URL}${path}`, {
      ...init,
      headers: { 'X-API-Key': apiKey, ...(init.body instanceof FormData ? {} : { 'Content-Type': 'application/json' }), ...(init.headers || {}) },
    });
  } catch {
    throw new ApiError(`Cannot reach the API at ${API_BASE_URL}. Is the backend running?`);
  }
  if (!res.ok) throw await parseError(res);
  if (res.status === 204) return undefined as T;
  const text = await res.text();
  if (!text) return undefined as T;
  try { return JSON.parse(text) as T; } catch { return text as unknown as T; }
}

export const api = {
  health: (k: string) => apiFetch<Health>('/health', k),
  chat: (k: string, message: string, conversationId?: string) =>
    apiFetch<ChatResponse>('/api/chat', k, { method: 'POST', body: JSON.stringify({ message, ...(conversationId ? { conversation_id: conversationId } : {}) }) }),
  conversations: (k: string) => apiFetch<ConversationSummary[]>('/api/conversations', k),
  conversation: (k: string, id: string) => apiFetch<ConversationDetail>(`/api/conversations/${encodeURIComponent(id)}`, k),
  documents: (k: string) => apiFetch<DocumentItem[]>('/api/documents', k),
  uploadDocument: (k: string, file: File) => {
    const form = new FormData(); form.append('file', file);
    return apiFetch<unknown>('/api/documents/upload', k, { method: 'POST', body: form });
  },
  reindex: (k: string) => apiFetch<unknown>('/api/documents/reindex', k, { method: 'POST', body: JSON.stringify({}) }),
  approvals: (k: string) => apiFetch<ApprovalItem[]>('/api/approvals', k),
  approve: (k: string, id: string) => apiFetch<unknown>(`/api/approvals/${encodeURIComponent(id)}/approve`, k, { method: 'POST', body: JSON.stringify({}) }),
  reject: (k: string, id: string) => apiFetch<unknown>(`/api/approvals/${encodeURIComponent(id)}/reject`, k, { method: 'POST', body: JSON.stringify({}) }),
  evaluations: (k: string) => apiFetch<EvaluationItem[]>('/api/evaluations', k),
  evaluation: (k: string, id: string) => apiFetch<EvaluationItem>(`/api/evaluations/${encodeURIComponent(id)}`, k),
  runEvaluation: (k: string, configName?: string) =>
    apiFetch<EvaluationItem>('/api/evaluations/run', k, { method: 'POST', body: JSON.stringify(configName ? { config_name: configName } : {}) }),
  humanReview: (k: string, payload: { evaluation_id: string; reviewer: string; score: number; comment: string }) =>
    apiFetch<unknown>('/api/evaluations/human-review', k, { method: 'POST', body: JSON.stringify(payload) }),
  obsSummary: (k: string) => apiFetch<Record<string, unknown>>('/api/observability/summary', k),
  obsTraces: (k: string) => apiFetch<unknown>('/api/observability/traces', k),
  obsDrift: (k: string) => apiFetch<Record<string, unknown>>('/api/observability/drift', k),
};

export interface StreamHandlers {
  onTimeline: (event: TimelineEvent) => void;
  onToken: (token: string) => void;
  onDone: (response: ChatResponse) => void;
}

/** POST /api/chat/stream and parse Server-Sent Events from the fetch stream. */
export async function streamChat(apiKey: string, message: string, conversationId: string | undefined, handlers: StreamHandlers): Promise<ChatResponse> {
  let res: Response;
  try {
    res = await fetch(`${API_BASE_URL}/api/chat/stream`, {
      method: 'POST',
      headers: { 'X-API-Key': apiKey, 'Content-Type': 'application/json', Accept: 'text/event-stream' },
      body: JSON.stringify({ message, ...(conversationId ? { conversation_id: conversationId } : {}) }),
    });
  } catch {
    throw new ApiError(`Cannot reach the API at ${API_BASE_URL}. Is the backend running?`);
  }
  if (!res.ok) throw await parseError(res);
  if (!res.body) throw new ApiError('Streaming is not supported by this browser response.');

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  let doneResponse: ChatResponse | null = null;

  const handleBlock = (block: string) => {
    let eventName = 'message';
    const dataLines: string[] = [];
    for (const line of block.split(/\r?\n/)) {
      if (line.startsWith('event:')) eventName = line.slice(6).trim();
      else if (line.startsWith('data:')) dataLines.push(line.slice(5).replace(/^ /, ''));
    }
    if (!dataLines.length) return;
    const raw = dataLines.join('\n');
    if (raw === '[DONE]') return;
    let data: unknown = raw;
    try { data = JSON.parse(raw); } catch { /* plain-text token */ }

    if (eventName === 'timeline' && data && typeof data === 'object') {
      handlers.onTimeline(data as TimelineEvent);
    } else if (eventName === 'token') {
      if (typeof data === 'string') handlers.onToken(data);
      else if (data && typeof data === 'object') {
        const d = data as Record<string, unknown>;
        const token = d.token ?? d.text ?? d.content ?? d.delta ?? '';
        if (typeof token === 'string' && token) handlers.onToken(token);
      }
    } else if (eventName === 'done' && data && typeof data === 'object') {
      doneResponse = data as ChatResponse;
      handlers.onDone(doneResponse);
    } else if (eventName === 'error') {
      const msg = typeof data === 'string' ? data : JSON.stringify(data);
      throw new ApiError(`Stream error: ${msg}`);
    }
  };

  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let sep: number;
    while ((sep = buffer.search(/\r?\n\r?\n/)) >= 0) {
      const block = buffer.slice(0, sep);
      const match = buffer.slice(sep).match(/^\r?\n\r?\n/)!;
      buffer = buffer.slice(sep + match[0].length);
      if (block.trim()) handleBlock(block);
    }
  }
  buffer += decoder.decode();
  if (buffer.trim()) handleBlock(buffer);
  if (!doneResponse) throw new ApiError('Stream ended without a final response.');
  return doneResponse;
}
