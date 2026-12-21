import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { isCanceledError } from '../../api/client';
import {
  executeDashboardInteraction,
  getDashboard,
  getWidgetData,
} from '../../api/dashboardsApi';
import { Breadcrumbs } from '../../components/Breadcrumbs';
import { ErrorAlert } from '../../components/ErrorAlert';
import { LoadingSpinner } from '../../components/LoadingSpinner';
import { PageHeader } from '../../components/PageHeader';
import { StatusBadge } from '../../components/StatusBadge';
import { WidgetRenderer } from '../../components/widgets/WidgetRenderer';
import { useToast } from '../../context/ToastContext';
import { useWorkspaceContext } from '../../context/WorkspaceContext';
import { useLatestRequest } from '../../hooks/useLatestRequest';

function buildInitialFilterOverrides(defaultFilters = []) {
  const out = {};
  defaultFilters.forEach((f) => {
    if (f?.filter_id) {
      if (f.default_values !== undefined && f.default_values !== null) {
        out[f.filter_id] = { values: f.default_values };
      } else if (f.default_value !== undefined && f.default_value !== null) {
        out[f.filter_id] = f.default_value;
      } else {
        out[f.filter_id] = '';
      }
    }
  });
  return out;
}

function buildEffectiveDashboardFiltersPayload(defaultFilters = [], draftValues = {}) {
  const payload = {};
  defaultFilters.forEach((f) => {
    const raw = draftValues[f.filter_id];
    if (raw === '' || raw === null || raw === undefined) {
      return;
    }
    if (typeof raw === 'object' && !Array.isArray(raw)) {
      payload[f.filter_id] = raw;
    } else if (f.operator === 'in') {
      const list = String(raw)
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean);
      if (list.length > 0) {
        payload[f.filter_id] = { values: list };
      }
    } else {
      payload[f.filter_id] = { value: raw };
    }
  });
  return payload;
}

