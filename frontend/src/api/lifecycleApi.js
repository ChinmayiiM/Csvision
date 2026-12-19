import { apiClient, normalizeApiError } from './client';

export async function getActiveVersion(datasetId, { signal } = {}) {
  try {
    const res = await apiClient.get(`/api/v1/datasets/${datasetId}/active-version`, { signal });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function promoteVersion(datasetId, versionId, payload = {}) {
  try {
    const res = await apiClient.post(
      `/api/v1/datasets/${datasetId}/versions/${versionId}/promote`,
      payload,
    );
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function rollbackVersion(datasetId, payload) {
  try {
    const res = await apiClient.post(`/api/v1/datasets/${datasetId}/rollback`, payload);
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function archiveVersion(datasetId, versionId, payload = {}) {
  try {
    const res = await apiClient.post(
      `/api/v1/datasets/${datasetId}/versions/${versionId}/archive`,
      payload,
    );
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function compareVersions(datasetId, sourceVersionId, targetVersionId, { signal } = {}) {
  try {
    const res = await apiClient.get(`/api/v1/datasets/${datasetId}/versions/compare`, {
      params: {
        source_version_id: sourceVersionId,
        target_version_id: targetVersionId,
      },
      signal,
    });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function getVersionLineage(datasetId, versionId, { signal } = {}) {
  try {
    const res = await apiClient.get(
      `/api/v1/datasets/${datasetId}/versions/${versionId}/lineage`,
      { signal },
    );
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function getDatasetDependencies(datasetId, { signal } = {}) {
  try {
    const res = await apiClient.get(`/api/v1/datasets/${datasetId}/dependencies`, { signal });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function getVersionDependencies(datasetId, versionId, { signal } = {}) {
  try {
    const res = await apiClient.get(
      `/api/v1/datasets/${datasetId}/versions/${versionId}/dependencies`,
      { signal },
    );
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function archiveDataset(datasetId, payload = {}) {
  try {
    const res = await apiClient.post(`/api/v1/datasets/${datasetId}/archive`, payload);
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function restoreDataset(datasetId, payload = {}) {
  try {
    const res = await apiClient.post(`/api/v1/datasets/${datasetId}/restore`, payload);
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function evaluateRetention(datasetId, { signal } = {}) {
  try {
    const res = await apiClient.post(`/api/v1/datasets/${datasetId}/retention/evaluate`, null, {
      signal,
    });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function deleteDataset(datasetId) {
  try {
    const res = await apiClient.delete(`/api/v1/datasets/${datasetId}`);
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function listLifecycleEvents(datasetId, params = {}, { signal } = {}) {
  try {
    const res = await apiClient.get(`/api/v1/datasets/${datasetId}/lifecycle-events`, {
      params,
      signal,
    });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}
