import { apiClient, normalizeApiError } from './client';

function cleanParams(params = {}) {
  const next = {};
  Object.entries(params).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== '') {
      next[key] = value;
    }
  });
  return next;
}

export async function listNotifications(params = {}, { signal } = {}) {
  try {
    const res = await apiClient.get('/api/v1/notifications', {
      params: cleanParams(params),
      signal,
    });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function listUnreadNotifications(params = {}, { signal } = {}) {
  try {
    const res = await apiClient.get('/api/v1/notifications/unread', {
      params: cleanParams(params),
      signal,
    });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function getUnreadNotificationCount(params = {}, { signal } = {}) {
  try {
    const res = await apiClient.get('/api/v1/notifications/unread-count', {
      params: cleanParams(params),
      signal,
    });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function markNotificationRead(notificationId) {
  try {
    const res = await apiClient.post(`/api/v1/notifications/${notificationId}/read`, {});
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function markAllNotificationsRead(payload = {}) {
  try {
    const body = cleanParams(payload);
    const res = await apiClient.post('/api/v1/notifications/read-all', body);
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function sendCustomNotification(payload) {
  try {
    const res = await apiClient.post('/api/v1/notifications/send', payload);
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}
