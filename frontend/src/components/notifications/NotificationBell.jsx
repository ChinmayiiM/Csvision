import { useEffect, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useNotificationContext } from '../../context/NotificationContext';
import { useWorkspaceContext } from '../../context/WorkspaceContext';
import { formatDateTime } from '../../utils/formatters';
import { formatNotificationTypeLabel } from '../../utils/notificationHelpers';
import { ErrorAlert } from '../ErrorAlert';
import { StatusBadge } from '../StatusBadge';

export function NotificationBell() {
  const navigate = useNavigate();
  const { activeWorkspaceId, selectWorkspace } = useWorkspaceContext();
  const {
    recentItems,
    unreadCount,
    loading,
    error,
    refreshNotifications,
    markAsRead,
    markAllAsRead,
  } = useNotificationContext();

  const [open, setOpen] = useState(false);
  const [busyId, setBusyId] = useState(null);
  const [markingAll, setMarkingAll] = useState(false);
  const containerRef = useRef(null);
  const buttonRef = useRef(null);

  useEffect(() => {
    if (!open) {
      return undefined;
    }
    refreshNotifications();

    const handleOutsideClick = (event) => {
      if (containerRef.current && !containerRef.current.contains(event.target)) {
        setOpen(false);
      }
    };
    const handleKeyDown = (event) => {
      if (event.key === 'Escape') {
        setOpen(false);
        buttonRef.current?.focus();
      }
    };

    document.addEventListener('mousedown', handleOutsideClick);
    window.addEventListener('keydown', handleKeyDown);
    return () => {
      document.removeEventListener('mousedown', handleOutsideClick);
      window.removeEventListener('keydown', handleKeyDown);
    };
  }, [open, refreshNotifications]);

  const handleOpenNotification = async (item) => {
    setOpen(false);
    if (item.workspace_id && item.workspace_id !== activeWorkspaceId) {
      selectWorkspace(item.workspace_id);
    }
    if (!item.is_read) {
      try {
        await markAsRead(item.id, { silent: true });
      } catch {
        // Proceed with navigation cleanly even if mark-read fails transiently.
      }
    }
    if (item.task_id) {
      navigate(`/tasks/${item.task_id}`);
    } else {
      navigate('/notifications');
    }
  };

  const handleMarkOneRead = async (event, item) => {
    event.stopPropagation();
    if (busyId || item.is_read) {
      return;
    }
    setBusyId(item.id);
    try {
      await markAsRead(item.id);
    } catch {
      // Error toast emitted by context
    } finally {
      setBusyId(null);
    }
  };

  const handleMarkAll = async () => {
    if (markingAll || unreadCount === 0) {
      return;
    }
    setMarkingAll(true);
    try {
      await markAllAsRead({});
    } catch {
      // Error toast emitted by context
    } finally {
      setMarkingAll(false);
    }
  };

  const badgeText = unreadCount > 99 ? '99+' : String(unreadCount);

  return (
    <div ref={containerRef} className="position-relative">
      <button
        ref={buttonRef}
        type="button"
        className="btn btn-outline-secondary btn-sm position-relative d-inline-flex align-items-center gap-1"
        aria-label={
          unreadCount > 0 ? `Notifications (${unreadCount} unread)` : 'Notifications'
        }
        aria-expanded={open}
        aria-haspopup="dialog"
        aria-controls="notification-bell-panel"
        onClick={() => setOpen((prev) => !prev)}
      >
        <svg
          width="16"
          height="16"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="2"
          strokeLinecap="round"
          strokeLinejoin="round"
          aria-hidden="true"
        >
          <path d="M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9" />
          <path d="M13.73 21a2 2 0 0 1-3.46 0" />
        </svg>
        <span className="d-none d-md-inline">Alerts</span>
        {unreadCount > 0 && (
          <span
            className="badge rounded-pill text-bg-danger"
            data-testid="notification-unread-badge"
          >
            {badgeText}
          </span>
        )}
      </button>

      {open && (
        <section
          id="notification-bell-panel"
          role="dialog"
          aria-label="Recent notifications"
          className="surface-card notification-bell-dropdown shadow-lg"
        >
          <div className="d-flex justify-content-between align-items-center px-3 py-2 border-bottom">
            <div className="d-flex align-items-center gap-2">
              <h2 className="h6 fw-bold mb-0">Notifications</h2>
              {unreadCount > 0 && (
                <StatusBadge status="info" label={`${unreadCount} unread`} />
              )}
            </div>
            {unreadCount > 0 && (
              <button
                type="button"
                className="btn btn-link btn-sm p-0 text-decoration-none"
                disabled={markingAll}
                onClick={handleMarkAll}
              >
                {markingAll ? 'Marking...' : 'Mark all read'}
              </button>
            )}
          </div>

          <div className="notification-bell-list">
            {error && (
              <div className="p-2">
                <ErrorAlert
                  title="Notifications Unavailable"
                  error={error}
                  onRetry={() => refreshNotifications()}
                />
              </div>
            )}

            {loading && recentItems.length === 0 ? (
              <div className="p-3 small text-secondary text-center" role="status">
                Loading notifications...
              </div>
            ) : recentItems.length === 0 ? (
              <div className="p-4 text-center small text-secondary">
                No notifications yet. Task assignments, reviews, comments, and reminders appear
                here.
              </div>
            ) : (
              recentItems.map((item) => (
                <div
                  key={item.id}
                  className={`notification-bell-item border-bottom ${
                    item.is_read ? 'notification-item-read' : 'notification-item-unread'
                  }`}
                >
                  <button
                    type="button"
                    className="btn btn-link text-start text-decoration-none p-0 w-100"
                    onClick={() => handleOpenNotification(item)}
                  >
                    <div className="d-flex justify-content-between align-items-start gap-2 mb-1">
                      <StatusBadge
                        status={item.notification_type}
                        label={formatNotificationTypeLabel(item.notification_type)}
                      />
                      <span className="small text-muted">
                        {formatDateTime(item.created_at)}
                      </span>
                    </div>
                    <div className={`small text-dark ${item.is_read ? 'fw-normal' : 'fw-bold'}`}>
                      {item.title}
                    </div>
                    <div className="small text-secondary text-truncate">{item.message}</div>
                  </button>

                  {!item.is_read && (
                    <div className="d-flex justify-content-end mt-1">
                      <button
                        type="button"
                        className="btn btn-outline-secondary btn-sm py-0 px-2"
                        style={{ fontSize: '0.72rem' }}
                        disabled={busyId === item.id}
                        onClick={(e) => handleMarkOneRead(e, item)}
                      >
                        {busyId === item.id ? 'Saving...' : 'Mark read'}
                      </button>
                    </div>
                  )}
                </div>
              ))
            )}
          </div>

          <div className="px-3 py-2 border-top bg-light d-flex justify-content-between align-items-center">
            <Link
              to="/notifications"
              className="small fw-semibold text-decoration-none"
              onClick={() => setOpen(false)}
            >
              View all notifications &rarr;
            </Link>
            <button
              type="button"
              className="btn btn-outline-secondary btn-sm py-0"
              onClick={() => {
                setOpen(false);
                buttonRef.current?.focus();
              }}
            >
              Close
            </button>
          </div>
        </section>
      )}
    </div>
  );
}
