export function PaginationControls({ total = 0, limit = 20, offset = 0, onPageChange }) {
  if (total <= limit && offset === 0) {
    return null;
  }

  const currentPage = Math.floor(offset / limit) + 1;
  const totalPages = Math.max(1, Math.ceil(total / limit));
  const start = total === 0 ? 0 : offset + 1;
  const end = Math.min(total, offset + limit);

  return (
    <div className="d-flex flex-wrap justify-content-between align-items-center gap-2 mt-3 pt-2 border-top small text-secondary">
      <div>
        Showing <strong>{start}</strong>–<strong>{end}</strong> of <strong>{total}</strong>
      </div>
      <div className="btn-group btn-group-sm" role="group" aria-label="Pagination navigation">
        <button
          type="button"
          className="btn btn-outline-secondary"
          disabled={offset === 0}
          onClick={() => onPageChange(Math.max(0, offset - limit))}
        >
          Previous
        </button>
        <span className="btn btn-outline-secondary disabled text-dark">
          Page {currentPage} / {totalPages}
        </span>
        <button
          type="button"
          className="btn btn-outline-secondary"
          disabled={offset + limit >= total}
          onClick={() => onPageChange(offset + limit)}
        >
          Next
        </button>
      </div>
    </div>
  );
}
