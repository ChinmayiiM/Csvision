import { useState } from 'react';
import { archiveVersion, promoteVersion, rollbackVersion } from '../../../api/lifecycleApi';
import { ConfirmDialog } from '../../../components/ConfirmDialog';
import { DataTable } from '../../../components/DataTable';
import { ErrorAlert } from '../../../components/ErrorAlert';
import { StatusBadge } from '../../../components/StatusBadge';
import { useToast } from '../../../context/ToastContext';
import { formatBytes, formatDateTime, formatNumber, shortDigest } from '../../../utils/formatters';

export function DatasetVersionsTab({
  dataset,
  versions,
  activeVersionState,
  onReload,
}) {
  const { notifySuccess, notifyError } = useToast();

  const [pendingAction, setPendingAction] = useState(null); // { type: 'promote'|'rollback'|'archive', version }
  const [reasonInput, setReasonInput] = useState('');
  const [requireProfile, setRequireProfile] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [actionError, setActionError] = useState(null);
  const [lastTransition, setLastTransition] = useState(null);

  const hasActive = Boolean(activeVersionState?.has_active_version);
  const activeVersionId = activeVersionState?.active_version?.id || dataset.active_version_id;
  const isDatasetArchived = dataset.status === 'archived';

  const openModal = (type, version) => {
    setActionError(null);
    setReasonInput('');
    setRequireProfile(false);
    setPendingAction({ type, version });
  };

  const executeTransition = async () => {
    if (!pendingAction || submitting) {
      return;
    }
    setSubmitting(true);
    setActionError(null);
    const { type, version } = pendingAction;
    try {
      const reason = reasonInput.trim() || undefined;
      if (type === 'promote') {
        const res = await promoteVersion(dataset.id, version.id, {
          reason,
          expected_lifecycle_revision: dataset.lifecycle_revision,
          require_profile: requireProfile,
        });
        setLastTransition(res);
        notifySuccess('Version Promoted', `v${version.version_number} is now the active version.`);
      } else if (type === 'rollback') {
        const res = await rollbackVersion(dataset.id, {
          target_version_id: version.id,
          reason,
          expected_lifecycle_revision: dataset.lifecycle_revision,
        });
        setLastTransition(res);
        notifySuccess('Rollback Complete', `Active version rolled back to v${version.version_number}.`);
      } else if (type === 'archive') {
        await archiveVersion(dataset.id, version.id, {
          reason,
          expected_lifecycle_revision: dataset.lifecycle_revision,
        });
        notifySuccess('Version Archived', `v${version.version_number} archived without deleting artifacts.`);
      }
      setPendingAction(null);
      await onReload();
    } catch (err) {
      setActionError(err);
      notifyError('Lifecycle Transition Blocked', err.message);
      setPendingAction(null);
    } finally {
      setSubmitting(false);
    }
  };

  const validationFailures = actionError?.details?.validation?.hard_failures || [];
  const validationWarnings = actionError?.details?.validation?.warnings || [];

  return (
    <div className="d-flex flex-column gap-3">
      <div className="d-flex flex-wrap justify-content-between align-items-center gap-2">
        <div>
          <h2 className="h5 fw-bold mb-1">Dataset Version History &amp; Promotion</h2>
          <p className="text-secondary small mb-0">
            New uploads enter as READY. Promotion and rollback atomically update the dataset&apos;s sole active pointer.
          </p>
        </div>
        <div className="small text-secondary">
          Lifecycle Revision: <strong>{dataset.lifecycle_revision}</strong>
        </div>
      </div>

      {lastTransition && (
        <div className="alert alert-success small mb-0">
          <strong>Transition recorded ({lastTransition.operation}):</strong> active version is now{' '}
          <strong>v{lastTransition.active_version?.version_number}</strong>.
          {lastTransition.warnings?.length > 0 && (
            <div className="mt-1 text-warning-emphasis">
              Warnings: {lastTransition.warnings.join(' · ')}
            </div>
          )}
          {lastTransition.affected_draft_dashboards_count > 0 && (
            <div className="mt-1">
              Affected draft dashboards (not automatically rebound):{' '}
              {lastTransition.affected_draft_dashboards_count}.
            </div>
          )}
        </div>
      )}

      <ErrorAlert title="Lifecycle Action Blocked" error={actionError} />

      {(validationFailures.length > 0 || validationWarnings.length > 0) && (
        <div className="surface-card p-3 small border-danger">
          <div className="fw-bold text-danger mb-1">Pre-Activation Eligibility Report</div>
          {validationFailures.map((f, i) => (
            <div key={i} className="text-danger">
              <code>{f.code}</code>: {f.message}
            </div>
          ))}
          {validationWarnings.map((w, i) => (
            <div key={i} className="text-warning-emphasis mt-1">
              <code>{w.code}</code>: {w.message}
            </div>
          ))}
        </div>
      )}

      <DataTable
        rows={versions}
        caption="Dataset immutable versions"
        emptyTitle="No versions uploaded"
        columns={[
          {
            key: 'version_number',
            label: 'Version',
            render: (v) => (
              <div>
                <div className="fw-bold">
                  v{v.version_number}
                  {v.id === activeVersionId && (
                    <span className="ms-2 badge text-bg-success">Current Active</span>
                  )}
                </div>
                <div className="text-muted small">{v.original_filename}</div>
              </div>
            ),
          },
          {
            key: 'lifecycle_status',
            label: 'Lifecycle & Processing',
            render: (v) => (
              <div className="d-flex flex-wrap gap-1">
                <StatusBadge status={v.lifecycle_status} label={v.lifecycle_status} />
                <StatusBadge status={v.processing_status} label={v.processing_status} />
              </div>
            ),
          },
          {
            key: 'shape',
            label: 'Shape & Digest',
            render: (v) => (
              <div>
                <div>
                  {formatNumber(v.row_count)} &times; {formatNumber(v.column_count)} ({formatBytes(v.file_size)})
                </div>
                <div className="text-muted small">SHA-256: {shortDigest(v.checksum_sha256)}</div>
              </div>
            ),
          },
          {
            key: 'quality',
            label: 'Profile Quality',
            render: (v) =>
              v.quality_summary ? (
                <span>
                  {v.quality_summary.issue_count} issues ({v.quality_summary.missing_percentage?.toFixed(1)}% null)
                </span>
              ) : (
                <span className="text-muted">Not profiled</span>
              ),
          },
          {
            key: 'created_at',
            label: 'Timeline',
            render: (v) => (
              <div>
                <div>Uploaded {formatDateTime(v.created_at)}</div>
                {v.promoted_at && (
                  <div className="text-muted small">Promoted {formatDateTime(v.promoted_at)}</div>
                )}
              </div>
            ),
          },
          {
            key: 'actions',
            label: 'Actions',
            headerClassName: 'text-end',
            cellClassName: 'text-end',
            render: (v) => {
              const isCurrent = v.id === activeVersionId;
              const canPromote =
                !isDatasetArchived &&
                !isCurrent &&
                v.processing_status === 'completed' &&
                ['READY', 'SUPERSEDED'].includes(v.lifecycle_status);
              const canRollback =
                !isDatasetArchived &&
                hasActive &&
                !isCurrent &&
                v.processing_status === 'completed' &&
                ['READY', 'SUPERSEDED'].includes(v.lifecycle_status);
              const canArchive =
                !isDatasetArchived &&
                !isCurrent &&
                v.lifecycle_status !== 'ARCHIVED';

              return (
                <div className="d-inline-flex flex-wrap justify-content-end gap-1">
                  {canPromote && (
                    <button
                      type="button"
                      className="btn btn-teal btn-sm"
                      onClick={() => openModal('promote', v)}
                    >
                      Promote
                    </button>
                  )}
                  {canRollback && (
                    <button
                      type="button"
                      className="btn btn-outline-warning btn-sm"
                      onClick={() => openModal('rollback', v)}
                    >
                      Rollback To
                    </button>
                  )}
                  {canArchive && (
                    <button
                      type="button"
                      className="btn btn-outline-secondary btn-sm"
                      onClick={() => openModal('archive', v)}
                    >
                      Archive
                    </button>
                  )}
                </div>
              );
            },
          },
        ]}
      />

      <ConfirmDialog
        open={Boolean(pendingAction)}
        title={
          pendingAction?.type === 'promote'
            ? `Promote v${pendingAction?.version?.version_number} to ACTIVE?`
            : pendingAction?.type === 'rollback'
              ? `Roll Back Active Version to v${pendingAction?.version?.version_number}?`
              : `Archive Version v${pendingAction?.version?.version_number}?`
        }
        message={
          pendingAction?.type === 'archive'
            ? 'Archiving marks this historical version inactive while keeping source CSV and Parquet artifacts intact.'
            : 'The backend will revalidate artifacts, SHA-256 integrity, and eligibility before switching the dataset active-version pointer.'
        }
        consequences={
          pendingAction?.type === 'archive'
            ? ['Archived versions cannot be promoted or edited.', 'Published dashboard revisions remain preserved.']
            : [
                'Any previous ACTIVE version transitions cleanly to SUPERSEDED.',
                'Published dashboard snapshots remain pinned to their original versions.',
              ]
        }
        confirmLabel={
          pendingAction?.type === 'promote'
            ? 'Confirm Promotion'
            : pendingAction?.type === 'rollback'
              ? 'Confirm Rollback'
              : 'Archive Version'
        }
        confirmVariant={pendingAction?.type === 'archive' ? 'danger' : 'primary'}
        loading={submitting}
        onConfirm={executeTransition}
        onCancel={() => setPendingAction(null)}
      >
        <div className="mb-2">
          <label htmlFor="lifecycle-reason-input" className="form-label small fw-semibold">
            Audit Reason (optional)
          </label>
          <input
            id="lifecycle-reason-input"
            type="text"
            maxLength={255}
            className="form-control form-control-sm"
            placeholder="e.g. Validated schema & quality thresholds"
            value={reasonInput}
            onChange={(e) => setReasonInput(e.target.value)}
          />
        </div>
        {pendingAction?.type === 'promote' && (
          <div className="form-check small">
            <input
              id="promote-require-profile"
              type="checkbox"
              className="form-check-input"
              checked={requireProfile}
              onChange={(e) => setRequireProfile(e.target.checked)}
            />
            <label htmlFor="promote-require-profile" className="form-check-label">
              Require completed profile before allowing promotion
            </label>
          </div>
        )}
      </ConfirmDialog>
    </div>
  );
}
