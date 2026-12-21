export function AuthLayout({ title, subtitle, children, footer }) {
  return (
    <div
      className="min-vh-100 d-flex align-items-center justify-content-center py-5 px-3"
      style={{ background: 'linear-gradient(135deg, #f8fafc 0%, #e2e8f0 100%)' }}
    >
      <main id="main-content" tabIndex={-1} className="w-100" style={{ maxWidth: 460 }}>
        <div className="text-center mb-4">
          <div className="fw-bold fs-4 text-dark">Csvision</div>
          <div className="small text-secondary">Multi-Project CSV &amp; Workflow Platform</div>
        </div>
        <div className="surface-card p-4 shadow-sm">
          <h1 className="h4 fw-bold mb-1">{title}</h1>
          {subtitle && <p className="small text-secondary mb-3">{subtitle}</p>}
          {children}
        </div>
        {footer && <div className="text-center small text-secondary mt-3">{footer}</div>}
      </main>
    </div>
  );
}
