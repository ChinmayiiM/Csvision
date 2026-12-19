export const ALL_WIDGET_KEYS = [
  { key: 'kpi', widget_type: 'kpi', chart_type: null, label: 'KPI / Metric Card' },
  { key: 'table', widget_type: 'table', chart_type: null, label: 'Data Table' },
  { key: 'bar', widget_type: 'chart', chart_type: 'bar', label: 'Bar Chart' },
  { key: 'line', widget_type: 'chart', chart_type: 'line', label: 'Line Chart' },
  { key: 'area', widget_type: 'chart', chart_type: 'area', label: 'Area Chart' },
  { key: 'pie', widget_type: 'chart', chart_type: 'pie', label: 'Pie Chart' },
  { key: 'donut', widget_type: 'chart', chart_type: 'donut', label: 'Donut Chart' },
  { key: 'histogram', widget_type: 'chart', chart_type: 'histogram', label: 'Histogram' },
  { key: 'scatter', widget_type: 'chart', chart_type: 'scatter', label: 'Scatter Plot' },
  { key: 'heatmap', widget_type: 'chart', chart_type: 'heatmap', label: 'Heatmap' },
  { key: 'quality', widget_type: 'quality', chart_type: null, label: 'Data Quality Summary' },
  { key: 'text', widget_type: 'text', chart_type: null, label: 'Text / Insight Card' },
];

export function resolveWidgetKey(widgetType, chartType) {
  const wt = String(widgetType || '').toUpperCase();
  if (wt !== 'CHART') return wt.toLowerCase();
  return String(chartType || 'bar').toLowerCase();
}

export function buildDefaultWidgetConfig(key, fieldCaps = null) {
  const measures = fieldCaps?.eligible_measures || [];
  const dims = fieldCaps?.eligible_dimensions || [];
  const temps = fieldCaps?.eligible_temporal_fields || [];
  const allCols = (fieldCaps?.fields || []).map((f) => f.column_name);
  const firstMeasure = measures[0] || null;
  const secondMeasure = measures[1] || firstMeasure;
  const firstDim = dims[0] || allCols[0] || '';
  const secondDim = dims[1] || firstDim;
  const firstTemp = temps[0] || '';

  switch (key) {
    case 'kpi':
      return {
        schema_version: 2,
        metric: firstMeasure
          ? { function: 'SUM', column: firstMeasure }
          : { function: 'COUNT', column: null, alias: 'total_rows' },
        number_format: 'number',
      };
    case 'table':
      return {
        schema_version: 2,
        columns: allCols.slice(0, 5),
        page_size: 20,
        sort_order: 'asc',
        show_row_numbers: false,
      };
    case 'bar':
      return {
        schema_version: 2,
        variant: 'vertical',
        dimension_column: firstDim,
        measures: [
          firstMeasure ? { function: 'SUM', column: firstMeasure } : { function: 'COUNT' },
        ],
        limit: 15,
        sort_order: 'desc',
      };
    case 'line':
    case 'area':
      return firstTemp
        ? {
            schema_version: 2,
            mode: 'time_series',
            date_column: firstTemp,
            granularity: 'month',
            missing_periods: 'omit',
            measures: [
              firstMeasure ? { function: 'SUM', column: firstMeasure } : { function: 'COUNT' },
            ],
            smooth_curve: key === 'area',
            show_points: true,
            stacked: false,
          }
        : {
            schema_version: 2,
            mode: 'category',
            dimension_column: firstDim,
            measures: [
              firstMeasure ? { function: 'SUM', column: firstMeasure } : { function: 'COUNT' },
            ],
            limit: 30,
          };
    case 'pie':
    case 'donut':
      return {
        schema_version: 2,
        dimension_column: firstDim,
        measure: firstMeasure ? { function: 'SUM', column: firstMeasure } : { function: 'COUNT' },
        max_slices: 8,
        group_other_slices: true,
      };
    case 'histogram':
      return {
        schema_version: 2,
        column: firstMeasure || allCols[0] || '',
        bins: 10,
        density_mode: 'count',
      };
    case 'scatter':
      return {
        schema_version: 2,
        x_column: firstMeasure || '',
        y_column: secondMeasure || '',
        limit: 250,
      };
    case 'heatmap':
      return measures.length >= 2
        ? {
            schema_version: 2,
            mode: 'correlation_matrix',
            columns: measures.slice(0, 5),
            correlation_method: 'pearson',
          }
        : {
            schema_version: 2,
            mode: 'grouped_matrix',
            row_column: firstDim,
            column_column: secondDim,
            measure: firstMeasure ? { function: 'SUM', column: firstMeasure } : { function: 'COUNT' },
            limit: 100,
          };
    case 'quality':
      return { schema_version: 2, max_issues: 10, min_severity: 'INFO', include_remediation_hints: true };
    case 'text':
    default:
      return {
        schema_version: 2,
        content: 'Analytical summary note.',
        content_format: 'plain_text',
        alignment: 'left',
        summary_bindings: [],
      };
  }
}
