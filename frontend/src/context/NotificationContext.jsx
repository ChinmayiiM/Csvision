import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from 'react';
import { isCanceledError } from '../api/client';
import {
  listNotifications,
  markAllNotificationsRead,
  markNotificationRead,
} from '../api/notificationsApi';
import { env } from '../config/env';
import { useLatestRequest } from '../hooks/useLatestRequest';
import { useToast } from './ToastContext';

const NotificationContext = createContext(null);

export function NotificationProvider({
  children,
  pollIntervalMs = env.notificationPollIntervalMs,
}) {
  const { notifySuccess, notifyError } = useToast();

  const [recentItems, setRecentItems] = useState([]);
  const [unreadCount, setUnreadCount] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const [versionEpoch, setVersionEpoch] = useState(0);

  const { begin } = useLatestRequest();

  const refreshNotifications = useCallback(
    async ({ signal: externalSignal, silent = false } = {}) => {
      const { signal, isCurrent, cleanup } = begin(externalSignal);
      if (!silent) {
        setLoading(true);
      }
      try {
        const res = await listNotifications({ limit: 8, offset: 0 }, { signal });
        if (!isCurrent()) {
          return null;
        }
        const items = Array.isArray(res?.items) ? res.items : [];
        const count =
          typeof res?.unread_count === 'number'
            ? res.unread_count
            : items.filter((item) => !item.is_read).length;
        setRecentItems(items);
        setUnreadCount(count);
        setError(null);
        return res;
      } catch (err) {
        if (isCurrent() && !isCanceledError(err)) {
          setError(err);
        }
        return null;
      } finally {
        cleanup();
        if (isCurrent() && !silent) {
          setLoading(false);
        }
      }
    },
    [begin],
  );

  useEffect(() => {
    const controller = new AbortController();
    refreshNotifications({ signal: controller.signal, silent: true });
    return () => controller.abort();
  }, [refreshNotifications]);

  useEffect(() => {
    if (!pollIntervalMs || pollIntervalMs <= 0) {
      return undefined;
    }
    const pollController = new AbortController();
    const intervalId = window.setInterval(() => {
      if (typeof document !== 'undefined' && document.visibilityState === 'hidden') {
        return;
      }
      refreshNotifications({ signal: pollController.signal, silent: true });
    }, pollIntervalMs);

    return () => {
      window.clearInterval(intervalId);
      pollController.abort();
    };
  }, [pollIntervalMs, refreshNotifications]);

  const markAsRead = useCallback(
    async (notificationId, { silent = false } = {}) => {
      try {
        const updated = await markNotificationRead(notificationId);
        let decremented = false;
        setRecentItems((prev) =>
          prev.map((item) => {
            if (item.id !== notificationId) {
              return item;
            }
            if (!item.is_read) {
              decremented = true;
            }
            return updated;
          }),
        );
        setUnreadCount((prev) => {
          if (decremented) {
            return Math.max(0, prev - 1);
          }
          return prev;
        });
        setVersionEpoch((n) => n + 1);
        refreshNotifications({ silent: true });
        return updated;
      } catch (err) {
        if (!silent) {
          notifyError('Unable to Mark Read', err.message);
        }
        throw err;
      }
    },
    [notifyError, refreshNotifications],
  );

  const markAllAsRead = useCallback(
    async (filters = {}) => {
      try {
        const res = await markAllNotificationsRead(filters);
        const markedCount = res?.marked_count ?? 0;
        const readAt = res?.read_at || new Date().toISOString();
        setRecentItems((prev) =>
          prev.map((item) => {
            const matchesWs = !filters.workspace_id || item.workspace_id === filters.workspace_id;
            const matchesType =
              !filters.notification_type || item.notification_type === filters.notification_type;
            if (!item.is_read && matchesWs && matchesType) {
              return { ...item, is_read: true, read_at: readAt };
            }
            return item;
          }),
        );
        setVersionEpoch((n) => n + 1);
        await refreshNotifications({ silent: true });
        notifySuccess(
          'Notifications Marked Read',
          markedCount > 0
            ? `Marked ${markedCount} notification${markedCount === 1 ? '' : 's'} as read.`
            : 'All matching notifications are already read.',
        );
        return res;
      } catch (err) {
        notifyError('Action Failed', err.message);
        throw err;
      }
    },
    [notifyError, notifySuccess, refreshNotifications],
  );

  const value = useMemo(
    () => ({
      recentItems,
      unreadCount,
      loading,
      error,
      versionEpoch,
      refreshNotifications,
      markAsRead,
      markAllAsRead,
    }),
    [
      recentItems,
      unreadCount,
      loading,
      error,
      versionEpoch,
      refreshNotifications,
      markAsRead,
      markAllAsRead,
    ],
  );

  return <NotificationContext.Provider value={value}>{children}</NotificationContext.Provider>;
}

// eslint-disable-next-line react-refresh/only-export-components
export function useNotificationContext() {
  const ctx = useContext(NotificationContext);
  if (!ctx) {
    throw new Error('useNotificationContext must be used inside NotificationProvider.');
  }
  return ctx;
}
