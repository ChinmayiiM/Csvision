import { useMemo } from 'react';
import { resolveWidgetKey } from '../../utils/widgetDefaults';

const AGG_FNS = ['COUNT', 'COUNT_DISTINCT', 'SUM', 'AVG', 'MIN', 'MAX', 'MEDIAN', 'STDDEV', 'VARIANCE'];
const TREND_FNS = ['COUNT', 'COUNT_DISTINCT', 'SUM', 'AVG', 'MIN', 'MAX', 'MEDIAN'];

export function WidgetConfigForm({
  draft,
  onChange,
  builderDatasets = [],
  fieldCaps = null,
  loadingFields = false,
}) {
  const widgetKey = resolveWidgetKey(draft.widget_type, draft.chart_type);
  const cfg = draft.configuration || {};
  const disp = draft.display_options || {};

  const measures = useMemo(() => fieldCaps?.eligible_measures || [], [fieldCaps]);
  const dimensions = useMemo(() => fieldCaps?.eligible_dimensions || [], [fieldCaps]);
  const temporals = useMemo(() => fieldCaps?.eligible_temporal_fields || [], [fieldCaps]);
  const allCols = useMemo(
    () => (fieldCaps?.fields || []).map((f) => f.column_name),
    [fieldCaps],
  );

  const selectedDsEntry = builderDatasets.find((d) => d.dataset_id === draft.data_source?.dataset_id);
  const dsVersions = selectedDsEntry?.versions || [];
  const dsCleaningRuns = (selectedDsEntry?.cleaning_runs || []).filter(
    (cr) => !draft.data_source?.dataset_version_id || cr.source_version_id === draft.data_source.dataset_version_id,
  );

  const setCfg = (patch) => onChange({ ...draft, configuration: { ...cfg, ...patch } });
  const setDisp = (patch) => onChange({ ...draft, display_options: { ...disp, ...patch } });

  return (
    <div className="d-flex flex-column gap-3">
      <div className="row g-2">
        <div className="col-md-6">
          <label htmlFor="w-title" className="form-label small fw-semibold mb-1">
            Widget Title *
          </label>
          <input
            id="w-title"
            type="text"
            required
            className="form-control form-control-sm"
            value={draft.title || ''}
            onChange={(e) => onChange({ ...draft, title: e.target.value })}
          />
        </div>
        <div className="col-md-6">
          <label htmlFor="w-subtitle" className="form-label small fw-semibold mb-1">
            Subtitle
          </label>
          <input
            id="w-subtitle"
            type="text"
            className="form-control form-control-sm"
            value={disp.subtitle || ''}
            onChange={(e) => setDisp({ subtitle: e.target.value || undefined })}
          />
        </div>
      </div>

      {/* Dataset Source Binding */}
      <div className="surface-subtle p-2 rounded border">
        <div className="small fw-semibold mb-2">Data Source Lineage</div>
        <div className="row g-2">
          <div className="col-md-4">
            <label htmlFor="w-ds" className="form-label small mb-1">
              Dataset {widgetKey === 'text' ? '(Optional)' : '*'}
            </label>
            <select
              id="w-ds"
              className="form-select form-select-sm"
              value={draft.data_source?.dataset_id || ''}
              onChange={(e) => {
                const dsId = e.target.value || null;
                const dsObj = builderDatasets.find((d) => d.dataset_id === dsId);
                onChange({
                  ...draft,
                  data_source: {
                    dataset_id: dsId,
                    dataset_version_id: dsObj?.latest_version_id || dsObj?.versions?.[0]?.id || null,
                    cleaning_run_id: null,
                  },
                });
              }}
            >
              <option value="">None / Select dataset...</option>
              {builderDatasets.map((ds) => (
                <option key={ds.dataset_id} value={ds.dataset_id}>
                  {ds.name} ({ds.status})
                </option>
              ))}
            </select>
          </div>
          <div className="col-md-4">
            <label htmlFor="w-ver" className="form-label small mb-1">
              Version
            </label>
            <select
              id="w-ver"
              className="form-select form-select-sm"
              disabled={!draft.data_source?.dataset_id}
              value={draft.data_source?.dataset_version_id || ''}
              onChange={(e) =>
                onChange({
                  ...draft,
                  data_source: {
                    ...draft.data_source,
                    dataset_version_id: e.target.value || null,
                    cleaning_run_id: null,
                  },
                })
              }
            >
              {dsVersions.map((v) => (
                <option key={v.id} value={v.id}>
                  v{v.version_number} ({v.row_count ?? 0} rows)
                </option>
              ))}
            </select>
          </div>
          <div className="col-md-4">
            <label htmlFor="w-clean" className="form-label small mb-1">
              Cleaning Run
            </label>
            <select
              id="w-clean"
              className="form-select form-select-sm"
              disabled={!draft.data_source?.dataset_version_id}
              value={draft.data_source?.cleaning_run_id || ''}
              onChange={(e) =>
                onChange({
                  ...draft,
                  data_source: {
                    ...draft.data_source,
                    cleaning_run_id: e.target.value || null,
                  },
                })
              }
            >
              <option value="">Original Analytical Parquet</option>
              {dsCleaningRuns.map((cr) => (
                <option key={cr.id} value={cr.id}>
                  Run ({cr.output_row_count ?? 0} rows)
                </option>
              ))}
            </select>
          </div>
        </div>
        {loadingFields && <div className="small text-muted mt-1">Inspecting schema columns...</div>}
      </div>

      {/* Type-Specific Configuration Controls */}
      {widgetKey === 'kpi' && (
        <div className="row g-2">
          <div className="col-md-4">
            <label htmlFor="kpi-fn" className="form-label small fw-semibold mb-1">
              Aggregation Function
            </label>
            <select
              id="kpi-fn"
              className="form-select form-select-sm"
              value={cfg.metric?.function || 'COUNT'}
              onChange={(e) =>
                setCfg({
                  metric: {
                    ...(cfg.metric || {}),
                    function: e.target.value,
                    column:
                      e.target.value === 'COUNT' && !cfg.metric?.column
                        ? null
                        : cfg.metric?.column || measures[0] || allCols[0] || null,
                  },
                })
              }
            >
              {AGG_FNS.map((fn) => (
                <option key={fn} value={fn}>
                  {fn}
                </option>
              ))}
            </select>
          </div>
          <div className="col-md-4">
            <label htmlFor="kpi-col" className="form-label small fw-semibold mb-1">
              Column
            </label>
            <select
              id="kpi-col"
              className="form-select form-select-sm"
              value={cfg.metric?.column || ''}
              onChange={(e) =>
                setCfg({ metric: { ...(cfg.metric || {}), column: e.target.value || null } })
              }
            >
              <option value="">All Rows (*)</option>
              {(cfg.metric?.function === 'COUNT' || cfg.metric?.function === 'COUNT_DISTINCT'
                ? allCols
                : measures
              ).map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
          </div>
          <div className="col-md-4">
            <label htmlFor="kpi-fmt" className="form-label small fw-semibold mb-1">
              Number Style
            </label>
            <select
              id="kpi-fmt"
              className="form-select form-select-sm"
              value={cfg.number_format || 'number'}
              onChange={(e) => setCfg({ number_format: e.target.value })}
            >
              <option value="number">Number</option>
              <option value="percent">Percent</option>
              <option value="compact">Compact</option>
            </select>
          </div>
        </div>
      )}

      {widgetKey === 'table' && (
        <div className="d-flex flex-column gap-2">
          <div>
            <div className="small fw-semibold mb-1">Visible Columns *</div>
            <div className="d-flex flex-wrap gap-2">
              {allCols.map((col) => {
                const selected = Array.isArray(cfg.columns) && cfg.columns.includes(col);
                return (
                  <label key={col} className="form-check form-check-inline small border rounded px-2 py-1 bg-white">
                    <input
                      type="checkbox"
                      className="form-check-input me-1"
                      checked={selected}
                      onChange={() => {
                        const prev = Array.isArray(cfg.columns) ? cfg.columns : [];
                        const next = selected ? prev.filter((c) => c !== col) : [...prev, col];
                        setCfg({ columns: next });
                      }}
                    />
                    {col}
                  </label>
                );
              })}
            </div>
          </div>
          <div className="row g-2">
            <div className="col-md-4">
              <label htmlFor="tbl-sort" className="form-label small mb-1">
                Default Sort Column
              </label>
              <select
                id="tbl-sort"
                className="form-select form-select-sm"
                value={cfg.sort_by || ''}
                onChange={(e) => setCfg({ sort_by: e.target.value || null })}
              >
                <option value="">None</option>
                {(cfg.columns || []).map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
            </div>
            <div className="col-md-4">
              <label htmlFor="tbl-size" className="form-label small mb-1">
                Page Size (1–100)
              </label>
              <input
                id="tbl-size"
                type="number"
                min={1}
                max={100}
                className="form-control form-control-sm"
                value={cfg.page_size ?? 20}
                onChange={(e) => setCfg({ page_size: Number(e.target.value) || 20 })}
              />
            </div>
            <div className="col-md-4 d-flex align-items-end">
              <label className="form-check small">
                <input
                  type="checkbox"
                  className="form-check-input"
                  checked={Boolean(cfg.show_row_numbers)}
                  onChange={(e) => setCfg({ show_row_numbers: e.target.checked })}
                />
                Show row numbers
              </label>
            </div>
          </div>
        </div>
      )}

      {widgetKey === 'bar' && (
        <div className="row g-2">
          <div className="col-md-3">
            <label htmlFor="bar-variant" className="form-label small fw-semibold mb-1">
              Variant
            </label>
            <select
              id="bar-variant"
              className="form-select form-select-sm"
              value={cfg.variant || 'vertical'}
              onChange={(e) => {
                const v = e.target.value;
                setCfg({
                  variant: v,
                  series_column: v === 'grouped' || v === 'stacked' ? cfg.series_column || dimensions[1] || null : null,
                });
              }}
            >
              <option value="vertical">Vertical</option>
              <option value="horizontal">Horizontal</option>
              <option value="grouped">Grouped</option>
              <option value="stacked">Stacked</option>
            </select>
          </div>
          <div className="col-md-3">
            <label htmlFor="bar-dim" className="form-label small fw-semibold mb-1">
              Category Column *
            </label>
            <select
              id="bar-dim"
              className="form-select form-select-sm"
              value={cfg.dimension_column || ''}
              onChange={(e) => setCfg({ dimension_column: e.target.value })}
            >
              {dimensions.concat(temporals).map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
          </div>
          {(cfg.variant === 'grouped' || cfg.variant === 'stacked') && (
            <div className="col-md-3">
              <label htmlFor="bar-series" className="form-label small fw-semibold mb-1">
                Series Breakdown
              </label>
              <select
                id="bar-series"
                className="form-select form-select-sm"
                value={cfg.series_column || ''}
                onChange={(e) => setCfg({ series_column: e.target.value || null })}
              >
                {dimensions
                  .filter((d) => d !== cfg.dimension_column)
                  .map((c) => (
                    <option key={c} value={c}>
                      {c}
                    </option>
                  ))}
              </select>
            </div>
          )}
          <div className="col-md-3">
            <label htmlFor="bar-fn" className="form-label small fw-semibold mb-1">
              Metric Function
            </label>
            <select
              id="bar-fn"
              className="form-select form-select-sm"
              value={cfg.measures?.[0]?.function || 'COUNT'}
              onChange={(e) =>
                setCfg({
                  measures: [{ ...(cfg.measures?.[0] || {}), function: e.target.value }],
                })
              }
            >
              {AGG_FNS.map((fn) => (
                <option key={fn} value={fn}>
                  {fn}
                </option>
              ))}
            </select>
          </div>
          <div className="col-md-4">
            <label htmlFor="bar-mcol" className="form-label small fw-semibold mb-1">
              Metric Column
            </label>
            <select
              id="bar-mcol"
              className="form-select form-select-sm"
              value={cfg.measures?.[0]?.column || ''}
              onChange={(e) =>
                setCfg({
                  measures: [{ ...(cfg.measures?.[0] || { function: 'COUNT' }), column: e.target.value || null }],
                })
              }
            >
              <option value="">All Rows (*)</option>
              {measures.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
          </div>
        </div>
      )}

      {(widgetKey === 'line' || widgetKey === 'area') && (
        <div className="row g-2">
          <div className="col-md-3">
            <label htmlFor="line-mode" className="form-label small fw-semibold mb-1">
              X-Axis Mode
            </label>
            <select
              id="line-mode"
              className="form-select form-select-sm"
              value={cfg.mode || 'time_series'}
              onChange={(e) => {
                const m = e.target.value;
                setCfg(
                  m === 'time_series'
                    ? {
                        mode: 'time_series',
                        date_column: temporals[0] || '',
                        dimension_column: null,
                        granularity: cfg.granularity || 'month',
                        missing_periods: cfg.missing_periods || 'omit',
                      }
                    : {
                        mode: 'category',
                        date_column: null,
                        dimension_column: dimensions[0] || allCols[0] || '',
                        granularity: null,
                        missing_periods: null,
                      },
                );
              }}
            >
              <option value="time_series" disabled={temporals.length === 0}>
                Time Series
              </option>
              <option value="category">Ordered Category</option>
            </select>
          </div>
          {cfg.mode === 'time_series' ? (
            <>
              <div className="col-md-3">
                <label htmlFor="line-date" className="form-label small fw-semibold mb-1">
                  Date Column
                </label>
                <select
                  id="line-date"
                  className="form-select form-select-sm"
                  value={cfg.date_column || ''}
                  onChange={(e) => setCfg({ date_column: e.target.value })}
                >
                  {temporals.map((c) => (
                    <option key={c} value={c}>
                      {c}
                    </option>
                  ))}
                </select>
              </div>
              <div className="col-md-2">
                <label htmlFor="line-gran" className="form-label small fw-semibold mb-1">
                  Granularity
                </label>
                <select
                  id="line-gran"
                  className="form-select form-select-sm"
                  value={cfg.granularity || 'month'}
                  onChange={(e) => setCfg({ granularity: e.target.value })}
                >
                  {['day', 'week', 'month', 'quarter', 'year'].map((g) => (
                    <option key={g} value={g}>
                      {g}
                    </option>
                  ))}
                </select>
              </div>
            </>
          ) : (
            <div className="col-md-5">
              <label htmlFor="line-dim" className="form-label small fw-semibold mb-1">
                Category Column
              </label>
              <select
                id="line-dim"
                className="form-select form-select-sm"
                value={cfg.dimension_column || ''}
                onChange={(e) => setCfg({ dimension_column: e.target.value })}
              >
                {dimensions.concat(allCols).map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
            </div>
          )}
          <div className="col-md-2">
            <label htmlFor="line-fn" className="form-label small fw-semibold mb-1">
              Measure
            </label>
            <select
              id="line-fn"
              className="form-select form-select-sm"
              value={cfg.measures?.[0]?.function || 'COUNT'}
              onChange={(e) =>
                setCfg({
                  measures: [{ ...(cfg.measures?.[0] || {}), function: e.target.value }],
                })
              }
            >
              {TREND_FNS.map((fn) => (
                <option key={fn} value={fn}>
                  {fn}
                </option>
              ))}
            </select>
          </div>
          <div className="col-md-2">
            <label htmlFor="line-col" className="form-label small fw-semibold mb-1">
              Column
            </label>
            <select
              id="line-col"
              className="form-select form-select-sm"
              value={cfg.measures?.[0]?.column || ''}
              onChange={(e) =>
                setCfg({
                  measures: [{ ...(cfg.measures?.[0] || { function: 'COUNT' }), column: e.target.value || null }],
                })
              }
            >
              <option value="">*</option>
              {measures.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
          </div>
        </div>
      )}

      {(widgetKey === 'pie' || widgetKey === 'donut') && (
        <div className="row g-2">
          <div className="col-md-4">
            <label htmlFor="pie-dim" className="form-label small fw-semibold mb-1">
              Slice Dimension *
            </label>
            <select
              id="pie-dim"
              className="form-select form-select-sm"
              value={cfg.dimension_column || ''}
              onChange={(e) => setCfg({ dimension_column: e.target.value })}
            >
              {dimensions.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
          </div>
          <div className="col-md-3">
            <label htmlFor="pie-fn" className="form-label small fw-semibold mb-1">
              Aggregation
            </label>
            <select
              id="pie-fn"
              className="form-select form-select-sm"
              value={cfg.measure?.function || 'COUNT'}
              onChange={(e) => setCfg({ measure: { ...(cfg.measure || {}), function: e.target.value } })}
            >
              {AGG_FNS.map((fn) => (
                <option key={fn} value={fn}>
                  {fn}
                </option>
              ))}
            </select>
          </div>
          <div className="col-md-3">
            <label htmlFor="pie-col" className="form-label small fw-semibold mb-1">
              Measure Column
            </label>
            <select
              id="pie-col"
              className="form-select form-select-sm"
              value={cfg.measure?.column || ''}
              onChange={(e) =>
                setCfg({ measure: { ...(cfg.measure || { function: 'COUNT' }), column: e.target.value || null } })
              }
            >
              <option value="">Row count (*)</option>
              {measures.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
          </div>
          <div className="col-md-2">
            <label htmlFor="pie-slices" className="form-label small fw-semibold mb-1">
              Max Slices
            </label>
            <input
              id="pie-slices"
              type="number"
              min={2}
              max={12}
              className="form-control form-control-sm"
              value={cfg.max_slices ?? 8}
              onChange={(e) => setCfg({ max_slices: Number(e.target.value) || 8 })}
            />
          </div>
        </div>
      )}

      {widgetKey === 'histogram' && (
        <div className="row g-2">
          <div className="col-md-6">
            <label htmlFor="hist-col" className="form-label small fw-semibold mb-1">
              Numeric Column *
            </label>
            <select
              id="hist-col"
              className="form-select form-select-sm"
              value={cfg.column || ''}
              onChange={(e) => setCfg({ column: e.target.value })}
            >
              {measures.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
          </div>
          <div className="col-md-3">
            <label htmlFor="hist-bins" className="form-label small fw-semibold mb-1">
              Bins (2–50)
            </label>
            <input
              id="hist-bins"
              type="number"
              min={2}
              max={50}
              className="form-control form-control-sm"
              value={cfg.bins ?? 10}
              onChange={(e) => setCfg({ bins: Number(e.target.value) || 10 })}
            />
          </div>
        </div>
      )}

      {widgetKey === 'scatter' && (
        <div className="row g-2">
          <div className="col-md-4">
            <label htmlFor="scat-x" className="form-label small fw-semibold mb-1">
              X Numeric Column *
            </label>
            <select
              id="scat-x"
              className="form-select form-select-sm"
              value={cfg.x_column || ''}
              onChange={(e) => setCfg({ x_column: e.target.value })}
            >
              {measures.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
          </div>
          <div className="col-md-4">
            <label htmlFor="scat-y" className="form-label small fw-semibold mb-1">
              Y Numeric Column *
            </label>
            <select
              id="scat-y"
              className="form-select form-select-sm"
              value={cfg.y_column || ''}
              onChange={(e) => setCfg({ y_column: e.target.value })}
            >
              {measures.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
          </div>
          <div className="col-md-4">
            <label htmlFor="scat-grp" className="form-label small fw-semibold mb-1">
              Color By Dimension
            </label>
            <select
              id="scat-grp"
              className="form-select form-select-sm"
              value={cfg.color_by_column || ''}
              onChange={(e) => setCfg({ color_by_column: e.target.value || null })}
            >
              <option value="">None</option>
              {dimensions.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
          </div>
        </div>
      )}

      {widgetKey === 'heatmap' && (
        <div className="d-flex flex-column gap-2">
          <div className="row g-2">
            <div className="col-md-4">
              <label htmlFor="hm-mode" className="form-label small fw-semibold mb-1">
                Heatmap Mode
              </label>
              <select
                id="hm-mode"
                className="form-select form-select-sm"
                value={cfg.mode || 'grouped_matrix'}
                onChange={(e) => {
                  const m = e.target.value;
                  setCfg(
                    m === 'correlation_matrix'
                      ? {
                          mode: 'correlation_matrix',
                          columns: measures.slice(0, 4),
                          correlation_method: 'pearson',
                          row_column: null,
                          column_column: null,
                          measure: null,
                        }
                      : {
                          mode: 'grouped_matrix',
                          columns: null,
                          row_column: dimensions[0] || '',
                          column_column: dimensions[1] || dimensions[0] || '',
                          measure: measures[0]
                            ? { function: 'SUM', column: measures[0] }
                            : { function: 'COUNT' },
                        },
                  );
                }}
              >
                <option value="grouped_matrix">Grouped 2D Matrix</option>
                <option value="correlation_matrix" disabled={measures.length < 2}>
                  Correlation Matrix
                </option>
              </select>
            </div>
            {cfg.mode === 'grouped_matrix' && (
              <>
                <div className="col-md-4">
                  <label htmlFor="hm-row" className="form-label small fw-semibold mb-1">
                    Row Dimension
                  </label>
                  <select
                    id="hm-row"
                    className="form-select form-select-sm"
                    value={cfg.row_column || ''}
                    onChange={(e) => setCfg({ row_column: e.target.value })}
                  >
                    {dimensions.map((c) => (
                      <option key={c} value={c}>
                        {c}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="col-md-4">
                  <label htmlFor="hm-col" className="form-label small fw-semibold mb-1">
                    Column Dimension
                  </label>
                  <select
                    id="hm-col"
                    className="form-select form-select-sm"
                    value={cfg.column_column || ''}
                    onChange={(e) => setCfg({ column_column: e.target.value })}
                  >
                    {dimensions.map((c) => (
                      <option key={c} value={c}>
                        {c}
                      </option>
                    ))}
                  </select>
                </div>
              </>
            )}
          </div>
          {cfg.mode === 'correlation_matrix' && (
            <div className="d-flex flex-wrap gap-2">
              {measures.map((col) => {
                const selected = Array.isArray(cfg.columns) && cfg.columns.includes(col);
                return (
                  <label key={col} className="form-check form-check-inline small border rounded px-2 py-1 bg-white">
                    <input
                      type="checkbox"
                      className="form-check-input me-1"
                      checked={selected}
                      onChange={() => {
                        const prev = Array.isArray(cfg.columns) ? cfg.columns : [];
                        const next = selected ? prev.filter((c) => c !== col) : [...prev, col];
                        setCfg({ columns: next });
                      }}
                    />
                    {col}
                  </label>
                );
              })}
            </div>
          )}
        </div>
      )}

      {widgetKey === 'quality' && (
        <div className="row g-2">
          <div className="col-md-4">
            <label htmlFor="qual-sev" className="form-label small fw-semibold mb-1">
              Minimum Severity
            </label>
            <select
              id="qual-sev"
              className="form-select form-select-sm"
              value={cfg.min_severity || 'INFO'}
              onChange={(e) => setCfg({ min_severity: e.target.value })}
            >
              {['INFO', 'LOW', 'MEDIUM', 'HIGH', 'CRITICAL'].map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
          </div>
          <div className="col-md-4">
            <label htmlFor="qual-max" className="form-label small fw-semibold mb-1">
              Max Issues
            </label>
            <input
              id="qual-max"
              type="number"
              min={1}
              max={25}
              className="form-control form-control-sm"
              value={cfg.max_issues ?? 10}
              onChange={(e) => setCfg({ max_issues: Number(e.target.value) || 10 })}
            />
          </div>
        </div>
      )}

      {widgetKey === 'text' && (
        <div>
          <label htmlFor="txt-content" className="form-label small fw-semibold mb-1">
            Narrative Content (Plain Text) *
          </label>
          <textarea
            id="txt-content"
            rows={3}
            required
            maxLength={4000}
            className="form-control form-control-sm"
            value={cfg.content || ''}
            onChange={(e) => setCfg({ content: e.target.value })}
          />
        </div>
      )}

      {/* Presentation & Formatting Options */}
      <div className="surface-subtle p-2 rounded border">
        <div className="small fw-semibold mb-2">Presentation &amp; Formatting</div>
        <div className="row g-2">
          <div className="col-md-3">
            <label htmlFor="w-width" className="form-label small mb-1">
              Grid Width (1–12 cols)
            </label>
            <input
              id="w-width"
              type="number"
              min={1}
              max={12}
              className="form-control form-control-sm"
              value={draft.width ?? 6}
              onChange={(e) => onChange({ ...draft, width: Number(e.target.value) || 6 })}
            />
          </div>
          <div className="col-md-3">
            <label htmlFor="w-accent" className="form-label small mb-1">
              Accent Hex (#RRGGBB)
            </label>
            <input
              id="w-accent"
              type="text"
              placeholder="#0F766E"
              className="form-control form-control-sm"
              value={disp.accent_color || ''}
              onChange={(e) => setDisp({ accent_color: e.target.value || undefined })}
            />
          </div>
          <div className="col-md-3">
            <label htmlFor="w-null" className="form-label small mb-1">
              Null Display
            </label>
            <select
              id="w-null"
              className="form-select form-select-sm"
              value={disp.null_display || 'dash'}
              onChange={(e) => setDisp({ null_display: e.target.value })}
            >
              <option value="dash">Dash (—)</option>
              <option value="zero">Zero (0)</option>
              <option value="omit">Omit</option>
              <option value="empty_label">Empty label</option>
            </select>
          </div>
          <div className="col-md-3 d-flex align-items-end">
            <label className="form-check small">
              <input
                type="checkbox"
                className="form-check-input"
                checked={draft.is_visible !== false}
                onChange={(e) => onChange({ ...draft, is_visible: e.target.checked })}
              />
              Visible on Dashboard
            </label>
          </div>
        </div>
      </div>
    </div>
  );
}
