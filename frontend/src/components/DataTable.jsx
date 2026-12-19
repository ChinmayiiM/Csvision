import { useCallback, useEffect, useRef, useState } from 'react';

export function DataTable({
  columns,
  rows,
  rowKey = (row) => row.id,
  loading = false,
  emptyTitle = 'No matching records',
  emptyDescription = '',
  emptyAction = null,
  sortBy = null,
  sortOrder = 'desc',
  onSort = null,
  caption = null,
  compact = false,
  tableClassName = '',
}) {
  const scrollRef = useRef(null);
  const [overflowState, setOverflowState] = useState({ hasLeft: false, hasRight: false });

  const updateScrollState = useCallback(() => {
    const el = scrollRef.current;
    if (!el) {
      return;
    }
    const hasLeft = el.scrollLeft > 4;
    const hasRight = el.scrollWidth - el.clientWidth - el.scrollLeft > 4;
    setOverflowState((prev) =>
      prev.hasLeft === hasLeft && prev.hasRight === hasRight ? prev : { hasLeft, hasRight },
    );
  }, []);

  useEffect(() => {
    updateScrollState();
    const el = scrollRef.current;
    if (!el) {
      return undefined;
    }
    let observer = null;
    if (typeof ResizeObserver !== 'undefined') {
      observer = new ResizeObserver(() => updateScrollState());
      observer.observe(el);
      if (el.firstElementChild) {
        observer.observe(el.firstElementChild);
      }
    }
    window.addEventListener('resize', updateScrollState);
    return () => {
      window.removeEventListener('resize', updateScrollState);
      if (observer) {
        observer.disconnect();
      }
    };
  }, [updateScrollState, rows, columns]);

  if (loading && (!rows || rows.length === 0)) {
    return (
      <div className="surface-card p-3" aria-busy="true">
        {Array.from({ length: 4 }).map((_, idx) => (
          <div key={idx} className="skeleton-line my-3" style={{ width: `${85 - idx * 8}%` }} />
        ))}
      </div>
    );
  }

  if (!rows || rows.length === 0) {
    return <EmptyStateInline title={emptyTitle} description={emptyDescription} action={emptyAction} />;
  }

  const isScrollable = overflowState.hasLeft || overflowState.hasRight;

  return (
    <div className="surface-card overflow-hidden">
      {isScrollable && (
        <div className="d-flex justify-content-between align-items-center px-3 py-1 border-bottom bg-light small text-secondary">
          <span>Horizontal scroll active — swipe or scroll to inspect all columns</span>
          <span aria-hidden="true" className="fw-semibold">
            &larr; &rarr;
          </span>
        </div>
      )}
      <div
        className={`table-scroll-wrapper ${overflowState.hasRight ? 'has-overflow-right' : ''}`}
      >
        <div
          ref={scrollRef}
          className="table-scroll-container"
          tabIndex={isScrollable ? 0 : undefined}
          aria-label={isScrollable ? `${caption || 'Data table'} (horizontally scrollable)` : undefined}
          onScroll={updateScrollState}
        >
          <table
            className={`table table-hover align-middle mb-0 small${
              compact ? ' table-sm' : ''
            }${tableClassName ? ` ${tableClassName}` : ''}`}
          >
            {caption && <caption className="visually-hidden">{caption}</caption>}
            <thead className="table-light">
              <tr>
                {columns.map((col) => {
                  const isSortable = Boolean(col.sortKey && onSort);
                  const isActiveSort = isSortable && sortBy === col.sortKey;
                  const ariaSort = isSortable
                    ? isActiveSort
                      ? sortOrder === 'asc'
                        ? 'ascending'
                        : 'descending'
                      : 'none'
                    : undefined;
                  return (
                    <th
                      key={col.key}
                      scope="col"
                      aria-sort={ariaSort}
                      style={col.minWidth ? { minWidth: col.minWidth } : undefined}
                      className={col.headerClassName || ''}
                    >
                      {isSortable ? (
                        <button
                          type="button"
                          className="btn btn-link btn-sm p-0 text-dark fw-semibold text-decoration-none d-inline-flex align-items-center gap-1"
                          onClick={() => onSort(col.sortKey)}
                        >
                          <span>{col.label}</span>
                          <span aria-hidden="true" className="text-muted">
                            {isActiveSort ? (sortOrder === 'asc' ? '↑' : '↓') : '↕'}
                          </span>
                        </button>
                      ) : (
                        <span className="fw-semibold">{col.label}</span>
                      )}
                    </th>
                  );
                })}
              </tr>
            </thead>
            <tbody>
              {rows.map((row, rowIndex) => (
                <tr key={rowKey(row, rowIndex)}>
                  {columns.map((col) => (
                    <td
                      key={col.key}
                      style={col.minWidth ? { minWidth: col.minWidth } : undefined}
                      className={col.cellClassName || ''}
                    >
                      {col.render ? col.render(row, rowIndex) : row[col.key] ?? '—'}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

function EmptyStateInline({ title, description, action }) {
  return (
    <div className="surface-card p-4 text-center">
      <h2 className="h6 fw-semibold mb-1">{title}</h2>
      {description && <p className="text-secondary small mb-3">{description}</p>}
      {action}
    </div>
  );
}
