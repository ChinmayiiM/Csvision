import { useCallback, useEffect, useRef } from 'react';

/**
 * Coordinates abortable async requests for a single logical fetch stream:
 * - Aborts any superseded in-flight request on re-run, retry, or unmount.
 * - Links an optional external AbortSignal (e.g. from useEffect cleanup).
 * - Exposes `isCurrent()` so stale/aborted requests cannot overwrite state or clear loading.
 */
export function useLatestRequest() {
  const seqRef = useRef(0);
  const controllerRef = useRef(null);

  const cancel = useCallback(() => {
    seqRef.current += 1;
    if (controllerRef.current) {
      controllerRef.current.abort();
      controllerRef.current = null;
    }
  }, []);

  const begin = useCallback((externalSignal) => {
    if (controllerRef.current) {
      controllerRef.current.abort();
    }
    const controller = new AbortController();
    controllerRef.current = controller;
    const seq = ++seqRef.current;

    let removeExternalListener = null;
    if (externalSignal) {
      if (externalSignal.aborted) {
        controller.abort();
      } else {
        const handleExternalAbort = () => controller.abort();
        externalSignal.addEventListener('abort', handleExternalAbort, { once: true });
        removeExternalListener = () =>
          externalSignal.removeEventListener('abort', handleExternalAbort);
      }
    }

    const isCurrent = () => seqRef.current === seq && !controller.signal.aborted;

    const cleanup = () => {
      if (removeExternalListener) {
        removeExternalListener();
        removeExternalListener = null;
      }
      if (controllerRef.current === controller) {
        controllerRef.current = null;
      }
    };

    return { signal: controller.signal, isCurrent, cleanup };
  }, []);

  useEffect(() => () => cancel(), [cancel]);

  return { begin, cancel };
}
