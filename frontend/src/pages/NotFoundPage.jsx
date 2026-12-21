import { Link } from 'react-router-dom';

export function NotFoundPage() {
  return (
    <div className="surface-card p-4">
      <h1 className="h4 fw-bold mb-2">Page Not Found</h1>
      <p className="text-secondary mb-3">
        The requested route does not exist or has been removed in the simplified workspace.
      </p>
      <div className="d-flex flex-wrap gap-2">
        <Link to="/" className="btn btn-teal btn-sm">
          Return to Home
        </Link>
        <Link to="/dashboards" className="btn btn-outline-secondary btn-sm">
          Go to Dashboards
        </Link>
      </div>
    </div>
  );
}
