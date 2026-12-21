import { useCallback, useEffect, useState } from 'react';
import { isCanceledError } from '../../../api/client';
import {
  applyCleaning,
  getCleaningRunRows,
  listCleaningRuns,
  previewCleaning,
} from '../../../api/cleaningApi';
import { DataTable } from '../../../components/DataTable';
import { EmptyState } from '../../../components/EmptyState';
import { ErrorAlert } from '../../../components/ErrorAlert';
import { StatusBadge } from '../../../components/StatusBadge';
import { useToast } from '../../../context/ToastContext';
import { useLatestRequest } from '../../../hooks/useLatestRequest';
import { formatBytes, formatDateTime, formatNumber, shortDigest } from '../../../utils/formatters';

const PRESET_CARDS = [
  {
    id: 'auto_clean',
    title: 'Auto-Clean Everything',
    description: 'Removes blank rows, trims spaces, fixes missing text tokens, and deduplicates.',
    badge: 'Recommended',
    buildSteps: (hasTextCols) => [
      { label: 'Remove blank rows', op: { op: 'remove_empty_rows' } },
      ...(hasTextCols
        ? [
            { label: 'Trim extra spaces', op: { op: 'trim_whitespace' } },
            { label: 'Collapse repeated spaces', op: { op: 'normalize_whitespace' } },
            { label: 'Convert empty text to missing', op: { op: 'empty_to_null' } },
            {
              label: 'Fix N/A & NULL tokens',
              op: {
                op: 'normalize_null_tokens',
                tokens: ['N/A', 'NA', 'NULL', 'null', 'None', 'unknown'],
                case_sensitive: false,
              },
            },
          ]
        : []),
      { label: 'Remove duplicate rows', op: { op: 'remove_duplicates', keep: 'first' } },
    ],
  },
  {
    id: 'remove_dups',
    title: 'Remove Duplicates',
    description: 'Deletes exact duplicate rows while keeping the first occurrence.',
    buildSteps: () => [
      { label: 'Remove duplicate rows', op: { op: 'remove_duplicates', keep: 'first' } },
    ],
  },
  {
    id: 'trim_spaces',
    title: 'Trim Extra Spaces',
    description: 'Strips leading/trailing whitespace and collapses double spaces in text columns.',
    buildSteps: () => [
      { label: 'Trim extra spaces', op: { op: 'trim_whitespace' } },
      { label: 'Collapse repeated spaces', op: { op: 'normalize_whitespace' } },
    ],
  },
  {
    id: 'fix_missing',
    title: 'Fix Missing Values',
    description: 'Converts blanks, "N/A", "NULL", and "unknown" into proper empty cells.',
    buildSteps: () => [
      { label: 'Convert empty text to missing', op: { op: 'empty_to_null' } },
      {
        label: 'Fix N/A & NULL tokens',
        op: {
          op: 'normalize_null_tokens',
          tokens: ['N/A', 'NA', 'NULL', 'null', 'None', 'unknown'],
          case_sensitive: false,
        },
      },
    ],
  },
  {
    id: 'remove_blank',
    title: 'Remove Blank Rows',
    description: 'Drops rows where every single column is empty or blank.',
    buildSteps: () => [{ label: 'Remove blank rows', op: { op: 'remove_empty_rows' } }],
  },
];

