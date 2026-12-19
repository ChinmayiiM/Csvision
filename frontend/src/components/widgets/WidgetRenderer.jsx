import { useMemo } from 'react';
import { Bar, Doughnut, Line, Pie, Scatter } from 'react-chartjs-2';
import {
  DEFAULT_SERIES_PALETTE,
  ensureChartsRegistered,
  formatDisplayValue,
  hexWithAlpha,
} from '../../utils/chartSetup';
import { StatusBadge } from '../StatusBadge';
import { LoadingSpinner } from '../LoadingSpinner';

ensureChartsRegistered();

function resolvePalette(displayOptions, configuration) {
  const custom = displayOptions?.color_palette || configuration?.color_palette;
  if (Array.isArray(custom) && custom.length > 0) {
    return custom;
  }
  return DEFAULT_SERIES_PALETTE;
}

function getComparisonTone(delta, trendDirection = 'higher_is_better') {
  if (delta == null || Number(delta) === 0 || trendDirection === 'neutral') {
    return 'text-secondary bg-light border';
  }
  const positive = Number(delta) > 0;
  const isGood = trendDirection === 'lower_is_better' ? !positive : positive;
  return isGood
    ? 'text-success bg-success-subtle border border-success-subtle'
    : 'text-danger bg-danger-subtle border border-danger-subtle';
}

function buildLegendOption(displayOptions, showByDefault = true) {
  const legendCfg = displayOptions?.legend;
  const visible = legendCfg?.visible !== undefined ? legendCfg.visible : showByDefault;
  const pos = legendCfg?.position || 'bottom';
  if (!visible || pos === 'hidden') {
    return { display: false };
  }
  return {
    display: true,
    position: pos,
    labels: { boxWidth: 12, usePointStyle: true },
  };
}

function buildScaleAxes(displayOptions, configuration, isHorizontal = false) {
  const xLabel = displayOptions?.x_axis?.label || '';
  const yLabel = displayOptions?.y_axis?.label || '';
  const stacked =
    configuration?.variant === 'stacked' || Boolean(configuration?.stacked);

  const primaryAxis = {
    stacked,
    title: {
      display: Boolean(isHorizontal ? yLabel : xLabel),
      text: isHorizontal ? yLabel : xLabel,
    },
    grid: { display: false },
  };

  const valueAxis = {
    stacked,
    beginAtZero: displayOptions?.y_axis?.begin_at_zero !== false,
    title: {
      display: Boolean(isHorizontal ? xLabel : yLabel),
      text: isHorizontal ? xLabel : yLabel,
    },
  };

  return isHorizontal ? { x: valueAxis, y: primaryAxis } : { x: primaryAxis, y: valueAxis };
}

