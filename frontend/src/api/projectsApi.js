import { apiClient, normalizeApiError } from './client';

export async function getProject(projectId, { workspaceId, signal } = {}) {
  try {
    const params = workspaceId ? { workspace_id: workspaceId } : undefined;
    const res = await apiClient.get(`/api/v1/projects/${projectId}`, { params, signal });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function updateProject(projectId, payload, { workspaceId } = {}) {
  try {
    const params = workspaceId ? { workspace_id: workspaceId } : undefined;
    const res = await apiClient.patch(`/api/v1/projects/${projectId}`, payload, { params });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function archiveProject(projectId, { workspaceId } = {}) {
  try {
    const params = workspaceId ? { workspace_id: workspaceId } : undefined;
    const res = await apiClient.delete(`/api/v1/projects/${projectId}`, { params });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function listProjectMembers(projectId, params = {}, { signal } = {}) {
  try {
    const res = await apiClient.get(`/api/v1/projects/${projectId}/members`, {
      params,
      signal,
    });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function addProjectMember(projectId, payload, { workspaceId } = {}) {
  try {
    const params = workspaceId ? { workspace_id: workspaceId } : undefined;
    const res = await apiClient.post(`/api/v1/projects/${projectId}/members`, payload, { params });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function updateProjectMember(projectId, userId, payload, { workspaceId } = {}) {
  try {
    const params = workspaceId ? { workspace_id: workspaceId } : undefined;
    const res = await apiClient.patch(
      `/api/v1/projects/${projectId}/members/${userId}`,
      payload,
      { params },
    );
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function removeProjectMember(projectId, userId, { workspaceId } = {}) {
  try {
    const params = workspaceId ? { workspace_id: workspaceId } : undefined;
    await apiClient.delete(`/api/v1/projects/${projectId}/members/${userId}`, { params });
  } catch (error) {
    throw normalizeApiError(error);
  }
}
