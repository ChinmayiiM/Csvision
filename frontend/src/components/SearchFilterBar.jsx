export function SearchFilterBar({
  search = '',
  onSearchChange,
  searchPlaceholder = 'Search...',
  searchLabel = 'Search',
  filters = [],
  onReset = null,
}) {
  return (
    <div className="surface-card p-3 mb-3">
      <div className="row g-2 align-items-end">
        <div className="col-12 col-md-5 col-lg-4">
          <label className="form-label small fw-semibold text-secondary mb-1" htmlFor="search-input-bar">
            {searchLabel}
          </label>
          <input
            id="search-input-bar"
            type="search"
            className="form-control form-control-sm"
            placeholder={searchPlaceholder}
            value={search}
            onChange={(e) => onSearchChange(e.target.value)}
          />
        </div>

        {filters.map((f) => (
          <div key={f.id} className="col-6 col-md-3 col-lg-2">
            <label className="form-label small fw-semibold text-secondary mb-1" htmlFor={f.id}>
              {f.label}
            </label>
            <select
              id={f.id}
              className="form-select form-select-sm"
              value={f.value}
              onChange={(e) => f.onChange(e.target.value)}
            >
              {f.options.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </div>
        ))}

        {onReset && (
          <div className="col-auto ms-auto">
            <button type="button" className="btn btn-outline-secondary btn-sm" onClick={onReset}>
              Reset
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
