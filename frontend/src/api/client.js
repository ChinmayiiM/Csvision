import axios from 'axios';
import { env } from '../config/env';
import { recordApiErrorDiagnostic } from '../utils/errorDiagnostics';
import { generateRequestId } from '../utils/requestId';
import {
  getAccessToken,
  getRefreshHandler,
  notifyUnauthorized,
} from './authTokenStore';

const STATUS_FALLBACK_MESSAGES = {
  401: 'Authentication or active development identity is required to access this resource.',
  403: 'You do not have permission to perform this action in this workspace or project.',
  404: 'The requested resource was not found or is outside your tenant scope.',
  409: 'This action conflicts with current resource state or a concurrent modification.',
  410: 'The requested export artifact or resource has expired and is no longer available.',
  413: 'The submitted file or JSON payload exceeds the server size limit.',
  422: 'Submitted input failed validation. Review the highlighted requirements.',
  429: 'Too many requests. Please wait briefly and retry.',
  500: 'An unexpected server error occurred. Please retry or check diagnostics.',
  503: 'A required backend dependency is currently unavailable.',
};

export const apiClient = axios.create({
  baseURL: env.apiBaseUrl,
  timeout: 30000,
  withCredentials: true,
  headers: {
    'Content-Type': 'application/json',
  },
});

const NO_REFRESH_PATHS = [
  '/api/v1/auth/login',
  '/api/v1/auth/register',
  '/api/v1/auth/refresh',
  '/api/v1/auth/logout',
  '/api/v1/auth/activate',
  '/api/v1/auth/invitations/accept',
  '/api/v1/auth/password-reset/',
  '/api/v1/shared/',
];

let pendingRefreshPromise = null;

apiClient.interceptors.request.use((config) => {
  const nextConfig = { ...config };
  nextConfig.headers = { ...(nextConfig.headers || {}) };
  if (!nextConfig.headers['X-Request-ID']) {
    nextConfig.headers['X-Request-ID'] = generateRequestId();
  }
  const urlStr = String(nextConfig.url || '');
  const isPublicShare = urlStr.includes('/api/v1/shared/');
  const token = getAccessToken();
  if (token && !isPublicShare && !nextConfig.headers.Authorization) {
    nextConfig.headers.Authorization = `Bearer ${token}`;
  }
  // Allow browser/Axios to automatically set multipart boundary when sending FormData.
  if (typeof FormData !== 'undefined' && nextConfig.data instanceof FormData) {
    delete nextConfig.headers['Content-Type'];
  }
  return nextConfig;
});

apiClient.interceptors.response.use(
  (response) => response,
  async (error) => {
    const originalConfig = error?.config;
    const status = error?.response?.status;
    const urlStr = String(originalConfig?.url || '');
    const skipRefresh =
      !originalConfig ||
      originalConfig._authRetry ||
      status !== 401 ||
      NO_REFRESH_PATHS.some((prefix) => urlStr.includes(prefix));

    if (skipRefresh) {
      return Promise.reject(error);
    }

    const refreshFn = getRefreshHandler();
    if (!refreshFn) {
      return Promise.reject(error);
    }

    originalConfig._authRetry = true;
    try {
      if (!pendingRefreshPromise) {
        pendingRefreshPromise = Promise.resolve()
          .then(() => refreshFn())
          .finally(() => {
            pendingRefreshPromise = null;
          });
      }
      const nextToken = await pendingRefreshPromise;
      if (!nextToken) {
        notifyUnauthorized();
        return Promise.reject(error);
      }
      originalConfig.headers = {
        ...(originalConfig.headers || {}),
        Authorization: `Bearer ${nextToken}`,
      };
      return apiClient(originalConfig);
    } catch {
      notifyUnauthorized();
      return Promise.reject(error);
    }
  },
);

export function isCanceledError(error) {
  return Boolean(
    error?.canceled === true ||
      error?.code === 'REQUEST_CANCELED' ||
      error?.code === 'REQUEST_CANCELLED' ||
      axios.isCancel(error) ||
      error?.code === 'ERR_CANCELED' ||
      error?.code === 'ABORT_ERR' ||
      error?.name === 'CanceledError' ||
      error?.name === 'AbortError',
  );
}

/**
 * Format structured validation details from FastAPI / domain errors without leaking internals.
 */
