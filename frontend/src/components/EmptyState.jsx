export function EmptyState({ title, description, action = null }) {
  return (
    <div className="surface-card p-4 text-center">
      <h2 className="h5 fw-semibold mb-1">{title}</h2>
      {description && <p className="text-secondary small mb-3 mx-auto" style={{ maxWidth: 460 }}>{description}</p>}
      {action}
    </div>
  );
}
