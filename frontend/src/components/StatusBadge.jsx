const VARIANT_META = {
  ok: { className: 'status-pill status-pill--ok', symbol: '✓' },
  healthy: { className: 'status-pill status-pill--ok', symbol: '✓' },
  ready: { className: 'status-pill status-pill--ok', symbol: '●' },
  active: { className: 'status-pill status-pill--ok', symbol: '●' },
  completed: { className: 'status-pill status-pill--ok', symbol: '✓' },
  low: { className: 'status-pill status-pill--info', symbol: 'i' },
  info: { className: 'status-pill status-pill--info', symbol: 'i' },
  pending: { className: 'status-pill status-pill--info', symbol: '◔' },
  processing: { className: 'status-pill status-pill--warn', symbol: '◐' },
  uploading: { className: 'status-pill status-pill--warn', symbol: '◐' },
  in_progress: { className: 'status-pill status-pill--warn', symbol: '◐' },
  submitted: { className: 'status-pill status-pill--info', symbol: '↑' },
  approved: { className: 'status-pill status-pill--ok', symbol: '✓' },
  rejected: { className: 'status-pill status-pill--error', symbol: '✕' },
  degraded: { className: 'status-pill status-pill--warn', symbol: '!' },
  warning: { className: 'status-pill status-pill--warn', symbol: '!' },
  medium: { className: 'status-pill status-pill--warn', symbol: '!' },
  urgent: { className: 'status-pill status-pill--error', symbol: '▲▲' },
  general: { className: 'status-pill status-pill--neutral', symbol: '■' },
  analytics: { className: 'status-pill status-pill--info', symbol: '◈' },
  superseded: { className: 'status-pill status-pill--neutral', symbol: '↺' },
  archived: { className: 'status-pill status-pill--neutral', symbol: '▪' },
  published: { className: 'status-pill status-pill--ok', symbol: '●' },
  draft: { className: 'status-pill status-pill--info', symbol: '✎' },
  revoked: { className: 'status-pill status-pill--error', symbol: '■' },
  expired: { className: 'status-pill status-pill--neutral', symbol: '⏱' },
  exhausted: { className: 'status-pill status-pill--warn', symbol: '!' },
  suspended: { className: 'status-pill status-pill--error', symbol: '■' },
  unhealthy: { className: 'status-pill status-pill--error', symbol: '✕' },
  unavailable: { className: 'status-pill status-pill--error', symbol: '✕' },
  failed: { className: 'status-pill status-pill--error', symbol: '✕' },
  error: { className: 'status-pill status-pill--error', symbol: '✕' },
  high: { className: 'status-pill status-pill--error', symbol: '▲' },
  critical: { className: 'status-pill status-pill--error', symbol: '▲' },
  owner: { className: 'status-pill status-pill--ok', symbol: '✓' },
  admin: { className: 'status-pill status-pill--ok', symbol: '★' },
  editor: { className: 'status-pill status-pill--info', symbol: '✎' },
  viewer: { className: 'status-pill status-pill--neutral', symbol: '◎' },
  member: { className: 'status-pill status-pill--neutral', symbol: '•' },
  task_assigned: { className: 'status-pill status-pill--info', symbol: '→' },
  task_reassigned: { className: 'status-pill status-pill--warn', symbol: '⇄' },
  task_unassigned: { className: 'status-pill status-pill--neutral', symbol: '○' },
  task_submitted: { className: 'status-pill status-pill--info', symbol: '↑' },
  task_approved: { className: 'status-pill status-pill--ok', symbol: '✓' },
  task_rejected: { className: 'status-pill status-pill--error', symbol: '✕' },
  task_comment_added: { className: 'status-pill status-pill--info', symbol: '✉' },
  task_deadline_changed: { className: 'status-pill status-pill--warn', symbol: '◔' },
  task_cancelled: { className: 'status-pill status-pill--neutral', symbol: '–' },
  task_due_soon: { className: 'status-pill status-pill--warn', symbol: '!' },
  task_overdue: { className: 'status-pill status-pill--error', symbol: '▲' },
  admin_message: { className: 'status-pill status-pill--info', symbol: '✉' },
  offline: { className: 'status-pill status-pill--error', symbol: '✕' },
  cancelled: { className: 'status-pill status-pill--neutral', symbol: '–' },
  planned: { className: 'status-pill status-pill--neutral', symbol: '○' },
  neutral: { className: 'status-pill status-pill--neutral', symbol: '•' },
};

export function StatusBadge({ status, label }) {
  const normalized = (status || 'neutral').toLowerCase();
  const meta = VARIANT_META[normalized] || VARIANT_META.neutral;
  return (
    <span className={meta.className}>
      <span aria-hidden="true">{meta.symbol}</span>
      <span>{label || status}</span>
    </span>
  );
}
