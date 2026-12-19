import { apiClient, normalizeApiError } from './client';

export async function previewCleaning(datasetId, versionId, payload) {
  try {
    const res = await apiClient.post(
      `/api/v1/datasets/${datasetId}/versions/${versionId}/cleaning/preview`,
      payload,
      { timeout: 120000 },
    );
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function applyCleaning(datasetId, versionId, payload) {
  try {
    const res = await apiClient.post(
      `/api/v1/datasets/${datasetId}/versions/${versionId}/cleaning/apply`,
      payload,
      { timeout: 120000 },
    );
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function listCleaningRuns(datasetId, params = {}, { signal } = {}) {
  try {
    const res = await apiClient.get(`/api/v1/datasets/${datasetId}/cleaning-runs`, {
      params,
      signal,
    });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function getCleaningRunRows(datasetId, runId, params = {}, { signal } = {}) {
  try {
    const res = await apiClient.get(`/api/v1/datasets/${datasetId}/cleaning-runs/${runId}/rows`, {
      params,
      signal,
    });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}
