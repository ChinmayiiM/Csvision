import { useCallback, useEffect, useMemo, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { isCanceledError } from '../../api/client';
import { listNotifications } from '../../api/notificationsApi';
import { Breadcrumbs } from '../../components/Breadcrumbs';
import { EmptyState } from '../../components/EmptyState';
import { ErrorAlert } from '../../components/ErrorAlert';
import { LoadingSpinner } from '../../components/LoadingSpinner';
import { PageHeader } from '../../components/PageHeader';
import { PaginationControls } from '../../components/PaginationControls';
import { StatusBadge } from '../../components/StatusBadge';
import { useNotificationContext } from '../../context/NotificationContext';
import { useWorkspaceContext } from '../../context/WorkspaceContext';
import { useLatestRequest } from '../../hooks/useLatestRequest';
import { formatDateTime } from '../../utils/formatters';
import {
  formatNotificationTypeLabel,
  NOTIFICATION_TYPES,
} from '../../utils/notificationHelpers';

const PAGE_LIMIT = 20;

export function NotificationsPage() {
  const navigate = useNavigate();
  const { workspaces, activeWorkspaceId, selectWorkspace } = useWorkspaceContext();
  const {
    unreadCount: globalUnreadCount,
    versionEpoch,
    markAsRead,
    markAllAsRead,
  } = useNotificationContext();

  const [readMode, setReadMode] = useState('all'); // 'all' | 'unread' | 'read'
  const [workspaceFilter, setWorkspaceFilter] = useState('');
  const [typeFilter, setTypeFilter] = useState('');
  const [offset, setOffset] = useState(0);

  const [items, setItems] = useState([]);
  const [total, setTotal] = useState(0);
  const [scopedUnreadCount, setScopedUnreadCount] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [busyId, setBusyId] = useState(null);
  const [markingAll, setMarkingAll] = useState(false);

  const { begin } = useLatestRequest();

  const workspaceNameById = useMemo(() => {
    const map = {};
    workspaces.forEach((ws) => {
      map[ws.id] = ws.name;
    });
    return map;
  }, [workspaces]);

  const loadNotifications = useCallback(
    async ({ signal: externalSignal } = {}) => {
      const { signal, isCurrent, cleanup } = begin(externalSignal);
      setLoading(true);
      setError(null);

      const params = {
        workspace_id: workspaceFilter || undefined,
        notification_type: typeFilter || undefined,
        is_read: readMode === 'unread' ? false : readMode === 'read' ? true : undefined,
        limit: PAGE_LIMIT,
        offset,
      };

      try {
        const res = await listNotifications(params, { signal });
        if (!isCurrent()) {
          return;
        }
        setItems(Array.isArray(res?.items) ? res.items : []);
        setTotal(res?.meta?.total ?? 0);
        setScopedUnreadCount(
          typeof res?.unread_count === 'number' ? res.unread_count : 0,
        );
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
    [begin, offset, readMode, typeFilter, workspaceFilter],
  );

  useEffect(() => {
    const controller = new AbortController();
    loadNotifications({ signal: controller.signal });
    return () => controller.abort();
  }, [loadNotifications, versionEpoch]);

  const handleMarkSingleRead = async (notification) => {
    if (busyId || notification.is_read) {
      return;
    }
    setBusyId(notification.id);
    try {
      await markAsRead(notification.id);
      await loadNotifications();
    } catch {
      // NotificationContext surfaces Error toast
    } finally {
      setBusyId(null);
    }
  };

  const handleMarkAll = async () => {
    if (markingAll) {
      return;
    }
    setMarkingAll(true);
    try {
      await markAllAsRead({
        workspace_id: workspaceFilter || undefined,
        notification_type: typeFilter || undefined,
      });
      setOffset(0);
      await loadNotifications();
    } catch {
      // NotificationContext surfaces Error toast
    } finally {
      setMarkingAll(false);
    }
  };

  const handleOpenTask = async (notification) => {
    if (notification.workspace_id && notification.workspace_id !== activeWorkspaceId) {
      selectWorkspace(notification.workspace_id);
    }
    if (!notification.is_read) {
      try {
        await markAsRead(notification.id, { silent: true });
      } catch {
        // Navigate safely even if read acknowledgment fails transiently
      }
    }
    if (notification.task_id) {
      navigate(`/tasks/${notification.task_id}`);
    }
  };

  const displayUnread = workspaceFilter ? scopedUnreadCount : globalUnreadCount;
  const hasFilters = Boolean(workspaceFilter || typeFilter || readMode !== 'all');

  return (
    <div>
      <Breadcrumbs
        items={[
          { label: 'My Tasks', to: '/tasks/my' },
          { label: 'Notifications' },
        ]}
      />

      <PageHeader
        title="Notification Center"
        subtitle="Track task assignments, reassignments, review decisions, comments, and deadline reminders."
        badges={
          <StatusBadge
            status={displayUnread > 0 ? 'info' : 'neutral'}
            label={`${displayUnread} unread`}
          />
        }
        actions={
          <>
            <Link to="/tasks/my" className="btn btn-outline-secondary btn-sm">
              My Tasks
            </Link>
            <button
              type="button"
              className="btn btn-teal btn-sm"
              disabled={markingAll || displayUnread === 0}
              onClick={handleMarkAll}
            >
              {markingAll ? 'Marking Read...' : 'Mark all as read'}
            </button>
          </>
        }
      />

      <div className="alert alert-info py-2 px-3 small mb-3" role="note">
        <strong>Deferred Authentication Notice:</strong> Notifications reflect the configured
        backend development identity until multi-employee JWT authentication is enabled.
        Recipient ownership and cross-workspace isolation remain enforced server-side.
      </div>

      <div className="surface-card p-3 mb-3">
        <div className="row g-2 align-items-end">
          <div className="col-12 col-lg-auto">
            <div className="btn-group btn-group-sm" role="group" aria-label="Notification read status">
              {[
                { key: 'all', label: 'All' },
                { key: 'unread', label: 'Unread' },
                { key: 'read', label: 'Read' },
              ].map((tab) => (
                <button
                  key={tab.key}
                  type="button"
                  className={`btn ${readMode === tab.key ? 'btn-primary' : 'btn-outline-secondary'}`}
                  onClick={() => {
                    setReadMode(tab.key);
                    setOffset(0);
                  }}
                >
                  {tab.label}
                </button>
              ))}
            </div>
          </div>

          <div className="col-12 col-md-4 col-lg-3">
            <label htmlFor="notif-workspace-filter" className="form-label small fw-semibold text-secondary mb-1">
              Workspace
            </label>
            <select
              id="notif-workspace-filter"
              className="form-select form-select-sm"
              value={workspaceFilter}
              onChange={(e) => {
                setWorkspaceFilter(e.target.value);
                setOffset(0);
              }}
            >
              <option value="">All Accessible Workspaces</option>
              {workspaces.map((ws) => (
                <option key={ws.id} value={ws.id}>
                  {ws.name}
                </option>
              ))}
            </select>
          </div>

          <div className="col-12 col-md-4 col-lg-3">
            <label htmlFor="notif-type-filter" className="form-label small fw-semibold text-secondary mb-1">
              Notification Type
            </label>
            <select
              id="notif-type-filter"
              className="form-select form-select-sm"
              value={typeFilter}
              onChange={(e) => {
                setTypeFilter(e.target.value);
                setOffset(0);
              }}
            >
              <option value="">All Notification Types</option>
              {NOTIFICATION_TYPES.map((nt) => (
                <option key={nt.value} value={nt.value}>
                  {nt.label}
                </option>
              ))}
            </select>
          </div>

          <div className="col-auto ms-auto d-flex gap-2">
            {hasFilters && (
              <button
                type="button"
                className="btn btn-outline-secondary btn-sm"
                onClick={() => {
                  setReadMode('all');
                  setWorkspaceFilter('');
                  setTypeFilter('');
                  setOffset(0);
                }}
              >
                Reset
              </button>
            )}
          </div>
        </div>
      </div>

      <ErrorAlert
        title="Unable to Load Notifications"
        error={error}
        onRetry={() => loadNotifications()}
      />

      {loading && items.length === 0 ? (
        <div className="surface-card p-4 text-center">
          <LoadingSpinner label="Loading notification history..." />
        </div>
      ) : items.length === 0 ? (
        <EmptyState
          title={readMode === 'unread' ? 'No unread notifications' : 'No matching notifications'}
          description={
            hasFilters
              ? 'Adjust your read-status, workspace, or notification type filters to view earlier activity.'
              : 'Task assignments, comments, submissions, reviews, and deadline reminders appear here.'
          }
          action={
            hasFilters ? (
              <button
                type="button"
                className="btn btn-outline-secondary btn-sm"
                onClick={() => {
                  setReadMode('all');
                  setWorkspaceFilter('');
                  setTypeFilter('');
                  setOffset(0);
                }}
              >
                Reset Filters
              </button>
            ) : (
              <Link to="/tasks/my" className="btn btn-teal btn-sm">
                Go to My Tasks
              </Link>
            )
          }
        />
      ) : (
        <div className="d-flex flex-column gap-2" aria-label="Notification list">
          {items.map((item) => {
            const wsName = workspaceNameById[item.workspace_id] || 'Workspace';
            return (
              <article
                key={item.id}
                className={`surface-card p-3 ${
                  item.is_read ? 'notification-item-read' : 'notification-item-unread'
                }`}
              >
                <div className="d-flex flex-wrap justify-content-between align-items-start gap-2 mb-1">
                  <div className="d-flex flex-wrap align-items-center gap-2">
                    <StatusBadge
                      status={item.notification_type}
                      label={formatNotificationTypeLabel(item.notification_type)}
                    />
                    <StatusBadge
                      status={item.is_read ? 'neutral' : 'active'}
                      label={item.is_read ? 'Read' : 'Unread'}
                    />
                    <span className="small text-secondary">{wsName}</span>
                  </div>
                  <span className="small text-muted">{formatDateTime(item.created_at)}</span>
                </div>

                <h2 className={`h6 mb-1 ${item.is_read ? 'fw-semibold text-secondary' : 'fw-bold text-dark'}`}>
                  {item.title}
                </h2>
                <p className="small text-secondary mb-2">{item.message}</p>

                <div className="d-flex flex-wrap justify-content-between align-items-center gap-2 pt-2 border-top small">
                  <span className="text-muted">
                    {item.is_read && item.read_at
                      ? `Read ${formatDateTime(item.read_at)}`
                      : 'Unread alert'}
                  </span>
                  <div className="d-flex flex-wrap gap-2">
                    {!item.is_read && (
                      <button
                        type="button"
                        className="btn btn-outline-secondary btn-sm"
                        disabled={busyId === item.id}
                        onClick={() => handleMarkSingleRead(item)}
                      >
                        {busyId === item.id ? 'Marking...' : 'Mark as read'}
                      </button>
                    )}
                    {item.task_id && (
                      <button
                        type="button"
                        className="btn btn-outline-primary btn-sm"
                        onClick={() => handleOpenTask(item)}
                      >
                        Open Task &rarr;
                      </button>
                    )}
                  </div>
                </div>
              </article>
            );
          })}
        </div>
      )}

      <PaginationControls
        total={total}
        limit={PAGE_LIMIT}
        offset={offset}
        onPageChange={setOffset}
      />
    </div>
  );
}
