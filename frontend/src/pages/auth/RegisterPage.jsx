import { useState } from 'react';
import { Link, Navigate, useNavigate } from 'react-router-dom';
import { ErrorAlert } from '../../components/ErrorAlert';
import { useAuth } from '../../context/AuthContext';
import { AuthLayout } from './AuthLayout';

export function RegisterPage() {
  const navigate = useNavigate();
  const { isAuthenticated, isLoading, authStatus, register } = useAuth();

  const [fullName, setFullName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState(null);
  const [pendingActivation, setPendingActivation] = useState(null);

  if (!isLoading && isAuthenticated) {
    return <Navigate to="/" replace />;
  }

  const minLen = authStatus?.password_min_length || 10;

  const handleSubmit = async (event) => {
    event.preventDefault();
    if (submitting) {
      return;
    }
    setError(null);
    if (fullName.trim().length < 2) {
      setError({ message: 'Full name must be at least 2 characters.' });
      return;
    }
    if (!email.trim()) {
      setError({ message: 'Enter a valid email address.' });
      return;
    }
    if (password !== confirmPassword) {
      setError({ message: 'Passwords do not match.' });
      return;
    }

    setSubmitting(true);
    try {
      const res = await register({
        full_name: fullName.trim(),
        email: email.trim(),
        password,
      });
      if (res?.account_activated && res?.session?.access_token) {
        navigate('/', { replace: true });
      } else {
        setPendingActivation(res);
      }
    } catch (err) {
      setError(err);
    } finally {
      setSubmitting(false);
    }
  };

  if (pendingActivation) {
    return (
      <AuthLayout
        title="Activation required"
        subtitle="Your account record was created and awaits single-use token activation."
        footer={<Link to="/login">Return to sign in</Link>}
      >
        <div className="alert alert-info small mb-3" role="status">
          {pendingActivation.email_delivery?.sent
            ? 'Check your email inbox for a single-use activation link.'
            : pendingActivation.email_delivery?.detail ||
              'No email delivery provider is configured. Contact your administrator to activate.'}
        </div>
        <Link to="/activate" className="btn btn-teal w-100">
          Enter Activation Token
        </Link>
      </AuthLayout>
    );
  }

  return (
    <AuthLayout
      title="Create account"
      subtitle="Register an independent employee identity."
      footer={
        <>
          Already have an account? <Link to="/login">Sign in</Link>
        </>
      }
    >
      {authStatus?.registration_enabled === false && (
        <div className="alert alert-warning small" role="status">
          Self-registration is currently disabled. Ask a workspace owner for an employee invitation.
        </div>
      )}

      <ErrorAlert title="Registration Failed" error={error} />

      <form onSubmit={handleSubmit} noValidate>
        <div className="mb-3">
          <label htmlFor="register-name" className="form-label small fw-semibold">
            Full Name
          </label>
          <input
            id="register-name"
            type="text"
            autoComplete="name"
            className="form-control"
            value={fullName}
            onChange={(e) => setFullName(e.target.value)}
            required
          />
        </div>

        <div className="mb-3">
          <label htmlFor="register-email" className="form-label small fw-semibold">
            Work Email
          </label>
          <input
            id="register-email"
            type="email"
            autoComplete="email"
            className="form-control"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            required
          />
        </div>

        <div className="mb-3">
          <label htmlFor="register-password" className="form-label small fw-semibold">
            Password
          </label>
          <input
            id="register-password"
            type="password"
            autoComplete="new-password"
            className="form-control"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
          />
          <div className="form-text">
            Minimum {minLen} characters with uppercase, lowercase, number, and special character.
          </div>
        </div>

        <div className="mb-3">
          <label htmlFor="register-confirm" className="form-label small fw-semibold">
            Confirm Password
          </label>
          <input
            id="register-confirm"
            type="password"
            autoComplete="new-password"
            className="form-control"
            value={confirmPassword}
            onChange={(e) => setConfirmPassword(e.target.value)}
            required
          />
        </div>

        <button
          type="submit"
          className="btn btn-teal w-100"
          disabled={submitting || authStatus?.registration_enabled === false}
        >
          {submitting ? 'Creating account...' : 'Create account'}
        </button>
      </form>
    </AuthLayout>
  );
}
