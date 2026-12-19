import { apiClient, normalizeApiError } from './client';

export async function listProjectDatasets(projectId, params = {}, { signal } = {}) {
  try {
    const res = await apiClient.get(`/api/v1/projects/${projectId}/datasets`, {
      params,
      signal,
    });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function previewDatasetCsv(projectId, formData, { signal } = {}) {
  try {
    const res = await apiClient.post(`/api/v1/projects/${projectId}/datasets/preview`, formData, {
      signal,
      timeout: 120000,
    });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function uploadDatasetCsv(projectId, formData, { signal, onUploadProgress } = {}) {
  try {
    const res = await apiClient.post(`/api/v1/projects/${projectId}/datasets/upload`, formData, {
      signal,
      timeout: 120000,
      onUploadProgress,
    });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function getDataset(datasetId, { signal } = {}) {
  try {
    const res = await apiClient.get(`/api/v1/datasets/${datasetId}`, { signal });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function listDatasetVersions(datasetId, params = {}, { signal } = {}) {
  try {
    const res = await apiClient.get(`/api/v1/datasets/${datasetId}/versions`, { params, signal });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function getDatasetVersion(datasetId, versionId, { signal } = {}) {
  try {
    const res = await apiClient.get(`/api/v1/datasets/${datasetId}/versions/${versionId}`, {
      signal,
    });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function listDatasetJobs(datasetId, params = {}, { signal } = {}) {
  try {
    const res = await apiClient.get(`/api/v1/datasets/${datasetId}/jobs`, { params, signal });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function getDatasetJob(jobId, { signal } = {}) {
  try {
    const res = await apiClient.get(`/api/v1/dataset-jobs/${jobId}`, { signal });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}
