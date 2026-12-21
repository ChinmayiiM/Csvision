import { useCallback, useEffect, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { isCanceledError } from '../../api/client';
import { getDashboard } from '../../api/dashboardsApi';
import {
  createDashboardShare,
  listDashboardShares,
  revokeDashboardShare,
} from '../../api/sharesApi';
import { Breadcrumbs } from '../../components/Breadcrumbs';
import { ConfirmDialog } from '../../components/ConfirmDialog';
import { DataTable } from '../../components/DataTable';
import { ErrorAlert } from '../../components/ErrorAlert';
import { LoadingSpinner } from '../../components/LoadingSpinner';
import { PageHeader } from '../../components/PageHeader';
import { PaginationControls } from '../../components/PaginationControls';
import { StatusBadge } from '../../components/StatusBadge';
import { useToast } from '../../context/ToastContext';
import { useLatestRequest } from '../../hooks/useLatestRequest';
import { formatDateTime } from '../../utils/formatters';

export function DashboardSharingPage() {
  const { dashboardId } = useParams();
  const { notifySuccess, notifyError } = useToast();

  const [dashboard, setDashboard] = useState(null);
  const [shares, setShares] = useState({ items: [], total: 0, limit: 20, offset: 0 });
  const [statusFilter, setStatusFilter] = useState('');
  const [offset, setOffset] = useState(0);

  // Create Share link state
  const [label, setLabel] = useState('');
  const [expiresInHours, setExpiresInHours] = useState(168);
  const [maxAccesses, setMaxAccesses] = useState('');
  const [allowExports, setAllowExports] = useState(false);

  // One-time returned raw capability token (in React state only — NEVER persisted to web storage)
  const [createdShareBanner, setCreatedShareBanner] = useState(null);

  const [revokeTarget, setRevokeTarget] = useState(null);
  const [creating, setCreating] = useState(false);
  const [revoking, setRevoking] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const { begin: beginLoad, cancel: cancelLoad } = useLatestRequest();

  const loadData = useCallback(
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
        const [dashRes, sharesRes] = await Promise.all([
          getDashboard(dashboardId, { snapshot: 'auto' }, { signal }),
          listDashboardShares(
            dashboardId,
            { status: statusFilter || undefined, limit: 20, offset },
            { signal },
          ),
        ]);
        if (!isCurrent()) return;
        setDashboard(dashRes);
        setShares({
          items: sharesRes.items || [],
          total: sharesRes.meta?.total ?? (sharesRes.items || []).length,
          limit: sharesRes.meta?.limit ?? 20,
          offset: sharesRes.meta?.offset ?? offset,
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
    [beginLoad, cancelLoad, dashboardId, statusFilter, offset],
  );

  useEffect(() => {
    const controller = new AbortController();
    loadData({ signal: controller.signal });
    return () => controller.abort();
  }, [loadData]);

  const handleCreateShare = async (e) => {
    e.preventDefault();
    if (!dashboardId) return;
    setCreating(true);
    setError(null);
    try {
      const created = await createDashboardShare(dashboardId, {
        label: label.trim() || null,
        expires_in_hours: expiresInHours ? Number(expiresInHours) : null,
        max_accesses: maxAccesses ? Number(maxAccesses) : null,
        allow_exports: allowExports,
      });
      setCreatedShareBanner(created);
      setLabel('');
      notifySuccess('Share Link Created', 'Copy the one-time share URL below now.');
      loadData();
    } catch (err) {
      setError(err);
      notifyError('Failed Creating Share Link', err.message);
    } finally {
      setCreating(false);
    }
  };

  const handleRevokeConfirm = async () => {
    if (!revokeTarget) return;
    setRevoking(true);
    try {
      await revokeDashboardShare(dashboardId, revokeTarget.id);
      notifySuccess('Share Link Revoked', 'External access via that link is now disabled.');
      setRevokeTarget(null);
      loadData();
    } catch (err) {
      setError(err);
      notifyError('Revocation Failed', err.message);
    } finally {
      setRevoking(false);
    }
  };

  const handleCopyLink = async (token) => {
    const url = `${window.location.origin}/shared/dashboards/${encodeURIComponent(token)}`;
    try {
      await navigator.clipboard.writeText(url);
      notifySuccess('Copied Link', 'Share URL copied to clipboard.');
    } catch {
      notifyError('Copy Failed', 'Copy the URL manually from the banner.');
    }
  };

  const columns = [
    {
      key: 'label',
      label: 'Share Label',
      render: (row) => (
        <div>
          <div className="fw-semibold">{row.label || 'Untitled Share Link'}</div>
          <div className="small text-muted">
            Exports: {row.allow_exports ? 'Allowed' : 'Disabled'}
          </div>
        </div>
      ),
    },
    {
      key: 'status',
      label: 'Status',
      render: (row) => <StatusBadge status={row.status} />,
    },
    {
      key: 'access_count',
      label: 'Usage',
      render: (row) => (
        <span className="small">
          {row.access_count}
          {row.max_accesses != null ? ` / ${row.max_accesses} max` : ' views'}
        </span>
      ),
    },
    {
      key: 'expires_at',
      label: 'Expires',
      render: (row) => (
        <span className="small text-secondary">
          {row.expires_at ? formatDateTime(row.expires_at) : 'No expiry'}
        </span>
      ),
    },
    {
      key: 'actions',
      label: 'Actions',
      headerClassName: 'text-end',
      cellClassName: 'text-end',
      render: (row) =>
        row.status === 'ACTIVE' ? (
          <button
            type="button"
            className="btn btn-outline-danger btn-sm"
            onClick={() => setRevokeTarget(row)}
          >
            Revoke
          </button>
        ) : (
          <span className="small text-muted">Closed</span>
        ),
    },
  ];

  if (loading && !dashboard) {
    return (
      <div className="surface-card p-4">
        <LoadingSpinner label="Loading dashboard sharing settings..." />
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
            { label: 'Sharing' },
          ]}
        />
      )}

      <PageHeader
        title={`Share Links: ${dashboard?.name || ''}`}
        subtitle="Create revocable, published-revision-pinned read-only links. Tokens are never retrievable after creation."
        badges={dashboard && <StatusBadge status={dashboard.status} />}
        actions={
          dashboard && (
            <Link to={`/dashboards/${dashboard.id}/view`} className="btn btn-outline-primary btn-sm">
              View Dashboard
            </Link>
          )
        }
      />

      <ErrorAlert error={error} />

      {dashboard && dashboard.published_revision_id == null && (
        <div className="alert alert-warning small mb-0" role="alert">
          This dashboard has not been published yet. Only dashboards with a{' '}
          <strong>PUBLISHED</strong> revision snapshot can be shared externally.
        </div>
      )}

      {createdShareBanner && (
        <div className="alert alert-success" role="status">
          <div className="d-flex justify-content-between align-items-start gap-2 mb-2">
            <strong>One-Time Capability Link Created</strong>
            <button
              type="button"
              className="btn-close btn-sm"
              aria-label="Dismiss one-time share token"
              onClick={() => setCreatedShareBanner(null)}
            />
          </div>
          <p className="small mb-2">
            Store this URL securely now. The raw capability token cannot be retrieved from the backend again once dismissed.
          </p>
          <div className="d-flex flex-wrap align-items-center gap-2">
            <code className="bg-white border rounded px-2 py-1 small text-break">
              {`${window.location.origin}/shared/dashboards/${createdShareBanner.share_token}`}
            </code>
            <button
              type="button"
              className="btn btn-primary btn-sm"
              onClick={() => handleCopyLink(createdShareBanner.share_token)}
            >
              Copy Share URL
            </button>
            <Link
              to={`/shared/dashboards/${encodeURIComponent(createdShareBanner.share_token)}`}
              className="btn btn-outline-dark btn-sm"
            >
              Open Public View
            </Link>
          </div>
        </div>
      )}

      {/* Create Share Link Form */}
      <form onSubmit={handleCreateShare} className="surface-card p-3">
        <h2 className="h6 fw-bold mb-3">Mint Read-Only Share Link</h2>
        <div className="row g-3 align-items-end">
          <div className="col-md-4">
            <label htmlFor="share-label" className="form-label small fw-semibold mb-1">
              Label
            </label>
            <input
              id="share-label"
              type="text"
              maxLength={150}
              className="form-control form-control-sm"
              placeholder="Board Update Q4"
              value={label}
              onChange={(e) => setLabel(e.target.value)}
            />
          </div>
          <div className="col-md-2">
            <label htmlFor="share-exp-hours" className="form-label small fw-semibold mb-1">
              Expires In (Hours)
            </label>
            <input
              id="share-exp-hours"
              type="number"
              min={1}
              max={87600}
              className="form-control form-control-sm"
              value={expiresInHours}
              onChange={(e) => setExpiresInHours(e.target.value)}
            />
          </div>
          <div className="col-md-2">
            <label htmlFor="share-max-acc" className="form-label small fw-semibold mb-1">
              Max Views
            </label>
            <input
              id="share-max-acc"
              type="number"
              min={1}
              placeholder="Unlimited"
              className="form-control form-control-sm"
              value={maxAccesses}
              onChange={(e) => setMaxAccesses(e.target.value)}
            />
          </div>
          <div className="col-md-2">
            <label className="form-check small mb-1">
              <input
                type="checkbox"
                className="form-check-input"
                checked={allowExports}
                onChange={(e) => setAllowExports(e.target.checked)}
              />
              Allow bounded export
            </label>
          </div>
          <div className="col-md-2 text-end">
            <button
              type="submit"
              className="btn btn-primary btn-sm w-100"
              disabled={creating || dashboard?.published_revision_id == null}
            >
              {creating ? 'Creating...' : 'Create Share Link'}
            </button>
          </div>
        </div>
      </form>

      {/* Shares List */}
      <section className="surface-card p-3">
        <div className="d-flex justify-content-between align-items-center mb-3">
          <h2 className="h6 fw-bold mb-0">Existing Share Links</h2>
          <select
            aria-label="Filter shares by status"
            className="form-select form-select-sm w-auto"
            value={statusFilter}
            onChange={(e) => {
              setStatusFilter(e.target.value);
              setOffset(0);
            }}
          >
            <option value="">All Statuses</option>
            <option value="ACTIVE">ACTIVE</option>
            <option value="REVOKED">REVOKED</option>
            <option value="EXPIRED">EXPIRED</option>
            <option value="EXHAUSTED">EXHAUSTED</option>
          </select>
        </div>

        <DataTable
          columns={columns}
          rows={shares.items}
          emptyTitle="No share links created yet"
          emptyDescription="Mint a capability link above once this dashboard is published."
        />
        <PaginationControls
          total={shares.total}
          limit={shares.limit}
          offset={shares.offset}
          onPageChange={setOffset}
        />
      </section>

      <ConfirmDialog
        open={Boolean(revokeTarget)}
        title="Revoke Share Link"
        message={`Immediately revoke "${revokeTarget?.label || 'Share Link'}"?`}
        consequences={[
          'Anyone holding the external capability URL will immediately receive an access-revoked error.',
        ]}
        confirmLabel={revoking ? 'Revoking...' : 'Revoke Link'}
        loading={revoking}
        onConfirm={handleRevokeConfirm}
        onCancel={() => setRevokeTarget(null)}
      />
    </div>
  );
}
