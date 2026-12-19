import { Link } from 'react-router-dom';

export function Breadcrumbs({ items = [] }) {
  if (!items.length) {
    return null;
  }

  return (
    <nav aria-label="Breadcrumb" className="mb-2">
      <ol className="breadcrumb mb-0 small">
        {items.map((item, idx) => {
          const isLast = idx === items.length - 1;
          return (
            <li
              key={`${item.label}-${idx}`}
              className={`breadcrumb-item ${isLast ? 'active text-dark fw-medium' : ''}`}
              aria-current={isLast ? 'page' : undefined}
            >
              {isLast || !item.to ? (
                item.label
              ) : (
                <Link to={item.to} className="text-decoration-none text-secondary">
                  {item.label}
                </Link>
              )}
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
