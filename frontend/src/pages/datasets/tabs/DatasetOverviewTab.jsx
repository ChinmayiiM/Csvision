import { Link } from 'react-router-dom';
import { StatCard } from '../../../components/StatCard';
import { StatusBadge } from '../../../components/StatusBadge';
import { formatBytes, formatDateTime, formatNumber, shortDigest } from '../../../utils/formatters';

export function DatasetOverviewTab({
  dataset,
  activeVersionState,
  versions,
  onSelectTab,
  canEdit = true,
}) {
  const activeVersion = activeVersionState?.active_version || null;
  const displayVersion = activeVersion || versions[0] || null;
  const schemaCols = displayVersion?.schema_metadata?.columns || [];

  return (
    <div className="d-flex flex-column gap-4">
      <div className="row g-3">
        <div className="col-6 col-md-3">
          <StatCard
            label="Dataset Status"
            value={dataset.status}
            subtitle={`Lifecycle rev ${dataset.lifecycle_revision}`}
            badge={<StatusBadge status={dataset.status} label={dataset.status} />}
          />
        </div>
        <div className="col-6 col-md-3">
          <StatCard
            label="Active Version"
            value={activeVersion ? `v${activeVersion.version_number}` : 'None Promoted'}
            subtitle={
              activeVersion
                ? activeVersion.original_filename
                : 'Promote a READY version in Versions tab'
            }
            badge={
              activeVersion ? (
                <StatusBadge status="active" label="ACTIVE" />
              ) : (
                <StatusBadge status="neutral" label="NONE" />
              )
            }
          />
        </div>
        <div className="col-6 col-md-3">
          <StatCard
            label="Total Versions"
            value={versions.length}
            subtitle={
              displayVersion
                ? `${formatNumber(displayVersion.row_count)} rows × ${formatNumber(displayVersion.column_count)} cols`
                : 'No versions ingested'
            }
          />
        </div>
        <div className="col-6 col-md-3">
          <StatCard
            label="Source Artifact"
            value={displayVersion ? formatBytes(displayVersion.file_size) : '—'}
            subtitle={
              displayVersion
                ? `SHA-256 ${shortDigest(displayVersion.checksum_sha256)}`
                : 'Immutable raw CSV'
            }
          />
        </div>
      </div>

      {displayVersion && (
        <div className="surface-card p-3">
          <div className="d-flex flex-wrap justify-content-between align-items-center gap-2 mb-3">
            <div>
              <h2 className="h6 fw-bold mb-0">
                {activeVersion ? 'Active' : 'Latest'} Version Schema (v{displayVersion.version_number})
              </h2>
              <div className="small text-secondary">
                Encoding: <strong>{displayVersion.detected_encoding}</strong> &middot; Delimiter:{' '}
                <strong>
                  {displayVersion.detected_delimiter === '\t'
                    ? 'TAB'
                    : `"${displayVersion.detected_delimiter}"`}
                </strong>{' '}
                &middot; Header: <strong>{displayVersion.has_header ? 'Yes' : 'No'}</strong> &middot;
                Created {formatDateTime(displayVersion.created_at)}
              </div>
            </div>
            <div className="d-flex gap-2">
              {canEdit && (
                <button
                  type="button"
                  className="btn btn-teal btn-sm"
                  onClick={() => onSelectTab('cleaning')}
                >
                  Edit &amp; Clean
                </button>
              )}
              <button
                type="button"
                className="btn btn-outline-primary btn-sm"
                onClick={() => onSelectTab('profile')}
              >
                Data Profile
              </button>
              <button
                type="button"
                className="btn btn-outline-secondary btn-sm"
                onClick={() => onSelectTab('versions')}
              >
                Versions
              </button>
              {canEdit && dataset.status === 'active' && (
                <Link
                  to={`/projects/${dataset.project_id}/datasets/upload?datasetId=${dataset.id}`}
                  className="btn btn-outline-secondary btn-sm"
                >
                  + Upload Version
                </Link>
              )}
            </div>
          </div>

          <div className="table-scroll-container">
            <table className="table table-sm table-bordered mb-0 small">
              <thead className="table-light">
                <tr>
                  <th>Column Name</th>
                  <th>Inferred Type</th>
                  <th>Confidence</th>
                  <th>Nullable</th>
                  <th>Safeguards / Notes</th>
                </tr>
              </thead>
              <tbody>
                {schemaCols.map((c) => (
                  <tr key={c.name}>
                    <td className="fw-semibold">{c.name}</td>
                    <td>
                      <span className="badge text-bg-light border">{c.inferred_type}</span>
                      {c.is_identifier_like && (
                        <span className="ms-1 badge text-bg-info">Identifier</span>
                      )}
                    </td>
                    <td>{c.confidence != null ? `${(c.confidence * 100).toFixed(0)}%` : '—'}</td>
                    <td>{c.nullable ? 'Yes' : 'No'}</td>
                    <td className="text-secondary">
                      {c.date_format ? `Date format: ${c.date_format}. ` : ''}
                      {(c.notes || []).join(' ') || '—'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}
