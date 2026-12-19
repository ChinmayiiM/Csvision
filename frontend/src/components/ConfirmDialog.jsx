import { useId, useRef } from 'react';
import { useModalAccessibility } from '../hooks/useModalAccessibility';

export function ConfirmDialog({
  open,
  title,
  message,
  consequences = [],
  confirmLabel = 'Confirm',
  cancelLabel = 'Cancel',
  confirmVariant = 'danger',
  loading = false,
  onConfirm,
  onCancel,
  children = null,
}) {
  const titleId = useId();
  const dialogRef = useRef(null);
  const confirmBtnRef = useRef(null);

  useModalAccessibility({
    open,
    busy: loading,
    onClose: onCancel,
    dialogRef,
    initialFocusRef: confirmBtnRef,
  });

  if (!open) {
    return null;
  }

  return (
    <div
      className="modal-backdrop-custom"
      role="presentation"
      onClick={(e) => {
        if (e.target === e.currentTarget && !loading) {
          onCancel();
        }
      }}
    >
      <div
        ref={dialogRef}
        tabIndex={-1}
        className="modal-dialog-card"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
      >
        <div className="d-flex justify-content-between align-items-start gap-2 mb-2">
          <h2 id={titleId} className="h5 fw-bold mb-0">
            {title}
          </h2>
          <button
            type="button"
            className="btn-close"
            aria-label="Close dialog"
            disabled={loading}
            onClick={onCancel}
          />
        </div>

        <p className="text-secondary small mb-3">{message}</p>

        {consequences.length > 0 && (
          <ul className="small text-secondary surface-subtle p-3 ps-4 mb-3">
            {consequences.map((item, idx) => (
              <li key={idx}>{item}</li>
            ))}
          </ul>
        )}

        {children}

        <div className="d-flex justify-content-end gap-2 mt-3">
          <button
            type="button"
            className="btn btn-outline-secondary btn-sm"
            disabled={loading}
            onClick={onCancel}
          >
            {cancelLabel}
          </button>
          <button
            ref={confirmBtnRef}
            type="button"
            className={`btn btn-sm ${
              confirmVariant === 'danger'
                ? 'btn-danger'
                : confirmVariant === 'warning'
                  ? 'btn-warning'
                  : 'btn-teal'
            }`}
            disabled={loading}
            onClick={onConfirm}
          >
            {loading ? 'Processing...' : confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}
