import { useCallback, useEffect, useMemo, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { isCanceledError } from '../../api/client';
import {
  addDashboardWidget,
  applyDashboardThemePreset,
  deleteDashboardWidget,
  getBuilderDatasets,
  getDashboard,
  getVersionDashboardFields,
  getWidgetData,
  listThemePresets,
  patchDashboardConfiguration,
  previewDashboardConfiguration,
  publishDashboard,
  reorderDashboardWidgets,
  updateDashboardInteractions,
  updateDashboardLayout,
  updateDashboardWidget,
  validateDashboardConfiguration,
  validateDashboardFilters,
  validateDashboardLayout,
} from '../../api/dashboardsApi';
import { Breadcrumbs } from '../../components/Breadcrumbs';
import { ConfirmDialog } from '../../components/ConfirmDialog';
import { ErrorAlert } from '../../components/ErrorAlert';
import { LoadingSpinner } from '../../components/LoadingSpinner';
import { PageHeader } from '../../components/PageHeader';
import { StatusBadge } from '../../components/StatusBadge';
import { WidgetConfigForm } from '../../components/widgets/WidgetConfigForm';
import {
  ALL_WIDGET_KEYS,
  buildDefaultWidgetConfig,
  resolveWidgetKey,
} from '../../utils/widgetDefaults';
import { WidgetRenderer } from '../../components/widgets/WidgetRenderer';
import { useToast } from '../../context/ToastContext';
import { useLatestRequest } from '../../hooks/useLatestRequest';

const BUILDER_TABS = [
  { key: 'widgets', label: 'Widgets (12 Types)' },
  { key: 'layout', label: 'Responsive Layout' },
  { key: 'theme', label: 'Theme & Presets' },
  { key: 'filters', label: 'Shared Filters' },
  { key: 'interactions', label: 'Interactions' },
];

export function DashboardBuilderPage() {
  const { dashboardId } = useParams();
  const { notifySuccess, notifyError, notifyWarning, notifyInfo } = useToast();

  const [dashboard, setDashboard] = useState(null);
  const [loadedVersion, setLoadedVersion] = useState(1);

  // Editable draft states (preserved intact on 409 conflicts!)
  const [metaName, setMetaName] = useState('');
  const [metaDesc, setMetaDesc] = useState('');
  const [layoutConfig, setLayoutConfig] = useState({ columns: 12, row_height: 80, gap_px: 16 });
  const [themeConfig, setThemeConfig] = useState({ preset: 'professional', mode: 'light', tokens: {} });
  const [defaultFilters, setDefaultFilters] = useState([]);
  const [interactions, setInteractions] = useState([]);
  const [hasUnsavedChanges, setHasUnsavedChanges] = useState(false);

  // Optimistic lock conflict banner state
  const [conflictError, setConflictError] = useState(null);

  // Discovery metadata & fields cache
  const [builderDatasets, setBuilderDatasets] = useState([]);
  const [themePresets, setThemePresets] = useState([]);
  const [fieldCapsCache, setFieldCapsCache] = useState({});
  const [loadingFieldsKey, setLoadingFieldsKey] = useState('');

  // Widget editor drawer/panel
  const [activeTab, setActiveTab] = useState('widgets');
  const [editingWidgetId, setEditingWidgetId] = useState(null); // null -> closed, 'NEW' -> creating
  const [widgetDraft, setWidgetDraft] = useState(null);
  const [widgetPreviews, setWidgetPreviews] = useState({});
  const [deleteTarget, setDeleteTarget] = useState(null);

  // Validation & Preview diagnostic reports
  const [validationResult, setValidationResult] = useState(null);
  const [loading, setLoading] = useState(true);
  const [busyAction, setBusyAction] = useState('');
  const [error, setError] = useState(null);
  const { begin: beginLoad, cancel: cancelLoad } = useLatestRequest();

  const hydrateFromServer = useCallback((dash) => {
    setDashboard(dash);
    setLoadedVersion(dash.version_number);
    setMetaName(dash.name || '');
    setMetaDesc(dash.description || '');
    setLayoutConfig(dash.layout_config || { columns: 12, row_height: 80, gap_px: 16 });
    setThemeConfig(dash.theme_config || { preset: 'professional', mode: 'light', tokens: {} });
    setDefaultFilters(Array.isArray(dash.default_filters) ? dash.default_filters : []);
    setInteractions(Array.isArray(dash.interactions) ? dash.interactions : []);
    setHasUnsavedChanges(false);
    setConflictError(null);
  }, []);

  const loadAll = useCallback(
    async ({ signal: externalSignal } = {}) => {
      if (!dashboardId) {
        cancelLoad();
        setLoading(false);
        return;
      }
      const { signal, isCurrent, cleanup } = beginLoad(externalSignal);
      setLoading(true);
      setError(null);
      try {
        const dash = await getDashboard(dashboardId, { snapshot: 'draft' }, { signal });
        if (!isCurrent()) return;
        hydrateFromServer(dash);
        const [dsRes, presetsRes] = await Promise.all([
          getBuilderDatasets(dash.project_id, { limit: 100 }, { signal }),
          listThemePresets({ signal }),
        ]);
        if (!isCurrent()) return;
        setBuilderDatasets(dsRes.items || []);
        setThemePresets(Array.isArray(presetsRes) ? presetsRes : []);
      } catch (err) {
        if (isCurrent() && !isCanceledError(err)) setError(err);
      } finally {
        cleanup();
        if (isCurrent()) {
          setLoading(false);
        }
      }
    },
    [beginLoad, cancelLoad, dashboardId, hydrateFromServer],
  );

  useEffect(() => {
    const controller = new AbortController();
    loadAll({ signal: controller.signal });
    return () => controller.abort();
  }, [loadAll]);

  const ensureFieldCapabilities = useCallback(
    async (datasetId, versionId, cleaningRunId = null) => {
      if (!datasetId || !versionId) return null;
      const cacheKey = `${datasetId}:${versionId}:${cleaningRunId || 'base'}`;
      if (fieldCapsCache[cacheKey]) {
        return fieldCapsCache[cacheKey];
      }
      setLoadingFieldsKey(cacheKey);
      try {
        const res = await getVersionDashboardFields(datasetId, versionId, {
          cleaning_run_id: cleaningRunId || undefined,
        });
        setFieldCapsCache((prev) => ({ ...prev, [cacheKey]: res }));
        return res;
      } catch {
        return null;
      } finally {
        setLoadingFieldsKey('');
      }
    },
    [fieldCapsCache],
  );

  const handleMutationError = (err, fallbackTitle) => {
    if (err?.status === 409) {
      setConflictError(err);
      notifyWarning(
        'Concurrent Modification Conflict (409)',
        'Your unsaved local edits were preserved. Review or reload the latest dashboard version.',
      );
      return;
    }
    setError(err);
    notifyError(fallbackTitle, err.message);
  };

  const widgets = useMemo(() => {
    const list = Array.isArray(dashboard?.widgets) ? dashboard.widgets : [];
    return [...list].sort((a, b) => (a.display_order ?? 0) - (b.display_order ?? 0));
  }, [dashboard]);

  // Open existing widget for editing
  const startEditWidget = async (w) => {
    const dsId = w.dataset_id || w.data_source_config?.dataset_id || null;
    const verId = w.dataset_version_id || w.data_source_config?.dataset_version_id || null;
    const cleanId = w.cleaning_run_id || w.data_source_config?.cleaning_run_id || null;
    setEditingWidgetId(w.id);
    setWidgetDraft({
      title: w.title,
      description: w.description || '',
      widget_type: w.widget_type,
      chart_type: w.chart_type || null,
      position_x: w.position_x,
      position_y: w.position_y,
      width: w.width,
      height: w.height,
      display_order: w.display_order,
      is_visible: w.is_visible !== false,
      data_source: {
        dataset_id: dsId,
        dataset_version_id: verId,
        cleaning_run_id: cleanId,
      },
      configuration: structuredClone(w.configuration || {}),
      display_options: structuredClone(w.display_options || { schema_version: 2 }),
    });
    if (dsId && verId) {
      await ensureFieldCapabilities(dsId, verId, cleanId);
    }
  };

  // Start adding new widget of any of the 12 types
  const startNewWidget = async (typeSpec) => {
    const firstDs = builderDatasets[0] || null;
    const dsId = firstDs?.dataset_id || null;
    const verId = firstDs?.latest_version_id || firstDs?.versions?.[0]?.id || null;
    const caps = dsId && verId ? await ensureFieldCapabilities(dsId, verId, null) : null;
    const isText = typeSpec.key === 'text';

    setEditingWidgetId('NEW');
    setWidgetDraft({
      title: typeSpec.label,
      description: '',
      widget_type: typeSpec.widget_type,
      chart_type: typeSpec.chart_type,
      position_x: 0,
      position_y: widgets.length * 4,
      width: typeSpec.key === 'kpi' ? 4 : 6,
      height: typeSpec.key === 'kpi' ? 2 : 4,
      display_order: widgets.length,
      is_visible: true,
      data_source: isText && !dsId ? { dataset_id: null, dataset_version_id: null } : { dataset_id: dsId, dataset_version_id: verId, cleaning_run_id: null },
      configuration: buildDefaultWidgetConfig(typeSpec.key, caps),
      display_options: { schema_version: 2, null_display: 'dash' },
    });
  };

  // Watch source change inside widget editor to reload field capabilities
  useEffect(() => {
    const dsId = widgetDraft?.data_source?.dataset_id;
    const verId = widgetDraft?.data_source?.dataset_version_id;
    const cleanId = widgetDraft?.data_source?.cleaning_run_id || null;
    if (editingWidgetId && dsId && verId) {
      ensureFieldCapabilities(dsId, verId, cleanId);
    }
  }, [editingWidgetId, widgetDraft?.data_source?.dataset_id, widgetDraft?.data_source?.dataset_version_id, widgetDraft?.data_source?.cleaning_run_id, ensureFieldCapabilities]);

  const currentFieldCaps = useMemo(() => {
    const dsId = widgetDraft?.data_source?.dataset_id;
    const verId = widgetDraft?.data_source?.dataset_version_id;
    const cleanId = widgetDraft?.data_source?.cleaning_run_id || 'base';
    return dsId && verId ? fieldCapsCache[`${dsId}:${verId}:${cleanId}`] || null : null;
  }, [widgetDraft?.data_source, fieldCapsCache]);

  const handleSaveWidget = async (e) => {
    e.preventDefault();
    if (!widgetDraft || !dashboard) return;
    setBusyAction('saveWidget');
    setError(null);
    try {
      const ds = widgetDraft.data_source;
      const cleanDataSource =
        ds?.dataset_id && ds?.dataset_version_id
          ? {
              dataset_id: ds.dataset_id,
              dataset_version_id: ds.dataset_version_id,
              cleaning_run_id: ds.cleaning_run_id || null,
            }
          : {};

      if (editingWidgetId === 'NEW') {
        await addDashboardWidget(dashboard.id, {
          ...widgetDraft,
          data_source: cleanDataSource,
          expected_version: loadedVersion,
        });
        notifySuccess('Widget Added', `Added '${widgetDraft.title}'.`);
      } else {
        await updateDashboardWidget(dashboard.id, editingWidgetId, {
          ...widgetDraft,
          data_source: cleanDataSource,
          expected_version: loadedVersion,
        });
        notifySuccess('Widget Updated', `Saved changes to '${widgetDraft.title}'.`);
      }
      setEditingWidgetId(null);
      setWidgetDraft(null);
      const refreshed = await getDashboard(dashboard.id, { snapshot: 'draft' });
      hydrateFromServer(refreshed);
    } catch (err) {
      handleMutationError(err, 'Save Widget Failed');
    } finally {
      setBusyAction('');
    }
  };

  const handleDeleteWidget = async () => {
    if (!deleteTarget || !dashboard) return;
    setBusyAction('deleteWidget');
    try {
      await deleteDashboardWidget(dashboard.id, deleteTarget.id, { expected_version: loadedVersion });
      notifySuccess('Widget Removed', `Removed '${deleteTarget.title}'.`);
      setDeleteTarget(null);
      const refreshed = await getDashboard(dashboard.id, { snapshot: 'draft' });
      hydrateFromServer(refreshed);
    } catch (err) {
      handleMutationError(err, 'Delete Widget Failed');
    } finally {
      setBusyAction('');
    }
  };

  const handleMoveWidget = async (idx, delta) => {
    const swapIdx = idx + delta;
    if (swapIdx < 0 || swapIdx >= widgets.length || !dashboard) return;
    const reordered = [...widgets];
    const [moved] = reordered.splice(idx, 1);
    reordered.splice(swapIdx, 0, moved);
    setBusyAction('reorder');
    try {
      await reorderDashboardWidgets(dashboard.id, {
        items: reordered.map((w, newIdx) => ({
          widget_id: w.id,
          display_order: newIdx,
          position_x: w.position_x,
          position_y: newIdx * 4,
        })),
        expected_version: loadedVersion,
      });
      const refreshed = await getDashboard(dashboard.id, { snapshot: 'draft' });
      hydrateFromServer(refreshed);
      notifySuccess('Widgets Reordered', 'Updated display ordering.');
    } catch (err) {
      handleMutationError(err, 'Reorder Failed');
    } finally {
      setBusyAction('');
    }
  };

  const handleSaveMasterConfig = async () => {
    if (!dashboard) return;
    setBusyAction('saveMaster');
    setError(null);
    try {
      const updated = await patchDashboardConfiguration(dashboard.id, {
        name: metaName.trim(),
        description: metaDesc.trim() || null,
        layout_config: layoutConfig,
        theme_config: themeConfig,
        default_filters: defaultFilters,
        expected_version: loadedVersion,
      });
      hydrateFromServer(updated);
      notifySuccess('Configuration Saved', `Saved draft version v${updated.version_number}.`);
    } catch (err) {
      handleMutationError(err, 'Configuration Save Failed');
    } finally {
      setBusyAction('');
    }
  };

  const handleValidateAll = async () => {
    if (!dashboard) return;
    setBusyAction('validateAll');
    setError(null);
    try {
      const res = await validateDashboardConfiguration(dashboard.id, {
        name: metaName.trim(),
        description: metaDesc.trim() || null,
        layout_config: layoutConfig,
        theme_config: themeConfig,
        default_filters: defaultFilters,
        interactions,
      });
      setValidationResult(res);
      if (res.valid) {
        notifySuccess('Validation Passed', 'Configuration, layout, filters, and interactions are valid.');
      } else {
        notifyWarning('Validation Issues Found', `${res.errors?.length || 0} issue(s) detected.`);
      }
    } catch (err) {
      setError(err);
      notifyError('Validation Request Failed', err.message);
    } finally {
      setBusyAction('');
    }
  };

  const handlePreviewDashboard = async () => {
    if (!dashboard) return;
    setBusyAction('previewAll');
    setError(null);
    try {
      const res = await previewDashboardConfiguration(dashboard.id, {
        name: metaName.trim(),
        layout_config: layoutConfig,
        theme_config: themeConfig,
        default_filters: defaultFilters,
        interactions,
      });
      const map = {};
      (res.widget_previews || []).forEach((wp) => {
        if (wp.widget_id) map[wp.widget_id] = wp;
      });
      setWidgetPreviews(map);
      notifySuccess('Preview Loaded', `Rendered live preview for ${res.widget_previews?.length ?? 0} widget(s).`);
    } catch (err) {
      setError(err);
      notifyError('Preview Failed', err.message);
    } finally {
      setBusyAction('');
    }
  };

  const handleSaveLayout = async () => {
    if (!dashboard) return;
    setBusyAction('saveLayout');
    try {
      const updated = await updateDashboardLayout(dashboard.id, {
        layout_config: layoutConfig,
        placements: widgets.map((w) => ({
          widget_id: w.id,
          display_order: w.display_order,
          position_x: w.position_x,
          position_y: w.position_y,
          width: w.width,
          height: w.height,
        })),
        expected_version: loadedVersion,
      });
      hydrateFromServer(updated);
      notifySuccess('Layout Saved', `Saved responsive grid at v${updated.version_number}.`);
    } catch (err) {
      handleMutationError(err, 'Save Layout Failed');
    } finally {
      setBusyAction('');
    }
  };

  const handleValidateLayout = async () => {
    if (!dashboard) return;
    setBusyAction('valLayout');
    try {
      const res = await validateDashboardLayout(dashboard.id, {
        layout_config: layoutConfig,
        placements: widgets.map((w) => ({
          widget_id: w.id,
          display_order: w.display_order,
          position_x: w.position_x,
          position_y: w.position_y,
          width: w.width,
          height: w.height,
        })),
      });
      setValidationResult({ valid: res.valid !== false, errors: res.errors || [], warnings: res.warnings || [] });
      notifySuccess('Layout Validated', 'Responsive layout constraints verified.');
    } catch (err) {
      setError(err);
    } finally {
      setBusyAction('');
    }
  };

  const handleApplyThemePreset = async (presetKey, mode) => {
    if (!dashboard) return;
    setBusyAction(`preset-${presetKey}`);
    try {
      const updated = await applyDashboardThemePreset(dashboard.id, {
        preset: presetKey,
        mode,
        preview_only: false,
        expected_version: loadedVersion,
      });
      setDashboard((prev) =>
        prev
          ? {
              ...prev,
              theme_config: updated.theme_config ?? prev.theme_config,
              version_number: updated.version_number ?? prev.version_number,
            }
          : prev,
      );
      if (updated.version_number != null) {
        setLoadedVersion(updated.version_number);
      }
      if (updated.theme_config) {
        setThemeConfig(updated.theme_config);
      }
      setConflictError(null);
      notifySuccess('Theme Preset Applied', `Applied '${presetKey}' (${mode}) theme.`);
    } catch (err) {
      handleMutationError(err, 'Apply Preset Failed');
    } finally {
      setBusyAction('');
    }
  };

  const handleValidateFilters = async () => {
    if (!dashboard) return;
    setBusyAction('valFilters');
    try {
      const res = await validateDashboardFilters(dashboard.id, defaultFilters);
      setValidationResult(res);
      if (res.valid) notifySuccess('Filters Validated', 'All filter mappings verified.');
      else notifyWarning('Filter Validation Issues', 'Inspect filter errors below.');
    } catch (err) {
      setError(err);
    } finally {
      setBusyAction('');
    }
  };

  const handleSaveInteractions = async () => {
    if (!dashboard) return;
    setBusyAction('saveIx');
    try {
      const updated = await updateDashboardInteractions(dashboard.id, {
        interactions,
        expected_version: loadedVersion,
      });
      hydrateFromServer(updated);
      notifySuccess('Interactions Saved', 'Widget cross-filters and drill-downs updated.');
    } catch (err) {
      handleMutationError(err, 'Save Interactions Failed');
    } finally {
      setBusyAction('');
    }
  };

  const handlePublish = async () => {
    if (!dashboard) return;
    setBusyAction('publish');
    try {
      const updated = await publishDashboard(dashboard.id, {
        change_summary: 'Published from Interactive Builder',
        expected_version: loadedVersion,
      });
      hydrateFromServer(updated);
      notifySuccess('Published', `Live Revision #${updated.published_revision_number} created.`);
    } catch (err) {
      handleMutationError(err, 'Publish Failed');
    } finally {
      setBusyAction('');
    }
  };

  const handleReloadAfterConflict = async () => {
    await loadAll();
  };

  const handleReconcileConflict = async () => {
    if (!dashboard) return;
    const latest = await getDashboard(dashboard.id, { snapshot: 'draft' });
    setDashboard(latest);
    setLoadedVersion(latest.version_number);
    setConflictError(null);
    notifyInfo(
      'Reconciled Expected Version',
      `Now targeting version v${latest.version_number} while keeping your unsaved local edits.`,
    );
  };

  if (loading && !dashboard) {
    return (
      <div className="surface-card p-4">
        <LoadingSpinner label="Loading Interactive Dashboard Builder..." />
      </div>
    );
  }

  return (
    <div className="d-flex flex-column gap-3">
      {dashboard && (
        <Breadcrumbs
          items={[
            { label: 'Projects', to: '/projects' },
            { label: 'Dashboards', to: `/projects/${dashboard.project_id}/dashboards` },
            { label: dashboard.name, to: `/dashboards/${dashboard.id}` },
            { label: 'Interactive Builder' },
          ]}
        />
      )}

      <PageHeader
        title={`Builder: ${metaName || dashboard?.name || ''}`}
        subtitle="Configure all 12 widget types, responsive grid layouts, theme presets, shared filters, and acyclic interactions."
        badges={
          dashboard && (
            <>
              <StatusBadge status={dashboard.status} />
              <span className="badge text-bg-light border">Draft v{loadedVersion}</span>
              {hasUnsavedChanges && <StatusBadge status="warning" label="Unsaved Local Edits" />}
            </>
          )
        }
        actions={
          dashboard && (
            <div className="d-flex flex-wrap gap-2">
              <button
                type="button"
                className="btn btn-outline-secondary btn-sm"
                disabled={Boolean(busyAction)}
                onClick={handleValidateAll}
              >
                {busyAction === 'validateAll' ? 'Validating...' : 'Validate Config'}
              </button>
              <button
                type="button"
                className="btn btn-outline-primary btn-sm"
                disabled={Boolean(busyAction)}
                onClick={handlePreviewDashboard}
              >
                {busyAction === 'previewAll' ? 'Previewing...' : 'Live Preview All'}
              </button>
              <button
                type="button"
                className="btn btn-primary btn-sm"
                disabled={Boolean(busyAction)}
                onClick={handleSaveMasterConfig}
              >
                {busyAction === 'saveMaster' ? 'Saving...' : 'Save Configuration'}
              </button>
              <button
                type="button"
                className="btn btn-success btn-sm"
                disabled={Boolean(busyAction)}
                onClick={handlePublish}
              >
                {busyAction === 'publish' ? 'Publishing...' : 'Publish Snapshot'}
              </button>
              <Link to={`/dashboards/${dashboard.id}/view`} className="btn btn-outline-secondary btn-sm">
                Open Viewer
              </Link>
            </div>
          )
        }
      />

      {conflictError && (
        <div className="alert alert-warning d-flex flex-wrap justify-content-between align-items-center gap-2" role="alert">
          <div>
            <strong>Optimistic Lock Conflict (409):</strong> {conflictError.message} Your unsaved edits remain safely buffered below.
          </div>
          <div className="d-flex gap-2">
            <button
              type="button"
              className="btn btn-outline-dark btn-sm"
              onClick={handleReconcileConflict}
            >
              Keep Local Edits &amp; Refresh Lock
            </button>
            <button
              type="button"
              className="btn btn-outline-danger btn-sm"
              onClick={handleReloadAfterConflict}
            >
              Discard Edits &amp; Reload
            </button>
          </div>
        </div>
      )}

      <ErrorAlert error={error} />

      {validationResult && (
        <div
          className={`alert ${validationResult.valid ? 'alert-success' : 'alert-danger'} small`}
          role="status"
        >
          <div className="d-flex justify-content-between align-items-center">
            <strong>
              {validationResult.valid ? 'Configuration Valid' : 'Configuration Has Issues'}
            </strong>
            <button
              type="button"
              className="btn-close btn-sm"
              aria-label="Dismiss validation result"
              onClick={() => setValidationResult(null)}
            />
          </div>
          {Array.isArray(validationResult.errors) && validationResult.errors.length > 0 && (
            <ul className="mb-0 ps-3 mt-1">
              {validationResult.errors.map((e, i) => (
                <li key={i}>
                  <code>{e.path}</code>: {e.message}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      {/* Title & Description Metadata Row */}
      <section className="surface-card p-3">
        <div className="row g-2">
          <div className="col-md-5">
            <label htmlFor="builder-dash-name" className="form-label small fw-semibold mb-1">
              Dashboard Title
            </label>
            <input
              id="builder-dash-name"
              type="text"
              className="form-control form-control-sm"
              value={metaName}
              onChange={(e) => {
                setMetaName(e.target.value);
                setHasUnsavedChanges(true);
              }}
            />
          </div>
          <div className="col-md-7">
            <label htmlFor="builder-dash-desc" className="form-label small fw-semibold mb-1">
              Description
            </label>
            <input
              id="builder-dash-desc"
              type="text"
              className="form-control form-control-sm"
              value={metaDesc}
              onChange={(e) => {
                setMetaDesc(e.target.value);
                setHasUnsavedChanges(true);
              }}
            />
          </div>
        </div>
      </section>

      {/* Builder Section Tabs */}
      <section className="surface-card p-3">
        <ul className="nav nav-tabs mb-3" role="tablist">
          {BUILDER_TABS.map((t) => (
            <li key={t.key} className="nav-item">
              <button
                type="button"
                role="tab"
                aria-selected={activeTab === t.key}
                className={`nav-link small ${activeTab === t.key ? 'active fw-semibold' : 'text-secondary'}`}
                onClick={() => setActiveTab(t.key)}
              >
                {t.label}
              </button>
            </li>
          ))}
        </ul>

        {activeTab === 'widgets' && (
          <div className="d-flex flex-column gap-3">
            <div>
              <div className="small fw-semibold mb-2">Add Widget (All 12 Analytical Types)</div>
              <div className="d-flex flex-wrap gap-2">
                {ALL_WIDGET_KEYS.map((spec) => (
                  <button
                    key={spec.key}
                    type="button"
                    className="btn btn-outline-primary btn-sm"
                    onClick={() => startNewWidget(spec)}
                  >
                    + {spec.label}
                  </button>
                ))}
              </div>
            </div>

            {editingWidgetId && widgetDraft && (
              <form onSubmit={handleSaveWidget} className="surface-card border-primary p-3">
                <div className="d-flex justify-content-between align-items-center mb-2">
                  <h3 className="h6 fw-bold mb-0">
                    {editingWidgetId === 'NEW'
                      ? `Add ${resolveWidgetKey(widgetDraft.widget_type, widgetDraft.chart_type).toUpperCase()} Widget`
                      : `Edit Widget: ${widgetDraft.title}`}
                  </h3>
                  <button
                    type="button"
                    className="btn btn-outline-secondary btn-sm"
                    onClick={() => {
                      setEditingWidgetId(null);
                      setWidgetDraft(null);
                    }}
                  >
                    Close
                  </button>
                </div>
                <WidgetConfigForm
                  draft={widgetDraft}
                  onChange={setWidgetDraft}
                  builderDatasets={builderDatasets}
                  fieldCaps={currentFieldCaps}
                  loadingFields={Boolean(loadingFieldsKey)}
                />
                <div className="d-flex justify-content-end gap-2 mt-3 pt-2 border-top">
                  <button
                    type="button"
                    className="btn btn-outline-secondary btn-sm"
                    onClick={() => {
                      setEditingWidgetId(null);
                      setWidgetDraft(null);
                    }}
                  >
                    Cancel
                  </button>
                  <button
                    type="submit"
                    className="btn btn-primary btn-sm"
                    disabled={busyAction === 'saveWidget'}
                  >
                    {busyAction === 'saveWidget'
                      ? 'Saving...'
                      : editingWidgetId === 'NEW'
                        ? 'Create Widget'
                        : 'Save Widget'}
                  </button>
                </div>
              </form>
            )}

            <div className="row g-3">
              {widgets.map((w, idx) => (
                <div key={w.id} className="col-12 col-lg-6">
                  <WidgetRenderer
                    widget={w}
                    data={widgetPreviews[w.id] || null}
                    actions={
                      <div className="btn-group btn-group-sm">
                        <button
                          type="button"
                          className="btn btn-outline-secondary"
                          title="Move Up"
                          disabled={idx === 0 || Boolean(busyAction)}
                          onClick={() => handleMoveWidget(idx, -1)}
                        >
                          ↑
                        </button>
                        <button
                          type="button"
                          className="btn btn-outline-secondary"
                          title="Move Down"
                          disabled={idx === widgets.length - 1 || Boolean(busyAction)}
                          onClick={() => handleMoveWidget(idx, 1)}
                        >
                          ↓
                        </button>
                        <button
                          type="button"
                          className="btn btn-outline-primary"
                          onClick={() => startEditWidget(w)}
                        >
                          Edit
                        </button>
                        <button
                          type="button"
                          className="btn btn-outline-secondary"
                          onClick={async () => {
                            try {
                              const data = await getWidgetData(dashboard.id, w.id, { snapshot: 'draft' });
                              setWidgetPreviews((p) => ({ ...p, [w.id]: data }));
                            } catch (err) {
                              notifyError('Widget Preview Failed', err.message);
                            }
                          }}
                        >
                          Data
                        </button>
                        <button
                          type="button"
                          className="btn btn-outline-danger"
                          onClick={() => setDeleteTarget(w)}
                        >
                          ✕
                        </button>
                      </div>
                    }
                  />
                </div>
              ))}
            </div>
          </div>
        )}

        {activeTab === 'layout' && (
          <div className="d-flex flex-column gap-3">
            <div className="row g-3">
              <div className="col-md-3">
                <label htmlFor="lay-cols" className="form-label small fw-semibold mb-1">
                  Desktop Columns (lg: 4–24)
                </label>
                <input
                  id="lay-cols"
                  type="number"
                  min={4}
                  max={24}
                  className="form-control form-control-sm"
                  value={layoutConfig.columns ?? 12}
                  onChange={(e) => {
                    const cols = Number(e.target.value) || 12;
                    setLayoutConfig({ ...layoutConfig, columns: cols });
                    setHasUnsavedChanges(true);
                  }}
                />
              </div>
              <div className="col-md-3">
                <label htmlFor="lay-row-h" className="form-label small fw-semibold mb-1">
                  Row Height (px)
                </label>
                <input
                  id="lay-row-h"
                  type="number"
                  min={30}
                  max={240}
                  className="form-control form-control-sm"
                  value={layoutConfig.row_height ?? 80}
                  onChange={(e) => {
                    setLayoutConfig({ ...layoutConfig, row_height: Number(e.target.value) || 80 });
                    setHasUnsavedChanges(true);
                  }}
                />
              </div>
              <div className="col-md-3">
                <label htmlFor="lay-gap" className="form-label small fw-semibold mb-1">
                  Grid Gap (px)
                </label>
                <input
                  id="lay-gap"
                  type="number"
                  min={0}
                  max={64}
                  className="form-control form-control-sm"
                  value={layoutConfig.gap_px ?? 16}
                  onChange={(e) => {
                    setLayoutConfig({ ...layoutConfig, gap_px: Number(e.target.value) || 16 });
                    setHasUnsavedChanges(true);
                  }}
                />
              </div>
            </div>

            <div className="table-scroll-container">
              <table className="table table-sm small mb-0">
                <thead className="table-light">
                  <tr>
                    <th>Widget</th>
                    <th>X</th>
                    <th>Y</th>
                    <th>Width</th>
                    <th>Height</th>
                  </tr>
                </thead>
                <tbody>
                  {widgets.map((w) => (
                    <tr key={w.id}>
                      <td className="fw-semibold">{w.title}</td>
                      <td>{w.position_x}</td>
                      <td>{w.position_y}</td>
                      <td>{w.width}</td>
                      <td>{w.height}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            <div className="d-flex justify-content-end gap-2">
              <button
                type="button"
                className="btn btn-outline-secondary btn-sm"
                disabled={Boolean(busyAction)}
                onClick={handleValidateLayout}
              >
                {busyAction === 'valLayout' ? 'Validating...' : 'Validate Layout'}
              </button>
              <button
                type="button"
                className="btn btn-primary btn-sm"
                disabled={Boolean(busyAction)}
                onClick={handleSaveLayout}
              >
                {busyAction === 'saveLayout' ? 'Saving...' : 'Save Layout'}
              </button>
            </div>
          </div>
        )}

        {activeTab === 'theme' && (
          <div className="d-flex flex-column gap-3">
            <div>
              <div className="small fw-semibold mb-2">Built-In Presentation Presets</div>
              <div className="row g-2">
                {(themePresets.length > 0
                  ? themePresets
                  : [
                      { preset: 'minimal', name: 'Minimal' },
                      { preset: 'professional', name: 'Professional' },
                      { preset: 'compact', name: 'Compact' },
                      { preset: 'analytical', name: 'Analytical' },
                    ]
                ).map((p) => {
                  const key = p.id || p.preset || p.key || p.name?.toLowerCase();
                  return (
                    <div key={key} className="col-md-3">
                      <div className="surface-subtle border rounded p-2 h-100 d-flex flex-column justify-content-between gap-2">
                        <div>
                          <div className="fw-bold small">{p.name || key}</div>
                          {p.description && <div className="small text-muted">{p.description}</div>}
                        </div>
                        <div className="d-flex gap-1">
                          <button
                            type="button"
                            className="btn btn-outline-primary btn-sm flex-grow-1"
                            disabled={Boolean(busyAction)}
                            onClick={() => handleApplyThemePreset(key, 'light')}
                          >
                            Apply Light
                          </button>
                          <button
                            type="button"
                            className="btn btn-outline-dark btn-sm flex-grow-1"
                            disabled={Boolean(busyAction)}
                            onClick={() => handleApplyThemePreset(key, 'dark')}
                          >
                            Apply Dark
                          </button>
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>

            <div className="surface-subtle border rounded p-3">
              <div className="small fw-semibold mb-2">Controlled Token Customization</div>
              <div className="row g-2">
                <div className="col-md-3">
                  <label htmlFor="theme-mode" className="form-label small mb-1">
                    Mode
                  </label>
                  <select
                    id="theme-mode"
                    className="form-select form-select-sm"
                    value={themeConfig.mode || 'light'}
                    onChange={(e) => {
                      setThemeConfig({ ...themeConfig, mode: e.target.value });
                      setHasUnsavedChanges(true);
                    }}
                  >
                    <option value="light">Light</option>
                    <option value="dark">Dark</option>
                    <option value="system">System</option>
                  </select>
                </div>
                <div className="col-md-3">
                  <label htmlFor="theme-accent" className="form-label small mb-1">
                    Accent Hex
                  </label>
                  <input
                    id="theme-accent"
                    type="text"
                    className="form-control form-control-sm"
                    value={themeConfig.tokens?.accent_color || '#2563EB'}
                    onChange={(e) => {
                      setThemeConfig({
                        ...themeConfig,
                        preset: 'custom',
                        tokens: { ...(themeConfig.tokens || {}), accent_color: e.target.value },
                      });
                      setHasUnsavedChanges(true);
                    }}
                  />
                </div>
                <div className="col-md-3">
                  <label htmlFor="theme-bg" className="form-label small mb-1">
                    Background Hex
                  </label>
                  <input
                    id="theme-bg"
                    type="text"
                    className="form-control form-control-sm"
                    value={themeConfig.tokens?.background_color || '#F8FAFC'}
                    onChange={(e) => {
                      setThemeConfig({
                        ...themeConfig,
                        preset: 'custom',
                        tokens: { ...(themeConfig.tokens || {}), background_color: e.target.value },
                      });
                      setHasUnsavedChanges(true);
                    }}
                  />
                </div>
                <div className="col-md-3 d-flex align-items-end">
                  <button
                    type="button"
                    className="btn btn-primary btn-sm w-100"
                    disabled={Boolean(busyAction)}
                    onClick={handleSaveMasterConfig}
                  >
                    {busyAction === 'saveMaster' ? 'Saving...' : 'Save Theme Tokens'}
                  </button>
                </div>
              </div>
            </div>
          </div>
        )}

        {activeTab === 'filters' && (
          <div className="d-flex flex-column gap-3">
            <div className="d-flex justify-content-between align-items-center">
              <span className="small text-secondary">
                Shared dashboard filters map explicitly across compatible dataset columns.
              </span>
              <button
                type="button"
                className="btn btn-outline-primary btn-sm"
                onClick={() => {
                  const ds = builderDatasets[0];
                  setDefaultFilters([
                    ...defaultFilters,
                    {
                      filter_id: `filter_${defaultFilters.length + 1}`,
                      label: `Filter ${defaultFilters.length + 1}`,
                      operator: 'equals',
                      default_value: '',
                      allow_runtime_override: true,
                      mappings: ds ? [{ dataset_id: ds.dataset_id, column: '' }] : [],
                    },
                  ]);
                  setHasUnsavedChanges(true);
                }}
              >
                + Add Shared Filter
              </button>
            </div>

            {defaultFilters.map((f, idx) => (
              <div key={f.filter_id || idx} className="surface-subtle border rounded p-2 row g-2 mx-0 align-items-end">
                <div className="col-md-2">
                  <label className="form-label small mb-1">Filter ID</label>
                  <input
                    type="text"
                    className="form-control form-control-sm"
                    value={f.filter_id || ''}
                    onChange={(e) => {
                      const next = defaultFilters.map((it, i) =>
                        i === idx ? { ...it, filter_id: e.target.value } : it,
                      );
                      setDefaultFilters(next);
                      setHasUnsavedChanges(true);
                    }}
                  />
                </div>
                <div className="col-md-3">
                  <label className="form-label small mb-1">Display Label</label>
                  <input
                    type="text"
                    className="form-control form-control-sm"
                    value={f.label || ''}
                    onChange={(e) => {
                      const next = defaultFilters.map((it, i) =>
                        i === idx ? { ...it, label: e.target.value } : it,
                      );
                      setDefaultFilters(next);
                      setHasUnsavedChanges(true);
                    }}
                  />
                </div>
                <div className="col-md-2">
                  <label className="form-label small mb-1">Operator</label>
                  <select
                    className="form-select form-select-sm"
                    value={f.operator || 'equals'}
                    onChange={(e) => {
                      const next = defaultFilters.map((it, i) =>
                        i === idx ? { ...it, operator: e.target.value } : it,
                      );
                      setDefaultFilters(next);
                      setHasUnsavedChanges(true);
                    }}
                  >
                    {['equals', 'not_equals', 'contains', 'greater_than_or_equal', 'less_than_or_equal', 'in'].map(
                      (op) => (
                        <option key={op} value={op}>
                          {op}
                        </option>
                      ),
                    )}
                  </select>
                </div>
                <div className="col-md-4">
                  <label className="form-label small mb-1">Mapped Column Name</label>
                  <input
                    type="text"
                    className="form-control form-control-sm"
                    placeholder="dataset column..."
                    value={f.mappings?.[0]?.column || ''}
                    onChange={(e) => {
                      const col = e.target.value;
                      const ds = f.mappings?.[0]?.dataset_id || builderDatasets[0]?.dataset_id || '';
                      const next = defaultFilters.map((it, i) =>
                        i === idx
                          ? { ...it, mappings: ds ? [{ dataset_id: ds, column: col }] : [] }
                          : it,
                      );
                      setDefaultFilters(next);
                      setHasUnsavedChanges(true);
                    }}
                  />
                </div>
                <div className="col-md-1 text-end">
                  <button
                    type="button"
                    className="btn btn-outline-danger btn-sm"
                    onClick={() => {
                      setDefaultFilters(defaultFilters.filter((_, i) => i !== idx));
                      setHasUnsavedChanges(true);
                    }}
                  >
                    ✕
                  </button>
                </div>
              </div>
            ))}

            <div className="d-flex justify-content-end gap-2">
              <button
                type="button"
                className="btn btn-outline-secondary btn-sm"
                disabled={Boolean(busyAction)}
                onClick={handleValidateFilters}
              >
                {busyAction === 'valFilters' ? 'Validating...' : 'Validate Filter Mappings'}
              </button>
              <button
                type="button"
                className="btn btn-primary btn-sm"
                disabled={Boolean(busyAction)}
                onClick={handleSaveMasterConfig}
              >
                {busyAction === 'saveMaster' ? 'Saving...' : 'Save Shared Filters'}
              </button>
            </div>
          </div>
        )}

        {activeTab === 'interactions' && (
          <div className="d-flex flex-column gap-3">
            <div className="d-flex justify-content-between align-items-center">
              <span className="small text-secondary">
                Connect source widgets to target widgets via acyclic cross-filter or drill-down rules.
              </span>
              <button
                type="button"
                className="btn btn-outline-primary btn-sm"
                disabled={widgets.length < 2}
                onClick={() => {
                  const src = widgets[0];
                  const tgt = widgets[1];
                  setInteractions([
                    ...interactions,
                    {
                      interaction_id: `ix_${interactions.length + 1}`,
                      label: `Filter from ${src.title}`,
                      source_widget_id: src.id,
                      operation: 'filter',
                      source_field:
                        src.configuration?.dimension_column ||
                        src.configuration?.date_column ||
                        'category',
                      targets: [
                        {
                          target_widget_id: tgt.id,
                          target_column: 'category',
                          filter_operator: 'equals',
                        },
                      ],
                      max_depth: 2,
                      enabled: true,
                    },
                  ]);
                  setHasUnsavedChanges(true);
                }}
              >
                + Add Widget Interaction
              </button>
            </div>

            {interactions.map((ix, idx) => (
              <div key={ix.interaction_id || idx} className="surface-subtle border rounded p-2 row g-2 mx-0 align-items-end">
                <div className="col-md-2">
                  <label className="form-label small mb-1">ID</label>
                  <input
                    type="text"
                    className="form-control form-control-sm"
                    value={ix.interaction_id}
                    onChange={(e) => {
                      setInteractions(
                        interactions.map((it, i) =>
                          i === idx ? { ...it, interaction_id: e.target.value } : it,
                        ),
                      );
                      setHasUnsavedChanges(true);
                    }}
                  />
                </div>
                <div className="col-md-2">
                  <label className="form-label small mb-1">Label</label>
                  <input
                    type="text"
                    className="form-control form-control-sm"
                    value={ix.label}
                    onChange={(e) => {
                      setInteractions(
                        interactions.map((it, i) =>
                          i === idx ? { ...it, label: e.target.value } : it,
                        ),
                      );
                      setHasUnsavedChanges(true);
                    }}
                  />
                </div>
                <div className="col-md-2">
                  <label className="form-label small mb-1">Source Widget</label>
                  <select
                    className="form-select form-select-sm"
                    value={ix.source_widget_id}
                    onChange={(e) => {
                      setInteractions(
                        interactions.map((it, i) =>
                          i === idx ? { ...it, source_widget_id: e.target.value } : it,
                        ),
                      );
                      setHasUnsavedChanges(true);
                    }}
                  >
                    {widgets.map((w) => (
                      <option key={w.id} value={w.id}>
                        {w.title}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="col-md-2">
                  <label className="form-label small mb-1">Source Field</label>
                  <input
                    type="text"
                    className="form-control form-control-sm"
                    value={ix.source_field || ''}
                    onChange={(e) => {
                      setInteractions(
                        interactions.map((it, i) =>
                          i === idx ? { ...it, source_field: e.target.value } : it,
                        ),
                      );
                      setHasUnsavedChanges(true);
                    }}
                  />
                </div>
                <div className="col-md-3">
                  <label className="form-label small mb-1">Target Widget &amp; Column</label>
                  <div className="d-flex gap-1">
                    <select
                      className="form-select form-select-sm"
                      value={ix.targets?.[0]?.target_widget_id || ''}
                      onChange={(e) => {
                        const tgtId = e.target.value;
                        setInteractions(
                          interactions.map((it, i) =>
                            i === idx
                              ? {
                                  ...it,
                                  targets: [{ ...(it.targets?.[0] || {}), target_widget_id: tgtId }],
                                }
                              : it,
                          ),
                        );
                        setHasUnsavedChanges(true);
                      }}
                    >
                      {widgets
                        .filter((w) => w.id !== ix.source_widget_id)
                        .map((w) => (
                          <option key={w.id} value={w.id}>
                            {w.title}
                          </option>
                        ))}
                    </select>
                    <input
                      type="text"
                      className="form-control form-control-sm"
                      placeholder="target col"
                      value={ix.targets?.[0]?.target_column || ''}
                      onChange={(e) => {
                        const col = e.target.value;
                        setInteractions(
                          interactions.map((it, i) =>
                            i === idx
                              ? {
                                  ...it,
                                  targets: [{ ...(it.targets?.[0] || {}), target_column: col }],
                                }
                              : it,
                          ),
                        );
                        setHasUnsavedChanges(true);
                      }}
                    />
                  </div>
                </div>
                <div className="col-md-1 text-end">
                  <button
                    type="button"
                    className="btn btn-outline-danger btn-sm"
                    onClick={() => {
                      setInteractions(interactions.filter((_, i) => i !== idx));
                      setHasUnsavedChanges(true);
                    }}
                  >
                    ✕
                  </button>
                </div>
              </div>
            ))}

            <div className="d-flex justify-content-end">
              <button
                type="button"
                className="btn btn-primary btn-sm"
                disabled={Boolean(busyAction)}
                onClick={handleSaveInteractions}
              >
                {busyAction === 'saveIx' ? 'Saving...' : 'Save Interactions'}
              </button>
            </div>
          </div>
        )}
      </section>

      <ConfirmDialog
        open={Boolean(deleteTarget)}
        title="Remove Widget"
        message={`Remove widget "${deleteTarget?.title}" from this dashboard draft?`}
        confirmLabel={busyAction === 'deleteWidget' ? 'Removing...' : 'Remove Widget'}
        loading={busyAction === 'deleteWidget'}
        onConfirm={handleDeleteWidget}
        onCancel={() => setDeleteTarget(null)}
      />
    </div>
  );
}
