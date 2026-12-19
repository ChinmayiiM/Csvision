import { useEffect, useRef } from 'react';

const FOCUSABLE_SELECTOR = [
  'a[href]',
  'button:not([disabled])',
  'input:not([disabled]):not([type="hidden"])',
  'select:not([disabled])',
  'textarea:not([disabled])',
  '[tabindex]:not([tabindex="-1"])',
].join(', ');

function getFocusableElements(container) {
  if (!container) {
    return [];
  }
  return Array.from(container.querySelectorAll(FOCUSABLE_SELECTOR)).filter(
    (el) => el.getAttribute('aria-hidden') !== 'true' && el.tabIndex !== -1,
  );
}

/**
 * Manages dialog keyboard focus trapping, Escape dismissal, and trigger focus restoration.
 */
export function useModalAccessibility({
  open,
  busy = false,
  onClose,
  dialogRef,
  initialFocusRef = null,
}) {
  const onCloseRef = useRef(onClose);
  const busyRef = useRef(busy);
  onCloseRef.current = onClose;
  busyRef.current = busy;

  useEffect(() => {
    if (!open) {
      return undefined;
    }

    const previousFocus =
      typeof document !== 'undefined' ? document.activeElement : null;
    const dialogEl = dialogRef?.current;

    if (dialogEl) {
      const explicitTarget = initialFocusRef?.current;
      const focusables = getFocusableElements(dialogEl);
      if (explicitTarget && !explicitTarget.disabled) {
        explicitTarget.focus();
      } else if (focusables.length > 0) {
        focusables[0].focus();
      } else {
        dialogEl.focus();
      }
    }

    const handleKeyDown = (event) => {
      if (event.key === 'Escape') {
        if (!busyRef.current && onCloseRef.current) {
          event.preventDefault();
          onCloseRef.current();
        }
        return;
      }

      if (event.key !== 'Tab' || !dialogEl) {
        return;
      }

      const focusables = getFocusableElements(dialogEl);
      if (focusables.length === 0) {
        event.preventDefault();
        dialogEl.focus();
        return;
      }

      const first = focusables[0];
      const last = focusables[focusables.length - 1];
      const active = document.activeElement;

      if (event.shiftKey) {
        if (active === first || active === dialogEl || !dialogEl.contains(active)) {
          event.preventDefault();
          last.focus();
        }
      } else if (active === last || !dialogEl.contains(active)) {
        event.preventDefault();
        first.focus();
      }
    };

    window.addEventListener('keydown', handleKeyDown);
    return () => {
      window.removeEventListener('keydown', handleKeyDown);
      if (
        previousFocus &&
        typeof previousFocus.focus === 'function' &&
        previousFocus.isConnected !== false
      ) {
        previousFocus.focus();
      }
    };
  }, [open, dialogRef, initialFocusRef]);
}
