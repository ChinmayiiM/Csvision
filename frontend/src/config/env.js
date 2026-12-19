/**
 * Frontend environment configuration read from Vite build/runtime variables.
 */
const rawPollInterval = import.meta.env.VITE_NOTIFICATION_POLL_INTERVAL_MS;
const defaultPollInterval = import.meta.env.MODE === 'test' ? 0 : 30000;
const parsedPollInterval =
  rawPollInterval !== undefined && rawPollInterval !== ''
    ? Number(rawPollInterval)
    : defaultPollInterval;

export const env = {
  apiBaseUrl: (import.meta.env.VITE_API_BASE_URL || '').replace(/\/+$/, ''),
  appTitle: import.meta.env.VITE_APP_TITLE || 'Csvision – Multi-Project CSV & Workflow Platform',
  notificationPollIntervalMs:
    Number.isFinite(parsedPollInterval) && parsedPollInterval >= 0
      ? parsedPollInterval
      : defaultPollInterval,
};
