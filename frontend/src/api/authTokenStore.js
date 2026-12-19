/**
 * In-memory access token store.
 * Access tokens are NEVER persisted in localStorage or sessionStorage.
 * Long-lived refresh tokens live strictly inside HttpOnly server cookies.
 */
let currentAccessToken = null;
let onUnauthorizedHandler = null;
let onRefreshHandler = null;

export function getAccessToken() {
  return currentAccessToken;
}

export function setAccessToken(token) {
  currentAccessToken = token || null;
}

export function clearAccessToken() {
  currentAccessToken = null;
}

export function registerAuthHandlers({ onRefresh, onUnauthorized }) {
  onRefreshHandler = onRefresh || null;
  onUnauthorizedHandler = onUnauthorized || null;
}

export function getRefreshHandler() {
  return onRefreshHandler;
}

export function notifyUnauthorized() {
  currentAccessToken = null;
  if (typeof onUnauthorizedHandler === 'function') {
    onUnauthorizedHandler();
  }
}
