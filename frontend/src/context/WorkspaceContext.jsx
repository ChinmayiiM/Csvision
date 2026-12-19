import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from 'react';
import { isCanceledError } from '../api/client';
import { listProjectMembers } from '../api/projectsApi';
import {
  listWorkspaceMembers,
  listWorkspaceProjects,
  listWorkspaces,
} from '../api/workspacesApi';
import { useLatestRequest } from '../hooks/useLatestRequest';
import { useAuth } from './AuthContext';

const STORAGE_WS_KEY = 'analytics.selectedWorkspaceId';
const STORAGE_PROJ_KEY = 'analytics.selectedProjectId';

const WorkspaceContext = createContext(null);

export function WorkspaceProvider({ children }) {
  const { user } = useAuth();
  const [workspaces, setWorkspaces] = useState([]);
  const [projects, setProjects] = useState([]);
  const [workspaceMembers, setWorkspaceMembers] = useState([]);
  const [workspaceRole, setWorkspaceRole] = useState(null); // 'OWNER' | 'MEMBER' | null
  const [projectRole, setProjectRole] = useState(null); // 'ADMIN' | 'EDITOR' | 'VIEWER' | null
  const [roleResolved, setRoleResolved] = useState(false);

  const [activeWorkspaceId, setActiveWorkspaceIdState] = useState(() => {
    try {
      return window.localStorage.getItem(STORAGE_WS_KEY) || '';
    } catch {
      return '';
    }
  });
  const [activeProjectId, setActiveProjectIdState] = useState(() => {
    try {
      return window.localStorage.getItem(STORAGE_PROJ_KEY) || '';
    } catch {
      return '';
    }
  });
  const [workspaceEpoch, setWorkspaceEpoch] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const { begin: beginRefresh } = useLatestRequest();
  const { begin: beginRoleCheck } = useLatestRequest();

  const persistWs = useCallback((wsId) => {
    try {
      if (wsId) {
        window.localStorage.setItem(STORAGE_WS_KEY, wsId);
      } else {
        window.localStorage.removeItem(STORAGE_WS_KEY);
      }
    } catch {
      // Ignore storage access restriction cleanly.
    }
  }, []);

  const persistProj = useCallback((projId) => {
    try {
      if (projId) {
        window.localStorage.setItem(STORAGE_PROJ_KEY, projId);
      } else {
        window.localStorage.removeItem(STORAGE_PROJ_KEY);
      }
    } catch {
      // Ignore storage access restriction cleanly.
    }
  }, []);

  const selectWorkspace = useCallback(
    (nextWorkspaceId) => {
      const normalized = nextWorkspaceId || '';
      setActiveWorkspaceIdState((prev) => {
        if (prev !== normalized) {
          setActiveProjectIdState('');
          persistProj('');
          setWorkspaceRole(null);
          setProjectRole(null);
          setRoleResolved(false);
          setWorkspaceEpoch((e) => e + 1);
        }
        return normalized;
      });
      persistWs(normalized);
    },
    [persistWs, persistProj],
  );

  const selectProject = useCallback(
    (nextProjectId) => {
      const normalized = nextProjectId || '';
      setActiveProjectIdState(normalized);
      persistProj(normalized);
    },
    [persistProj],
  );

  const refreshWorkspaces = useCallback(
    async ({ signal: externalSignal } = {}) => {
      const { signal, isCurrent, cleanup } = beginRefresh(externalSignal);
      setLoading(true);
      setError(null);
      try {
        const res = await listWorkspaces({ limit: 100, offset: 0 }, { signal });
        if (!isCurrent()) {
          return;
        }
        const items = res.items || [];
        setWorkspaces(items);
        if (items.length === 0) {
          setActiveWorkspaceIdState('');
          setActiveProjectIdState('');
          persistWs('');
          persistProj('');
          setProjects([]);
          setWorkspaceMembers([]);
          setWorkspaceRole('OWNER');
          setProjectRole('ADMIN');
          setRoleResolved(true);
          return;
        }
        setActiveWorkspaceIdState((prev) => {
          const valid = prev && items.some((w) => w.id === prev);
          const next = valid ? prev : items[0]?.id || '';
          if (next !== prev) {
            setActiveProjectIdState('');
            persistProj('');
            setWorkspaceEpoch((e) => e + 1);
          }
          persistWs(next);
          return next;
        });
      } catch (err) {
        if (isCurrent() && !isCanceledError(err)) {
          setError(err);
          setRoleResolved(true);
        }
      } finally {
        cleanup();
        if (isCurrent()) {
          setLoading(false);
        }
      }
    },
    [beginRefresh, persistWs, persistProj],
  );

  useEffect(() => {
    const controller = new AbortController();
    refreshWorkspaces({ signal: controller.signal });
    return () => controller.abort();
  }, [refreshWorkspaces]);

  const refreshRoleContext = useCallback(
    async ({ signal: externalSignal } = {}) => {
      if (!activeWorkspaceId) {
        if (!loading && workspaces.length === 0) {
          setWorkspaceRole('OWNER');
          setProjectRole('ADMIN');
          setRoleResolved(true);
        }
        return;
      }
      const { signal, isCurrent, cleanup } = beginRoleCheck(externalSignal);
      try {
        const [membersRes, projectsRes] = await Promise.all([
          listWorkspaceMembers(activeWorkspaceId, { limit: 100, offset: 0 }, { signal }).catch(
            () => null,
          ),
          listWorkspaceProjects(activeWorkspaceId, { limit: 100, offset: 0 }, { signal }).catch(
            () => null,
          ),
        ]);
        if (!isCurrent()) {
          return;
        }
        const memberList = membersRes?.items || [];
        const projList = projectsRes?.items || [];
        setWorkspaceMembers(memberList);
        setProjects(projList);

        const currentUserId = user?.id;
        const myWsMember = currentUserId
          ? memberList.find((m) => m.user_id === currentUserId)
          : null;
        const resolvedWsRole = myWsMember?.workspace_role || (memberList.length === 0 ? 'OWNER' : null);
        setWorkspaceRole(resolvedWsRole);

        // Keep an active project selected when available so CSV Datasets & Dashboards load immediately.
        const activeProj =
          projList.find((p) => p.id === activeProjectId) ||
          projList.find((p) => p.status === 'active') ||
          projList[0] ||
          null;
        if (activeProj && activeProj.id !== activeProjectId) {
          setActiveProjectIdState(activeProj.id);
          persistProj(activeProj.id);
        }

        if (resolvedWsRole === 'OWNER') {
          setProjectRole('ADMIN');
        } else if (activeProj && currentUserId) {
          const pmRes = await listProjectMembers(
            activeProj.id,
            { limit: 100, offset: 0 },
            { signal },
          ).catch(() => null);
          if (!isCurrent()) {
            return;
          }
          const pmList = pmRes?.items || [];
          const myPm = pmList.find((m) => m.user_id === currentUserId);
          setProjectRole(myPm?.role || 'VIEWER');
        } else {
          setProjectRole(resolvedWsRole === 'OWNER' ? 'ADMIN' : 'VIEWER');
        }
      } catch (err) {
        if (isCurrent() && !isCanceledError(err)) {
          setProjectRole('VIEWER');
        }
      } finally {
        cleanup();
        if (isCurrent()) {
          setRoleResolved(true);
        }
      }
    },
    [activeWorkspaceId, activeProjectId, beginRoleCheck, loading, persistProj, user?.id, workspaces.length],
  );

  useEffect(() => {
    const controller = new AbortController();
    refreshRoleContext({ signal: controller.signal });
    return () => controller.abort();
  }, [refreshRoleContext, workspaceEpoch]);

  const effectiveRole = useMemo(() => {
    if (workspaces.length === 0 && !loading) {
      return 'ADMIN';
    }
    if (workspaceRole === 'OWNER' || projectRole === 'ADMIN') {
      return 'ADMIN';
    }
    if (projectRole === 'EDITOR') {
      return 'EDITOR';
    }
    return 'VIEWER';
  }, [loading, projectRole, workspaceRole, workspaces.length]);

  const activeWorkspace = useMemo(
    () => workspaces.find((w) => w.id === activeWorkspaceId) || null,
    [workspaces, activeWorkspaceId],
  );

  const value = useMemo(
    () => ({
      workspaces,
      projects,
      workspaceMembers,
      activeWorkspaceId,
      activeWorkspace,
      activeProjectId,
      workspaceEpoch,
      workspaceRole,
      projectRole,
      effectiveRole,
      isAdmin: effectiveRole === 'ADMIN',
      isEditor: effectiveRole === 'EDITOR',
      isViewer: effectiveRole === 'VIEWER',
      canEdit: effectiveRole === 'ADMIN' || effectiveRole === 'EDITOR',
      canUpload: effectiveRole === 'ADMIN' || effectiveRole === 'EDITOR',
      canManageTeam: effectiveRole === 'ADMIN',
      roleResolved,
      loading,
      error,
      selectWorkspace,
      selectProject,
      refreshWorkspaces,
      refreshRoleContext,
    }),
    [
      workspaces,
      projects,
      workspaceMembers,
      activeWorkspaceId,
      activeWorkspace,
      activeProjectId,
      workspaceEpoch,
      workspaceRole,
      projectRole,
      effectiveRole,
      roleResolved,
      loading,
      error,
      selectWorkspace,
      selectProject,
      refreshWorkspaces,
      refreshRoleContext,
    ],
  );

  return <WorkspaceContext.Provider value={value}>{children}</WorkspaceContext.Provider>;
}

// eslint-disable-next-line react-refresh/only-export-components
export function useWorkspaceContext() {
  const ctx = useContext(WorkspaceContext);
  if (!ctx) {
    throw new Error('useWorkspaceContext must be used inside WorkspaceProvider.');
  }
  return ctx;
}
