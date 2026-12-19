import { apiClient, normalizeApiError } from './client';

export async function runDatasetProfile(datasetId, versionId, { force = false } = {}) {
  try {
    const res = await apiClient.post(
      `/api/v1/datasets/${datasetId}/versions/${versionId}/profile`,
      null,
      { params: { force }, timeout: 120000 },
    );
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function getDatasetProfile(datasetId, versionId, { signal } = {}) {
  try {
    const res = await apiClient.get(
      `/api/v1/datasets/${datasetId}/versions/${versionId}/profile`,
      { signal },
    );
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function getDatasetQuality(datasetId, versionId, params = {}, { signal } = {}) {
  try {
    const res = await apiClient.get(
      `/api/v1/datasets/${datasetId}/versions/${versionId}/quality`,
      { params, signal },
    );
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function getColumnProfile(datasetId, versionId, columnName, { signal } = {}) {
  try {
    const res = await apiClient.get(
      `/api/v1/datasets/${datasetId}/versions/${versionId}/columns/${encodeURIComponent(columnName)}/profile`,
      { signal },
    );
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}
