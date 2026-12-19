export function formatBytes(bytes) {
  if (bytes == null || Number.isNaN(Number(bytes))) {
    return '—';
  }
  const num = Number(bytes);
  if (num < 1024) {
    return `${num} B`;
  }
  if (num < 1024 * 1024) {
    return `${(num / 1024).toFixed(1)} KB`;
  }
  if (num < 1024 * 1024 * 1024) {
    return `${(num / (1024 * 1024)).toFixed(2)} MB`;
  }
  return `${(num / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

export function formatNumber(value, decimals = null) {
  if (value == null || Number.isNaN(Number(value))) {
    return '—';
  }
  const num = Number(value);
  if (decimals != null) {
    return num.toLocaleString(undefined, {
      minimumFractionDigits: decimals,
      maximumFractionDigits: decimals,
    });
  }
  return num.toLocaleString();
}

export function formatDateTime(isoString) {
  if (!isoString) {
    return '—';
  }
  const d = new Date(isoString);
  if (Number.isNaN(d.getTime())) {
    return String(isoString);
  }
  return d.toLocaleString(undefined, {
    year: 'numeric',
    month: 'short',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  });
}

export function shortDigest(sha256, len = 12) {
  if (!sha256) {
    return '—';
  }
  return `${sha256.slice(0, len)}...`;
}
