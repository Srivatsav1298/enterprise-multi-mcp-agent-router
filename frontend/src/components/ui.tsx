import type { ReactNode } from 'react';

export function formatDate(value?: string): string {
  if (!value) return '—';
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? value : d.toLocaleString();
}
export function formatBytes(value?: number): string {
  if (value === undefined || value === null) return '—';
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
  return `${(value / (1024 * 1024)).toFixed(2)} MB`;
}
export function formatValue(value: unknown): string {
  if (value === null || value === undefined) return '—';
  if (typeof value === 'number') return Number.isInteger(value) ? value.toLocaleString() : value.toFixed(4).replace(/0+$/, '').replace(/\.$/, '');
  if (typeof value === 'boolean') return value ? 'Yes' : 'No';
  if (typeof value === 'string') return value;
  return JSON.stringify(value);
}
export function isLocalProvider(provider?: string, model?: string): boolean {
  const text = `${provider || ''} ${model || ''}`.toLowerCase();
  return /local|extractive|demo|mock|offline|deterministic/.test(text);
}

export function Badge({ tone = 'neutral', children }: { tone?: 'neutral' | 'green' | 'amber' | 'red' | 'blue' | 'violet'; children: ReactNode }) {
  return <span className={`badge badge-${tone}`}>{children}</span>;
}
export function statusTone(status?: string): 'neutral' | 'green' | 'amber' | 'red' | 'blue' {
  const s = (status || '').toLowerCase();
  if (/ok|success|complete|done|approved|healthy|pass|active|ready/.test(s)) return 'green';
  if (/pending|running|in.progress|waiting|review|warn|drift/.test(s)) return 'amber';
  if (/error|fail|reject|denied|down|critical/.test(s)) return 'red';
  if (/info|queued|started/.test(s)) return 'blue';
  return 'neutral';
}
export function ErrorBanner({ message }: { message: string }) {
  return <div className="banner banner-error" role="alert"><strong>Something went wrong.</strong> {message}</div>;
}
export function NoticeBanner({ message }: { message: string }) {
  return <div className="banner banner-info" role="status">{message}</div>;
}
export function Spinner({ label = 'Loading…' }: { label?: string }) {
  return <div className="spinner-wrap"><span className="spinner" aria-hidden="true" /><span>{label}</span></div>;
}
export function EmptyState({ title, hint }: { title: string; hint?: string }) {
  return <div className="empty"><p className="empty-title">{title}</p>{hint && <p className="muted">{hint}</p>}</div>;
}
export function StatCard({ label, value, sub }: { label: string; value: ReactNode; sub?: string }) {
  return <div className="stat-card"><div className="stat-label">{label}</div><div className="stat-value">{value}</div>{sub && <div className="muted small">{sub}</div>}</div>;
}
export function JsonView({ value }: { value: unknown }) {
  return <pre className="json-view">{JSON.stringify(value, null, 2)}</pre>;
}
/** Render the primitive entries of an object as stat cards; nested values as JSON. */
export function ObjectCards({ data }: { data: Record<string, unknown> }) {
  const entries = Object.entries(data);
  if (!entries.length) return <EmptyState title="No data returned" />;
  const primitives = entries.filter(([, v]) => v === null || ['string', 'number', 'boolean'].includes(typeof v));
  const nested = entries.filter(([, v]) => !(v === null || ['string', 'number', 'boolean'].includes(typeof v)));
  return (
    <>
      {primitives.length > 0 && (
        <div className="stat-grid">
          {primitives.map(([k, v]) => <StatCard key={k} label={k.replace(/_/g, ' ')} value={formatValue(v)} />)}
        </div>
      )}
      {nested.map(([k, v]) => (
        <div key={k} className="sub-section">
          <h4>{k.replace(/_/g, ' ')}</h4>
          {Array.isArray(v) && v.length && typeof v[0] === 'object' && v[0] !== null
            ? <GenericTable rows={v as Record<string, unknown>[]} />
            : <JsonView value={v} />}
        </div>
      ))}
    </>
  );
}
export function GenericTable({ rows }: { rows: Record<string, unknown>[] }) {
  if (!rows.length) return <EmptyState title="Nothing here yet" />;
  const columns = Array.from(new Set(rows.flatMap((r) => Object.keys(r)))).slice(0, 8);
  return (
    <div className="table-wrap">
      <table>
        <thead><tr>{columns.map((c) => <th key={c}>{c.replace(/_/g, ' ')}</th>)}</tr></thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i}>{columns.map((c) => <td key={c}>{formatValue(row[c])}</td>)}</tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
