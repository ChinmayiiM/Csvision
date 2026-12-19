import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from 'react';
import {
  acceptEmployeeInvitation,
  activateAccount as activateAccountApi,
  fetchAuthStatus,
  loginAccount,
  logoutAccount,
  logoutAllSessions,
  refreshAuthSession,
  registerAccount,
} from '../api/authApi';
import {
  clearAccessToken,
  registerAuthHandlers,
  setAccessToken,
} from '../api/authTokenStore';
import { isCanceledError } from '../api/client';

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [sessionId, setSessionId] = useState(null);
  const [authStatus, setAuthStatus] = useState(null);
  const [isLoading, setIsLoading] = useState(true);
  const [sessionExpired, setSessionExpired] = useState(false);

  const clearSessionState = useCallback((expired = false) => {
    clearAccessToken();
    setUser(null);
    setSessionId(null);
    setSessionExpired(expired);
  }, []);

  const applySessionPayload = useCallback((sessionPayload) => {
    if (!sessionPayload?.access_token) {
      return null;
    }
    setAccessToken(sessionPayload.access_token);
    setUser(sessionPayload.user || null);
    setSessionId(sessionPayload.session_id || null);
    setSessionExpired(false);
    return sessionPayload.access_token;
  }, []);

  const refreshSession = useCallback(
    async ({ signal } = {}) => {
      try {
        const payload = await refreshAuthSession({ signal });
        return applySessionPayload(payload);
      } catch (err) {
        if (!isCanceledError(err)) {
          clearAccessToken();
        }
        return null;
      }
    },
    [applySessionPayload],
  );

  useEffect(() => {
    registerAuthHandlers({
      onRefresh: () => refreshSession(),
      onUnauthorized: () => clearSessionState(true),
    });
    return () => {
      registerAuthHandlers({ onRefresh: null, onUnauthorized: null });
    };
  }, [clearSessionState, refreshSession]);

  useEffect(() => {
    const controller = new AbortController();
    let mounted = true;
    (async () => {
      try {
        const [statusRes, refreshed] = await Promise.all([
          fetchAuthStatus({ signal: controller.signal }).catch(() => null),
          refreshAuthSession({ signal: controller.signal }).catch(() => null),
        ]);
        if (!mounted) {
          return;
        }
        if (statusRes) {
          setAuthStatus(statusRes);
        }
        if (refreshed?.access_token) {
          applySessionPayload(refreshed);
        } else {
          clearAccessToken();
          setUser(null);
          setSessionId(null);
        }
      } finally {
        if (mounted) {
          setIsLoading(false);
        }
      }
    })();
    return () => {
      mounted = false;
      controller.abort();
    };
  }, [applySessionPayload]);

  const login = useCallback(
    async ({ email, password }) => {
      const payload = await loginAccount({ email, password });
      applySessionPayload(payload);
      return payload;
    },
    [applySessionPayload],
  );

  const register = useCallback(
    async ({ full_name, email, password }) => {
      const res = await registerAccount({ full_name, email, password });
      if (res?.session?.access_token) {
        applySessionPayload(res.session);
      }
      return res;
    },
    [applySessionPayload],
  );

  const acceptInvitation = useCallback(
    async ({ token, password, full_name }) => {
      const body = { token, password };
      if (full_name && full_name.trim()) {
        body.full_name = full_name.trim();
      }
      const payload = await acceptEmployeeInvitation(body);
      applySessionPayload(payload);
      return payload;
    },
    [applySessionPayload],
  );

  const activateAccount = useCallback((token) => activateAccountApi(token), []);

  const logout = useCallback(async () => {
    try {
      await logoutAccount();
    } catch {
      // Clear local session regardless of network outcome.
    } finally {
      clearSessionState(false);
    }
  }, [clearSessionState]);

  const logoutAll = useCallback(async () => {
    try {
      await logoutAllSessions();
    } finally {
      clearSessionState(false);
    }
  }, [clearSessionState]);

  const value = useMemo(
    () => ({
      user,
      sessionId,
      authStatus,
      isAuthenticated: Boolean(user),
      isLoading,
      sessionExpired,
      login,
      register,
      acceptInvitation,
      activateAccount,
      logout,
      logoutAll,
      refreshSession,
    }),
    [
      user,
      sessionId,
      authStatus,
      isLoading,
      sessionExpired,
      login,
      register,
      acceptInvitation,
      activateAccount,
      logout,
      logoutAll,
      refreshSession,
    ],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

// eslint-disable-next-line react-refresh/only-export-components
export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error('useAuth must be used inside AuthProvider.');
  }
  return ctx;
}
