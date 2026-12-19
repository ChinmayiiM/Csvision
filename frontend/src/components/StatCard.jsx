export function StatCard({ label, value, subtitle = null, badge = null }) {
  return (
    <div className="surface-card p-3 h-100">
      <div className="d-flex flex-wrap justify-content-between align-items-center gap-1 mb-1">
        <span className="text-muted small fw-semibold text-uppercase">{label}</span>
        {badge}
      </div>
      <div className="fw-bold fs-5 text-dark">{value}</div>
      {subtitle && <div className="small text-secondary mt-1">{subtitle}</div>}
    </div>
  );
}
