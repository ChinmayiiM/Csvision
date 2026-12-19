import { apiClient, normalizeApiError } from './client';

export async function listWorkspaces(params = {}, { signal } = {}) {
  try {
    const res = await apiClient.get('/api/v1/workspaces', { params, signal });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function getWorkspace(workspaceId, { signal } = {}) {
  try {
    const res = await apiClient.get(`/api/v1/workspaces/${workspaceId}`, { signal });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function createWorkspace(payload) {
  try {
    const res = await apiClient.post('/api/v1/workspaces', payload);
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function updateWorkspace(workspaceId, payload) {
  try {
    const res = await apiClient.patch(`/api/v1/workspaces/${workspaceId}`, payload);
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function listWorkspaceMembers(workspaceId, params = {}, { signal } = {}) {
  try {
    const res = await apiClient.get(`/api/v1/workspaces/${workspaceId}/members`, {
      params,
      signal,
    });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function addWorkspaceMember(workspaceId, payload) {
  try {
    const res = await apiClient.post(`/api/v1/workspaces/${workspaceId}/members`, payload);
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function updateWorkspaceMember(workspaceId, userId, payload) {
  try {
    const res = await apiClient.patch(
      `/api/v1/workspaces/${workspaceId}/members/${userId}`,
      payload,
    );
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function removeWorkspaceMember(workspaceId, userId) {
  try {
    await apiClient.delete(`/api/v1/workspaces/${workspaceId}/members/${userId}`);
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function listWorkspaceProjects(workspaceId, params = {}, { signal } = {}) {
  try {
    const res = await apiClient.get(`/api/v1/workspaces/${workspaceId}/projects`, {
      params,
      signal,
    });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function createWorkspaceProject(workspaceId, payload) {
  try {
    const res = await apiClient.post(`/api/v1/workspaces/${workspaceId}/projects`, payload);
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}
