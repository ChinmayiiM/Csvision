import { useCallback, useEffect, useState } from 'react';
import { Doughnut } from 'react-chartjs-2';
import { ArcElement, Chart as ChartJS, Legend, Tooltip } from 'chart.js';
import { isCanceledError } from '../../../api/client';
import { getDatasetQuality } from '../../../api/profilingApi';
import { DataTable } from '../../../components/DataTable';
import { EmptyState } from '../../../components/EmptyState';
import { ErrorAlert } from '../../../components/ErrorAlert';
import { LoadingSpinner } from '../../../components/LoadingSpinner';
import { PaginationControls } from '../../../components/PaginationControls';
import { SearchFilterBar } from '../../../components/SearchFilterBar';
import { StatusBadge } from '../../../components/StatusBadge';
import { useLatestRequest } from '../../../hooks/useLatestRequest';
import { formatNumber } from '../../../utils/formatters';

ChartJS.register(ArcElement, Tooltip, Legend);

const PAGE_LIMIT = 20;

export function DatasetQualityTab({ datasetId, version }) {
  const versionId = version?.id || '';
  const [report, setReport] = useState(null);
  const [notFound, setNotFound] = useState(false);
  const [severityFilter, setSeverityFilter] = useState('');
  const [columnSearch, setColumnSearch] = useState('');
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(Boolean(versionId));
  const [error, setError] = useState(null);
  const { begin: beginLoad, cancel: cancelLoad } = useLatestRequest();

  const loadQuality = useCallback(
    async ({ signal: externalSignal } = {}) => {
      if (!datasetId || !versionId) {
        cancelLoad();
        setLoading(false);
        return;
      }
      const { signal, isCurrent, cleanup } = beginLoad(externalSignal);
      setLoading(true);
      setError(null);
      setNotFound(false);
      try {
        const res = await getDatasetQuality(
          datasetId,
          versionId,
          {
            severity: severityFilter || undefined,
            column_name: columnSearch.trim() || undefined,
            limit: PAGE_LIMIT,
            offset,
          },
          { signal },
        );
        if (isCurrent()) {
          setReport(res);
        }
      } catch (err) {
        if (isCurrent() && !isCanceledError(err)) {
          if (err.status === 404) {
            setReport(null);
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
    [beginLoad, cancelLoad, datasetId, versionId, severityFilter, columnSearch, offset],
  );

  useEffect(() => {
    const controller = new AbortController();
    loadQuality({ signal: controller.signal });
    return () => controller.abort();
  }, [loadQuality]);

  if (!version) {
    return (
      <EmptyState
        title="No Version Available"
        description="Upload a CSV version and run profiling to inspect quality issues."
      />
    );
  }

  if ((loading && !report) || (!report && !notFound && !error)) {
    return (
      <div className="surface-card p-4">
        <LoadingSpinner label="Loading data quality issues..." />
      </div>
    );
  }

  if (notFound && !report) {
    return (
      <EmptyState
        title="Quality Report Unavailable"
        description="Run profiling in the Data Profile tab first so quality rules can evaluate this dataset version."
      />
    );
  }

  const sevCounts = report?.meta?.severity_counts || {};
  const sevEntries = Object.entries(sevCounts);
  const doughnutData =
    sevEntries.length > 0
      ? {
          labels: sevEntries.map(([k]) => k),
          datasets: [
            {
              data: sevEntries.map(([, v]) => v),
              backgroundColor: ['#991b1b', '#dc2626', '#d97706', '#2563eb', '#64748b'],
            },
          ],
        }
      : null;

  return (
    <div className="d-flex flex-column gap-3">
      <div>
        <h2 className="h5 fw-bold mb-1">Data Quality Assessment (v{version.version_number})</h2>
        <p className="text-secondary small mb-0">
          Rule-based diagnostics, severity distribution, remediation guidance, and bounded sample examples.
        </p>
      </div>

      <ErrorAlert error={error} onRetry={() => loadQuality()} />

      {report && (
        <div className="row g-3 align-items-stretch">
          <div className="col-md-8">
            <SearchFilterBar
              search={columnSearch}
              searchLabel="Column Filter"
              searchPlaceholder="Exact column name..."
              onSearchChange={(val) => {
                setOffset(0);
                setColumnSearch(val);
              }}
              filters={[
                {
                  id: 'quality-severity-filter',
                  label: 'Severity',
                  value: severityFilter,
                  onChange: (val) => {
                    setOffset(0);
                    setSeverityFilter(val);
                  },
                  options: [
                    { value: '', label: 'All severities' },
                    { value: 'CRITICAL', label: 'CRITICAL' },
                    { value: 'HIGH', label: 'HIGH' },
                    { value: 'MEDIUM', label: 'MEDIUM' },
                    { value: 'LOW', label: 'LOW' },
                    { value: 'INFO', label: 'INFO' },
                  ],
                },
              ]}
              onReset={() => {
                setColumnSearch('');
                setSeverityFilter('');
                setOffset(0);
              }}
            />

            <div className="d-flex flex-wrap gap-2 mb-2">
              {sevEntries.map(([sev, count]) => (
                <StatusBadge key={sev} status={sev} label={`${sev}: ${count}`} />
              ))}
            </div>
          </div>

          <div className="col-md-4">
            <div className="surface-card p-3 h-100 d-flex flex-column align-items-center justify-content-center">
              {doughnutData ? (
                <div style={{ width: '160px', height: '160px' }}>
                  <Doughnut
                    data={doughnutData}
                    options={{
                      responsive: true,
                      maintainAspectRatio: false,
                      plugins: { legend: { position: 'bottom' } },
                    }}
                  />
                </div>
              ) : (
                <span className="small text-secondary">Zero quality issues reported.</span>
              )}
            </div>
          </div>
        </div>
      )}

      <DataTable
        loading={loading}
        rows={report?.issues || []}
        rowKey={(i, idx) => `${i.issue_code}-${i.column_name || 'dataset'}-${idx}`}
        emptyTitle="No matching quality issues"
        emptyDescription="No issues match your current severity or column filter criteria."
        columns={[
          {
            key: 'issue_code',
            label: 'Issue & Severity',
            render: (i) => (
              <div>
                <div className="fw-semibold">
                  <code>{i.issue_code}</code>
                </div>
                <div className="mt-1">
                  <StatusBadge status={i.severity} label={i.severity} />
                </div>
              </div>
            ),
          },
          {
            key: 'column_name',
            label: 'Target Column',
            render: (i) => <span className="fw-medium">{i.column_name || '(Dataset-level)'}</span>,
          },
          {
            key: 'affected',
            label: 'Affected Rows',
            render: (i) =>
              `${formatNumber(i.affected_row_count)} (${i.affected_percentage.toFixed(1)}%)`,
          },
          {
            key: 'description',
            label: 'Finding & Remediation',
            render: (i) => (
              <div>
                <div>{i.description}</div>
                <div className="text-muted small mt-1">
                  Remediation: {i.suggested_remediation}
                  {i.auto_cleanable ? ' · Auto-cleanable' : ''}
                </div>
                {i.examples?.length > 0 && (
                  <div className="text-muted small mt-1">
                    Examples: <code>{i.examples.join(', ')}</code>
                  </div>
                )}
              </div>
            ),
          },
        ]}
      />

      {report && (
        <PaginationControls
          total={report.meta?.total ?? 0}
          limit={PAGE_LIMIT}
          offset={offset}
          onPageChange={setOffset}
        />
      )}
    </div>
  );
}
