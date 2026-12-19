import { useEffect, useRef, useState } from 'react';
import { NavLink, useLocation, useNavigate } from 'react-router-dom';
import { NotificationBell } from '../components/notifications/NotificationBell';
import { useAuth } from '../context/AuthContext';
import { useWorkspaceContext } from '../context/WorkspaceContext';

function NavIcon({ name }) {
  const common = {
    className: 'sidebar-nav-icon',
    viewBox: '0 0 24 24',
    fill: 'none',
    stroke: 'currentColor',
    strokeWidth: '1.9',
    strokeLinecap: 'round',
    strokeLinejoin: 'round',
    'aria-hidden': true,
  };
  switch (name) {
    case 'projects':
      return (
        <svg {...common}>
          <path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" />
        </svg>
      );
    case 'workspaces':
      return (
        <svg {...common}>
          <path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2" />
          <circle cx="9" cy="7" r="4" />
          <path d="M22 21v-2a4 4 0 0 0-3-3.87" />
          <path d="M16 3.13a4 4 0 0 1 0 7.75" />
        </svg>
      );
    case 'tasks':
      return (
        <svg {...common}>
          <rect x="3" y="4" width="18" height="16" rx="2" />
          <path d="m9 12 2 2 4-4" />
        </svg>
      );
    case 'datasets':
      return (
        <svg {...common}>
          <ellipse cx="12" cy="5" rx="9" ry="3" />
          <path d="M3 5v14c0 1.66 4 3 9 3s9-1.34 9-3V5" />
          <path d="M3 12c0 1.66 4 3 9 3s9-1.34 9-3" />
        </svg>
      );
    case 'dashboards':
      return (
        <svg {...common}>
          <rect x="3" y="3" width="7" height="9" rx="1" />
          <rect x="14" y="3" width="7" height="5" rx="1" />
          <rect x="14" y="12" width="7" height="9" rx="1" />
          <rect x="3" y="16" width="7" height="5" rx="1" />
        </svg>
      );
    default:
      return (
        <svg {...common}>
          <circle cx="12" cy="12" r="9" />
        </svg>
      );
  }
}

const ROLE_CONFIG = {
  ADMIN: {
    theme: 'admin',
    bannerLabel: 'ADMIN CONSOLE',
    subtitle: 'Workspaces, Roles & Alerts',
    navLabel: 'Admin navigation',
    items: [
      { to: '/projects', label: 'Projects & Roles', icon: 'projects' },
      { to: '/workspaces', label: 'Workspaces & Team', icon: 'workspaces' },
      { to: '/tasks', label: 'Tasks & Alerts', icon: 'tasks' },
      { to: '/datasets', label: 'CSV Datasets', icon: 'datasets', projectRoute: 'datasets' },
      { to: '/dashboards', label: 'Dashboards', icon: 'dashboards', projectRoute: 'dashboards' },
    ],
  },
  EDITOR: {
    theme: 'editor',
    bannerLabel: 'EDITOR STUDIO',
    subtitle: 'Data Prep & Dashboards',
    navLabel: 'Editor navigation',
    items: [
      { to: '/tasks/my', label: 'My Tasks', icon: 'tasks' },
      { to: '/datasets', label: 'CSV Datasets', icon: 'datasets', projectRoute: 'datasets' },
      { to: '/dashboards', label: 'Dashboards', icon: 'dashboards', projectRoute: 'dashboards' },
    ],
  },
  VIEWER: {
    theme: 'viewer',
    bannerLabel: 'READ-ONLY VIEW',
    subtitle: 'Live Insights & Checklist',
    navLabel: 'Viewer navigation',
    items: [
      { to: '/tasks/my', label: 'Tasks To Do', icon: 'tasks' },
      { to: '/dashboards', label: 'Dashboards', icon: 'dashboards', projectRoute: 'dashboards' },
    ],
  },
};

