import { useCallback, useEffect, useState } from 'react';
import { useParams } from 'react-router-dom';
import { isCanceledError } from '../../api/client';
import {
  exportPublicSharedDashboard,
  getPublicSharedDashboard,
} from '../../api/sharesApi';
import { ErrorAlert } from '../../components/ErrorAlert';
import { LoadingSpinner } from '../../components/LoadingSpinner';
import { StatusBadge } from '../../components/StatusBadge';
import { WidgetRenderer } from '../../components/widgets/WidgetRenderer';
import { useToast } from '../../context/ToastContext';
import { useLatestRequest } from '../../hooks/useLatestRequest';
import { triggerBlobDownload } from '../../utils/download';
import { formatDateTime } from '../../utils/formatters';

export function PublicSharedDashboardPage() {
  const { token } = useParams();
  const { notifySuccess, notifyError } = useToast();

  const [payload, setPayload] = useState(null);
  const [filterDraft, setFilterDraft] = useState({});
  const [appliedOverrides, setAppliedOverrides] = useState({});
  const [exportFormat, setExportFormat] = useState('pdf');
  const [exporting, setExporting] = useState(false);

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const { begin: beginLoad, cancel: cancelLoad } = useLatestRequest();

  const loadSharedDashboard = useCallback(
    async ({ signal: externalSignal } = {}) => {
      if (!token) {
        cancelLoad();
        setLoading(false);
        return;
      }
      const { signal, isCurrent, cleanup } = beginLoad(externalSignal);
      setLoading(true);
      setError(null);
      try {
        const res = await getPublicSharedDashboard(
          token,
          {
            dashboard_filters:
              Object.keys(appliedOverrides).length > 0 ? appliedOverrides : undefined,
          },
          { signal },
        );
        if (!isCurrent()) return;
        setPayload(res);
        setFilterDraft((prev) => {
          if (Object.keys(prev).length > 0) return prev;
          const init = {};
          (res.default_filters || []).forEach((f) => {
            if (f?.filter_id) init[f.filter_id] = f.default_value ?? '';
          });
          return init;
        });
      } catch (err) {
        if (isCurrent() && !isCanceledError(err)) setError(err);
      } finally {
        cleanup();
        if (isCurrent()) {
          setLoading(false);
        }
      }
    },
    [beginLoad, cancelLoad, token, appliedOverrides],
  );

  useEffect(() => {
    const controller = new AbortController();
    loadSharedDashboard({ signal: controller.signal });
    return () => controller.abort();
  }, [loadSharedDashboard]);

  const handleApplyFilters = (e) => {
    e.preventDefault();
    const out = {};
    (payload?.default_filters || []).forEach((f) => {
      const val = filterDraft[f.filter_id];
      if (val !== '' && val !== null && val !== undefined) {
        out[f.filter_id] = { value: val };
      }
    });
    setAppliedOverrides(out);
  };

  const handlePublicExport = async () => {
    if (!token || !payload?.allow_exports) return;
    setExporting(true);
    try {
      const { blob, filename } = await exportPublicSharedDashboard(token, {
        export_format: exportFormat,
        dashboard_filters: appliedOverrides,
      });
      triggerBlobDownload(blob, filename || `shared-dashboard.${exportFormat}`);
      notifySuccess('Export Ready', `Downloaded ${filename || exportFormat.toUpperCase()}.`);
    } catch (err) {
      notifyError('Public Export Failed', err.message);
    } finally {
      setExporting(false);
    }
  };

  if (loading && !payload) {
    return (
      <main className="container py-5">
        <div className="surface-card p-4">
          <LoadingSpinner label="Verifying read-only shared dashboard capability..." />
        </div>
      </main>
    );
  }

  if (error) {
    return (
      <main className="container py-5">
        <div className="surface-card p-4">
          <h1 className="h4 fw-bold mb-2">Shared Dashboard Unavailable</h1>
          <ErrorAlert title="Share Access Denied" error={error} />
          <p className="small text-secondary mb-0">
            This share link may have been revoked, expired, exhausted, or targets a dashboard whose published snapshot is no longer active.
          </p>
        </div>
      </main>
    );
  }

  if (!payload) return null;

  const isDark = payload.theme_config?.mode === 'dark';
  const gridCols = Number(payload.layout_config?.columns || 12);
  const gapPx = Number(payload.layout_config?.gap_px ?? 16);
  const filters = Array.isArray(payload.default_filters) ? payload.default_filters : [];
  const widgets = Array.isArray(payload.widgets) ? payload.widgets : [];

  return (
    <main
      className={`min-vh-100 py-4 px-3 px-md-5 ${isDark ? 'dashboard-theme-dark' : ''}`}
      style={
        !isDark && payload.theme_config?.tokens?.background_color
          ? { backgroundColor: payload.theme_config.tokens.background_color }
          : undefined
      }
    >
      <div className="container-fluid">
        <header className="surface-card p-3 mb-3 d-flex flex-wrap justify-content-between align-items-start gap-3">
          <div>
            <div className="d-flex flex-wrap align-items-center gap-2 mb-1">
              <h1 className="h4 fw-bold mb-0">{payload.dashboard_name}</h1>
              <StatusBadge status="published" label={`Published Rev #${payload.published_revision_number}`} />
              {payload.share_label && (
                <span className="badge text-bg-light border">{payload.share_label}</span>
              )}
            </div>
            {payload.dashboard_description && (
              <p className="small text-secondary mb-1">{payload.dashboard_description}</p>
            )}
            <div className="small text-muted d-flex flex-wrap gap-3">
              {payload.published_at && <span>Published: {formatDateTime(payload.published_at)}</span>}
              {payload.expires_at && <span>Link Expires: {formatDateTime(payload.expires_at)}</span>}
              <span>Read-Only Capability View</span>
            </div>
          </div>

          {payload.allow_exports && (
            <div className="d-flex align-items-center gap-2">
              <select
                aria-label="Public export format"
                className="form-select form-select-sm w-auto"
                value={exportFormat}
                onChange={(e) => setExportFormat(e.target.value)}
              >
                <option value="pdf">PDF</option>
                <option value="xlsx">XLSX</option>
                <option value="csv">CSV</option>
              </select>
              <button
                type="button"
                className="btn btn-primary btn-sm"
                disabled={exporting}
                onClick={handlePublicExport}
              >
                {exporting ? 'Exporting...' : 'Export Snapshot'}
              </button>
            </div>
          )}
        </header>

        {filters.length > 0 && (
          <form onSubmit={handleApplyFilters} className="surface-card p-3 mb-3">
            <div className="d-flex flex-wrap align-items-end gap-3">
              {filters.map((f) => (
                <div key={f.filter_id} style={{ minWidth: 180 }}>
                  <label htmlFor={`pub-filter-${f.filter_id}`} className="form-label small fw-semibold mb-1">
                    {f.label} ({f.operator})
                  </label>
                  <input
                    id={`pub-filter-${f.filter_id}`}
                    type="text"
                    className="form-control form-control-sm"
                    disabled={f.allow_runtime_override === false}
                    value={filterDraft[f.filter_id] ?? ''}
                    onChange={(e) =>
                      setFilterDraft((prev) => ({ ...prev, [f.filter_id]: e.target.value }))
                    }
                  />
                </div>
              ))}
              <button type="submit" className="btn btn-primary btn-sm">
                Apply Filters
              </button>
            </div>
          </form>
        )}

        <div
          className="dashboard-grid"
          style={{
            gap: `${gapPx}px`,
            gridTemplateColumns: `repeat(${gridCols}, minmax(0, 1fr))`,
          }}
        >
          {widgets.map((w) => {
            const spanW = Math.min(gridCols, Math.max(1, Number(w.width || 6)));
            return (
              <div
                key={w.widget_id}
                className="dashboard-grid-item"
                style={{ gridColumn: `span ${spanW} / span ${spanW}` }}
              >
                <WidgetRenderer
                  widget={{
                    id: w.widget_id,
                    title: w.title,
                    description: w.description,
                    widget_type: w.widget_type,
                    chart_type: w.chart_type,
                    display_options: w.display_options,
                  }}
                  data={w}
                  error={w.error ? { message: w.error } : null}
                />
              </div>
            );
          })}
        </div>
      </div>
    </main>
  );
}
