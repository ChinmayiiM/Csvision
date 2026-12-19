export function LoadingSpinner({ label = 'Loading...' }) {
  return (
    <div className="d-inline-flex align-items-center gap-2 text-secondary" role="status" aria-live="polite">
      <span className="spinner-border spinner-border-sm" aria-hidden="true" />
      <span>{label}</span>
    </div>
  );
}
