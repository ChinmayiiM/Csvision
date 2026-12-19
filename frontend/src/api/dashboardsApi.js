import { apiClient, normalizeApiError } from './client';

export async function recommendDashboards(projectId, payload, { signal } = {}) {
  try {
    const res = await apiClient.post(`/api/v1/projects/${projectId}/dashboards/recommend`, payload, {
      signal,
      timeout: 120000,
    });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function generateDashboard(projectId, payload, { signal } = {}) {
  try {
    const res = await apiClient.post(`/api/v1/projects/${projectId}/dashboards/generate`, payload, {
      signal,
      timeout: 120000,
    });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function createDashboard(projectId, payload) {
  try {
    const res = await apiClient.post(`/api/v1/projects/${projectId}/dashboards`, payload);
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function previewDashboardDraft(projectId, payload, { signal } = {}) {
  try {
    const res = await apiClient.post(`/api/v1/projects/${projectId}/dashboards/preview`, payload, {
      signal,
      timeout: 120000,
    });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function listProjectDashboards(projectId, params = {}, { signal } = {}) {
  try {
    const res = await apiClient.get(`/api/v1/projects/${projectId}/dashboards`, {
      params,
      signal,
    });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function getDashboard(dashboardId, params = {}, { signal } = {}) {
  try {
    const res = await apiClient.get(`/api/v1/dashboards/${dashboardId}`, { params, signal });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function updateDashboard(dashboardId, payload) {
  try {
    const res = await apiClient.patch(`/api/v1/dashboards/${dashboardId}`, payload);
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function patchDashboardConfiguration(dashboardId, payload) {
  try {
    const res = await apiClient.patch(`/api/v1/dashboards/${dashboardId}/configuration`, payload);
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function validateDashboardConfiguration(dashboardId, payload, { signal } = {}) {
  try {
    const res = await apiClient.post(
      `/api/v1/dashboards/${dashboardId}/configuration/validate`,
      payload,
      { signal },
    );
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function previewDashboardConfiguration(dashboardId, payload, { signal } = {}) {
  try {
    const res = await apiClient.post(
      `/api/v1/dashboards/${dashboardId}/configuration/preview`,
      payload,
      { signal, timeout: 120000 },
    );
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function updateDashboardLayout(dashboardId, payload) {
  try {
    const res = await apiClient.put(`/api/v1/dashboards/${dashboardId}/layout`, payload);
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function validateDashboardLayout(dashboardId, payload, { signal } = {}) {
  try {
    const res = await apiClient.post(`/api/v1/dashboards/${dashboardId}/layout/validate`, payload, {
      signal,
    });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function applyDashboardThemePreset(dashboardId, payload) {
  try {
    const res = await apiClient.post(
      `/api/v1/dashboards/${dashboardId}/theme/apply-preset`,
      payload,
    );
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function validateDashboardFilters(dashboardId, filtersList = [], { signal } = {}) {
  try {
    const res = await apiClient.post(
      `/api/v1/dashboards/${dashboardId}/filters/validate`,
      filtersList,
      { signal },
    );
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function updateDashboardInteractions(dashboardId, payload) {
  try {
    const res = await apiClient.put(`/api/v1/dashboards/${dashboardId}/interactions`, payload);
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function executeDashboardInteraction(dashboardId, payload, { signal } = {}) {
  try {
    const res = await apiClient.post(
      `/api/v1/dashboards/${dashboardId}/interactions/execute`,
      payload,
      { signal, timeout: 120000 },
    );
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function publishDashboard(dashboardId, payload = {}) {
  try {
    const res = await apiClient.post(`/api/v1/dashboards/${dashboardId}/publish`, payload);
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function unpublishDashboard(dashboardId, params = {}) {
  try {
    const res = await apiClient.post(`/api/v1/dashboards/${dashboardId}/unpublish`, null, {
      params,
    });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function duplicateDashboard(dashboardId, payload) {
  try {
    const res = await apiClient.post(`/api/v1/dashboards/${dashboardId}/duplicate`, payload);
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function archiveDashboard(dashboardId, params = {}) {
  try {
    const res = await apiClient.post(`/api/v1/dashboards/${dashboardId}/archive`, null, {
      params,
    });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function listDashboardRevisions(dashboardId, params = {}, { signal } = {}) {
  try {
    const res = await apiClient.get(`/api/v1/dashboards/${dashboardId}/revisions`, {
      params,
      signal,
    });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function getDashboardRevision(dashboardId, revisionId, { signal } = {}) {
  try {
    const res = await apiClient.get(
      `/api/v1/dashboards/${dashboardId}/revisions/${revisionId}`,
      { signal },
    );
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function addDashboardWidget(dashboardId, payload) {
  try {
    const res = await apiClient.post(`/api/v1/dashboards/${dashboardId}/widgets`, payload);
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function updateDashboardWidget(dashboardId, widgetId, payload) {
  try {
    const res = await apiClient.patch(
      `/api/v1/dashboards/${dashboardId}/widgets/${widgetId}`,
      payload,
    );
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function deleteDashboardWidget(dashboardId, widgetId, params = {}) {
  try {
    await apiClient.delete(`/api/v1/dashboards/${dashboardId}/widgets/${widgetId}`, {
      params,
    });
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function reorderDashboardWidgets(dashboardId, payload) {
  try {
    const res = await apiClient.post(`/api/v1/dashboards/${dashboardId}/widgets/reorder`, payload);
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function getWidgetData(dashboardId, widgetId, params = {}, { signal } = {}) {
  try {
    const query = { ...params };
    if (query.filters && typeof query.filters !== 'string') {
      query.filters = JSON.stringify(query.filters);
    }
    if (query.dashboard_filters && typeof query.dashboard_filters !== 'string') {
      query.dashboard_filters = JSON.stringify(query.dashboard_filters);
    }
    const res = await apiClient.get(`/api/v1/dashboards/${dashboardId}/widgets/${widgetId}/data`, {
      params: query,
      signal,
      timeout: 120000,
    });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function getBuilderMetadata(projectId, { signal } = {}) {
  try {
    const res = await apiClient.get(`/api/v1/projects/${projectId}/dashboard-builder/metadata`, {
      signal,
    });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function getBuilderDatasets(projectId, params = {}, { signal } = {}) {
  try {
    const res = await apiClient.get(`/api/v1/projects/${projectId}/dashboard-builder/datasets`, {
      params,
      signal,
    });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function getVersionDashboardFields(datasetId, versionId, params = {}, { signal } = {}) {
  try {
    const res = await apiClient.get(
      `/api/v1/datasets/${datasetId}/versions/${versionId}/dashboard-fields`,
      { params, signal },
    );
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function listBuilderWidgetTypes(params = { include_schemas: true }, { signal } = {}) {
  try {
    const res = await apiClient.get('/api/v1/dashboard-builder/widget-types', { params, signal });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function getBuilderWidgetSchema(widgetType, params = {}, { signal } = {}) {
  try {
    const res = await apiClient.get(`/api/v1/dashboard-builder/widget-types/${widgetType}/schema`, {
      params,
      signal,
    });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function listThemePresets({ signal } = {}) {
  try {
    const res = await apiClient.get('/api/v1/dashboard-builder/theme-presets', { signal });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}
