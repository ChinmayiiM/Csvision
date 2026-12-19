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

export async function listWorkspaceTasks(workspaceId, params = {}, { signal } = {}) {
  try {
    const res = await apiClient.get(`/api/v1/workspaces/${workspaceId}/tasks`, {
      params: cleanParams(params),
      signal,
    });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function listWorkspaceOverdueTasks(workspaceId, params = {}, { signal } = {}) {
  try {
    const res = await apiClient.get(`/api/v1/workspaces/${workspaceId}/tasks/overdue`, {
      params: cleanParams(params),
      signal,
    });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function getWorkspaceTaskSummary(workspaceId, params = {}, { signal } = {}) {
  try {
    const res = await apiClient.get(`/api/v1/workspaces/${workspaceId}/tasks/summary`, {
      params: cleanParams(params),
      signal,
    });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function getWorkspaceWorkload(workspaceId, params = {}, { signal } = {}) {
  try {
    const res = await apiClient.get(`/api/v1/workspaces/${workspaceId}/tasks/workload`, {
      params: cleanParams(params),
      signal,
    });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function listWorkspaceMemberTasks(workspaceId, userId, params = {}, { signal } = {}) {
  try {
    const res = await apiClient.get(
      `/api/v1/workspaces/${workspaceId}/members/${userId}/tasks`,
      { params: cleanParams(params), signal },
    );
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function getWorkspaceMemberWorkload(
  workspaceId,
  userId,
  params = {},
  { signal } = {},
) {
  try {
    const res = await apiClient.get(
      `/api/v1/workspaces/${workspaceId}/members/${userId}/workload`,
      { params: cleanParams(params), signal },
    );
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function createWorkspaceTask(workspaceId, payload) {
  try {
    const res = await apiClient.post(`/api/v1/workspaces/${workspaceId}/tasks`, payload);
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function listProjectTasks(projectId, params = {}, { signal } = {}) {
  try {
    const res = await apiClient.get(`/api/v1/projects/${projectId}/tasks`, {
      params: cleanParams(params),
      signal,
    });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function listProjectOverdueTasks(projectId, params = {}, { signal } = {}) {
  try {
    const res = await apiClient.get(`/api/v1/projects/${projectId}/tasks/overdue`, {
      params: cleanParams(params),
      signal,
    });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function getProjectTaskSummary(projectId, params = {}, { signal } = {}) {
  try {
    const res = await apiClient.get(`/api/v1/projects/${projectId}/tasks/summary`, {
      params: cleanParams(params),
      signal,
    });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function getProjectWorkload(projectId, params = {}, { signal } = {}) {
  try {
    const res = await apiClient.get(`/api/v1/projects/${projectId}/tasks/workload`, {
      params: cleanParams(params),
      signal,
    });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function listProjectMemberTasks(projectId, userId, params = {}, { signal } = {}) {
  try {
    const res = await apiClient.get(`/api/v1/projects/${projectId}/members/${userId}/tasks`, {
      params: cleanParams(params),
      signal,
    });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function getProjectMemberWorkload(projectId, userId, params = {}, { signal } = {}) {
  try {
    const res = await apiClient.get(`/api/v1/projects/${projectId}/members/${userId}/workload`, {
      params: cleanParams(params),
      signal,
    });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function createProjectTask(projectId, payload) {
  try {
    const res = await apiClient.post(`/api/v1/projects/${projectId}/tasks`, payload);
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function getTask(taskId, { signal } = {}) {
  try {
    const res = await apiClient.get(`/api/v1/tasks/${taskId}`, { signal });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function updateTask(taskId, payload) {
  try {
    const res = await apiClient.patch(`/api/v1/tasks/${taskId}`, payload);
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function assignTask(taskId, payload) {
  try {
    const res = await apiClient.patch(`/api/v1/tasks/${taskId}/assign`, payload);
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function updateTaskPriority(taskId, payload) {
  try {
    const res = await apiClient.patch(`/api/v1/tasks/${taskId}/priority`, payload);
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function updateTaskDeadline(taskId, payload) {
  try {
    const res = await apiClient.patch(`/api/v1/tasks/${taskId}/deadline`, payload);
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function updateTaskProgress(taskId, payload) {
  try {
    const res = await apiClient.patch(`/api/v1/tasks/${taskId}/progress`, payload);
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function updateTaskStatus(taskId, payload) {
  try {
    const res = await apiClient.patch(`/api/v1/tasks/${taskId}/status`, payload);
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function submitTask(taskId, payload = {}) {
  try {
    const res = await apiClient.post(`/api/v1/tasks/${taskId}/submit`, payload);
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function reviewTask(taskId, payload) {
  try {
    const res = await apiClient.post(`/api/v1/tasks/${taskId}/review`, payload);
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function approveTask(taskId, payload = {}) {
  try {
    const res = await apiClient.post(`/api/v1/tasks/${taskId}/approve`, payload);
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function rejectTask(taskId, payload) {
  try {
    const res = await apiClient.post(`/api/v1/tasks/${taskId}/reject`, payload);
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function cancelTask(taskId, payload = {}) {
  try {
    const res = await apiClient.post(`/api/v1/tasks/${taskId}/cancel`, payload);
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function listTaskComments(taskId, params = {}, { signal } = {}) {
  try {
    const res = await apiClient.get(`/api/v1/tasks/${taskId}/comments`, {
      params: cleanParams(params),
      signal,
    });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function addTaskComment(taskId, payload) {
  try {
    const res = await apiClient.post(`/api/v1/tasks/${taskId}/comments`, payload);
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function updateTaskComment(taskId, commentId, payload) {
  try {
    const res = await apiClient.patch(`/api/v1/tasks/${taskId}/comments/${commentId}`, payload);
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function listTaskActivity(taskId, params = {}, { signal } = {}) {
  try {
    const res = await apiClient.get(`/api/v1/tasks/${taskId}/activity`, {
      params: cleanParams(params),
      signal,
    });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}