export function DatasetCleaningTab({ datasetId, version, isDatasetArchived }) {
  const { notifySuccess, notifyError } = useToast();
  const versionId = version?.id || '';
  const schemaCols = version?.schema_metadata?.columns || [];
  const columns = schemaCols.map((c) => c.name);
  const hasTextCols = schemaCols.some((c) => {
    const t = String(c.inferred_type || '').toUpperCase();
    return t === 'TEXT' || t === 'UNKNOWN';
  });

  const [activePresetId, setActivePresetId] = useState('');
  const [chips, setChips] = useState([]); // [{ id, label, op }]
  const [previewResult, setPreviewResult] = useState(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewError, setPreviewError] = useState(null);
  const [applying, setApplying] = useState(false);
  const [applyError, setApplyError] = useState(null);

  // Collapsible custom column edit bar
  const [customOpen, setCustomOpen] = useState(false);
  const [customCol, setCustomCol] = useState('');
  const [customAction, setCustomAction] = useState('case_title');

  const [runs, setRuns] = useState([]);
  const [runsLoading, setRunsLoading] = useState(false);
  const [runsError, setRunsError] = useState(null);
  const { begin: beginRuns, cancel: cancelRuns } = useLatestRequest();
  const { begin: beginRunRows, cancel: cancelRunRows } = useLatestRequest();

  const [inspectedRunId, setInspectedRunId] = useState('');
  const [runRowsData, setRunRowsData] = useState(null);
  const [runRowsLoading, setRunRowsLoading] = useState(false);

  const loadRuns = useCallback(
    async ({ signal: externalSignal } = {}) => {
      if (!datasetId) {
        cancelRuns();
        setRuns([]);
        setRunsLoading(false);
        return;
      }
      const { signal, isCurrent, cleanup } = beginRuns(externalSignal);
      setRunsLoading(true);
      setRunsError(null);
      try {
        const res = await listCleaningRuns(datasetId, { limit: 20, offset: 0 }, { signal });
        if (!isCurrent()) {
          return;
        }
        setRuns(res.items || []);
      } catch (err) {
        if (isCurrent() && !isCanceledError(err)) {
          setRunsError(err);
        }
      } finally {
        cleanup();
        if (isCurrent()) {
          setRunsLoading(false);
        }
      }
    },
    [beginRuns, cancelRuns, datasetId],
  );

  useEffect(() => {
    setActivePresetId('');
    setChips([]);
    setPreviewResult(null);
    setPreviewError(null);
    setInspectedRunId('');
    setRunRowsData(null);
    setCustomCol(columns[0] || '');
    cancelRunRows();
    const controller = new AbortController();
    loadRuns({ signal: controller.signal });
    return () => controller.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loadRuns, versionId, cancelRunRows]);

  const runPreview = useCallback(
    async (nextChips) => {
      if (!datasetId || !versionId || nextChips.length === 0) {
        setPreviewResult(null);
        setPreviewError(null);
        return;
      }
      setPreviewLoading(true);
      setPreviewError(null);
      setApplyError(null);
      try {
        const res = await previewCleaning(datasetId, versionId, {
          operations: nextChips.map((c) => c.op),
        });
        setPreviewResult(res);
      } catch (err) {
        setPreviewResult(null);
        setPreviewError(err);
      } finally {
        setPreviewLoading(false);
      }
    },
    [datasetId, versionId],
  );

  const handleSelectPreset = async (preset) => {
    if (isDatasetArchived) {
      return;
    }
    const built = preset.buildSteps(hasTextCols).map((item, idx) => ({
      id: `${preset.id}-${idx}-${Date.now()}`,
      label: item.label,
      op: item.op,
    }));
    setActivePresetId(preset.id);
    setChips(built);
    await runPreview(built);
  };

  const handleRemoveChip = async (chipId) => {
    const remaining = chips.filter((c) => c.id !== chipId);
    setChips(remaining);
    if (remaining.length === 0) {
      setActivePresetId('');
      setPreviewResult(null);
      return;
    }
    await runPreview(remaining);
  };

  const handleAddCustomEdit = async () => {
    const col = customCol || columns[0];
    if (!col) {
      return;
    }
    let nextChip = null;
    if (customAction === 'case_lower') {
      nextChip = {
        id: `custom-${Date.now()}`,
        label: `Lowercase "${col}"`,
        op: { op: 'normalize_case', columns: [col], case_mode: 'lower' },
      };
    } else if (customAction === 'case_upper') {
      nextChip = {
        id: `custom-${Date.now()}`,
        label: `Uppercase "${col}"`,
        op: { op: 'normalize_case', columns: [col], case_mode: 'upper' },
      };
    } else if (customAction === 'case_title') {
      nextChip = {
        id: `custom-${Date.now()}`,
        label: `Title Case "${col}"`,
        op: { op: 'normalize_case', columns: [col], case_mode: 'title' },
      };
    } else if (customAction === 'trim_col') {
      nextChip = {
        id: `custom-${Date.now()}`,
        label: `Trim "${col}"`,
        op: { op: 'trim_whitespace', columns: [col] },
      };
    } else if (customAction === 'cast_number') {
      nextChip = {
        id: `custom-${Date.now()}`,
        label: `Convert "${col}" to number`,
        op: { op: 'cast_column_type', column: col, target_type: 'DECIMAL', mode: 'safe' },
      };
    } else if (customAction === 'cast_date') {
      nextChip = {
        id: `custom-${Date.now()}`,
        label: `Convert "${col}" to date`,
        op: { op: 'cast_column_type', column: col, target_type: 'DATE', mode: 'safe' },
      };
    } else if (customAction === 'flag_outliers') {
      nextChip = {
        id: `custom-${Date.now()}`,
        label: `Flag outliers in "${col}"`,
        op: { op: 'handle_outliers', column: col, method: 'iqr', action: 'flag', iqr_multiplier: 1.5 },
      };
    }
    if (!nextChip) {
      return;
    }
    const updated = [...chips, nextChip];
    setChips(updated);
    await runPreview(updated);
  };

  const handleApplyChanges = async () => {
    if (!datasetId || !versionId || chips.length === 0 || applying || isDatasetArchived) {
      return;
    }
    setApplying(true);
    setApplyError(null);
    try {
      const run = await applyCleaning(datasetId, versionId, {
        operations: chips.map((c) => c.op),
      });
      notifySuccess(
        'Changes Applied',
        `Saved non-destructive cleaned copy (${formatNumber(run.output_row_count)} rows). Original CSV untouched.`,
      );
      await loadRuns();
    } catch (err) {
      setApplyError(err);
      notifyError('Cleaning Failed', err.message);
    } finally {
      setApplying(false);
    }
  };

  const inspectCleanedRows = async (runId) => {
    const { signal, isCurrent, cleanup } = beginRunRows();
    setInspectedRunId(runId);
    setRunRowsLoading(true);
    try {
      const data = await getCleaningRunRows(datasetId, runId, { limit: 15, offset: 0 }, { signal });
      if (isCurrent()) {
        setRunRowsData(data);
      }
    } catch (err) {
      if (isCurrent() && !isCanceledError(err)) {
        notifyError('Unable to Load Sample Rows', err.message);
      }
    } finally {
      cleanup();
      if (isCurrent()) {
        setRunRowsLoading(false);
      }
    }
  };

  if (!version) {
    return (
      <EmptyState
        title="No Version Available"
        description="Upload a CSV version before using 1-click cleaning."
      />
    );
  }

  return (
    <div className="d-flex flex-column gap-4">
      <div className="alert alert-info small mb-0">
        <strong>Safe Non-Destructive Editing:</strong> Every change saves a fresh cleaned copy. Your
        original CSV and v{version.version_number} stay untouched.
      </div>

      <section className="surface-card p-3">
        <h2 className="h6 fw-bold mb-1">1-Click Cleaning Presets (v{version.version_number})</h2>
        <p className="small text-secondary mb-3">
          Click any preset card for an instant before/after preview, then apply in one click.
        </p>

        <div className="preset-card-grid">
          {PRESET_CARDS.map((card) => (
            <button
              key={card.id}
              type="button"
              disabled={isDatasetArchived || previewLoading}
              className={`preset-card ${activePresetId === card.id ? 'is-active' : ''}`}
              onClick={() => handleSelectPreset(card)}
            >
              <div className="d-flex justify-content-between align-items-start gap-2 mb-1">
                <span className="fw-bold small text-dark">{card.title}</span>
                {card.badge && (
                  <span className="badge text-bg-success" style={{ fontSize: '0.62rem' }}>
                    {card.badge}
                  </span>
                )}
              </div>
              <div className="small text-secondary" style={{ fontSize: '0.78rem' }}>
                {card.description}
              </div>
            </button>
          ))}
        </div>

        {/* Collapsible Custom Column Edit bar */}
        <div className="mt-3 pt-3 border-top">
          <button
            type="button"
            className="btn btn-link btn-sm p-0 text-decoration-none"
            aria-expanded={customOpen}
            onClick={() => setCustomOpen((prev) => !prev)}
          >
            {customOpen ? '▾ Hide Custom Column Edit' : '▸ Custom Column Edit'}
          </button>

          {customOpen && (
            <div className="row g-2 align-items-end mt-2 p-3 surface-subtle">
              <div className="col-sm-4">
                <label htmlFor="custom-clean-col" className="form-label small fw-semibold mb-1">
                  Column
                </label>
                <select
                  id="custom-clean-col"
                  className="form-select form-select-sm"
                  value={customCol || columns[0] || ''}
                  onChange={(e) => setCustomCol(e.target.value)}
                >
                  {columns.map((c) => (
                    <option key={c} value={c}>
                      {c}
                    </option>
                  ))}
                </select>
              </div>
              <div className="col-sm-5">
                <label htmlFor="custom-clean-action" className="form-label small fw-semibold mb-1">
                  Quick Action
                </label>
                <select
                  id="custom-clean-action"
                  className="form-select form-select-sm"
                  value={customAction}
                  onChange={(e) => setCustomAction(e.target.value)}
                >
                  <option value="case_title">Format as Title Case</option>
                  <option value="case_lower">Format as lowercase</option>
                  <option value="case_upper">Format as UPPERCASE</option>
                  <option value="trim_col">Trim spaces in this column</option>
                  <option value="cast_number">Convert to number</option>
                  <option value="cast_date">Convert to date</option>
                  <option value="flag_outliers">Flag numeric outliers</option>
                </select>
              </div>
              <div className="col-sm-3 d-grid">
                <button
                  type="button"
                  className="btn btn-outline-primary btn-sm"
                  disabled={isDatasetArchived || columns.length === 0}
                  onClick={handleAddCustomEdit}
                >
                  + Add Edit
                </button>
              </div>
            </div>
          )}
        </div>

        {/* Removable plain-English chips */}
        {chips.length > 0 && (
          <div className="mt-3 pt-3 border-top d-flex flex-wrap align-items-center justify-content-between gap-2">
            <div className="d-flex flex-wrap gap-2">
              {chips.map((chip) => (
                <span key={chip.id} className="preset-chip">
                  <span>{chip.label}</span>
                  <button
                    type="button"
                    aria-label={`Remove ${chip.label}`}
                    className="btn-close"
                    style={{ fontSize: '0.55rem' }}
                    onClick={() => handleRemoveChip(chip.id)}
                  />
                </span>
              ))}
            </div>

            <button
              type="button"
              className="btn btn-teal btn-sm fw-semibold"
              disabled={
                !previewResult?.summary?.safe_to_apply ||
                previewLoading ||
                applying ||
                isDatasetArchived
              }
              onClick={handleApplyChanges}
            >
              {applying ? 'Applying Changes...' : 'Apply Changes'}
            </button>
          </div>
        )}
      </section>

      <ErrorAlert title="Cleaning Error" error={previewError || applyError} />

      {previewLoading && (
        <div className="surface-card p-3 small text-secondary" role="status">
          Calculating instant before/after preview...
        </div>
      )}

      {previewResult && !previewLoading && (
        <div className="surface-card p-3">
          <div className="d-flex flex-wrap justify-content-between align-items-center gap-2 mb-3">
            <h3 className="h6 fw-bold mb-0">Before / After Preview</h3>
            <StatusBadge
              status={previewResult.summary.safe_to_apply ? 'ok' : 'error'}
              label={previewResult.summary.safe_to_apply ? 'Safe to Apply' : 'Blocked'}
            />
          </div>

          <div className="row g-2 mb-3 small">
            <div className="col-6 col-md-3">
              <div className="surface-subtle p-2">
                <div className="text-muted">Rows</div>
                <div className="fw-bold font-mono">
                  {formatNumber(previewResult.summary.before_rows)} &rarr;{' '}
                  {formatNumber(previewResult.summary.after_rows)}
                </div>
              </div>
            </div>
            <div className="col-6 col-md-3">
              <div className="surface-subtle p-2">
                <div className="text-muted">Cells Modified</div>
                <div className="fw-bold font-mono">
                  {formatNumber(previewResult.summary.cells_modified)}
                </div>
              </div>
            </div>
            <div className="col-6 col-md-3">
              <div className="surface-subtle p-2">
                <div className="text-muted">Duplicates Removed</div>
                <div className="fw-bold font-mono">
                  {formatNumber(previewResult.summary.duplicates_removed)}
                </div>
              </div>
            </div>
            <div className="col-6 col-md-3">
              <div className="surface-subtle p-2">
                <div className="text-muted">Rows Removed</div>
                <div className="fw-bold font-mono">
                  {formatNumber(previewResult.summary.rows_removed)}
                </div>
              </div>
            </div>
          </div>

          {previewResult.summary.warnings?.length > 0 && (
            <div className="alert alert-warning small">
              {previewResult.summary.warnings.join(' · ')}
            </div>
          )}
          {previewResult.summary.errors?.length > 0 && (
            <div className="alert alert-danger small">
              {previewResult.summary.errors.join(' · ')}
            </div>
          )}

          {previewResult.sample_rows?.length > 0 && (
            <div className="table-scroll-container">
              <table className="table table-sm table-striped mb-0 small">
                <thead className="table-light">
                  <tr>
                    {(previewResult.output_schema || []).map((c) => (
                      <th key={c.name}>{c.name}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {previewResult.sample_rows.slice(0, 6).map((r, idx) => (
                    <tr key={idx}>
                      {(previewResult.output_schema || []).map((c) => (
                        <td key={c.name}>
                          {r[c.name] === null ? (
                            <span className="text-muted">NULL</span>
                          ) : (
                            String(r[c.name])
                          )}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      <div>
        <h3 className="h6 fw-bold mb-2">Saved Clean Copies</h3>
        <ErrorAlert error={runsError} onRetry={() => loadRuns()} />
        <DataTable
          loading={runsLoading}
          rows={runs}
          emptyTitle="No cleaned copies saved yet"
          emptyDescription="Click any preset above to preview and apply safe edits."
          columns={[
            {
              key: 'status',
              label: 'Status',
              render: (r) => <StatusBadge status={r.status} label={r.status} />,
            },
            {
              key: 'impact',
              label: 'Impact',
              render: (r) =>
                r.cleaning_summary
                  ? `${formatNumber(r.cleaning_summary.before_rows)}→${formatNumber(r.cleaning_summary.after_rows)} rows · ${formatNumber(r.cleaning_summary.cells_modified)} modified`
                  : r.error_message || '—',
            },
            {
              key: 'artifact',
              label: 'Copy',
              render: (r) =>
                r.output_checksum_sha256 ? (
                  <span className="font-mono small">
                    {formatBytes(r.output_file_size)} · {shortDigest(r.output_checksum_sha256)}
                  </span>
                ) : (
                  '—'
                ),
            },
            {
              key: 'created_at',
              label: 'Created',
              render: (r) => formatDateTime(r.created_at),
            },
            {
              key: 'actions',
              label: 'Preview',
              headerClassName: 'text-end',
              cellClassName: 'text-end',
              render: (r) =>
                r.status === 'COMPLETED' && (
                  <button
                    type="button"
                    className="btn btn-outline-primary btn-sm"
                    onClick={() => inspectCleanedRows(r.id)}
                  >
                    Sample Rows
                  </button>
                ),
            },
          ]}
        />
      </div>

      {inspectedRunId && (
        <div className="surface-card p-3">
          <div className="d-flex justify-content-between align-items-center mb-2">
            <h4 className="h6 fw-bold mb-0">Cleaned Sample Rows</h4>
            <button
              type="button"
              className="btn-close btn-sm"
              aria-label="Close sample rows"
              onClick={() => {
                setInspectedRunId('');
                setRunRowsData(null);
              }}
            />
          </div>
          {runRowsLoading ? (
            <span className="small text-secondary">Loading sample rows...</span>
          ) : (
            runRowsData && (
              <div className="table-scroll-container">
                <table className="table table-sm table-striped mb-0 small">
                  <thead className="table-light">
                    <tr>
                      {(runRowsData.columns || []).map((col) => (
                        <th key={col}>{col}</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {(runRowsData.rows || []).map((row, idx) => (
                      <tr key={idx}>
                        {(runRowsData.columns || []).map((col) => (
                          <td key={col}>
                            {row[col] === null ? (
                              <span className="text-muted">NULL</span>
                            ) : (
                              String(row[col])
                            )}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )
          )}
        </div>
      )}
    </div>
  );
}
