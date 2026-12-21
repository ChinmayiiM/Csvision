import { useCallback, useEffect, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { isCanceledError } from '../../api/client';
import { createWorkspaceProject, listWorkspaceProjects } from '../../api/workspacesApi';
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

const PAGE_LIMIT = 15;

export function ProjectsPage() {
  const { workspaceId: routeWorkspaceId } = useParams();
  const {
    activeWorkspaceId,
    activeWorkspace,
    activeProjectId,
    isAdmin,
    isViewer,
    selectWorkspace,
    selectProject,
    refreshRoleContext,
    workspaceEpoch,
  } = useWorkspaceContext();
  const { notifySuccess, notifyError } = useToast();

  const effectiveWorkspaceId = routeWorkspaceId || activeWorkspaceId;

  const [items, setItems] = useState([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [sortBy, setSortBy] = useState('created_at');
  const [sortOrder, setSortOrder] = useState('desc');
  const [viewMode, setViewMode] = useState('cards');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const { begin: beginLoad, cancel: cancelLoad } = useLatestRequest();

  const [showCreate, setShowCreate] = useState(false);
  const [projName, setProjName] = useState('');
  const [projSlug, setProjSlug] = useState('');
  const [projDesc, setProjDesc] = useState('');
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState(null);

  useEffect(() => {
    if (routeWorkspaceId && routeWorkspaceId !== activeWorkspaceId) {
      selectWorkspace(routeWorkspaceId);
    }
  }, [routeWorkspaceId, activeWorkspaceId, selectWorkspace]);

  useEffect(() => {
    setItems([]);
    setTotal(0);
    setOffset(0);
    setError(null);
  }, [effectiveWorkspaceId, workspaceEpoch]);

  const loadProjects = useCallback(
    async ({ signal: externalSignal } = {}) => {
      if (!effectiveWorkspaceId) {
        cancelLoad();
        setItems([]);
        setTotal(0);
        setLoading(false);
        return;
      }
      const { signal, isCurrent, cleanup } = beginLoad(externalSignal);
      setLoading(true);
      setError(null);
      try {
        const res = await listWorkspaceProjects(
          effectiveWorkspaceId,
          {
            search: search.trim() || undefined,
            status: statusFilter || undefined,
            sort_by: sortBy,
            sort_order: sortOrder,
            limit: PAGE_LIMIT,
            offset,
          },
          { signal },
        );
        if (!isCurrent()) {
          return;
        }
        setItems(res.items || []);
        setTotal(res.meta?.total ?? 0);
      } catch (err) {
        if (isCurrent() && !isCanceledError(err)) {
          setError(err);
        }
      } finally {
        cleanup();
        if (isCurrent()) {
          setLoading(false);
        }
      }
    },
    [beginLoad, cancelLoad, effectiveWorkspaceId, search, statusFilter, sortBy, sortOrder, offset],
  );

  useEffect(() => {
    const controller = new AbortController();
    loadProjects({ signal: controller.signal });
    return () => controller.abort();
  }, [loadProjects]);

  const handleSort = (columnKey) => {
    setOffset(0);
    if (sortBy === columnKey) {
      setSortOrder((prev) => (prev === 'asc' ? 'desc' : 'asc'));
    } else {
      setSortBy(columnKey);
      setSortOrder('asc');
    }
  };

  const handleCreateProject = async (e) => {
    e.preventDefault();
    if (creating || !effectiveWorkspaceId) {
      return;
    }
    setCreating(true);
    setCreateError(null);
    try {
      const created = await createWorkspaceProject(effectiveWorkspaceId, {
        name: projName.trim(),
        ...(projSlug.trim() ? { slug: projSlug.trim() } : {}),
        ...(projDesc.trim() ? { description: projDesc.trim() } : {}),
      });
      selectProject(created.id);
      notifySuccess('Project Created', `"${created.name}" is ready in this workspace.`);
      setProjName('');
      setProjSlug('');
      setProjDesc('');
      setShowCreate(false);
      await Promise.all([loadProjects(), refreshRoleContext()]);
    } catch (err) {
      setCreateError(err);
      notifyError('Unable to Create Project', err.message);
    } finally {
      setCreating(false);
    }
  };

  const columns = [
    {
      key: 'name',
      label: 'Project',
      sortKey: 'name',
      render: (p) => (
        <div>
          <Link
            to={`/projects/${p.id}`}
            onClick={() => selectProject(p.id)}
            className="fw-semibold text-decoration-none"
          >
            {p.name}
          </Link>
          <div className="text-muted small font-mono">{p.slug}</div>
        </div>
      ),
    },
    {
      key: 'description',
      label: 'Description',
      render: (p) => <span className="text-secondary">{p.description || 'No description'}</span>,
    },
    {
      key: 'status',
      label: 'Status',
      render: (p) => <StatusBadge status={p.status} label={p.status} />,
    },
    {
      key: 'updated_at',
      label: 'Updated',
      sortKey: 'updated_at',
      render: (p) => <span className="text-secondary">{formatDateTime(p.updated_at)}</span>,
    },
    {
      key: 'actions',
      label: 'Actions',
      headerClassName: 'text-end',
      cellClassName: 'text-end',
      render: (p) => (
        <div className="d-inline-flex gap-2">
          {!isViewer && (
            <Link
              to={`/projects/${p.id}/datasets`}
              onClick={() => selectProject(p.id)}
              className={`btn btn-sm ${
                p.id === activeProjectId ? 'btn-teal' : 'btn-outline-secondary'
              }`}
            >
              Datasets
            </Link>
          )}
          <Link
            to={`/projects/${p.id}`}
            onClick={() => selectProject(p.id)}
            className="btn btn-outline-primary btn-sm"
          >
            {isAdmin ? 'Roles & Settings' : 'Open'}
          </Link>
        </div>
      ),
    },
  ];

  return (
    <div className="container-fluid px-0">
      <PageHeader
        hero
        title={isAdmin ? 'Projects & Roles' : 'Projects'}
        subtitle={
          activeWorkspace
            ? isAdmin
              ? `Create projects and assign ADMIN, EDITOR, or VIEWER roles inside "${activeWorkspace.name}".`
              : `Accessible projects inside "${activeWorkspace.name}".`
            : 'Create or select a workspace to get started.'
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
            {isAdmin && effectiveWorkspaceId && (
              <button
                type="button"
                className="btn btn-light btn-sm fw-semibold"
                onClick={() => setShowCreate((prev) => !prev)}
              >
                {showCreate ? 'Cancel' : '+ New Project'}
              </button>
            )}
          </div>
        }
      />

      {!effectiveWorkspaceId ? (
        <EmptyState
          title="No Workspace Selected"
          description="Create or choose a workspace before managing projects and roles."
          action={
            isAdmin ? (
              <Link to="/workspaces" className="btn btn-teal btn-sm">
                Go to Workspaces &amp; Team
              </Link>
            ) : null
          }
        />
      ) : (
        <>
          {isAdmin && showCreate && (
            <div className="surface-card p-3 mb-4">
              <h2 className="h6 fw-bold mb-3">Create Project</h2>
              <ErrorAlert title="Project Creation Failed" error={createError} />
              <form onSubmit={handleCreateProject} className="row g-3">
                <div className="col-md-4">
                  <label htmlFor="proj-create-name" className="form-label small fw-semibold">
                    Project Name <span className="text-danger">*</span>
                  </label>
                  <input
                    id="proj-create-name"
                    type="text"
                    required
                    minLength={2}
                    maxLength={150}
                    className="form-control form-control-sm"
                    placeholder="e.g. Regional KPIs"
                    value={projName}
                    onChange={(e) => setProjName(e.target.value)}
                  />
                </div>
                <div className="col-md-3">
                  <label htmlFor="proj-create-slug" className="form-label small fw-semibold">
                    Slug (optional)
                  </label>
                  <input
                    id="proj-create-slug"
                    type="text"
                    minLength={2}
                    maxLength={80}
                    className="form-control form-control-sm font-mono"
                    placeholder="regional-kpis"
                    value={projSlug}
                    onChange={(e) => setProjSlug(e.target.value)}
                  />
                </div>
                <div className="col-md-5">
                  <label htmlFor="proj-create-desc" className="form-label small fw-semibold">
                    Description
                  </label>
                  <input
                    id="proj-create-desc"
                    type="text"
                    maxLength={2000}
                    className="form-control form-control-sm"
                    placeholder="Structured CSV dataset workspace"
                    value={projDesc}
                    onChange={(e) => setProjDesc(e.target.value)}
                  />
                </div>
                <div className="col-12 d-flex justify-content-end gap-2">
                  <button
                    type="button"
                    className="btn btn-outline-secondary btn-sm"
                    disabled={creating}
                    onClick={() => setShowCreate(false)}
                  >
                    Close
                  </button>
                  <button type="submit" className="btn btn-teal btn-sm" disabled={creating}>
                    {creating ? 'Creating...' : 'Create Project'}
                  </button>
                </div>
              </form>
            </div>
          )}

          <ErrorAlert error={error} onRetry={() => loadProjects()} />

          <SearchFilterBar
            search={search}
            searchLabel="Search Projects"
            searchPlaceholder="Filter accessible projects..."
            onSearchChange={(val) => {
              setOffset(0);
              setSearch(val);
            }}
            filters={[
              {
                id: 'proj-status-filter',
                label: 'Status',
                value: statusFilter,
                onChange: (val) => {
                  setOffset(0);
                  setStatusFilter(val);
                },
                options: [
                  { value: '', label: 'All statuses' },
                  { value: 'active', label: 'Active' },
                  { value: 'archived', label: 'Archived' },
                ],
              },
            ]}
            onReset={() => {
              setSearch('');
              setStatusFilter('');
              setOffset(0);
            }}
          />

          {viewMode === 'cards' && !loading && items.length > 0 ? (
            <div className="item-card-grid mb-3">
              {items.map((p) => (
                <div key={p.id} className="item-card">
                  <div className="d-flex justify-content-between align-items-start gap-2">
                    <div className="min-w-0">
                      <Link
                        to={`/projects/${p.id}`}
                        onClick={() => selectProject(p.id)}
                        className="h6 fw-bold text-decoration-none text-dark d-block mb-0"
                      >
                        {p.name}
                      </Link>
                      <span className="small text-muted font-mono">{p.slug}</span>
                    </div>
                    <StatusBadge status={p.status} label={p.status} />
                  </div>
                  <p className="small text-secondary mb-0 flex-grow-1">
                    {p.description || 'Analytics project workspace.'}
                  </p>
                  <div className="d-flex flex-wrap gap-2 pt-2 border-top">
                    {!isViewer && (
                      <Link
                        to={`/projects/${p.id}/datasets`}
                        onClick={() => selectProject(p.id)}
                        className="btn btn-outline-secondary btn-sm"
                      >
                        CSV Datasets
                      </Link>
                    )}
                    <Link
                      to={`/projects/${p.id}/dashboards`}
                      onClick={() => selectProject(p.id)}
                      className="btn btn-outline-secondary btn-sm"
                    >
                      Dashboards
                    </Link>
                    <Link
                      to={`/projects/${p.id}`}
                      onClick={() => selectProject(p.id)}
                      className="btn btn-teal btn-sm ms-auto"
                    >
                      {isAdmin ? 'Roles & Settings' : 'Open'}
                    </Link>
                  </div>
                </div>
              ))}
            </div>
          ) : (
            <DataTable
              columns={columns}
              rows={items}
              loading={loading}
              sortBy={sortBy}
              sortOrder={sortOrder}
              onSort={handleSort}
              caption="Workspace analytics projects"
              emptyTitle="No accessible projects found"
              emptyDescription="Only projects you are authorized to access in this workspace appear here."
              emptyAction={
                isAdmin ? (
                  <button
                    type="button"
                    className="btn btn-teal btn-sm"
                    onClick={() => setShowCreate(true)}
                  >
                    Create Project
                  </button>
                ) : null
              }
            />
          )}

          <PaginationControls
            total={total}
            limit={PAGE_LIMIT}
            offset={offset}
            onPageChange={setOffset}
          />
        </>
      )}
    </div>
  );
}
