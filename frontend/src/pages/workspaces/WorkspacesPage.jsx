import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { isCanceledError } from '../../api/client';
import { createWorkspace, listWorkspaces } from '../../api/workspacesApi';
import { DataTable } from '../../components/DataTable';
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

export function WorkspacesPage() {
  const { activeWorkspaceId, selectWorkspace, refreshWorkspaces } = useWorkspaceContext();
  const { notifySuccess, notifyError } = useToast();

  const [items, setItems] = useState([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [sortBy, setSortBy] = useState('created_at');
  const [sortOrder, setSortOrder] = useState('desc');
  const [viewMode, setViewMode] = useState('cards');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const { begin: beginLoad } = useLatestRequest();

  const [showCreate, setShowCreate] = useState(false);
  const [nameInput, setNameInput] = useState('');
  const [slugInput, setSlugInput] = useState('');
  const [descInput, setDescInput] = useState('');
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState(null);

  const loadWorkspaces = useCallback(
    async ({ signal: externalSignal } = {}) => {
      const { signal, isCurrent, cleanup } = beginLoad(externalSignal);
      setLoading(true);
      setError(null);
      try {
        const res = await listWorkspaces(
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
    [beginLoad, search, statusFilter, sortBy, sortOrder, offset],
  );

  useEffect(() => {
    const controller = new AbortController();
    loadWorkspaces({ signal: controller.signal });
    return () => controller.abort();
  }, [loadWorkspaces]);

  const handleSort = (columnKey) => {
    setOffset(0);
    if (sortBy === columnKey) {
      setSortOrder((prev) => (prev === 'asc' ? 'desc' : 'asc'));
    } else {
      setSortBy(columnKey);
      setSortOrder('asc');
    }
  };

  const handleCreateSubmit = async (e) => {
    e.preventDefault();
    if (creating) {
      return;
    }
    setCreating(true);
    setCreateError(null);
    try {
      const payload = {
        name: nameInput.trim(),
        ...(slugInput.trim() ? { slug: slugInput.trim() } : {}),
        ...(descInput.trim() ? { description: descInput.trim() } : {}),
      };
      const created = await createWorkspace(payload);
      notifySuccess('Workspace Created', `Switched active tenant to "${created.name}".`);
      setNameInput('');
      setSlugInput('');
      setDescInput('');
      setShowCreate(false);
      await refreshWorkspaces();
      selectWorkspace(created.id);
      await loadWorkspaces();
    } catch (err) {
      setCreateError(err);
      notifyError('Unable to Create Workspace', err.message);
    } finally {
      setCreating(false);
    }
  };

  const columns = [
    {
      key: 'name',
      label: 'Workspace',
      sortKey: 'name',
      render: (row) => (
        <div>
          <Link to={`/workspaces/${row.id}`} className="fw-semibold text-decoration-none">
            {row.name}
          </Link>
          <div className="text-muted small font-mono">{row.slug}</div>
        </div>
      ),
    },
    {
      key: 'description',
      label: 'Description',
      render: (row) => (
        <span className="text-secondary">{row.description || 'No description'}</span>
      ),
    },
    {
      key: 'status',
      label: 'Status',
      render: (row) => <StatusBadge status={row.status} label={row.status} />,
    },
    {
      key: 'created_at',
      label: 'Created',
      sortKey: 'created_at',
      render: (row) => <span className="text-secondary">{formatDateTime(row.created_at)}</span>,
    },
    {
      key: 'actions',
      label: 'Actions',
      headerClassName: 'text-end',
      cellClassName: 'text-end',
      render: (row) => {
        const isCurrent = row.id === activeWorkspaceId;
        return (
          <div className="d-inline-flex gap-2">
            <button
              type="button"
              className={`btn btn-sm ${isCurrent ? 'btn-teal' : 'btn-outline-secondary'}`}
              disabled={isCurrent}
              onClick={() => {
                selectWorkspace(row.id);
                notifySuccess('Active Workspace Updated', `Selected "${row.name}".`);
              }}
            >
              {isCurrent ? 'Active' : 'Select'}
            </button>
            <Link to={`/workspaces/${row.id}`} className="btn btn-outline-primary btn-sm">
              Manage Team
            </Link>
          </div>
        );
      },
    },
  ];

  return (
    <div className="container-fluid px-0">
      <PageHeader
        hero
        title="Workspaces & Team"
        subtitle="Manage tenant boundaries, add team members by email, switch OWNER/MEMBER roles inline, or remove access."
        actions={
          <div className="d-flex flex-wrap gap-2">
            <div className="btn-group btn-group-sm" role="group" aria-label="View mode">
              <button
                type="button"
                className={`btn ${viewMode === 'cards' ? 'btn-light' : 'btn-outline-light'}`}
                onClick={() => setViewMode('cards')}
              >
                Cards
              </button>
              <button
                type="button"
                className={`btn ${viewMode === 'table' ? 'btn-light' : 'btn-outline-light'}`}
                onClick={() => setViewMode('table')}
              >
                Table
              </button>
            </div>
            <button
              type="button"
              className="btn btn-light btn-sm fw-semibold"
              onClick={() => setShowCreate((prev) => !prev)}
            >
              {showCreate ? 'Cancel' : '+ New Workspace'}
            </button>
          </div>
        }
      />

      {showCreate && (
        <div className="surface-card p-3 mb-4">
          <h2 className="h6 fw-bold mb-3">Create Workspace</h2>
          <ErrorAlert title="Creation Failed" error={createError} />
          <form onSubmit={handleCreateSubmit} className="row g-3">
            <div className="col-md-5">
              <label htmlFor="ws-create-name" className="form-label small fw-semibold">
                Workspace Name <span className="text-danger">*</span>
              </label>
              <input
                id="ws-create-name"
                type="text"
                required
                minLength={2}
                maxLength={120}
                className="form-control form-control-sm"
                placeholder="e.g. Acme Analytics"
                value={nameInput}
                onChange={(e) => setNameInput(e.target.value)}
              />
            </div>
            <div className="col-md-3">
              <label htmlFor="ws-create-slug" className="form-label small fw-semibold">
                Slug (optional)
              </label>
              <input
                id="ws-create-slug"
                type="text"
                minLength={2}
                maxLength={80}
                className="form-control form-control-sm font-mono"
                placeholder="acme-analytics"
                value={slugInput}
                onChange={(e) => setSlugInput(e.target.value)}
              />
            </div>
            <div className="col-md-4">
              <label htmlFor="ws-create-desc" className="form-label small fw-semibold">
                Description
              </label>
              <input
                id="ws-create-desc"
                type="text"
                maxLength={2000}
                className="form-control form-control-sm"
                placeholder="Organization analytics workspace"
                value={descInput}
                onChange={(e) => setDescInput(e.target.value)}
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
                {creating ? 'Creating...' : 'Create Workspace'}
              </button>
            </div>
          </form>
        </div>
      )}

      <ErrorAlert error={error} onRetry={() => loadWorkspaces()} />

      <SearchFilterBar
        search={search}
        searchLabel="Search Workspaces"
        searchPlaceholder="Filter by name or slug..."
        onSearchChange={(val) => {
          setOffset(0);
          setSearch(val);
        }}
        filters={[
          {
            id: 'ws-status-filter',
            label: 'Status',
            value: statusFilter,
            onChange: (val) => {
              setOffset(0);
              setStatusFilter(val);
            },
            options: [
              { value: '', label: 'All statuses' },
              { value: 'active', label: 'Active' },
              { value: 'suspended', label: 'Suspended' },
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
          {items.map((row) => {
            const isCurrent = row.id === activeWorkspaceId;
            return (
              <div key={row.id} className="item-card">
                <div className="d-flex justify-content-between align-items-start gap-2">
                  <div className="min-w-0">
                    <Link to={`/workspaces/${row.id}`} className="h6 fw-bold text-decoration-none text-dark d-block mb-0">
                      {row.name}
                    </Link>
                    <span className="small text-muted font-mono">{row.slug}</span>
                  </div>
                  <StatusBadge status={row.status} label={row.status} />
                </div>
                <p className="small text-secondary mb-0 flex-grow-1">
                  {row.description || 'Multi-tenant analytics workspace.'}
                </p>
                <div className="d-flex flex-wrap justify-content-between align-items-center gap-2 pt-2 border-top">
                  <span className="small text-muted">{formatDateTime(row.created_at)}</span>
                  <div className="d-flex gap-2">
                    <button
                      type="button"
                      className={`btn btn-sm ${isCurrent ? 'btn-teal' : 'btn-outline-secondary'}`}
                      disabled={isCurrent}
                      onClick={() => {
                        selectWorkspace(row.id);
                        notifySuccess('Active Workspace Updated', `Selected "${row.name}".`);
                      }}
                    >
                      {isCurrent ? 'Active' : 'Select'}
                    </button>
                    <Link to={`/workspaces/${row.id}`} className="btn btn-outline-primary btn-sm">
                      Manage Team
                    </Link>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      ) : (
        <DataTable
          columns={columns}
          rows={items}
          loading={loading}
          sortBy={sortBy}
          sortOrder={sortOrder}
          onSort={handleSort}
          caption="Accessible workspaces"
          emptyTitle="No workspaces found"
          emptyDescription="Create a workspace to organize projects and invite team members."
          emptyAction={
            <button type="button" className="btn btn-teal btn-sm" onClick={() => setShowCreate(true)}>
              Create First Workspace
            </button>
          }
        />
      )}

      <PaginationControls
        total={total}
        limit={PAGE_LIMIT}
        offset={offset}
        onPageChange={setOffset}
      />
    </div>
  );
}
