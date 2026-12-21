import { useCallback, useEffect, useState } from 'react';
import { Bar } from 'react-chartjs-2';
import {
  BarElement,
  CategoryScale,
  Chart as ChartJS,
  Legend,
  LinearScale,
  Tooltip,
} from 'chart.js';
import { isCanceledError } from '../../../api/client';
import { getColumnProfile, getDatasetProfile, runDatasetProfile } from '../../../api/profilingApi';
import { DataTable } from '../../../components/DataTable';
import { EmptyState } from '../../../components/EmptyState';
import { ErrorAlert } from '../../../components/ErrorAlert';
import { LoadingSpinner } from '../../../components/LoadingSpinner';
import { StatCard } from '../../../components/StatCard';
import { StatusBadge } from '../../../components/StatusBadge';
import { useToast } from '../../../context/ToastContext';
import { useLatestRequest } from '../../../hooks/useLatestRequest';
import { formatBytes, formatDateTime, formatNumber } from '../../../utils/formatters';

ChartJS.register(CategoryScale, LinearScale, BarElement, Tooltip, Legend);

export function DatasetProfileTab({ datasetId, version, isDatasetArchived }) {
  const { notifySuccess, notifyError } = useToast();
  const versionId = version?.id || '';

  const [profile, setProfile] = useState(null);
  const [notFound, setNotFound] = useState(false);
  const [loading, setLoading] = useState(Boolean(versionId));
  const [running, setRunning] = useState(false);
  const [error, setError] = useState(null);

  const [selectedColumnName, setSelectedColumnName] = useState('');
  const [columnDetail, setColumnDetail] = useState(null);
  const [loadingCol, setLoadingCol] = useState(false);
  const { begin: beginProfileLoad, cancel: cancelProfileLoad } = useLatestRequest();
  const { begin: beginColInspect, cancel: cancelColInspect } = useLatestRequest();

  const loadExistingProfile = useCallback(
    async ({ signal: externalSignal } = {}) => {
      if (!datasetId || !versionId) {
        cancelProfileLoad();
        setLoading(false);
        return;
      }
      const { signal, isCurrent, cleanup } = beginProfileLoad(externalSignal);
      setLoading(true);
      setError(null);
      setNotFound(false);
      try {
        const res = await getDatasetProfile(datasetId, versionId, { signal });
        if (isCurrent()) {
          setProfile(res);
        }
      } catch (err) {
        if (isCurrent() && !isCanceledError(err)) {
          if (err.status === 404) {
            setProfile(null);
            setNotFound(true);
          } else {
            setError(err);
          }
        }
      } finally {
        cleanup();
        if (isCurrent()) {
          setLoading(false);
        }
      }
    },
    [beginProfileLoad, cancelProfileLoad, datasetId, versionId],
  );

  useEffect(() => {
    setProfile(null);
    setSelectedColumnName('');
    setColumnDetail(null);
    setLoadingCol(false);
    cancelColInspect();
    const controller = new AbortController();
    loadExistingProfile({ signal: controller.signal });
    return () => controller.abort();
  }, [loadExistingProfile, cancelColInspect]);

  const handleRunProfile = async (force = false) => {
    if (!datasetId || !versionId || running) {
      return;
    }
    setRunning(true);
    setError(null);
    try {
      const res = await runDatasetProfile(datasetId, versionId, { force });
      setProfile(res);
      setNotFound(false);
      notifySuccess(
        'Profile Complete',
        `Analyzed ${formatNumber(res.total_rows)} rows across ${res.total_columns} columns.`,
      );
    } catch (err) {
      setError(err);
      notifyError('Profiling Failed', err.message);
    } finally {
      setRunning(false);
    }
  };

  const inspectColumn = async (colName) => {
    const { signal, isCurrent, cleanup } = beginColInspect();
    setSelectedColumnName(colName);
    setLoadingCol(true);
    try {
      const detail = await getColumnProfile(datasetId, versionId, colName, { signal });
      if (isCurrent()) {
        setColumnDetail(detail);
      }
    } catch (err) {
      if (isCurrent() && !isCanceledError(err)) {
        notifyError('Column Profile Error', err.message);
      }
    } finally {
      cleanup();
      if (isCurrent()) {
        setLoadingCol(false);
      }
    }
  };

  if (!version) {
    return (
      <EmptyState
        title="No Dataset Version Available"
        description="Upload a CSV version first to generate dataset profiling statistics."
      />
    );
  }

  if ((loading && !profile) || (!profile && !notFound && !error)) {
    return (
      <div className="surface-card p-4">
        <LoadingSpinner label={`Loading profile for v${version.version_number}...`} />
      </div>
    );
  }

  const typeEntries = Object.entries(profile?.column_type_counts || {});
  const chartData =
    typeEntries.length > 0
      ? {
          labels: typeEntries.map(([k]) => k),
          datasets: [
            {
              label: 'Columns by Inferred Type',
              data: typeEntries.map(([, v]) => v),
              backgroundColor: '#0f766e',
              borderRadius: 4,
            },
          ],
        }
      : null;

  return (
    <div className="d-flex flex-column gap-4">
      <div className="d-flex flex-wrap justify-content-between align-items-center gap-2">
        <div>
          <h2 className="h5 fw-bold mb-1">Dataset Profile (v{version.version_number})</h2>
          <p className="text-secondary small mb-0">
            Computed by backend DuckDB over immutable Parquet. Identifiers never undergo numeric averaging.
          </p>
        </div>
        <div className="d-flex gap-2">
          <button
            type="button"
            className="btn btn-teal btn-sm"
            disabled={running || isDatasetArchived}
            onClick={() => handleRunProfile(Boolean(profile))}
          >
            {running ? 'Profiling...' : profile ? 'Refresh Profile' : 'Compute Profile'}
          </button>
        </div>
      </div>

      <ErrorAlert error={error} onRetry={() => loadExistingProfile()} />

      {notFound && !profile && (
        <EmptyState
          title={`No Profile Computed Yet for v${version.version_number}`}
          description="Trigger backend DuckDB profiling to inspect missingness, distinct counts, distributions, and quality issues."
          action={
            <button
              type="button"
              className="btn btn-teal btn-sm"
              disabled={running || isDatasetArchived}
              onClick={() => handleRunProfile(false)}
            >
              {running ? 'Computing...' : 'Compute Profile Now'}
            </button>
          }
        />
      )}

      {profile && (
        <>
          <div className="row g-3">
            <div className="col-6 col-md-3">
              <StatCard
                label="Rows &amp; Columns"
                value={`${formatNumber(profile.total_rows)} × ${formatNumber(profile.total_columns)}`}
                subtitle={`${formatNumber(profile.distinct_rows)} distinct rows`}
              />
            </div>
            <div className="col-6 col-md-3">
              <StatCard
                label="Missing Cells"
                value={`${profile.missing_percentage.toFixed(2)}%`}
                subtitle={`${formatNumber(profile.missing_cells)} missing cells`}
              />
            </div>
            <div className="col-6 col-md-3">
              <StatCard
                label="Duplicates &amp; Empty Rows"
                value={formatNumber(profile.duplicate_rows)}
                subtitle={`${formatNumber(profile.empty_rows)} empty rows`}
              />
            </div>
            <div className="col-6 col-md-3">
              <StatCard
                label="Quality Findings"
                value={formatNumber(profile.issue_count)}
                subtitle={`${profile.columns_with_issues} column(s) flagged`}
                badge={<StatusBadge status={profile.issue_count > 0 ? 'warn' : 'ok'} label={profile.status} />}
              />
            </div>
          </div>

          <div className="row g-3 small text-secondary">
            <div className="col-md-6">
              Raw Size: <strong>{formatBytes(profile.dataset_size_bytes)}</strong> &middot; Analytical Parquet:{' '}
              <strong>{formatBytes(profile.analytical_size_bytes)}</strong>
            </div>
            <div className="col-md-6 text-md-end">
              Completed: <strong>{formatDateTime(profile.completed_at)}</strong>
            </div>
          </div>

          {chartData && (
            <div className="surface-card p-3">
              <h3 className="h6 fw-bold mb-2">Column Type Distribution</h3>
              <div style={{ maxHeight: 220 }}>
                <Bar
                  data={chartData}
                  options={{
                    responsive: true,
                    maintainAspectRatio: false,
                    plugins: { legend: { display: false } },
                    scales: { y: { beginAtZero: true, ticks: { precision: 0 } } },
                  }}
                />
              </div>
            </div>
          )}

          <div>
            <h3 className="h6 fw-bold mb-2">Column-Level Statistics</h3>
            <DataTable
              rows={profile.column_profiles || []}
              rowKey={(c) => c.column_name}
              caption="Column profiling summary"
              columns={[
                {
                  key: 'column_name',
                  label: 'Column',
                  render: (c) => (
                    <button
                      type="button"
                      className="btn btn-link btn-sm p-0 fw-semibold text-decoration-none text-start"
                      onClick={() => inspectColumn(c.column_name)}
                    >
                      {c.column_name}
                    </button>
                  ),
                },
                {
                  key: 'inferred_type',
                  label: 'Type',
                  render: (c) => (
                    <div>
                      <span className="badge text-bg-light border">{c.inferred_type}</span>
                      {c.is_identifier_like && (
                        <span className="ms-1 badge text-bg-info">ID</span>
                      )}
                    </div>
                  ),
                },
                {
                  key: 'missing_percentage',
                  label: 'Missing',
                  render: (c) =>
                    `${c.missing_percentage.toFixed(1)}% (${formatNumber(c.null_count)})`,
                },
                {
                  key: 'distinct_count',
                  label: 'Distinct',
                  render: (c) => `${formatNumber(c.distinct_count)} (${c.unique_percentage.toFixed(1)}%)`,
                },
                {
                  key: 'summary',
                  label: 'Range / Summary',
                  render: (c) => {
                    if (c.is_identifier_like) {
                      return <span className="text-muted">Identifier safeguarded</span>;
                    }
                    if (c.mean != null) {
                      return `mean=${c.mean.toFixed(2)}, min=${c.min}, max=${c.max}`;
                    }
                    if (c.min != null || c.max != null) {
                      return `${String(c.min)} → ${String(c.max)}`;
                    }
                    if (c.min_length != null) {
                      return `len ${c.min_length}..${c.max_length}`;
                    }
                    return '—';
                  },
                },
              ]}
            />
          </div>

          {(loadingCol || columnDetail) && (
            <div className="surface-card p-3">
              <div className="d-flex justify-content-between align-items-center mb-2">
                <h3 className="h6 fw-bold mb-0">Column Inspector: {selectedColumnName}</h3>
                <button
                  type="button"
                  className="btn-close btn-sm"
                  aria-label="Close column inspector"
                  onClick={() => {
                    setColumnDetail(null);
                    setSelectedColumnName('');
                  }}
                />
              </div>
              {loadingCol ? (
                <LoadingSpinner label="Loading column metrics..." />
              ) : (
                columnDetail && (
                  <div className="row g-3 small">
                    <div className="col-md-6">
                      <ul className="list-unstyled mb-0 d-flex flex-column gap-1">
                        <li>
                          Non-null: <strong>{formatNumber(columnDetail.non_null_count)}</strong> /{' '}
                          {formatNumber(columnDetail.total_count)}
                        </li>
                        <li>
                          Min / Max: <strong>{String(columnDetail.min ?? '—')}</strong> /{' '}
                          <strong>{String(columnDetail.max ?? '—')}</strong>
                        </li>
                        {columnDetail.mean != null && (
                          <li>
                            Mean / Median / StdDev:{' '}
                            <strong>
                              {columnDetail.mean.toFixed(3)} / {columnDetail.median?.toFixed(3) ?? '—'} /{' '}
                              {columnDetail.stddev?.toFixed(3) ?? '—'}
                            </strong>
                          </li>
                        )}
                        {columnDetail.q25 != null && (
                          <li>
                            Q25 / Q75 / IQR (Outliers):{' '}
                            <strong>
                              {columnDetail.q25.toFixed(2)} / {columnDetail.q75?.toFixed(2)} /{' '}
                              {columnDetail.iqr?.toFixed(2)} ({columnDetail.outlier_count})
                            </strong>
                          </li>
                        )}
                        <li>
                          Empty strings / Whitespace-only / Null tokens:{' '}
                          <strong>
                            {columnDetail.empty_string_count} / {columnDetail.whitespace_only_count} /{' '}
                            {columnDetail.null_like_token_count}
                          </strong>
                        </li>
                      </ul>
                    </div>
                    <div className="col-md-6">
                      <div className="fw-semibold mb-1">Top Values</div>
                      {columnDetail.top_values?.length > 0 ? (
                        <ul className="list-unstyled mb-0 d-flex flex-column gap-1">
                          {columnDetail.top_values.slice(0, 8).map((tv) => (
                            <li key={tv.value} className="d-flex justify-content-between">
                              <span className="text-truncate me-2">{tv.value || '(empty)'}</span>
                              <span className="text-secondary">
                                {formatNumber(tv.count)} ({tv.percentage.toFixed(1)}%)
                              </span>
                            </li>
                          ))}
                        </ul>
                      ) : (
                        <span className="text-muted">No frequency summary returned.</span>
                      )}
                    </div>
                  </div>
                )
              )}
            </div>
          )}
        </>
      )}
    </div>
  );
}