function KpiWidgetBody({ widget, data, displayOptions, onInteract, hasInteraction }) {
  const numFormat = displayOptions?.number_format || widget?.configuration?.number_format || {};
  const nullMode = displayOptions?.null_display || 'dash';
  const nullLabel = displayOptions?.null_label || null;
  const primaryValue = Array.isArray(data?.values) ? data.values[0] : null;
  const primaryLabel = data?.labels?.[0] || data?.metadata?.function || 'Metric';
  const comp = data?.metadata?.comparison;
  const kpiCfg = widget?.configuration || {};
  const trendDir = kpiCfg.comparison?.trend_polarity || 'higher_is_better';
  const showSparkline = Boolean(comp);

  // Evaluate conditional thresholds if configured cleanly
  let thresholdClass = '';
  const thresholdRules = kpiCfg.conditional_thresholds || [];
  if (typeof primaryValue === 'number' && Array.isArray(thresholdRules)) {
    for (const rule of thresholdRules) {
      const val = Number(primaryValue);
      const tVal = Number(rule.value);
      const matched =
        (rule.operator === 'gte' && val >= tVal) ||
        (rule.operator === 'gt' && val > tVal) ||
        (rule.operator === 'lte' && val <= tVal) ||
        (rule.operator === 'lt' && val < tVal) ||
        (rule.operator === 'between' &&
          Array.isArray(rule.values) &&
          val >= Number(rule.values[0]) &&
          val <= Number(rule.values[1]));
      if (matched) {
        thresholdClass =
          rule.tone === 'negative'
            ? 'text-danger'
            : rule.tone === 'warning'
              ? 'text-warning'
              : rule.tone === 'positive'
                ? 'text-success'
                : 'text-primary';
        break;
      }
    }
  }

  return (
    <div className="d-flex flex-column justify-content-between h-100 py-2">
      <div>
        <div className="small text-secondary text-uppercase fw-semibold mb-1">{primaryLabel}</div>
        <div
          className={`display-6 fw-bold mb-2 ${thresholdClass}`}
          style={
            !thresholdClass && displayOptions?.accent_color
              ? { color: displayOptions.accent_color }
              : undefined
          }
        >
          {formatDisplayValue(primaryValue, {
            numberFormat: numFormat,
            nullDisplay: nullMode,
            nullLabel,
          })}
        </div>
      </div>

      <div className="d-flex flex-wrap align-items-center justify-content-between gap-2">
        {showSparkline && (
          <span
            className={`badge rounded-pill px-2 py-1 ${getComparisonTone(comp.delta, trendDir)}`}
          >
            {comp.delta > 0 ? '+' : ''}
            {formatDisplayValue(comp.delta, { numberFormat: numFormat })}
            {comp.percentage_delta != null ? ` (${comp.percentage_delta > 0 ? '+' : ''}${comp.percentage_delta}%)` : ''}
            {comp.mode === 'fixed_target' ? ` vs target ${comp.target_value}` : ''}
            {comp.mode === 'previous_period' && comp.previous_period
              ? ` vs ${comp.previous_period}`
              : ''}
          </span>
        )}
        <span className="small text-muted">
          {data?.metadata?.matched_rows != null
            ? `${Number(data.metadata.matched_rows).toLocaleString()} matched rows`
            : ''}
        </span>
      </div>

      {hasInteraction && (
        <div className="mt-2">
          <button
            type="button"
            className="btn btn-outline-primary btn-sm"
            onClick={() => onInteract?.(widget, primaryValue)}
          >
            Trigger Widget Filter
          </button>
        </div>
      )}
    </div>
  );
}

