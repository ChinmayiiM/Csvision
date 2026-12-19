export function ErrorAlert({ title = 'Request Failed', message = null, error = null, onRetry = null }) {
  const effectiveMessage = message || error?.message;
  if (!effectiveMessage) {
    return null;
  }

  const code = error?.code;
  const status = error?.status;
  const details = error?.details;
  const blockingReasons = Array.isArray(details?.blocking_reasons) ? details.blocking_reasons : [];
  const isForbidden = status === 403 || code === 'FORBIDDEN';
  const isNotFound = status === 404 || code === 'NOT_FOUND';
  const resolvedTitle = isForbidden
    ? 'Permission Denied'
    : isNotFound && title === 'Request Failed'
      ? 'Resource Not Found'
      : title;

  return (
    <div
      className={`alert ${isForbidden ? 'alert-warning' : 'alert-danger'} d-flex flex-column gap-2`}
      role="alert"
    >
      <div className="d-flex flex-wrap justify-content-between align-items-center gap-2">
        <div>
          <strong>{resolvedTitle}:</strong> {effectiveMessage}
          {code && <span className="ms-2 badge text-bg-light border">{code}</span>}
        </div>
        {onRetry && (
          <button
            type="button"
            className="btn btn-sm btn-outline-danger"
            onClick={onRetry}
          >
            Retry
          </button>
        )}
      </div>
      {blockingReasons.length > 0 && (
        <ul className="mb-0 ps-3 small">
          {blockingReasons.map((reason, idx) => (
            <li key={idx}>{reason}</li>
          ))}
        </ul>
      )}
    </div>
  );
}