export function DashboardViewerPage() {
  const { dashboardId } = useParams();
  const { canEdit, isViewer } = useWorkspaceContext();
  const { notifyInfo, notifyError } = useToast();

  const [snapshotMode, setSnapshotMode] = useState('auto');
  const [dashboard, setDashboard] = useState(null);
  const [filterDraft, setFilterDraft] = useState({});
  const [appliedFilterOverrides, setAppliedFilterOverrides] = useState({});
  const [activeInteraction, setActiveInteraction] = useState(null);

  const [widgetStates, setWidgetStates] = useState({});
  const [loadingDashboard, setLoadingDashboard] = useState(true);
  const [dashboardError, setDashboardError] = useState(null);
  const { begin: beginDashboardLoad, cancel: cancelDashboardLoad } = useLatestRequest();
  const widgetSeqRef = useRef(new Map());

  const loadDashboard = useCallback(
    async ({ signal: externalSignal } = {}) => {
      if (!dashboardId) {
        cancelDashboardLoad();
        setLoadingDashboard(false);
        return;
      }
      const { signal, isCurrent, cleanup } = beginDashboardLoad(externalSignal);
      setLoadingDashboard(true);
      setDashboardError(null);
      try {
        const res = await getDashboard(dashboardId, { snapshot: snapshotMode }, { signal });
        if (!isCurrent()) {
          return;
        }
        setDashboard(res);
        const init = buildInitialFilterOverrides(res.default_filters || []);
        setFilterDraft(init);
        setAppliedFilterOverrides(
          buildEffectiveDashboardFiltersPayload(res.default_filters || [], init),
        );
        setActiveInteraction(null);
      } catch (err) {
        if (isCurrent() && !isCanceledError(err)) {
          setDashboardError(err);
        }
      } finally {
        cleanup();
        if (isCurrent()) {
          setLoadingDashboard(false);
        }
      }
    },
    [beginDashboardLoad, cancelDashboardLoad, dashboardId, snapshotMode],
  );

  useEffect(() => {
    const controller = new AbortController();
    loadDashboard({ signal: controller.signal });
    return () => controller.abort();
  }, [loadDashboard]);

  const fetchSingleWidget = useCallback(
    async (widget, overrides, { signal } = {}) => {
      const nextSeq = (widgetSeqRef.current.get(widget.id) || 0) + 1;
      widgetSeqRef.current.set(widget.id, nextSeq);
      const isWidgetCurrent = () =>
        !signal?.aborted && widgetSeqRef.current.get(widget.id) === nextSeq;

      setWidgetStates((prev) => ({
        ...prev,
        [widget.id]: { ...prev[widget.id], loading: true, error: null },
      }));
      try {
        const data = await getWidgetData(
          dashboardId,
          widget.id,
          {
            snapshot: snapshotMode,
            dashboard_filters:
              Object.keys(overrides || {}).length > 0 ? overrides : undefined,
          },
          { signal },
        );
        if (!isWidgetCurrent()) {
          return;
        }
        setWidgetStates((prev) => ({
          ...prev,
          [widget.id]: { loading: false, error: null, data },
        }));
      } catch (err) {
        if (isWidgetCurrent() && !isCanceledError(err)) {
          setWidgetStates((prev) => ({
            ...prev,
            [widget.id]: { ...prev[widget.id], loading: false, error: err },
          }));
        }
      }
    },
    [dashboardId, snapshotMode],
  );

  const visibleWidgets = useMemo(() => {
    const raw = Array.isArray(dashboard?.widgets) ? dashboard.widgets : [];
    return [...raw]
      .filter((w) => w.is_visible !== false)
      .sort((a, b) => (a.display_order ?? 0) - (b.display_order ?? 0));
  }, [dashboard]);

  useEffect(() => {
    if (!dashboard || visibleWidgets.length === 0) {
      return undefined;
    }
    const controller = new AbortController();
    const seqMap = widgetSeqRef.current;
    visibleWidgets.forEach((w) => {
      fetchSingleWidget(w, appliedFilterOverrides, { signal: controller.signal });
    });
    return () => {
      controller.abort();
      visibleWidgets.forEach((w) => {
        seqMap.set(w.id, (seqMap.get(w.id) || 0) + 1);
      });
    };
  }, [dashboard, visibleWidgets, appliedFilterOverrides, fetchSingleWidget]);

  const interactionsBySource = useMemo(() => {
    const list = Array.isArray(dashboard?.interactions) ? dashboard.interactions : [];
    const map = new Map();
    list.forEach((ix) => {
      if (ix?.enabled !== false && ix?.source_widget_id && !map.has(ix.source_widget_id)) {
        map.set(ix.source_widget_id, ix);
      }
    });
    return map;
  }, [dashboard]);

  const handleWidgetInteract = async (widget, selectedValue) => {
    const ix = interactionsBySource.get(widget.id);
    if (!ix || selectedValue === undefined || selectedValue === null) {
      return;
    }
    try {
      const res = await executeDashboardInteraction(dashboardId, {
        interaction_id: ix.interaction_id,
        source_widget_id: widget.id,
        selected_value: selectedValue,
        depth: 1,
        snapshot: snapshotMode,
      });
      if (res.reset_filters) {
        setActiveInteraction(null);
        visibleWidgets.forEach((w) => fetchSingleWidget(w, appliedFilterOverrides));
        return;
      }
      setActiveInteraction({
        label: ix.label,
        sourceTitle: widget.title,
        value: selectedValue,
      });
      const updatedMap = {};
      (res.target_results || []).forEach((targetRes) => {
        if (targetRes.widget_id) {
          updatedMap[targetRes.widget_id] = {
            loading: false,
            error: null,
            data: targetRes,
          };
        }
      });
      setWidgetStates((prev) => ({ ...prev, ...updatedMap }));
      notifyInfo('Interaction Applied', `${ix.label}: filtered by "${selectedValue}".`);
    } catch (err) {
      notifyError('Interaction Failed', err.message);
    }
  };

  const handleResetInteraction = () => {
    setActiveInteraction(null);
    visibleWidgets.forEach((w) => fetchSingleWidget(w, appliedFilterOverrides));
  };

  const handleApplyFilters = (e) => {
    e.preventDefault();
    setActiveInteraction(null);
    setAppliedFilterOverrides(
      buildEffectiveDashboardFiltersPayload(dashboard?.default_filters || [], filterDraft),
    );
  };

  const theme = dashboard?.theme_config || {};
  const isDarkTheme = theme.mode === 'dark';
  const gridCols = Number(dashboard?.layout_config?.columns || 12);
  const gapPx = Number(dashboard?.layout_config?.gap_px ?? 16);
  const defaultFilters = Array.isArray(dashboard?.default_filters) ? dashboard.default_filters : [];

  if (loadingDashboard && !dashboard) {
    return (
      <div className="surface-card p-4">
        <LoadingSpinner label="Loading dashboard snapshot and widgets..." />
      </div>
    );
  }

  return (
    <div
      className={`d-flex flex-column gap-3 ${isDarkTheme ? 'dashboard-theme-dark p-3 rounded' : ''}`}
      style={
        !isDarkTheme && theme.tokens?.background_color
          ? { backgroundColor: theme.tokens.background_color, padding: '0.75rem', borderRadius: '0.75rem' }
          : undefined
      }
    >
      {dashboard && (
        <Breadcrumbs
          items={[
            { label: 'Projects', to: '/projects' },
            { label: 'Dashboards', to: `/projects/${dashboard.project_id}/dashboards` },
            { label: dashboard.name, to: `/dashboards/${dashboard.id}` },
            { label: 'Live Viewer' },
          ]}
        />
      )}

      <PageHeader
        title={dashboard?.name || 'Dashboard Viewer'}
        subtitle={dashboard?.description || 'Interactive analytical dashboard backed by verified DuckDB queries.'}
        badges={
          dashboard && (
            <>
              <StatusBadge status={dashboard.status} />
              <span className="badge text-bg-light border">
                Snapshot: {dashboard.serving_snapshot}
              </span>
              {isViewer && <span className="readonly-badge">Read-Only</span>}
            </>
          )
        }
        actions={
          dashboard && canEdit && (
            <div className="d-flex flex-wrap align-items-center gap-2">
              <select
                aria-label="Snapshot mode"
                className="form-select form-select-sm w-auto"
                value={snapshotMode}
                onChange={(e) => setSnapshotMode(e.target.value)}
              >
                <option value="auto">Snapshot: Auto</option>
                <option value="published">Published Snapshot</option>
                <option value="draft">Draft Snapshot</option>
              </select>
              {dashboard.status !== 'ARCHIVED' && (
                <Link to={`/dashboards/${dashboard.id}/builder`} className="btn btn-outline-primary btn-sm">
                  Customize in Builder
                </Link>
              )}
              <Link to={`/dashboards/${dashboard.id}/sharing`} className="btn btn-outline-secondary btn-sm">
                Share
              </Link>
            </div>
          )
        }
      />

      <ErrorAlert error={dashboardError} onRetry={() => loadDashboard()} />

      {dashboard && defaultFilters.length > 0 && theme.display_preferences?.show_filter_bar !== false && (
        <form onSubmit={handleApplyFilters} className="surface-card p-3">
          <div className="d-flex flex-wrap align-items-end gap-3">
            {defaultFilters.map((f) => {
              const rawVal = filterDraft[f.filter_id];
              const displayVal =
                rawVal && typeof rawVal === 'object' && Array.isArray(rawVal.values)
                  ? rawVal.values.join(', ')
                  : rawVal ?? '';
              return (
                <div key={f.filter_id} style={{ minWidth: 180 }}>
                  <label
                    htmlFor={`dash-filter-${f.filter_id}`}
                    className="form-label small fw-semibold mb-1"
                  >
                    {f.label} ({f.operator})
                  </label>
                  <input
                    id={`dash-filter-${f.filter_id}`}
                    type="text"
                    className="form-control form-control-sm"
                    disabled={f.allow_runtime_override === false}
                    value={displayVal}
                    onChange={(e) =>
                      setFilterDraft((prev) => ({
                        ...prev,
                        [f.filter_id]: e.target.value,
                      }))
                    }
                  />
                </div>
              );
            })}
            <button type="submit" className="btn btn-primary btn-sm">
              Apply Dashboard Filters
            </button>
          </div>
        </form>
      )}

      {activeInteraction && (
        <div
          className="alert alert-info py-2 px-3 d-flex flex-wrap justify-content-between align-items-center gap-2 mb-0"
          role="status"
        >
          <span className="small">
            Active Cross-Filter: <strong>{activeInteraction.label}</strong> (from{' '}
            {activeInteraction.sourceTitle}: <code>{String(activeInteraction.value)}</code>)
          </span>
          <button
            type="button"
            className="btn btn-outline-primary btn-sm"
            onClick={handleResetInteraction}
          >
            Reset Interactions
          </button>
        </div>
      )}

      {visibleWidgets.length === 0 ? (
        <div className="surface-card p-4 text-center text-secondary">
          No visible widgets are configured in this dashboard snapshot.
        </div>
      ) : (
        <div
          className="dashboard-grid"
          style={{
            gap: `${gapPx}px`,
            gridTemplateColumns: `repeat(${gridCols}, minmax(0, 1fr))`,
          }}
        >
          {visibleWidgets.map((w) => {
            const state = widgetStates[w.id] || { loading: true, error: null, data: null };
            const spanW = Math.min(gridCols, Math.max(1, Number(w.width || 6)));
            return (
              <div
                key={w.id}
                className="dashboard-grid-item"
                style={{ gridColumn: `span ${spanW} / span ${spanW}` }}
              >
                <WidgetRenderer
                  widget={w}
                  data={state.data}
                  loading={state.loading}
                  error={state.error}
                  hasInteraction={interactionsBySource.has(w.id)}
                  onInteract={handleWidgetInteract}
                  onRetry={() => fetchSingleWidget(w, appliedFilterOverrides)}
                />
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
