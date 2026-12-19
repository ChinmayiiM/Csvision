import { useCallback, useEffect, useState } from 'react';
import { isCanceledError } from '../../api/client';
import { listTaskActivity } from '../../api/tasksApi';
import { useLatestRequest } from '../../hooks/useLatestRequest';
import { formatDateTime } from '../../utils/formatters';
import { summarizeTaskActivityEvent, TASK_EVENT_TYPES } from '../../utils/taskHelpers';
import { ErrorAlert } from '../ErrorAlert';
import { LoadingSpinner } from '../LoadingSpinner';
import { PaginationControls } from '../PaginationControls';
import { StatusBadge } from '../StatusBadge';

export function TaskActivityTimeline({ taskId, refreshTrigger = 0 }) {
  const [events, setEvents] = useState([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [eventType, setEventType] = useState('');
  const [sortOrder, setSortOrder] = useState('desc');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  const limit = 25;
  const { begin } = useLatestRequest();

  const loadActivity = useCallback(
    async ({ signal: externalSignal } = {}) => {
      if (!taskId) {
        return;
      }
      const { signal, isCurrent, cleanup } = begin(externalSignal);
      setLoading(true);
      setError(null);
      try {
        const res = await listTaskActivity(
          taskId,
          { event_type: eventType || undefined, sort_order: sortOrder, limit, offset },
          { signal },
        );
        if (!isCurrent()) {
          return;
        }
        setEvents(res.items || []);
        setTotal(res.meta?.total ?? 0);
      } catch (err) {
        if (isCurrent() && !isCanceledError(err)) {
          setError(err);
        }
      } finally {
        cleanup();
        if (isCurrent()) {
          setLoading(false);
        }
      }
    },
    [begin, eventType, offset, sortOrder, taskId],
  );

  useEffect(() => {
    const controller = new AbortController();
    loadActivity({ signal: controller.signal });
    return () => controller.abort();
  }, [loadActivity, refreshTrigger]);

  return (
    <div className="surface-card p-3">
      <div className="d-flex flex-wrap justify-content-between align-items-center gap-2 mb-3">
        <h2 className="h6 fw-bold mb-0">Immutable Activity Timeline ({total})</h2>
        <div className="d-flex flex-wrap gap-2">
          <select
            aria-label="Filter activity by event type"
            className="form-select form-select-sm"
            style={{ width: '185px' }}
            value={eventType}
            onChange={(e) => {
              setEventType(e.target.value);
              setOffset(0);
            }}
          >
            <option value="">All event types</option>
            {TASK_EVENT_TYPES.map((t) => (
              <option key={t.value} value={t.value}>
                {t.label}
              </option>
            ))}
          </select>
          <select
            aria-label="Activity sort order"
            className="form-select form-select-sm"
            style={{ width: '140px' }}
            value={sortOrder}
            onChange={(e) => {
              setSortOrder(e.target.value);
              setOffset(0);
            }}
          >
            <option value="desc">Newest first</option>
            <option value="asc">Chronological</option>
          </select>
        </div>
      </div>

      <ErrorAlert error={error} onRetry={() => loadActivity()} />

      {loading && events.length === 0 ? (
        <LoadingSpinner label="Loading activity timeline..." />
      ) : events.length === 0 ? (
        <div className="text-muted small py-3 text-center">No matching activity events.</div>
      ) : (
        <div className="d-flex flex-column">
          {events.map((ev) => (
            <div key={ev.id} className="task-timeline-item">
              <div className="d-flex flex-wrap justify-content-between align-items-center gap-2">
                <div className="small fw-semibold text-dark">
                  <span className="badge text-bg-light border me-2">#{ev.sequence_number}</span>
                  {summarizeTaskActivityEvent(ev)}
                </div>
                <span className="small text-muted">{formatDateTime(ev.created_at)}</span>
              </div>
              <div className="d-flex flex-wrap align-items-center gap-2 mt-1 small text-secondary">
                <span>Actor: {ev.actor?.full_name || ev.actor_id}</span>
                {ev.from_status && ev.to_status && ev.from_status !== ev.to_status && (
                  <span>
                    <StatusBadge status={ev.from_status} label={ev.from_status} /> &rarr;{' '}
                    <StatusBadge status={ev.to_status} label={ev.to_status} />
                  </span>
                )}
              </div>
            </div>
          ))}
        </div>
      )}

      <PaginationControls
        total={total}
        limit={limit}
        offset={offset}
        onPageChange={(nextOffset) => setOffset(nextOffset)}
      />
    </div>
  );
}
