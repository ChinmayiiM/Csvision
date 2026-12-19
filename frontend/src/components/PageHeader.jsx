export function PageHeader({ title, subtitle, badges = null, actions = null, hero = false }) {
  if (hero) {
    return (
      <div className="role-hero-header d-flex flex-wrap justify-content-between align-items-start gap-3">
        <div className="min-w-0">
          <div className="d-flex flex-wrap align-items-center gap-2 mb-1">
            <h1 className="h3 fw-bold mb-0">{title}</h1>
            {badges}
          </div>
          {subtitle && <p className="role-hero-subtitle mb-0 small">{subtitle}</p>}
        </div>
        {actions && <div className="d-flex flex-wrap align-items-center gap-2">{actions}</div>}
      </div>
    );
  }

  return (
    <div className="d-flex flex-wrap justify-content-between align-items-start gap-3 mb-4">
      <div className="min-w-0">
        <div className="d-flex flex-wrap align-items-center gap-2 mb-1">
          <h1 className="h3 fw-bold mb-0">{title}</h1>
          {badges}
        </div>
        {subtitle && <p className="text-secondary mb-0">{subtitle}</p>}
      </div>
      {actions && <div className="d-flex flex-wrap align-items-center gap-2">{actions}</div>}
    </div>
  );
}
