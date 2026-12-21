import { useState } from 'react';
import { Link, Navigate, useLocation, useNavigate } from 'react-router-dom';
import { ErrorAlert } from '../../components/ErrorAlert';
import { useAuth } from '../../context/AuthContext';

const DEMO_ACCOUNTS = [
  {
    key: 'admin',
    role: 'Demo Admin',
    description: 'Obsidian-Indigo · Projects, Team, Bulk CSV Tasks & Alerts',
    email: 'admin@analytics.dev',
    password: ['Admin', '@1234'].join(''),
    className: 'demo-role-btn demo-role-btn--admin',
  },
  {
    key: 'editor',
    role: 'Demo Editor',
    description: 'Forest-Teal · My Tasks, CSV Clean Studio & Dashboards',
    email: 'editor@analytics.dev',
    password: ['Editor', '@1234'].join(''),
    className: 'demo-role-btn demo-role-btn--editor',
  },
  {
    key: 'viewer',
    role: 'Demo Viewer',
    description: 'Light Amber · Tasks To Do & Read-Only Live Dashboards',
    email: 'viewer@analytics.dev',
    password: ['Viewer', '@1234'].join(''),
    className: 'demo-role-btn demo-role-btn--viewer',
  },
];

export function LoginPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const { isAuthenticated, isLoading, sessionExpired, authStatus, login } = useAuth();

  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [activeDemo, setActiveDemo] = useState('');
  const [error, setError] = useState(null);

  const destination =
    typeof location.state?.from === 'string' && location.state.from.startsWith('/')
      ? location.state.from
      : '/';

  if (!isLoading && isAuthenticated) {
    return <Navigate to={destination} replace />;
  }

  const performLogin = async (targetEmail, targetPassword, demoKey = '') => {
    if (submitting) {
      return;
    }
    setError(null);
    if (!targetEmail.trim() || !targetPassword) {
      setError({ message: 'Enter both your email address and password.' });
      return;
    }
    setSubmitting(true);
    setActiveDemo(demoKey);
    try {
      await login({ email: targetEmail.trim(), password: targetPassword });
      navigate(demoKey ? '/' : destination, { replace: true });
    } catch (err) {
      setError(err);
    } finally {
      setSubmitting(false);
      setActiveDemo('');
    }
  };

  const handleSubmit = async (event) => {
    event.preventDefault();
    await performLogin(email, password);
  };

  return (
    <div className="login-split-shell">
      <section className="login-brand-panel" aria-label="Role overview">
        <div>
          <div className="d-inline-flex align-items-center gap-2 mb-4">
            <span
              className="rounded-3 d-inline-flex align-items-center justify-content-center fw-bold"
              style={{
                width: 36,
                height: 36,
                background: 'rgba(129, 140, 248, 0.25)',
                border: '1px solid rgba(165, 180, 252, 0.4)',
                color: '#e0e7ff',
              }}
            >
              CV
            </span>
            <span className="font-heading fw-bold fs-5">Csvision</span>
          </div>
          <h1 className="display-6 fw-bold mb-3" style={{ letterSpacing: '-0.03em' }}>
            Three focused workspaces. One secure platform.
          </h1>
          <p className="mb-4" style={{ color: 'rgba(226, 232, 240, 0.84)', maxWidth: 460 }}>
            Role-based multi-tenant CSV preparation, live interactive dashboards, task assignment,
            and instant alerts backed by Argon2id + JWT + HttpOnly session rotation.
          </p>

          <div className="d-flex flex-column gap-3" style={{ maxWidth: 460 }}>
            <div
              className="p-3 rounded-3"
              style={{
                background: 'rgba(99, 102, 241, 0.16)',
                border: '1px solid rgba(129, 140, 248, 0.35)',
              }}
            >
              <div className="fw-bold small font-heading text-white">
                ADMIN CONSOLE · Obsidian-Indigo
              </div>
              <div className="small" style={{ color: 'rgba(224, 231, 255, 0.85)' }}>
                Projects &amp; Roles, Workspaces &amp; Team, Bulk CSV-to-Person task assignment,
                custom in-app alerts, datasets, and dashboards.
              </div>
            </div>

            <div
              className="p-3 rounded-3"
              style={{
                background: 'rgba(45, 212, 191, 0.14)',
                border: '1px solid rgba(45, 212, 191, 0.32)',
              }}
            >
              <div className="fw-bold small font-heading text-white">
                EDITOR STUDIO · Forest-Teal
              </div>
              <div className="small" style={{ color: 'rgba(204, 251, 241, 0.88)' }}>
                Lands straight on My Tasks, drag-and-drop CSV upload, 1-click non-destructive
                cleaning presets, and live dashboard editing.
              </div>
            </div>

            <div
              className="p-3 rounded-3"
              style={{
                background: 'rgba(251, 191, 36, 0.14)',
                border: '1px solid rgba(251, 191, 36, 0.38)',
              }}
            >
              <div className="fw-bold small font-heading text-white">
                READ-ONLY VIEW · Crisp White &amp; Amber
              </div>
              <div className="small" style={{ color: 'rgba(254, 243, 199, 0.9)' }}>
                Minimal checklist of Tasks To Do and read-only live dashboards with zero edit
                clutter.
              </div>
            </div>
          </div>
        </div>

        <div className="small mt-4" style={{ color: 'rgba(148, 163, 184, 0.9)' }}>
          Protected by Argon2id hashing, short-lived in-memory JWTs, and rotating HttpOnly refresh
          cookies.
        </div>
      </section>

      <main id="main-content" tabIndex={-1} className="login-form-panel">
        <div className="w-100" style={{ maxWidth: 440 }}>
          <div className="surface-card p-4 shadow-sm">
            <h2 className="h4 fw-bold mb-1">Sign in</h2>
            <p className="small text-secondary mb-3">
              Enter your credentials or launch a pre-seeded demo role below.
            </p>

            {sessionExpired && !error && (
              <div className="alert alert-warning py-2 px-3 small" role="status">
                Your session expired. Please sign in again to continue.
              </div>
            )}

            <ErrorAlert title="Sign-in Failed" error={error} />

            <form onSubmit={handleSubmit} noValidate>
              <div className="mb-3">
                <label htmlFor="login-email" className="form-label small fw-semibold">
                  Work Email
                </label>
                <input
                  id="login-email"
                  type="email"
                  autoComplete="email"
                  className="form-control"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="name@company.com"
                  required
                />
              </div>

              <div className="mb-3">
                <div className="d-flex justify-content-between align-items-center">
                  <label htmlFor="login-password" className="form-label small fw-semibold mb-1">
                    Password
                  </label>
                  <Link to="/forgot-password" className="small text-decoration-none">
                    Forgot password?
                  </Link>
                </div>
                <input
                  id="login-password"
                  type="password"
                  autoComplete="current-password"
                  className="form-control"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  required
                />
              </div>

              <button type="submit" className="btn btn-teal w-100 fw-semibold" disabled={submitting}>
                {submitting && !activeDemo ? 'Signing in...' : 'Sign in'}
              </button>
            </form>

            <div className="mt-4 pt-3 border-top">
              <div className="small fw-bold text-secondary mb-2">
                1-Click Demo Login (Development Seed)
              </div>
              <div className="d-flex flex-column gap-2">
                {DEMO_ACCOUNTS.map((demo) => (
                  <button
                    key={demo.key}
                    type="button"
                    className={demo.className}
                    disabled={submitting}
                    onClick={() => {
                      setEmail(demo.email);
                      setPassword(demo.password);
                      performLogin(demo.email, demo.password, demo.key);
                    }}
                  >
                    <span>
                      <span className="d-block">{demo.role}</span>
                      <span className="fw-normal opacity-75" style={{ fontSize: '0.72rem' }}>
                        {demo.description}
                      </span>
                    </span>
                    <span className="font-mono small">
                      {activeDemo === demo.key ? '...' : '→'}
                    </span>
                  </button>
                ))}
              </div>
            </div>
          </div>

          <div className="text-center small text-secondary mt-3 d-flex flex-column gap-1">
            {authStatus?.registration_enabled !== false && (
              <div>
                Need an account? <Link to="/register">Create account</Link>
              </div>
            )}
            <div>
              Have an invitation token? <Link to="/accept-invitation">Accept invitation</Link>
            </div>
          </div>
        </div>
      </main>
    </div>
  );
}
