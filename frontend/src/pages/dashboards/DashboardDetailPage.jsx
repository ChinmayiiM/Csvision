import { useCallback, useEffect, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { isCanceledError } from '../../api/client';
import {
  archiveDashboard,
  duplicateDashboard,
  getDashboard,
  getDashboardRevision,
  listDashboardRevisions,
  publishDashboard,
  unpublishDashboard,
} from '../../api/dashboardsApi';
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

export function DashboardDetailPage() {
  const { dashboardId } = useParams();
  const navigate = useNavigate();
  const { notifySuccess, notifyError } = useToast();

  const [dashboard, setDashboard] = useState(null);
  const [revisions, setRevisions] = useState({ items: [], total: 0, limit: 20, offset: 0 });
  const [selectedRevision, setSelectedRevision] = useState(null);
  const [revOffset, setRevOffset] = useState(0);

  const [publishSummary, setPublishSummary] = useState('Published verified dashboard snapshot');
  const [dupName, setDupName] = useState('');
  const [showDup, setShowDup] = useState(false);
  const [confirmArchive, setConfirmArchive] = useState(false);

  const [loading, setLoading] = useState(true);
  const [busyAction, setBusyAction] = useState('');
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
        const [dashRes, revsRes] = await Promise.all([
          getDashboard(dashboardId, { snapshot: 'auto' }, { signal }),
          listDashboardRevisions(dashboardId, { limit: 20, offset: revOffset }, { signal }),
        ]);
        if (!isCurrent()) return;
        setDashboard(dashRes);
        setRevisions({
          items: revsRes.items || [],
          total: revsRes.meta?.total ?? (revsRes.items || []).length,
          limit: revsRes.meta?.limit ?? 20,
          offset: revsRes.meta?.offset ?? revOffset,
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
    [beginLoad, cancelLoad, dashboardId, revOffset],
  );

  useEffect(() => {
    const controller = new AbortController();
    loadData({ signal: controller.signal });
    return () => controller.abort();
  }, [loadData]);

  const handlePublish = async () => {
    if (!dashboard) return;
    setBusyAction('publish');
    setError(null);
    try {
      const updated = await publishDashboard(dashboard.id, {
        change_summary: publishSummary.trim() || 'Published dashboard snapshot',
        expected_version: dashboard.version_number,
      });
      setDashboard(updated);
      notifySuccess(
        'Dashboard Published',
        `Revision #${updated.published_revision_number} is now live for Viewers.`,
      );
      loadData();
    } catch (err) {
      setError(err);
      notifyError('Publish Failed', err.message);
    } finally {
      setBusyAction('');
    }
  };

  const handleUnpublish = async () => {
    if (!dashboard) return;
    setBusyAction('unpublish');
    setError(null);
    try {
      const updated = await unpublishDashboard(dashboard.id, {
        expected_version: dashboard.version_number,
      });
      setDashboard(updated);
      notifySuccess('Dashboard Unpublished', 'Dashboard returned cleanly to DRAFT status.');
      loadData();
    } catch (err) {
      setError(err);
      notifyError('Unpublish Failed', err.message);
    } finally {
      setBusyAction('');
    }
  };

  const handleDuplicate = async (e) => {
    e.preventDefault();
    if (!dupName.trim()) return;
    setBusyAction('duplicate');
    try {
      const copy = await duplicateDashboard(dashboard.id, { name: dupName.trim() });
      notifySuccess('Dashboard Duplicated', `Created copy '${copy.name}'.`);
      navigate(`/dashboards/${copy.id}`);
    } catch (err) {
      setError(err);
      notifyError('Duplicate Failed', err.message);
    } finally {
      setBusyAction('');
    }
  };

  const handleArchive = async () => {
    if (!dashboard) return;
    setBusyAction('archive');
    try {
      await archiveDashboard(dashboard.id, { expected_version: dashboard.version_number });
      notifySuccess('Dashboard Archived', `'${dashboard.name}' archived.`);
      setConfirmArchive(false);
      loadData();
    } catch (err) {
      setError(err);
      notifyError('Archive Failed', err.message);
    } finally {
      setBusyAction('');
    }
  };

  const handleInspectRevision = async (rev) => {
    setBusyAction(`rev-${rev.id}`);
    try {
      const detail = await getDashboardRevision(dashboardId, rev.id);
      setSelectedRevision(detail);
    } catch (err) {
      setError(err);
    } finally {
      setBusyAction('');
    }
  };

  if (loading && !dashboard) {
    return (
      <div className="surface-card p-4">
        <LoadingSpinner label="Loading dashboard metadata & revisions..." />
      </div>
    );
  }

  const revColumns = [
    {
      key: 'revision_number',
      label: 'Revision',
      render: (row) => (
        <div className="d-flex align-items-center gap-2">
          <span className="fw-bold">#{row.revision_number}</span>
          {row.is_published_snapshot && <StatusBadge status="published" label="Published" />}
        </div>
      ),
    },
    { key: 'change_summary', label: 'Summary' },
    {
      key: 'widgets',
      label: 'Widgets',
      render: (row) => <span>{Array.isArray(row.widgets_snapshot) ? row.widgets_snapshot.length : 0}</span>,
    },
    {
      key: 'created_at',
      label: 'Created',
      render: (row) => <span className="small text-secondary">{formatDateTime(row.created_at)}</span>,
    },
    {
      key: 'actions',
      label: 'Snapshot',
      headerClassName: 'text-end',
      cellClassName: 'text-end',
      render: (row) => (
        <button
          type="button"
          className="btn btn-outline-primary btn-sm"
          disabled={busyAction === `rev-${row.id}`}
          onClick={() => handleInspectRevision(row)}
        >
          {busyAction === `rev-${row.id}` ? 'Loading...' : 'Inspect Snapshot'}
        </button>
      ),
    },
  ];

  return (
    <div className="d-flex flex-column gap-3">
      {dashboard && (
        <Breadcrumbs
          items={[
            { label: 'Projects', to: '/projects' },
            { label: 'Dashboards', to: `/projects/${dashboard.project_id}/dashboards` },
            { label: dashboard.name },
          ]}
        />
      )}

      <PageHeader
        title={dashboard?.name || 'Dashboard'}
        subtitle={dashboard?.description || 'Dashboard governance, revisions, and snapshot control.'}
        badges={
          dashboard && (
            <>
              <StatusBadge status={dashboard.status} />
              <span className="badge text-bg-light border">Draft v{dashboard.version_number}</span>
              {dashboard.published_revision_number != null && (
                <span className="badge text-bg-light border text-success">
                  Live Revision #{dashboard.published_revision_number}
                </span>
              )}
            </>
          )
        }
        actions={
          dashboard && (
            <div className="d-flex flex-wrap gap-2">
              <Link to={`/dashboards/${dashboard.id}/view`} className="btn btn-primary btn-sm">
                Open Viewer
              </Link>
              {dashboard.status !== 'ARCHIVED' && (
                <Link to={`/dashboards/${dashboard.id}/builder`} className="btn btn-outline-primary btn-sm">
                  Open Builder
                </Link>
              )}
              <Link to={`/dashboards/${dashboard.id}/sharing`} className="btn btn-outline-secondary btn-sm">
                Manage Share Links
              </Link>
            </div>
          )
        }
      />

      <ErrorAlert error={error} onRetry={() => loadData()} />

      {dashboard && (
        <>
          <section className="surface-card p-3">
            <h2 className="h6 fw-bold mb-3">Publication &amp; Lifecycle Actions</h2>
            <div className="row g-3 align-items-end">
              <div className="col-12 col-md-5">
                <label htmlFor="pub-summary" className="form-label small fw-semibold mb-1">
                  Publish Change Summary
                </label>
                <input
                  id="pub-summary"
                  type="text"
                  className="form-control form-control-sm"
                  value={publishSummary}
                  onChange={(e) => setPublishSummary(e.target.value)}
                />
              </div>
              <div className="col-12 col-md-7 d-flex flex-wrap gap-2">
                {dashboard.status !== 'ARCHIVED' && (
                  <button
                    type="button"
                    className="btn btn-success btn-sm"
                    disabled={Boolean(busyAction)}
                    onClick={handlePublish}
                  >
                    {busyAction === 'publish' ? 'Publishing...' : 'Publish Snapshot'}
                  </button>
                )}
                {dashboard.status === 'PUBLISHED' && (
                  <button
                    type="button"
                    className="btn btn-outline-warning btn-sm"
                    disabled={Boolean(busyAction)}
                    onClick={handleUnpublish}
                  >
                    {busyAction === 'unpublish' ? 'Unpublishing...' : 'Unpublish to Draft'}
                  </button>
                )}
                <button
                  type="button"
                  className="btn btn-outline-secondary btn-sm"
                  onClick={() => {
                    setShowDup((s) => !s);
                    setDupName(`${dashboard.name} (Copy)`);
                  }}
                >
                  Duplicate Dashboard
                </button>
                {dashboard.status !== 'ARCHIVED' && (
                  <button
                    type="button"
                    className="btn btn-outline-danger btn-sm"
                    onClick={() => setConfirmArchive(true)}
                  >
                    Archive Dashboard
                  </button>
                )}
              </div>
            </div>

            {showDup && (
              <form onSubmit={handleDuplicate} className="row g-2 align-items-end mt-3 pt-3 border-top">
                <div className="col-md-5">
                  <label htmlFor="detail-dup-name" className="form-label small fw-semibold mb-1">
                    Duplicate Draft Name
                  </label>
                  <input
                    id="detail-dup-name"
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
                    onClick={() => setShowDup(false)}
                  >
                    Cancel
                  </button>
                  <button
                    type="submit"
                    className="btn btn-primary btn-sm"
                    disabled={busyAction === 'duplicate'}
                  >
                    Create Copy
                  </button>
                </div>
              </form>
            )}
          </section>

          <section className="surface-card p-3">
            <h2 className="h6 fw-bold mb-2">Revision History</h2>
            <DataTable
              columns={revColumns}
              rows={revisions.items}
              emptyTitle="No revisions recorded yet"
              emptyDescription="Publish or update dashboard configuration to capture immutable revision snapshots."
            />
            <PaginationControls
              total={revisions.total}
              limit={revisions.limit}
              offset={revisions.offset}
              onPageChange={setRevOffset}
            />
          </section>

          {selectedRevision && (
            <section className="surface-card p-3">
              <div className="d-flex justify-content-between align-items-center mb-2">
                <h3 className="h6 fw-bold mb-0">
                  Revision #{selectedRevision.revision_number} Snapshot Detail
                </h3>
                <button
                  type="button"
                  className="btn btn-outline-secondary btn-sm"
                  onClick={() => setSelectedRevision(null)}
                >
                  Close
                </button>
              </div>
              <div className="small text-secondary mb-2">
                Summary: <strong>{selectedRevision.change_summary}</strong> •{' '}
                {selectedRevision.published_at
                  ? `Published ${formatDateTime(selectedRevision.published_at)}`
                  : 'Draft Revision'}
              </div>
              <div className="table-scroll-container" style={{ maxHeight: 240 }}>
                <table className="table table-sm small mb-0">
                  <thead className="table-light">
                    <tr>
                      <th>Widget Title</th>
                      <th>Type</th>
                      <th>Grid (x, y, w, h)</th>
                      <th>Dataset</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(selectedRevision.widgets_snapshot || []).map((w, idx) => (
                      <tr key={w.id || idx}>
                        <td className="fw-medium">{w.title}</td>
                        <td>
                          {w.widget_type}
                          {w.chart_type ? `:${w.chart_type}` : ''}
                        </td>
                        <td>
                          ({w.position_x}, {w.position_y}) {w.width}×{w.height}
                        </td>
                        <td className="small text-muted">{w.dataset_id || 'Static Text'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}
        </>
      )}

      <ConfirmDialog
        open={confirmArchive}
        title="Archive Dashboard"
        message={`Archive "${dashboard?.name}"?`}
        consequences={[
          'This locks the dashboard from further edits while retaining historical revisions.',
        ]}
        confirmLabel="Archive"
        loading={busyAction === 'archive'}
        onConfirm={handleArchive}
        onCancel={() => setConfirmArchive(false)}
      />
    </div>
  );
}