function TableWidgetBody({ widget, data, displayOptions, onInteract, hasInteraction }) {
  const rows = Array.isArray(data?.rows) ? data.rows : [];
  const cfgCols = widget?.configuration?.columns;
  const schemaCols = Array.isArray(data?.data_schema?.fields)
    ? data.data_schema.fields.map((f) => f.name)
    : [];
  const visibleCols =
    Array.isArray(cfgCols) && cfgCols.length > 0
      ? cfgCols
      : schemaCols.length > 0
        ? schemaCols
        : Object.keys(rows[0] || {});

  const colOverrides = widget?.configuration?.column_options || {};
  const showRowNumbers = Boolean(widget?.configuration?.show_row_numbers);
  const nullMode = displayOptions?.null_display || 'dash';
  const nullLabel = displayOptions?.null_label || null;
  const defaultNumFmt = displayOptions?.number_format || null;

  if (rows.length === 0) {
    return (
      <div className="text-center text-muted small py-4">
        {displayOptions?.empty_state?.message || 'No table rows matched the active query.'}
      </div>
    );
  }

  return (
    <div className="table-scroll-container" style={{ maxHeight: 320 }}>
      <table className="table table-sm table-hover align-middle mb-0 small">
        <thead className="table-light sticky-top">
          <tr>
            {showRowNumbers && <th scope="col">#</th>}
            {visibleCols.map((col) => {
              const override = colOverrides[col];
              if (override?.visible === false) {
                return null;
              }
              return (
                <th key={col} scope="col">
                  {override?.label || col}
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, rIdx) => (
            <tr
              key={rIdx}
              style={hasInteraction ? { cursor: 'pointer' } : undefined}
              onClick={
                hasInteraction
                  ? () => {
                      const firstKey = visibleCols[0];
                      if (firstKey) onInteract?.(widget, row[firstKey]);
                    }
                  : undefined
              }
            >
              {showRowNumbers && <td className="text-muted">{rIdx + 1}</td>}
              {visibleCols.map((col) => {
                const override = colOverrides[col];
                if (override?.visible === false) {
                  return null;
                }
                const formatted = formatDisplayValue(row[col], {
                  numberFormat: override?.number_format || defaultNumFmt,
                  nullDisplay: nullMode,
                  nullLabel,
                });
                return <td key={col}>{formatted}</td>;
              })}
            </tr>
          ))}
        </tbody>
      </table>
      {data?.metadata?.total_rows != null && (
        <div className="small text-muted mt-2">
          Showing {rows.length} of {Number(data.metadata.total_rows).toLocaleString()} rows
        </div>
      )}
    </div>
  );
}

function HeatmapWidgetBody({ widget, data, displayOptions, onInteract, hasInteraction }) {
  const mode = data?.data_schema?.mode || widget?.configuration?.mode || 'grouped_matrix';
  const palette = resolvePalette(displayOptions, widget?.configuration);
  const accent = palette[0] || '#0f766e';

  const matrix = useMemo(() => {
    const rows = Array.isArray(data?.rows) ? data.rows : [];
    if (mode === 'correlation_matrix') {
      const cols = Array.isArray(data?.labels) ? data.labels : [];
      const map = new Map();
      rows.forEach((cell) => map.set(`${cell.row}::${cell.column}`, cell.value));
      return { rowLabels: cols, colLabels: cols, getValue: (r, c) => map.get(`${r}::${c}`) };
    }
    const rowCol = data?.data_schema?.row_column || widget?.configuration?.row_column;
    const colCol = data?.data_schema?.column_column || widget?.configuration?.column_column;
    const measureAlias = data?.data_schema?.measure?.alias;
    const rLabels = Array.isArray(data?.labels) ? data.labels : [];
    const cLabels = Array.isArray(data?.series?.[0]?.columns) ? data.series[0].columns : [];
    const map = new Map();
    rows.forEach((r) => {
      if (rowCol && colCol && measureAlias) {
        map.set(`${String(r[rowCol])}::${String(r[colCol])}`, r[measureAlias]);
      }
    });
    return {
      rowLabels: rLabels,
      colLabels: cLabels,
      getValue: (r, c) => map.get(`${r}::${c}`),
    };
  }, [data, mode, widget]);

  if (matrix.rowLabels.length === 0 || matrix.colLabels.length === 0) {
    return (
      <div className="text-center text-muted small py-4">
        {displayOptions?.empty_state?.message || 'No matrix cells returned for this heatmap.'}
      </div>
    );
  }

  let minVal = Infinity;
  let maxVal = -Infinity;
  for (const r of matrix.rowLabels) {
    for (const c of matrix.colLabels) {
      const v = matrix.getValue(r, c);
      if (typeof v === 'number' && Number.isFinite(v)) {
        minVal = Math.min(minVal, v);
        maxVal = Math.max(maxVal, v);
      }
    }
  }
  const span = maxVal > minVal ? maxVal - minVal : 1;

  return (
    <div className="table-scroll-container" style={{ maxHeight: 320 }}>
      <table className="table table-bordered table-sm small mb-0 text-center">
        <thead className="table-light">
          <tr>
            <th scope="col" className="text-start">
              {mode === 'correlation_matrix' ? 'Column' : data?.data_schema?.row_column || 'Row'}
            </th>
            {matrix.colLabels.map((c) => (
              <th key={c} scope="col" className="text-truncate" style={{ maxWidth: 110 }}>
                {c}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {matrix.rowLabels.map((rLabel) => (
            <tr key={rLabel}>
              <th scope="row" className="text-start bg-light fw-semibold">
                {rLabel}
              </th>
              {matrix.colLabels.map((cLabel) => {
                const rawVal = matrix.getValue(rLabel, cLabel);
                const numVal = typeof rawVal === 'number' && Number.isFinite(rawVal) ? rawVal : null;
                let bg = 'transparent';
                if (numVal !== null) {
                  if (mode === 'correlation_matrix') {
                    const alpha = Math.min(0.85, Math.max(0.08, Math.abs(numVal) * 0.7));
                    bg = numVal >= 0 ? hexWithAlpha(accent, alpha) : `rgba(220, 38, 38, ${alpha})`;
                  } else {
                    const ratio = (numVal - minVal) / span;
                    bg = hexWithAlpha(accent, 0.1 + ratio * 0.65);
                  }
                }
                return (
                  <td
                    key={cLabel}
                    style={{
                      backgroundColor: bg,
                      cursor: hasInteraction ? 'pointer' : undefined,
                    }}
                  >
                    {hasInteraction ? (
                      <button
                        type="button"
                        className="btn btn-link btn-sm p-0 text-dark text-decoration-none w-100"
                        onClick={() => onInteract?.(widget, rLabel)}
                      >
                        {formatDisplayValue(rawVal, {
                          numberFormat:
                            mode === 'correlation_matrix' ? { decimals: 3 } : displayOptions?.number_format,
                        })}
                      </button>
                    ) : (
                      formatDisplayValue(rawVal, {
                        numberFormat:
                          mode === 'correlation_matrix' ? { decimals: 3 } : displayOptions?.number_format,
                      })
                    )}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function QualityWidgetBody({ data }) {
  const meta = data?.metadata || {};
  const issues = Array.isArray(data?.rows) ? data.rows : [];
  const sevCounts = meta.severity_counts || {};

  if (meta.profile_available === false) {
    return (
      <div className="alert alert-info small mb-0">
        No Phase 4 quality profile found yet for this dataset version. Run dataset profiling first.
      </div>
    );
  }

  return (
    <div className="d-flex flex-column gap-2">
      <div className="d-flex flex-wrap gap-2">
        <span className="badge text-bg-light border">
          Rows: {Number(meta.total_rows ?? 0).toLocaleString()}
        </span>
        <span className="badge text-bg-light border">
          Missing: {meta.missing_percentage != null ? `${Number(meta.missing_percentage).toFixed(2)}%` : '—'}
        </span>
        <span className="badge text-bg-light border">
          Duplicates: {Number(meta.duplicate_rows ?? 0).toLocaleString()}
        </span>
        <span className="badge text-bg-light border">
          Issues: {Number(meta.total_issues ?? issues.length).toLocaleString()}
        </span>
      </div>

      {Object.keys(sevCounts).length > 0 && (
        <div className="d-flex flex-wrap gap-2">
          {Object.entries(sevCounts).map(([sev, count]) => (
            <StatusBadge key={sev} status={sev} label={`${sev}: ${count}`} />
          ))}
        </div>
      )}

      {issues.length > 0 ? (
        <div className="table-scroll-container" style={{ maxHeight: 220 }}>
          <table className="table table-sm mb-0 small">
            <thead className="table-light">
              <tr>
                <th>Severity</th>
                <th>Column</th>
                <th>Issue</th>
                <th className="text-end">Affected</th>
              </tr>
            </thead>
            <tbody>
              {issues.map((issue, idx) => (
                <tr key={`${issue.issue_code || 'issue'}-${idx}`}>
                  <td>
                    <StatusBadge status={issue.severity} />
                  </td>
                  <td className="fw-medium">{issue.column_name || 'Dataset'}</td>
                  <td>{issue.description || issue.issue_code}</td>
                  <td className="text-end">
                    {issue.affected_row_count != null
                      ? `${Number(issue.affected_row_count).toLocaleString()} (${issue.affected_percentage ?? 0}%)`
                      : '—'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="small text-success fw-medium">No quality issues matching severity threshold.</div>
      )}
    </div>
  );
}

function TextWidgetBody({ widget, data, displayOptions }) {
  const content = data?.metadata?.content ?? widget?.configuration?.content ?? '';
  const bindings = Array.isArray(data?.metadata?.summary_bindings)
    ? data.metadata.summary_bindings
    : [];

  return (
    <div className="d-flex flex-column gap-3">
      {content && (
        <p className="mb-0 small text-primary" style={{ whiteSpace: 'pre-wrap' }}>
          {content}
        </p>
      )}
      {bindings.length > 0 && (
        <div className="d-flex flex-wrap gap-2">
          {bindings.map((b, idx) => (
            <div key={`${b.label}-${idx}`} className="surface-subtle border rounded px-3 py-2">
              <div className="small text-muted">{b.label}</div>
              <div className="fw-bold">
                {formatDisplayValue(b.value, {
                  numberFormat: displayOptions?.number_format,
                  nullDisplay: displayOptions?.null_display || 'dash',
                })}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function ChartJsWidgetBody({ widget, data, displayOptions, onInteract, hasInteraction }) {
  const chartType = widget?.chart_type || data?.chart_type;
  const palette = resolvePalette(displayOptions, widget?.configuration);
  const labels = Array.isArray(data?.labels) ? data.labels : [];
  const series = Array.isArray(data?.series) ? data.series : [];

  const handleElementClick = (_event, elements) => {
    if (!hasInteraction || !elements || elements.length === 0) {
      return;
    }
    const el = elements[0];
    if (chartType === 'scatter') {
      const ds = series[el.datasetIndex];
      const pt = ds?.data?.[el.index];
      if (pt) {
        onInteract?.(widget, pt.group ?? pt.x);
      }
      return;
    }
    const clickedLabel = labels[el.index];
    if (clickedLabel !== undefined) {
      onInteract?.(widget, clickedLabel);
    }
  };

  const tooltipEnabled = displayOptions?.tooltip?.enabled !== false;

  if (chartType === 'scatter') {
    const rawPoints = Array.isArray(data?.rows)
      ? data.rows
      : Array.isArray(series[0]?.data)
        ? series[0].data
        : [];
    if (rawPoints.length === 0) {
      return (
        <div className="text-center text-muted small py-4">
          {displayOptions?.empty_state?.message || 'No valid scatter coordinate pairs returned.'}
        </div>
      );
    }

    const grouped = new Map();
    rawPoints.forEach((pt) => {
      const key = pt.group || data?.series?.[0]?.name || 'Observations';
      if (!grouped.has(key)) grouped.set(key, []);
      grouped.get(key).push({ x: Number(pt.x), y: Number(pt.y) });
    });

    const datasets = Array.from(grouped.entries()).map(([name, pts], idx) => {
      const color = palette[idx % palette.length];
      return {
        label: name,
        data: pts,
        backgroundColor: hexWithAlpha(color, 0.7),
        borderColor: color,
        pointRadius: 4,
      };
    });

    return (
      <div className="d-flex flex-column gap-2" style={{ height: 260 }}>
        <div className="flex-grow-1 position-relative">
          <Scatter
            data={{ datasets }}
            options={{
              responsive: true,
              maintainAspectRatio: false,
              onClick: handleElementClick,
              plugins: {
                legend: buildLegendOption(displayOptions, datasets.length > 1),
                tooltip: { enabled: tooltipEnabled },
              },
              scales: {
                x: {
                  title: {
                    display: true,
                    text: displayOptions?.x_axis?.label || data?.data_schema?.x_column || 'X',
                  },
                },
                y: {
                  title: {
                    display: true,
                    text: displayOptions?.y_axis?.label || data?.data_schema?.y_column || 'Y',
                  },
                },
              },
            }}
          />
        </div>
        {data?.metadata?.pearson_r != null && (
          <div className="small text-muted">
            Pearson r = <strong>{data.metadata.pearson_r}</strong> (n ={' '}
            {Number(data.metadata.total_valid_points ?? rawPoints.length).toLocaleString()})
          </div>
        )}
      </div>
    );
  }

  if (chartType === 'pie' || chartType === 'donut') {
    const values = Array.isArray(data?.values) ? data.values : series[0]?.data || [];
    if (labels.length === 0 || values.length === 0) {
      return (
        <div className="text-center text-muted small py-4">
          {displayOptions?.empty_state?.message || 'No category slices returned.'}
        </div>
      );
    }
    const chartData = {
      labels,
      datasets: [
        {
          label: series[0]?.name || widget?.title,
          data: values,
          backgroundColor: labels.map((_, idx) => palette[idx % palette.length]),
          borderWidth: 1,
          borderColor: '#ffffff',
        },
      ],
    };
    const options = {
      responsive: true,
      maintainAspectRatio: false,
      onClick: handleElementClick,
      plugins: {
        legend: buildLegendOption(displayOptions, true),
        tooltip: { enabled: tooltipEnabled },
      },
    };
    const Component = chartType === 'donut' ? Doughnut : Pie;
    return (
      <div style={{ height: 260 }}>
        <Component data={chartData} options={options} />
      </div>
    );
  }

  if (chartType === 'line' || chartType === 'area') {
    if (labels.length === 0 || series.length === 0) {
      return (
        <div className="text-center text-muted small py-4">
          {displayOptions?.empty_state?.message || 'No trend data points returned.'}
        </div>
      );
    }
    const isArea = chartType === 'area';
    const smooth = Boolean(widget?.configuration?.smooth_curve);
    const chartData = {
      labels,
      datasets: series.map((s, idx) => {
        const color = palette[idx % palette.length];
        return {
          label: s.name || `Series ${idx + 1}`,
          data: s.data || [],
          borderColor: color,
          backgroundColor: hexWithAlpha(color, isArea ? 0.24 : 0.12),
          fill: isArea,
          tension: smooth ? 0.35 : 0.15,
          pointRadius: widget?.configuration?.show_points === false ? 0 : 3,
        };
      }),
    };
    return (
      <div style={{ height: 260 }}>
        <Line
          data={chartData}
          options={{
            responsive: true,
            maintainAspectRatio: false,
            onClick: handleElementClick,
            plugins: {
              legend: buildLegendOption(displayOptions, series.length > 1),
              tooltip: { enabled: tooltipEnabled },
            },
            scales: buildScaleAxes(displayOptions, widget?.configuration, false),
          }}
        />
      </div>
    );
  }

  // Bar & Histogram
  if (labels.length === 0 || series.length === 0) {
    return (
      <div className="text-center text-muted small py-4">
        {displayOptions?.empty_state?.message || 'No categories or bins returned.'}
      </div>
    );
  }
  const isHistogram = chartType === 'histogram';
  const isHorizontal = !isHistogram && widget?.configuration?.variant === 'horizontal';
  const chartData = {
    labels,
    datasets: series.map((s, idx) => {
      const color = palette[idx % palette.length];
      return {
        label: s.name || (isHistogram ? 'Frequency' : `Series ${idx + 1}`),
        data: s.data || [],
        backgroundColor: hexWithAlpha(color, isHistogram ? 0.78 : 0.85),
        borderColor: color,
        borderWidth: 1,
        borderRadius: isHistogram ? 0 : 4,
      };
    }),
  };

  return (
    <div className="d-flex flex-column gap-2" style={{ height: 260 }}>
      <div className="flex-grow-1 position-relative">
        <Bar
          data={chartData}
          options={{
            responsive: true,
            maintainAspectRatio: false,
            indexAxis: isHorizontal ? 'y' : 'x',
            onClick: handleElementClick,
            plugins: {
              legend: buildLegendOption(displayOptions, !isHistogram && series.length > 1),
              tooltip: { enabled: tooltipEnabled },
            },
            scales: buildScaleAxes(displayOptions, widget?.configuration, isHorizontal),
          }}
        />
      </div>
      {isHistogram && data?.metadata?.mean != null && (
        <div className="small text-muted d-flex flex-wrap gap-3">
          <span>Mean: {formatDisplayValue(data.metadata.mean)}</span>
          <span>Median: {formatDisplayValue(data.metadata.median)}</span>
          <span>Min: {formatDisplayValue(data.metadata.min)}</span>
          <span>Max: {formatDisplayValue(data.metadata.max)}</span>
        </div>
      )}
    </div>
  );
}

export function WidgetRenderer({
  widget,
  data = null,
  loading = false,
  error = null,
  hasInteraction = false,
  onInteract = null,
  onRetry = null,
  actions = null,
}) {
  const displayOptions = widget?.display_options || {};
  const widgetType = String(widget?.widget_type || data?.widget_type || '').toLowerCase();
  const chartType = String(widget?.chart_type || data?.chart_type || '').toLowerCase();
  const subtitle = displayOptions?.subtitle || widget?.description;
  const warnings = Array.isArray(data?.warnings) ? data.warnings : [];

  const renderContent = () => {
    if (loading && !data) {
      return displayOptions?.loading_placeholder === 'spinner' ? (
        <LoadingSpinner label="Running analytical query..." />
      ) : (
        <div aria-busy="true" className="py-3">
          <div className="skeleton-line w-75 mb-3" />
          <div className="skeleton-line w-100 mb-3" />
          <div className="skeleton-line w-50" />
        </div>
      );
    }

    if (error) {
      if (displayOptions?.error_display === 'hidden') {
        return <div className="small text-muted py-2">Widget data unavailable.</div>;
      }
      return (
        <div className="alert alert-danger small mb-0 d-flex justify-content-between align-items-start gap-2">
          <div>
            <strong>Widget Error:</strong> {error.message || 'Unable to load widget data.'}
          </div>
          {onRetry && (
            <button type="button" className="btn btn-outline-danger btn-sm" onClick={onRetry}>
              Retry
            </button>
          )}
        </div>
      );
    }

    if (!data && widgetType !== 'text') {
      return (
        <div className="text-center text-muted small py-4">
          No computed widget data available yet.
        </div>
      );
    }

    if (widgetType === 'kpi') {
      return (
        <KpiWidgetBody
          widget={widget}
          data={data}
          displayOptions={displayOptions}
          onInteract={onInteract}
          hasInteraction={hasInteraction}
        />
      );
    }
    if (widgetType === 'table') {
      return (
        <TableWidgetBody
          widget={widget}
          data={data}
          displayOptions={displayOptions}
          onInteract={onInteract}
          hasInteraction={hasInteraction}
        />
      );
    }
    if (widgetType === 'quality') {
      return <QualityWidgetBody data={data} />;
    }
    if (widgetType === 'text') {
      return <TextWidgetBody widget={widget} data={data} displayOptions={displayOptions} />;
    }
    if (chartType === 'heatmap') {
      return (
        <HeatmapWidgetBody
          widget={widget}
          data={data}
          displayOptions={displayOptions}
          onInteract={onInteract}
          hasInteraction={hasInteraction}
        />
      );
    }

    return (
      <ChartJsWidgetBody
        widget={{ ...widget, chart_type: chartType }}
        data={data}
        displayOptions={displayOptions}
        onInteract={onInteract}
        hasInteraction={hasInteraction}
      />
    );
  };

  return (
    <article
      className="surface-card p-3 h-100 d-flex flex-column"
      style={
        displayOptions?.accent_color
          ? { borderTop: `3px solid ${displayOptions.accent_color}` }
          : undefined
      }
    >
      <header className="d-flex justify-content-between align-items-start gap-2 mb-2">
        <div className="min-w-0">
          <div className="d-flex flex-wrap align-items-center gap-2">
            <h3 className="h6 fw-bold mb-0 text-truncate">{widget?.title || data?.title}</h3>
            {hasInteraction && (
              <span className="badge text-bg-light border text-primary">Interactive</span>
            )}
            {data?.source_info?.dataset_archived && (
              <StatusBadge status="archived" label="Archived Source" />
            )}
          </div>
          {subtitle && <div className="small text-secondary mt-1">{subtitle}</div>}
        </div>
        {actions && <div className="d-flex gap-1 flex-shrink-0">{actions}</div>}
      </header>

      <div className="flex-grow-1">{renderContent()}</div>

      {warnings.length > 0 && (
        <div className="mt-2 pt-2 border-top small text-warning-emphasis">
          {warnings.slice(0, 2).map((w, idx) => (
            <div key={idx}>⚠ {w}</div>
          ))}
        </div>
      )}
    </article>
  );
}
