import { useState } from 'react';
import { Link } from 'react-router-dom';
import { requestPasswordReset } from '../../api/authApi';
import { ErrorAlert } from '../../components/ErrorAlert';
import { AuthLayout } from './AuthLayout';

export function ForgotPasswordPage() {
  const [email, setEmail] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState(null);
  const [result, setResult] = useState(null);

  const handleSubmit = async (event) => {
    event.preventDefault();
    if (submitting) {
      return;
    }
    setError(null);
    if (!email.trim()) {
      setError({ message: 'Enter your account email address.' });
      return;
    }
    setSubmitting(true);
    try {
      const res = await requestPasswordReset(email.trim());
      setResult(res);
    } catch (err) {
      setError(err);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <AuthLayout
      title="Reset password"
      subtitle="Request a single-use, expiring password reset token."
      footer={
        <div className="d-flex flex-column gap-1">
          <div>
            Already have a reset token? <Link to="/reset-password">Set new password</Link>
          </div>
          <div>
            <Link to="/login">Back to sign in</Link>
          </div>
        </div>
      }
    >
      <ErrorAlert title="Reset Request Failed" error={error} />

      {result ? (
        <div
          className={`alert ${result.email_delivery?.sent ? 'alert-info' : 'alert-warning'} small`}
          role="status"
        >
          <div className="fw-semibold mb-1">{result.message}</div>
          {!result.email_delivery?.sent && (
            <div>{result.email_delivery?.detail}</div>
          )}
        </div>
      ) : (
        <form onSubmit={handleSubmit} noValidate>
          <div className="mb-3">
            <label htmlFor="forgot-email" className="form-label small fw-semibold">
              Work Email
            </label>
            <input
              id="forgot-email"
              type="email"
              autoComplete="email"
              className="form-control"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              required
            />
          </div>
          <button type="submit" className="btn btn-teal w-100" disabled={submitting}>
            {submitting ? 'Submitting...' : 'Request Reset Link'}
          </button>
        </form>
      )}
    </AuthLayout>
  );
}
