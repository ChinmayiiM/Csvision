/**
 * Bounded in-memory ring buffer for normalized API error diagnostics.
 * Never persists to storage and strictly excludes headers, request bodies, query strings, and tokens.
 */
const MAX_DIAGNOSTIC_ENTRIES = 20;
const SHARE_PATH_RE = /(\/shared\/dashboards\/)([A-Za-z0-9_-]{8,})/g;
const UUID_RE = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/gi;

let entries = [];
const listeners = new Set();

export function sanitizeDiagnosticPath(rawUrl) {
  if (!rawUrl || typeof rawUrl !== 'string') {
    return null;
  }
  const withoutOrigin = rawUrl.replace(/^https?:\/\/[^/]+/i, '');
  const pathOnly = withoutOrigin.split('?')[0].split('#')[0];
  return pathOnly
    .replace(SHARE_PATH_RE, '$1[redacted]')
    .replace(UUID_RE, ':id')
    .slice(0, 120);
}

function notify() {
  const snapshot = entries.slice();
  listeners.forEach((cb) => cb(snapshot));
}

export function recordApiErrorDiagnostic(normalized, config) {
  if (!normalized || normalized.canceled) {
    return;
  }
  // Ignore expected validation/404 noise only? Keep operational errors (0, 401, 403, 409, 429, 5xx)
  // plus any API error with a safe code so operators can diagnose connectivity & runtime failures.
  const entry = {
    id: `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
    timestamp: new Date().toISOString(),
    method: config?.method ? String(config.method).toUpperCase() : 'REQUEST',
    path: sanitizeDiagnosticPath(config?.url),
    status: normalized.status ?? 0,
    code: normalized.code || 'API_ERROR',
    message: String(normalized.message || 'Request failed.').slice(0, 220),
    requestId: normalized.requestId || null,
  };
  entries = [entry, ...entries].slice(0, MAX_DIAGNOSTIC_ENTRIES);
  notify();
}

export function getRecentApiErrors() {
  return entries.slice();
}

export function clearRecentApiErrors() {
  entries = [];
  notify();
}

export function subscribeApiErrors(listener) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}