function extractSafeMessage(status, data) {
  const backendError = data?.error;
  if (backendError?.message) {
    return backendError.message;
  }
  if (Array.isArray(data?.detail) && data.detail.length > 0) {
    const first = data.detail[0];
    if (first?.msg) {
      const loc = Array.isArray(first.loc) ? first.loc.slice(1).join('.') : '';
      return loc ? `${loc}: ${first.msg}` : first.msg;
    }
  }
  if (typeof data?.detail === 'string' && status < 500) {
    return data.detail;
  }
  return STATUS_FALLBACK_MESSAGES[status] || `Backend responded with status ${status}.`;
}

/**
 * Normalize Axios errors into a consistent UI-friendly shape matching backend ErrorResponse.
 */
export function normalizeApiError(error) {
  if (isCanceledError(error)) {
    return {
      status: 0,
      code: 'REQUEST_CANCELED',
      message: 'Request was canceled.',
      details: null,
      requestId: null,
      canceled: true,
    };
  }

  if (error?.response) {
    const { status, data } = error.response;
    const backendError = data?.error;
    let normalized;
    if (backendError) {
      normalized = {
        status,
        code: backendError.code || 'API_ERROR',
        message:
          status >= 500
            ? backendError.message || STATUS_FALLBACK_MESSAGES[status] || 'Server error.'
            : backendError.message || 'Request failed.',
        details: backendError.details || null,
        requestId: backendError.request_id || error.response.headers?.['x-request-id'] || null,
      };
    } else {
      normalized = {
        status,
        code: 'HTTP_ERROR',
        message: extractSafeMessage(status, data),
        details: status >= 500 ? null : data || null,
        requestId: error.response.headers?.['x-request-id'] || null,
      };
    }
    recordApiErrorDiagnostic(normalized, error.config);
    return normalized;
  }

  if (error?.code === 'ECONNABORTED') {
    const normalized = {
      status: 0,
      code: 'REQUEST_TIMEOUT',
      message: 'The request timed out while waiting for the backend API.',
      details: null,
      requestId: null,
    };
    recordApiErrorDiagnostic(normalized, error.config);
    return normalized;
  }

  if (error?.request) {
    const normalized = {
      status: 0,
      code: 'NETWORK_ERROR',
      message: 'Unable to reach the backend API service.',
      details: null,
      requestId: null,
    };
    recordApiErrorDiagnostic(normalized, error.config);
    return normalized;
  }

  const normalized = {
    status: 0,
    code: 'CLIENT_ERROR',
    message: error?.message || 'Unexpected client error.',
    details: null,
    requestId: null,
  };
  recordApiErrorDiagnostic(normalized, error?.config);
  return normalized;
}

function parseFilenameFromHeaders(headers = {}) {
  const disposition = headers['content-disposition'] || '';
  const match = /filename="?([^";]+)"?/i.exec(disposition);
  return match ? match[1] : null;
}

async function readBlobAsText(blob) {
  if (typeof blob.text === 'function') {
    return blob.text();
  }
  if (typeof FileReader !== 'undefined') {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result || ''));
      reader.onerror = () => reject(reader.error || new Error('Blob read error'));
      reader.readAsText(blob);
    });
  }
  if (typeof Response !== 'undefined') {
    return new Response(blob).text();
  }
  return '';
}

async function normalizeBlobApiError(error) {
  if (error?.response && typeof Blob !== 'undefined' && error.response.data instanceof Blob) {
    try {
      const text = await readBlobAsText(error.response.data);
      const parsed = JSON.parse(text);
      return normalizeApiError({
        ...error,
        response: { ...error.response, data: parsed },
      });
    } catch {
      // Fall back safely when non-JSON blob error returned.
    }
  }
  return normalizeApiError(error);
}

/**
 * Request helper for binary / file download responses returning { blob, filename, headers }.
 */
export async function downloadBinary(url, { params, signal, timeout = 60000 } = {}) {
  try {
    const response = await apiClient.get(url, {
      params,
      signal,
      timeout,
      responseType: 'blob',
    });
    return {
      blob: response.data,
      filename: parseFilenameFromHeaders(response.headers),
      headers: response.headers || {},
    };
  } catch (error) {
    throw await normalizeBlobApiError(error);
  }
}

/**
 * POST-based binary download helper (e.g., public shared dashboard bounded exports).
 */
export async function downloadBinaryPost(url, data = {}, { params, signal, timeout = 120000 } = {}) {
  try {
    const response = await apiClient.post(url, data, {
      params,
      signal,
      timeout,
      responseType: 'blob',
    });
    return {
      blob: response.data,
      filename: parseFilenameFromHeaders(response.headers),
      headers: response.headers || {},
    };
  } catch (error) {
    throw await normalizeBlobApiError(error);
  }
}
