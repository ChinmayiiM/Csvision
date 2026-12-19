/**
 * Trigger a browser file download from an API-returned Blob cleanly.
 */
export function triggerBlobDownload(blob, filename = 'download') {
  if (!blob) {
    return;
  }
  const url = window.URL.createObjectURL(blob);
  try {
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = filename || 'download';
    anchor.rel = 'noopener';
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
  } finally {
    window.setTimeout(() => {
      window.URL.revokeObjectURL(url);
    }, 1000);
  }
}
