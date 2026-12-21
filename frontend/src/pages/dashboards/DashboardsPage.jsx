import { useCallback, useEffect, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { isCanceledError } from '../../api/client';
import { listCleaningRuns } from '../../api/cleaningApi';
import {
  archiveDashboard,
  createDashboard,
  duplicateDashboard,
  generateDashboard,
  listProjectDashboards,
  recommendDashboards,
} from '../../api/dashboardsApi';
import { listDatasetVersions, listProjectDatasets } from '../../api/datasetsApi';
import { getProject } from '../../api/projectsApi';
import { listWorkspaceProjects } from '../../api/workspacesApi';
import { Breadcrumbs } from '../../components/Breadcrumbs';
import { ConfirmDialog } from '../../components/ConfirmDialog';
import { DataTable } from '../../components/DataTable';
import { EmptyState } from '../../components/EmptyState';
import { ErrorAlert } from '../../components/ErrorAlert';
import { PageHeader } from '../../components/PageHeader';
import { PaginationControls } from '../../components/PaginationControls';
import { SearchFilterBar } from '../../components/SearchFilterBar';
import { StatusBadge } from '../../components/StatusBadge';
import { useToast } from '../../context/ToastContext';
import { useWorkspaceContext } from '../../context/WorkspaceContext';
import { useLatestRequest } from '../../hooks/useLatestRequest';
import { formatDateTime } from '../../utils/formatters';

export function DashboardsPage() {
  const { projectId: routeProjectId } = useParams();
  const navigate = useNavigate();
  const { activeWorkspaceId, activeProjectId, canEdit, isViewer, selectProject, workspaceEpoch } =
    useWorkspaceContext();
  const { notifySuccess, notifyError } = useToast();

  const resolvedProjectId = routeProjectId || activeProjectId || '';

  const [projects, setProjects] = useState([]);
  const [project, setProject] = useState(null);
  const [dashboards, setDashboards] = useState({ items: [], total: 0, limit: 20, offset: 0 });
  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [sortBy, setSortBy] = useState('updated_at');
  const [sortOrder, setSortOrder] = useState('desc');
  const [viewMode, setViewMode] = useState('cards');
  const [offset, setOffset] = useState(0);

  const [datasets, setDatasets] = useState([]);
  const [versions, setVersions] = useState([]);
  const [cleaningRuns, setCleaningRuns] = useState([]);

  // Create blank dashboard
  const [showCreate, setShowCreate] = useState(false);
  const [newName, setNewName] = useState('');
  const [newDesc, setNewDesc] = useState('');
  const [creating, setCreating] = useState(false);

  // Recommend / Generate from dataset
  const [showGenerate, setShowGenerate] = useState(false);
  const [genDatasetId, setGenDatasetId] = useState('');
  const [genVersionId, setGenVersionId] = useState('');
  const [genCleaningRunId, setGenCleaningRunId] = useState('');
  const [genName, setGenName] = useState('');
  const [genDesc, setGenDesc] = useState('');
  const [genMaxWidgets, setGenMaxWidgets] = useState(8);
  const [recResult, setRecResult] = useState(null);
  const [loadingRec, setLoadingRec] = useState(false);
  const [generating, setGenerating] = useState(false);

  // Duplicate & Archive dialogs
  const [dupTarget, setDupTarget] = useState(null);
  const [dupName, setDupName] = useState('');
  const [duplicating, setDuplicating] = useState(false);
  const [archiveTarget, setArchiveTarget] = useState(null);
  const [archiving, setArchiving] = useState(false);

  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const { begin: beginDashboards, cancel: cancelDashboards } = useLatestRequest();

  useEffect(() => {
    if (routeProjectId) {
      selectProject(routeProjectId);
    }
  }, [routeProjectId, selectProject]);

  useEffect(() => {
    if (!activeWorkspaceId) {
      setProjects([]);
      return undefined;
    }
    const controller = new AbortController();
    listWorkspaceProjects(activeWorkspaceId, { limit: 100, offset: 0 }, { signal: controller.signal })
      .then((res) => {
        if (!controller.signal.aborted) {
          setProjects(res.items || []);
        }
      })
      .catch((err) => {
        if (!controller.signal.aborted && !isCanceledError(err)) setProjects([]);
      });
    return () => controller.abort();
  }, [activeWorkspaceId, workspaceEpoch]);

  useEffect(() => {
    if (!resolvedProjectId) {
      setProject(null);
      setDatasets([]);
      return undefined;
    }
    const controller = new AbortController();
    Promise.all([
      getProject(resolvedProjectId, { signal: controller.signal }),
      listProjectDatasets(resolvedProjectId, { limit: 100, offset: 0 }, { signal: controller.signal }),
    ])
      .then(([projRes, dsRes]) => {
        if (controller.signal.aborted) return;
        setProject(projRes);
        const dsItems = dsRes.items || [];
        setDatasets(dsItems);
        setGenDatasetId((prev) => (prev && dsItems.some((d) => d.id === prev) ? prev : dsItems[0]?.id || ''));
      })
      .catch((err) => {
        if (!controller.signal.aborted && !isCanceledError(err)) setError(err);
      });
    return () => controller.abort();
  }, [resolvedProjectId]);

  useEffect(() => {
    if (!genDatasetId) {
      setVersions([]);
      setCleaningRuns([]);
      setGenVersionId('');
      setGenCleaningRunId('');
      return undefined;
    }
    const controller = new AbortController();
    Promise.all([
      listDatasetVersions(genDatasetId, { limit: 50, offset: 0 }, { signal: controller.signal }),
      listCleaningRuns(genDatasetId, { limit: 50, offset: 0 }, { signal: controller.signal }),
    ])
      .then(([verRes, cleanRes]) => {
        if (controller.signal.aborted) return;
        const completed = (verRes.items || []).filter(
          (v) => String(v.processing_status).toUpperCase() === 'COMPLETED',
        );
        setVersions(completed);
        setCleaningRuns(
          (cleanRes.items || []).filter((c) => String(c.status).toUpperCase() === 'COMPLETED'),
        );
        const active =
          completed.find((v) => v.lifecycle_status === 'ACTIVE' || v.is_active) || completed[0];
        setGenVersionId(active?.id || '');
        setGenCleaningRunId('');
      })
      .catch((err) => {
        if (!controller.signal.aborted && !isCanceledError(err)) setError(err);
      });
    return () => controller.abort();
  }, [genDatasetId]);

  const loadDashboards = useCallback(
    async ({ signal: externalSignal } = {}) => {
      if (!resolvedProjectId) {
        cancelDashboards();
        setDashboards({ items: [], total: 0, limit: 20, offset: 0 });
        setLoading(false);
        return;
      }
      const { signal, isCurrent, cleanup } = beginDashboards(externalSignal);
      setLoading(true);
      setError(null);
      try {
        const res = await listProjectDashboards(
          resolvedProjectId,
          {
            status: statusFilter || undefined,
            search: search.trim() || undefined,
            sort_by: sortBy,
            sort_order: sortOrder,
            limit: 20,
            offset,
          },
          { signal },
        );
        if (!isCurrent()) return;
        setDashboards({
          items: res.items || [],
          total: res.meta?.total ?? (res.items || []).length,
          limit: res.meta?.limit ?? 20,
          offset: res.meta?.offset ?? offset,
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
    [beginDashboards, cancelDashboards, resolvedProjectId, statusFilter, search, sortBy, sortOrder, offset],
  );

  useEffect(() => {
    const controller = new AbortController();
    loadDashboards({ signal: controller.signal });
    return () => controller.abort();
  }, [loadDashboards]);

  const handleSort = (colKey) => {
    if (sortBy === colKey) {
      setSortOrder((prev) => (prev === 'asc' ? 'desc' : 'asc'));
    } else {
      setSortBy(colKey);
      setSortOrder('asc');
    }
    setOffset(0);
  };

  const handleCreateBlank = async (e) => {
    e.preventDefault();
    if (!newName.trim()) return;
    setCreating(true);
    setError(null);
    try {
      const created = await createDashboard(resolvedProjectId, {
        name: newName.trim(),
        description: newDesc.trim() || null,
      });
      notifySuccess('Dashboard Created', `'${created.name}' initialized in DRAFT status.`);
      setShowCreate(false);
      setNewName('');
      setNewDesc('');
      navigate(`/dashboards/${created.id}/builder`);
    } catch (err) {
      setError(err);
      notifyError('Creation Failed', err.message);
    } finally {
      setCreating(false);
    }
  };

  const handleRecommendPreview = async () => {
    if (!genDatasetId || !genVersionId) return;
    setLoadingRec(true);
    setError(null);
    try {
      const res = await recommendDashboards(resolvedProjectId, {
        dataset_id: genDatasetId,
        dataset_version_id: genVersionId,
        cleaning_run_id: genCleaningRunId || null,
        max_widgets: Number(genMaxWidgets) || 8,
      });
      setRecResult(res);
    } catch (err) {
      setError(err);
      notifyError('Recommendation Failed', err.message);
    } finally {
      setLoadingRec(false);
    }
  };

  const handleAutoGenerate = async (e) => {
    e.preventDefault();
    if (!genDatasetId || !genVersionId || !genName.trim()) return;
    setGenerating(true);
    setError(null);
    try {
      const created = await generateDashboard(resolvedProjectId, {
        dataset_id: genDatasetId,
        dataset_version_id: genVersionId,
        cleaning_run_id: genCleaningRunId || null,
        name: genName.trim(),
        description: genDesc.trim() || null,
        max_widgets: Number(genMaxWidgets) || 8,
      });
      notifySuccess('Dashboard Generated', `Generated '${created.name}' with ${created.widgets?.length ?? 0} widgets.`);
      navigate(`/dashboards/${created.id}/builder`);
    } catch (err) {
      setError(err);
      notifyError('Generation Failed', err.message);
    } finally {
      setGenerating(false);
    }
  };

  const handleDuplicateConfirm = async (e) => {
    e.preventDefault();
    if (!dupTarget || !dupName.trim()) return;
    setDuplicating(true);
    try {
      const copy = await duplicateDashboard(dupTarget.id, { name: dupName.trim() });
      notifySuccess('Dashboard Duplicated', `Created draft copy '${copy.name}'.`);
      setDupTarget(null);
      setDupName('');
      loadDashboards();
    } catch (err) {
      setError(err);
      notifyError('Duplicate Failed', err.message);
    } finally {
      setDuplicating(false);
    }
  };

  const handleArchiveConfirm = async () => {
    if (!archiveTarget) return;
    setArchiving(true);
    try {
      await archiveDashboard(archiveTarget.id, {
        expected_version: archiveTarget.version_number,
      });
      notifySuccess('Dashboard Archived', `'${archiveTarget.name}' archived.`);
      setArchiveTarget(null);
      loadDashboards();
    } catch (err) {
      setError(err);
      notifyError('Archive Failed', err.message);
    } finally {
      setArchiving(false);
    }
  };

  const columns = [
    {
      key: 'name',
      label: 'Dashboard',
      sortKey: 'name',
      render: (row) => (
        <div>
          <Link to={`/dashboards/${row.id}/view`} className="fw-semibold text-decoration-none">
            {row.name}
          </Link>
          {row.description && (
            <div className="small text-secondary text-truncate" style={{ maxWidth: 320 }}>
              {row.description}
            </div>
          )}
        </div>
      ),
    },
    {
      key: 'status',
      label: 'Status',
      render: (row) => <StatusBadge status={row.status} />,
    },
    {
      key: 'version_number',
      label: 'Draft / Published',
      render: (row) => (
        <span className="small text-secondary">
          v{row.version_number}
          {row.published_revision_number != null
            ? ` • Rev #${row.published_revision_number} live`
            : ' • Not published'}
        </span>
      ),
    },
    {
      key: 'updated_at',
      label: 'Updated',
      sortKey: 'updated_at',
      render: (row) => <span className="small text-secondary">{formatDateTime(row.updated_at)}</span>,
    },
    {
      key: 'actions',
      label: 'Actions',
      headerClassName: 'text-end',
      cellClassName: 'text-end',
      render: (row) => (
        <div className="d-inline-flex flex-wrap gap-1 justify-content-end">
          <Link to={`/dashboards/${row.id}/view`} className="btn btn-teal btn-sm">
            {isViewer ? 'Open Live Viewer' : 'View'}
          </Link>
          {canEdit && (
            <>
              <Link to={`/dashboards/${row.id}/builder`} className="btn btn-outline-secondary btn-sm">
                Builder
              </Link>
              <Link to={`/dashboards/${row.id}`} className="btn btn-outline-secondary btn-sm">
                Revisions
              </Link>
              <Link to={`/dashboards/${row.id}/sharing`} className="btn btn-outline-secondary btn-sm">
                Share
              </Link>
              <button
                type="button"
                className="btn btn-outline-secondary btn-sm"
                onClick={() => {
                  setDupTarget(row);
                  setDupName(`${row.name} (Copy)`);
                }}
              >
                Duplicate
              </button>
              {row.status !== 'ARCHIVED' && (
                <button
                  type="button"
                  className="btn btn-outline-danger btn-sm"
                  onClick={() => setArchiveTarget(row)}
                >
                  Archive
                </button>
              )}
            </>
          )}
        </div>
      ),
    },
  ];

  if (!resolvedProjectId) {
    return (
      <div className="d-flex flex-column gap-3">
        <PageHeader title="Dashboards" subtitle="Select a project to view or build dashboards." />
        {projects.length > 0 ? (
          <div className="surface-card p-3">
            <label htmlFor="dash-project-picker" className="form-label small fw-semibold">
              Choose Project in Active Workspace
            </label>
            <select
              id="dash-project-picker"
              className="form-select form-select-sm w-auto"
              defaultValue=""
              onChange={(e) => {
                if (e.target.value) navigate(`/projects/${e.target.value}/dashboards`);
              }}
            >
              <option value="">Select project...</option>
              {projects.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </div>
        ) : (
          <EmptyState
            title="No Project Selected"
            description="Open a project first to manage dashboards."
            action={
              <Link to="/projects" className="btn btn-primary btn-sm">
                Browse Projects
              </Link>
            }
          />
        )}
      </div>
    );
  }

  return (
    <div className="d-flex flex-column gap-3">
      <Breadcrumbs
        items={[
          { label: 'Projects', to: '/projects' },
          { label: project?.name || 'Project', to: `/projects/${resolvedProjectId}` },
          { label: 'Dashboards' },
        ]}
      />

      <PageHeader
        hero
        title={isViewer ? 'Live Dashboards' : 'Dashboards'}
        subtitle={
          isViewer
            ? 'Read-only live dashboards published by your analytics team.'
            : 'Build, publish, share, and inspect interactive analytics dashboards.'
        }
        badges={isViewer ? <span className="readonly-badge">Read-Only</span> : null}
        actions={
          <div className="d-flex flex-wrap gap-2">
            <div className="btn-group btn-group-sm" role="group" aria-label="View mode">
              <button
                type="button"
                className={`btn ${
                  viewMode === 'cards'
                    ? isViewer
                      ? 'btn-dark'
                      : 'btn-light'
                    : isViewer
                      ? 'btn-outline-dark'
                      : 'btn-outline-light'
                }`}
                onClick={() => setViewMode('cards')}
              >
                Cards
              </button>
              <button
                type="button"
                className={`btn ${
                  viewMode === 'table'
                    ? isViewer
                      ? 'btn-dark'
                      : 'btn-light'
                    : isViewer
                      ? 'btn-outline-dark'
                      : 'btn-outline-light'
                }`}
                onClick={() => setViewMode('table')}
              >
                Table
              </button>
            </div>
            {canEdit && (
              <>
                <button
                  type="button"
                  className="btn btn-outline-light btn-sm"
                  onClick={() => {
                    setShowGenerate((s) => !s);
                    setShowCreate(false);
                  }}
                >
                  {showGenerate ? 'Close Auto-Generator' : 'Auto-Generate from Dataset'}
                </button>
                <button
                  type="button"
                  className="btn btn-light btn-sm fw-semibold"
                  onClick={() => {
                    setShowCreate((s) => !s);
                    setShowGenerate(false);
                  }}
                >
                  {showCreate ? 'Cancel' : '+ New Dashboard'}
                </button>
              </>
            )}
          </div>
        }
      />

      <ErrorAlert error={error} onRetry={() => loadDashboards()} />

      {canEdit && showCreate && (
        <form onSubmit={handleCreateBlank} className="surface-card p-3">
          <h2 className="h6 fw-bold mb-3">Create Blank Draft Dashboard</h2>
          <div className="row g-3">
            <div className="col-md-5">
              <label htmlFor="new-dash-name" className="form-label small fw-semibold">
                Dashboard Name *
              </label>
              <input
                id="new-dash-name"
                type="text"
                required
                minLength={2}
                maxLength={150}
                className="form-control form-control-sm"
                value={newName}
                onChange={(e) => setNewName(e.target.value)}
              />
            </div>
            <div className="col-md-7">
              <label htmlFor="new-dash-desc" className="form-label small fw-semibold">
                Description
              </label>
              <input
                id="new-dash-desc"
                type="text"
                maxLength={1000}
                className="form-control form-control-sm"
                value={newDesc}
                onChange={(e) => setNewDesc(e.target.value)}
              />
            </div>
          </div>
          <div className="d-flex justify-content-end gap-2 mt-3">
            <button
              type="button"
              className="btn btn-outline-secondary btn-sm"
              onClick={() => setShowCreate(false)}
            >
              Cancel
            </button>
            <button type="submit" className="btn btn-primary btn-sm" disabled={creating}>
              {creating ? 'Creating...' : 'Create & Open Builder'}
            </button>
          </div>
        </form>
      )}

      {canEdit && showGenerate && (
        <form onSubmit={handleAutoGenerate} className="surface-card p-3">
          <h2 className="h6 fw-bold mb-1">Automatic Dashboard Generator</h2>
          <p className="small text-secondary mb-3">
            Preview recommended schema-aware widgets or generate a DRAFT dashboard immediately from a dataset version.
          </p>
          <div className="row g-3">
            <div className="col-md-4">
              <label htmlFor="gen-dataset" className="form-label small fw-semibold">
                Dataset
              </label>
              <select
                id="gen-dataset"
                className="form-select form-select-sm"
                value={genDatasetId}
                onChange={(e) => {
                  setGenDatasetId(e.target.value);
                  setRecResult(null);
                }}
              >
                {datasets.map((ds) => (
                  <option key={ds.id} value={ds.id}>
                    {ds.name}
                  </option>
                ))}
              </select>
            </div>
            <div className="col-md-4">
              <label htmlFor="gen-version" className="form-label small fw-semibold">
                Version
              </label>
              <select
                id="gen-version"
                className="form-select form-select-sm"
                value={genVersionId}
                onChange={(e) => {
                  setGenVersionId(e.target.value);
                  setRecResult(null);
                }}
              >
                {versions.map((v) => (
                  <option key={v.id} value={v.id}>
                    v{v.version_number} ({v.row_count ?? 0} rows)
                  </option>
                ))}
              </select>
            </div>
            <div className="col-md-4">
              <label htmlFor="gen-cleaning" className="form-label small fw-semibold">
                Optional Cleaning Run
              </label>
              <select
                id="gen-cleaning"
                className="form-select form-select-sm"
                value={genCleaningRunId}
                onChange={(e) => {
                  setGenCleaningRunId(e.target.value);
                  setRecResult(null);
                }}
              >
                <option value="">Base analytical parquet</option>
                {cleaningRuns
                  .filter(
                    (cr) =>
                      !genVersionId ||
                      cr.source_version_id === genVersionId ||
                      cr.dataset_version_id === genVersionId,
                  )
                  .map((cr) => (
                    <option key={cr.id} value={cr.id}>
                      Cleaned ({cr.rows_affected ?? 0} rows affected)
                    </option>
                  ))}
              </select>
            </div>
            <div className="col-md-5">
              <label htmlFor="gen-name" className="form-label small fw-semibold">
                Generated Dashboard Name *
              </label>
              <input
                id="gen-name"
                type="text"
                required
                minLength={2}
                className="form-control form-control-sm"
                placeholder="Executive Overview"
                value={genName}
                onChange={(e) => setGenName(e.target.value)}
              />
            </div>
            <div className="col-md-5">
              <label htmlFor="gen-desc" className="form-label small fw-semibold">
                Description
              </label>
              <input
                id="gen-desc"
                type="text"
                className="form-control form-control-sm"
                value={genDesc}
                onChange={(e) => setGenDesc(e.target.value)}
              />
            </div>
            <div className="col-md-2">
              <label htmlFor="gen-max" className="form-label small fw-semibold">
                Max Widgets
              </label>
              <input
                id="gen-max"
                type="number"
                min={1}
                max={24}
                className="form-control form-control-sm"
                value={genMaxWidgets}
                onChange={(e) => setGenMaxWidgets(e.target.value)}
              />
            </div>
          </div>

          <div className="d-flex flex-wrap justify-content-end gap-2 mt-3">
            <button
              type="button"
              className="btn btn-outline-primary btn-sm"
              disabled={!genDatasetId || !genVersionId || loadingRec}
              onClick={handleRecommendPreview}
            >
              {loadingRec ? 'Recommending...' : 'Preview Recommended Widgets'}
            </button>
            <button
              type="submit"
              className="btn btn-primary btn-sm"
              disabled={!genDatasetId || !genVersionId || generating}
            >
              {generating ? 'Generating...' : 'Generate Draft Dashboard'}
            </button>
          </div>

          {recResult && (
            <div className="mt-3 pt-3 border-top">
              <div className="d-flex justify-content-between align-items-center mb-2">
                <span className="small fw-semibold">
                  Backend Recommendations ({recResult.recommendations?.length ?? 0} widgets across{' '}
                  {recResult.sections_available?.join(', ') || 'available sections'})
                </span>
                {!recResult.can_generate && (
                  <StatusBadge status="warning" label="Insufficient Schema" />
                )}
              </div>
              {recResult.warnings?.length > 0 && (
                <div className="alert alert-warning small py-2">
                  {recResult.warnings.map((w, i) => (
                    <div key={i}>{w}</div>
                  ))}
                </div>
              )}
              <div className="row g-2">
                {(recResult.recommendations || []).map((rec, i) => (
                  <div key={i} className="col-md-6">
                    <div className="surface-subtle border rounded p-2 small">
                      <div className="d-flex justify-content-between gap-2">
                        <strong>{rec.title}</strong>
                        <span className="badge text-bg-light border">
                          {rec.widget_type}
                          {rec.chart_type ? `:${rec.chart_type}` : ''}
                        </span>
                      </div>
                      <div className="text-secondary mt-1">{rec.reason}</div>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </form>
      )}

      {canEdit && dupTarget && (
        <form onSubmit={handleDuplicateConfirm} className="surface-card p-3 border-primary">
          <h2 className="h6 fw-bold mb-2">Duplicate &ldquo;{dupTarget.name}&rdquo;</h2>
          <div className="row g-2 align-items-end">
            <div className="col-md-6">
              <label htmlFor="dup-dash-name" className="form-label small fw-semibold mb-1">
                New Draft Dashboard Name *
              </label>
              <input
                id="dup-dash-name"
                type="text"
                required
                minLength={2}
                className="form-control form-control-sm"
                value={dupName}
                onChange={(e) => setDupName(e.target.value)}
              />
            </div>
            <div className="col-auto d-flex gap-2">
              <button
                type="button"
                className="btn btn-outline-secondary btn-sm"
                onClick={() => setDupTarget(null)}
              >
                Cancel
              </button>
              <button type="submit" className="btn btn-primary btn-sm" disabled={duplicating}>
                {duplicating ? 'Duplicating...' : 'Confirm Duplicate'}
              </button>
            </div>
          </div>
        </form>
      )}

      <SearchFilterBar
        search={search}
        onSearchChange={(val) => {
          setSearch(val);
          setOffset(0);
        }}
        searchLabel="Search Dashboards"
        searchPlaceholder="Search by name or description..."
        filters={[
          {
            id: 'dash-status-filter',
            label: 'Status',
            value: statusFilter,
            onChange: (val) => {
              setStatusFilter(val);
              setOffset(0);
            },
            options: [
              { value: '', label: 'All Statuses' },
              { value: 'DRAFT', label: 'DRAFT' },
              { value: 'PUBLISHED', label: 'PUBLISHED' },
              { value: 'ARCHIVED', label: 'ARCHIVED' },
            ],
          },
        ]}
        onReset={() => {
          setSearch('');
          setStatusFilter('');
          setOffset(0);
        }}
      />

      {viewMode === 'cards' && !loading && dashboards.items.length > 0 ? (
        <div className="item-card-grid mb-3">
          {dashboards.items.map((row) => (
            <div key={row.id} className="item-card">
              <div className="d-flex justify-content-between align-items-start gap-2">
                <Link
                  to={`/dashboards/${row.id}/view`}
                  className="h6 fw-bold text-decoration-none text-dark mb-0"
                >
                  {row.name}
                </Link>
                <StatusBadge status={row.status} />
              </div>
              <p className="small text-secondary mb-0 flex-grow-1">
                {row.description || 'Interactive live analytics dashboard.'}
              </p>
              <div className="small text-muted font-mono">
                v{row.version_number}
                {row.published_revision_number != null
                  ? ` · Rev #${row.published_revision_number} live`
                  : ' · Draft'}
              </div>
              <div className="d-flex flex-wrap gap-1 pt-2 border-top">
                <Link to={`/dashboards/${row.id}/view`} className="btn btn-teal btn-sm">
                  {isViewer ? 'Open Live Viewer' : 'Live View'}
                </Link>
                {canEdit && (
                  <>
                    <Link
                      to={`/dashboards/${row.id}/builder`}
                      className="btn btn-outline-secondary btn-sm"
                    >
                      Builder
                    </Link>
                    <Link
                      to={`/dashboards/${row.id}/sharing`}
                      className="btn btn-outline-secondary btn-sm"
                    >
                      Share
                    </Link>
                  </>
                )}
              </div>
            </div>
          ))}
        </div>
      ) : (
        <DataTable
          columns={columns}
          rows={dashboards.items}
          loading={loading}
          sortBy={sortBy}
          sortOrder={sortOrder}
          onSort={handleSort}
          emptyTitle="No dashboards in this project yet"
          emptyDescription={
            isViewer
              ? 'Published dashboards will appear here once shared by your team.'
              : 'Create a blank dashboard or let the engine auto-generate one from a verified dataset version.'
          }
        />
      )}

      <PaginationControls
        total={dashboards.total}
        limit={dashboards.limit}
        offset={dashboards.offset}
        onPageChange={setOffset}
      />

      <ConfirmDialog
        open={Boolean(archiveTarget)}
        title="Archive Dashboard"
        message={`Archive "${archiveTarget?.name}"?`}
        consequences={[
          'Archived dashboards become read-only historical records.',
          'Published revision snapshots remain preserved for audit lineage.',
        ]}
        confirmLabel={archiving ? 'Archiving...' : 'Archive Dashboard'}
        loading={archiving}
        onConfirm={handleArchiveConfirm}
        onCancel={() => setArchiveTarget(null)}
      />
    </div>
  );
}
