import { apiClient, downloadBinaryPost, normalizeApiError } from './client';

export async function createDashboardShare(dashboardId, payload = {}) {
  try {
    const res = await apiClient.post(`/api/v1/dashboards/${dashboardId}/shares`, payload);
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function listDashboardShares(dashboardId, params = {}, { signal } = {}) {
  try {
    const res = await apiClient.get(`/api/v1/dashboards/${dashboardId}/shares`, {
      params,
      signal,
    });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function getDashboardShare(dashboardId, shareId, { signal } = {}) {
  try {
    const res = await apiClient.get(`/api/v1/dashboards/${dashboardId}/shares/${shareId}`, {
      signal,
    });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function revokeDashboardShare(dashboardId, shareId) {
  try {
    const res = await apiClient.post(`/api/v1/dashboards/${dashboardId}/shares/${shareId}/revoke`);
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function getPublicSharedDashboard(token, params = {}, { signal } = {}) {
  try {
    const query = { ...params };
    if (query.filters && typeof query.filters !== 'string') {
      query.filters = JSON.stringify(query.filters);
    }
    if (query.dashboard_filters && typeof query.dashboard_filters !== 'string') {
      query.dashboard_filters = JSON.stringify(query.dashboard_filters);
    }
    const res = await apiClient.get(`/api/v1/shared/dashboards/${encodeURIComponent(token)}`, {
      params: query,
      signal,
      timeout: 120000,
    });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function exportPublicSharedDashboard(token, payload = {}, { signal } = {}) {
  return downloadBinaryPost(
    `/api/v1/shared/dashboards/${encodeURIComponent(token)}/export`,
    payload,
    { signal, timeout: 180000 },
  );
}
