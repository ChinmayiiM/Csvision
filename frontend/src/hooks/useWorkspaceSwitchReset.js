import { useEffect, useRef, useState } from 'react';

/**
 * Coordinates workspace-scoped filter/query resets only on genuine workspace transitions (wsA -> wsB),
 * preserving initial deep-link params during first mount hydration and skipping intermediate stale fetches.
 */
export function useWorkspaceSwitchReset(activeWorkspaceId, onReset) {
  const [trackedWorkspaceId, setTrackedWorkspaceId] = useState(activeWorkspaceId || '');
  const onResetRef = useRef(onReset);
  onResetRef.current = onReset;

  const isTransitioning = Boolean(
    trackedWorkspaceId && activeWorkspaceId && trackedWorkspaceId !== activeWorkspaceId,
  );

  useEffect(() => {
    if (!activeWorkspaceId) {
      return;
    }
    if (!trackedWorkspaceId) {
      setTrackedWorkspaceId(activeWorkspaceId);
      return;
    }
    if (trackedWorkspaceId !== activeWorkspaceId) {
      onResetRef.current?.();
      setTrackedWorkspaceId(activeWorkspaceId);
    }
  }, [activeWorkspaceId, trackedWorkspaceId]);

  return isTransitioning;
}