export function AppShell({ children }) {
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const closeNavBtnRef = useRef(null);
  const toggleNavBtnRef = useRef(null);
  const location = useLocation();
  const navigate = useNavigate();
  const {
    workspaces,
    activeWorkspaceId,
    activeWorkspace,
    activeProjectId,
    effectiveRole,
    isViewer,
    selectWorkspace,
    loading: wsLoading,
  } = useWorkspaceContext();
  const { user, logout } = useAuth();

  const roleUi = ROLE_CONFIG[effectiveRole] || ROLE_CONFIG.VIEWER;

  const handleSignOut = async () => {
    await logout();
    navigate('/login', { replace: true });
  };

  useEffect(() => {
    setSidebarOpen(false);
  }, [location.pathname]);

  useEffect(() => {
    if (!sidebarOpen) {
      return undefined;
    }
    closeNavBtnRef.current?.focus();
    const onKeyDown = (event) => {
      if (event.key === 'Escape') {
        setSidebarOpen(false);
        toggleNavBtnRef.current?.focus();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [sidebarOpen]);

  const handleWorkspaceSwitch = (nextId) => {
    selectWorkspace(nextId);
    if (nextId && location.pathname.startsWith('/workspaces/')) {
      navigate(`/workspaces/${nextId}`);
    } else if (effectiveRole === 'ADMIN') {
      if (
        location.pathname.startsWith('/projects/') ||
        location.pathname.startsWith('/datasets') ||
        location.pathname.startsWith('/dashboards')
      ) {
        navigate('/projects');
      } else if (location.pathname.startsWith('/tasks/')) {
        navigate('/tasks');
      }
    } else {
      navigate('/tasks/my');
    }
  };

  return (
    <div className="app-shell" data-role-theme={roleUi.theme}>
      <a href="#main-content" className="skip-to-content-link">
        Skip to main content
      </a>
      <div
        className={`sidebar-backdrop ${sidebarOpen ? 'is-open' : ''}`}
        aria-hidden="true"
        onClick={() => setSidebarOpen(false)}
      />

      <aside
        id="platform-sidebar"
        className={`app-sidebar ${sidebarOpen ? 'is-open' : ''}`}
        aria-label="Platform navigation"
      >
        <div className="app-brand">
          <div className="min-w-0">
            <div className="app-brand-title">Csvision</div>
            <div className="app-brand-subtitle">{roleUi.subtitle}</div>
          </div>
          <button
            ref={closeNavBtnRef}
            type="button"
            className={`btn btn-sm d-lg-none ${
              isViewer ? 'btn-outline-secondary' : 'btn-outline-light'
            }`}
            aria-label="Close navigation"
            onClick={() => {
              setSidebarOpen(false);
              toggleNavBtnRef.current?.focus();
            }}
          >
            ✕
          </button>
        </div>

        <div className="mb-3 px-1">
          <span className="role-pill-banner" data-testid="role-banner-badge">
            <span aria-hidden="true">●</span>
            {roleUi.bannerLabel}
          </span>
        </div>

        <div className="sidebar-section-label">{roleUi.navLabel}</div>
        <nav aria-label={roleUi.navLabel}>
          {roleUi.items.map((item) => {
            const target =
              item.projectRoute && activeProjectId
                ? `/projects/${activeProjectId}/${item.projectRoute}`
                : item.to;
            return (
              <NavLink
                key={item.to}
                to={target}
                className={({ isActive }) => `sidebar-nav-link ${isActive ? 'active' : ''}`}
              >
                <NavIcon name={item.icon} />
                <span>{item.label}</span>
              </NavLink>
            );
          })}
        </nav>

        <div className="sidebar-footer">
          <div className="mb-1 text-truncate" style={{ color: 'var(--sidebar-muted)' }}>
            Workspace:{' '}
            <strong style={{ color: 'var(--sidebar-active-text)' }}>
              {activeWorkspace ? activeWorkspace.name : 'Unselected'}
            </strong>
          </div>
          {user ? (
            <div className="mt-2">
              <div
                className="fw-semibold text-truncate"
                style={{ color: 'var(--sidebar-active-text)' }}
              >
                {user.full_name}
              </div>
              <div
                className="text-truncate"
                style={{ color: 'var(--sidebar-muted)', fontSize: '0.72rem' }}
              >
                {user.email}
              </div>
              <button
                type="button"
                className={`btn btn-sm mt-2 py-1 px-2 w-100 ${
                  isViewer ? 'btn-outline-dark' : 'btn-outline-light'
                }`}
                onClick={handleSignOut}
              >
                Sign out
              </button>
            </div>
          ) : (
            <span style={{ color: 'var(--sidebar-muted)' }}>Not signed in</span>
          )}
        </div>
      </aside>

      <div className="app-main-column">
        <header className="app-topbar">
          <div className="d-flex align-items-center gap-2 min-w-0">
            <button
              ref={toggleNavBtnRef}
              type="button"
              className="btn btn-outline-secondary btn-sm d-lg-none"
              aria-label="Toggle navigation menu"
              aria-controls="platform-sidebar"
              aria-expanded={sidebarOpen}
              onClick={() => setSidebarOpen((prev) => !prev)}
            >
              ☰ Menu
            </button>
            <div className="min-w-0">
              <div className="d-flex align-items-center gap-2 flex-wrap">
                <span className="fw-bold text-dark small font-heading text-truncate">
                  {activeWorkspace ? activeWorkspace.name : 'Csvision Workspace'}
                </span>
                {isViewer && (
                  <span className="readonly-badge" data-testid="viewer-readonly-badge">
                    Read-Only
                  </span>
                )}
              </div>
              <div className="small text-muted d-none d-sm-block" style={{ fontSize: '0.75rem' }}>
                {effectiveRole === 'ADMIN'
                  ? 'Full administration · roles, datasets, tasks & alerts'
                  : effectiveRole === 'EDITOR'
                    ? 'Editor studio · tasks, CSV cleaning & dashboards'
                    : 'Read-only access · assigned checklist & live dashboards'}
              </div>
            </div>
          </div>

          <div className="d-flex flex-wrap align-items-center gap-2 ms-auto">
            <NotificationBell />
            <label htmlFor="active-workspace-select" className="small text-secondary fw-medium mb-0">
              Workspace:
            </label>
            <select
              id="active-workspace-select"
              aria-label="Active workspace selector"
              className="form-select form-select-sm"
              style={{ minWidth: '155px', maxWidth: '240px' }}
              value={activeWorkspaceId}
              disabled={wsLoading || workspaces.length === 0}
              onChange={(e) => handleWorkspaceSwitch(e.target.value)}
            >
              {workspaces.length === 0 ? (
                <option value="">{wsLoading ? 'Loading workspaces...' : 'No workspaces'}</option>
              ) : (
                workspaces.map((ws) => (
                  <option key={ws.id} value={ws.id}>
                    {ws.name}
                  </option>
                ))
              )}
            </select>
          </div>
        </header>

        <main id="main-content" tabIndex={-1} className="app-content">
          {children}
        </main>
      </div>
    </div>
  );
}
