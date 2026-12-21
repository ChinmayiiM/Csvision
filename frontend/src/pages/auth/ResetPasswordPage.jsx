import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { confirmPasswordReset } from '../../api/authApi';
import { ErrorAlert } from '../../components/ErrorAlert';
import { AuthLayout } from './AuthLayout';

function readAndScrubResetToken() {
  if (typeof window === 'undefined') {
    return '';
  }
  const hashMatch = /[#&]token=([^&]+)/.exec(window.location.hash || '');
  const params = new URLSearchParams(window.location.search || '');
  const fromQuery = params.get('token');
  const extracted = hashMatch ? decodeURIComponent(hashMatch[1]) : fromQuery || '';
  if (extracted) {
    window.history.replaceState({}, document.title, window.location.pathname);
  }
  return extracted;
}

export function ResetPasswordPage() {
  const [token, setToken] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState(null);
  const [doneMsg, setDoneMsg] = useState('');

  useEffect(() => {
    const initial = readAndScrubResetToken();
    if (initial) {
      setToken(initial);
    }
  }, []);

  const handleSubmit = async (event) => {
    event.preventDefault();
    if (submitting) {
      return;
    }
    setError(null);
    if (!token.trim()) {
      setError({ message: 'Enter your single-use password reset token.' });
      return;
    }
    if (newPassword !== confirmPassword) {
      setError({ message: 'Passwords do not match.' });
      return;
    }
    setSubmitting(true);
    try {
      const res = await confirmPasswordReset({
        token: token.trim(),
        new_password: newPassword,
      });
      setDoneMsg(res?.message || 'Password reset successfully. Please sign in.');
      setToken('');
      setNewPassword('');
      setConfirmPassword('');
    } catch (err) {
      setError(err);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <AuthLayout
      title="Set new password"
      subtitle="Completing a reset immediately invalidates all existing signed-in sessions."
      footer={<Link to="/login">Back to sign in</Link>}
    >
      {doneMsg && (
        <div className="alert alert-success small" role="status">
          {doneMsg}{' '}
          <Link to="/login" className="fw-semibold">
            Sign in
          </Link>
        </div>
      )}

      <ErrorAlert title="Password Reset Failed" error={error} />

      {!doneMsg && (
        <form onSubmit={handleSubmit} noValidate>
          <div className="mb-3">
            <label htmlFor="reset-token" className="form-label small fw-semibold">
              Reset Token
            </label>
            <input
              id="reset-token"
              type="password"
              autoComplete="off"
              className="form-control"
              value={token}
              onChange={(e) => setToken(e.target.value)}
              required
            />
          </div>

          <div className="mb-3">
            <label htmlFor="reset-password" className="form-label small fw-semibold">
              New Password
            </label>
            <input
              id="reset-password"
              type="password"
              autoComplete="new-password"
              className="form-control"
              value={newPassword}
              onChange={(e) => setNewPassword(e.target.value)}
              required
            />
          </div>

          <div className="mb-3">
            <label htmlFor="reset-confirm" className="form-label small fw-semibold">
              Confirm New Password
            </label>
            <input
              id="reset-confirm"
              type="password"
              autoComplete="new-password"
              className="form-control"
              value={confirmPassword}
              onChange={(e) => setConfirmPassword(e.target.value)}
              required
            />
          </div>

          <button type="submit" className="btn btn-teal w-100" disabled={submitting}>
            {submitting ? 'Resetting password...' : 'Reset Password'}
          </button>
        </form>
      )}
    </AuthLayout>
  );
}
