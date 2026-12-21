import { useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { ErrorAlert } from '../../components/ErrorAlert';
import { useAuth } from '../../context/AuthContext';
import { AuthLayout } from './AuthLayout';

function readAndScrubTokenFromUrl() {
  if (typeof window === 'undefined') {
    return '';
  }
  const hashMatch = /[#&]token=([^&]+)/.exec(window.location.hash || '');
  const searchParams = new URLSearchParams(window.location.search || '');
  const fromQuery = searchParams.get('token');
  const extracted = hashMatch ? decodeURIComponent(hashMatch[1]) : fromQuery || '';
  if (extracted) {
    // Remove token immediately from browser history & address bar.
    window.history.replaceState({}, document.title, window.location.pathname);
  }
  return extracted;
}

export function AcceptInvitationPage({ mode = 'invitation' }) {
  const navigate = useNavigate();
  const { acceptInvitation, activateAccount } = useAuth();

  const [token, setToken] = useState('');
  const [fullName, setFullName] = useState('');
  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState(null);
  const [activatedMsg, setActivatedMsg] = useState('');

  useEffect(() => {
    const initial = readAndScrubTokenFromUrl();
    if (initial) {
      setToken(initial);
    }
  }, []);

  const isActivation = mode === 'activation';

  const handleSubmit = async (event) => {
    event.preventDefault();
    if (submitting) {
      return;
    }
    setError(null);
    if (!token.trim()) {
      setError({ message: 'Enter the single-use token from your invitation or activation link.' });
      return;
    }
    if (!isActivation && password !== confirmPassword) {
      setError({ message: 'Passwords do not match.' });
      return;
    }

    setSubmitting(true);
    try {
      if (isActivation) {
        const res = await activateAccount(token.trim());
        setActivatedMsg(res?.message || 'Account activated. You may now sign in.');
      } else {
        await acceptInvitation({
          token: token.trim(),
          password,
          full_name: fullName.trim() || undefined,
        });
        navigate('/', { replace: true });
      }
    } catch (err) {
      setError(err);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <AuthLayout
      title={isActivation ? 'Activate account' : 'Accept employee invitation'}
      subtitle={
        isActivation
          ? 'Enter your single-use activation token to enable sign-in.'
          : 'Complete your invited employee identity by setting a strong password.'
      }
      footer={<Link to="/login">Back to sign in</Link>}
    >
      {activatedMsg && (
        <div className="alert alert-success small" role="status">
          {activatedMsg}{' '}
          <Link to="/login" className="fw-semibold">
            Sign in now
          </Link>
        </div>
      )}

      <ErrorAlert
        title={isActivation ? 'Activation Failed' : 'Invitation Failed'}
        error={error}
      />

      {!activatedMsg && (
        <form onSubmit={handleSubmit} noValidate>
          <div className="mb-3">
            <label htmlFor="invite-token" className="form-label small fw-semibold">
              {isActivation ? 'Activation Token' : 'Invitation Token'}
            </label>
            <input
              id="invite-token"
              type="password"
              autoComplete="off"
              className="form-control"
              value={token}
              onChange={(e) => setToken(e.target.value)}
              required
            />
          </div>

          {!isActivation && (
            <>
              <div className="mb-3">
                <label htmlFor="invite-name" className="form-label small fw-semibold">
                  Full Name (optional override)
                </label>
                <input
                  id="invite-name"
                  type="text"
                  autoComplete="name"
                  className="form-control"
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                />
              </div>

              <div className="mb-3">
                <label htmlFor="invite-password" className="form-label small fw-semibold">
                  Password
                </label>
                <input
                  id="invite-password"
                  type="password"
                  autoComplete="new-password"
                  className="form-control"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  required
                />
              </div>

              <div className="mb-3">
                <label htmlFor="invite-confirm" className="form-label small fw-semibold">
                  Confirm Password
                </label>
                <input
                  id="invite-confirm"
                  type="password"
                  autoComplete="new-password"
                  className="form-control"
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                  required
                />
              </div>
            </>
          )}

          <button type="submit" className="btn btn-teal w-100" disabled={submitting}>
            {submitting
              ? 'Submitting...'
              : isActivation
                ? 'Activate Account'
                : 'Set Password & Join'}
          </button>
        </form>
      )}
    </AuthLayout>
  );
}
