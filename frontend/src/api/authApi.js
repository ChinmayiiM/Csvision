import { apiClient, normalizeApiError } from './client';

export async function fetchAuthStatus({ signal } = {}) {
  try {
    const res = await apiClient.get('/api/v1/auth/status', { signal });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function registerAccount(payload) {
  try {
    const res = await apiClient.post('/api/v1/auth/register', payload);
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function activateAccount(token) {
  try {
    const res = await apiClient.post('/api/v1/auth/activate', { token });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function loginAccount(payload) {
  try {
    const res = await apiClient.post('/api/v1/auth/login', payload);
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function refreshAuthSession({ signal } = {}) {
  try {
    const res = await apiClient.post('/api/v1/auth/refresh', {}, { signal });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function logoutAccount() {
  try {
    const res = await apiClient.post('/api/v1/auth/logout', {});
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function logoutAllSessions() {
  try {
    const res = await apiClient.post('/api/v1/auth/logout-all', {});
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function fetchCurrentUser({ signal } = {}) {
  try {
    const res = await apiClient.get('/api/v1/auth/me', { signal });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function createWorkspaceInvitation(payload) {
  try {
    const res = await apiClient.post('/api/v1/auth/invitations', payload);
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function acceptEmployeeInvitation(payload) {
  try {
    const res = await apiClient.post('/api/v1/auth/invitations/accept', payload);
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function requestPasswordReset(email) {
  try {
    const res = await apiClient.post('/api/v1/auth/password-reset/request', { email });
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}

export async function confirmPasswordReset(payload) {
  try {
    const res = await apiClient.post('/api/v1/auth/password-reset/confirm', payload);
    return res.data;
  } catch (error) {
    throw normalizeApiError(error);
  }
}
