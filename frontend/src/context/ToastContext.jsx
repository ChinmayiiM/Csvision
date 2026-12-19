import { createContext, useCallback, useContext, useMemo, useRef, useState } from 'react';

const ToastContext = createContext(null);

export function ToastProvider({ children }) {
  const [toasts, setToasts] = useState([]);
  const timersRef = useRef(new Map());

  const dismiss = useCallback((id) => {
    const timer = timersRef.current.get(id);
    if (timer) {
      clearTimeout(timer);
      timersRef.current.delete(id);
    }
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  const pushToast = useCallback(
    ({ title, message, variant = 'info', duration = 5000 }) => {
      const id = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      setToasts((prev) => [...prev.slice(-4), { id, title, message, variant }]);
      if (duration > 0) {
        const timer = setTimeout(() => dismiss(id), duration);
        timersRef.current.set(id, timer);
      }
      return id;
    },
    [dismiss],
  );

  const value = useMemo(
    () => ({
      toasts,
      dismiss,
      pushToast,
      notifySuccess: (title, message) => pushToast({ title, message, variant: 'ok' }),
      notifyError: (title, message) => pushToast({ title, message, variant: 'error', duration: 7000 }),
      notifyWarning: (title, message) => pushToast({ title, message, variant: 'warn', duration: 6000 }),
      notifyInfo: (title, message) => pushToast({ title, message, variant: 'info' }),
    }),
    [toasts, dismiss, pushToast],
  );

  return <ToastContext.Provider value={value}>{children}</ToastContext.Provider>;
}

// eslint-disable-next-line react-refresh/only-export-components
export function useToast() {
  const ctx = useContext(ToastContext);
  if (!ctx) {
    return {
      toasts: [],
      dismiss: () => {},
      pushToast: () => {},
      notifySuccess: () => {},
      notifyError: () => {},
      notifyWarning: () => {},
      notifyInfo: () => {},
    };
  }
  return ctx;
}
