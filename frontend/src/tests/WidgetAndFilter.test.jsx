import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { FilterBuilder } from '../components/analytics/FilterBuilder';
import { WidgetRenderer } from '../components/widgets/WidgetRenderer';
import { buildFilterGroupPayload, createEmptyFilterDraft } from '../utils/filterHelpers';
import * as clientModule from '../api/client';
import {
  getWidgetData,
  validateDashboardFilters,
} from '../api/dashboardsApi';
import { exportPublicSharedDashboard } from '../api/sharesApi';

vi.mock('react-chartjs-2', () => ({
  Bar: ({ data }) => <div data-testid="chart-bar" data-labels={JSON.stringify(data.labels)} />,
  Line: ({ data }) => <div data-testid="chart-line" data-labels={JSON.stringify(data.labels)} />,
  Pie: ({ data }) => <div data-testid="chart-pie" data-labels={JSON.stringify(data.labels)} />,
  Doughnut: ({ data }) => (
    <div data-testid="chart-doughnut" data-labels={JSON.stringify(data.labels)} />
  ),
  Scatter: ({ data }) => (
    <div data-testid="chart-scatter" data-series={JSON.stringify(data.datasets?.length || 0)} />
  ),
}));

describe('WidgetRenderer (all 12 widget types) & FilterBuilder', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it('renders KPI, Table, Text, Quality, Heatmap, and all Chart.js widgets accurately', () => {
    const kpiData = {
      values: [4250.5],
      labels: ['sum_amount'],
      metadata: {
        matched_rows: 120,
        comparison: { mode: 'fixed_target', target_value: 4000, delta: 250.5, percentage_delta: 6.26 },
      },
    };
    const tableData = {
      rows: [{ region: 'North', total: 100 }, { region: 'South', total: null }],
      metadata: { total_rows: 2 },
    };
    const qualityData = {
      metadata: {
        profile_available: true,
        total_rows: 120,
        missing_percentage: 1.5,
        duplicate_rows: 2,
        total_issues: 1,
        severity_counts: { HIGH: 1 },
      },
      rows: [
        {
          issue_code: 'MISSING_VALUES',
          severity: 'HIGH',
          column_name: 'email',
          description: 'Null emails detected',
          affected_row_count: 5,
          affected_percentage: 4.1,
        },
      ],
    };
    const heatmapData = {
      data_schema: { mode: 'correlation_matrix' },
      labels: ['a', 'b'],
      rows: [
        { row: 'a', column: 'a', value: 1 },
        { row: 'a', column: 'b', value: 0.85 },
        { row: 'b', column: 'a', value: 0.85 },
        { row: 'b', column: 'b', value: 1 },
      ],
    };

    const widgets = [
      {
        widget: {
          id: 'w-kpi',
          title: 'Total Revenue',
          widget_type: 'kpi',
          configuration: {
            metric: { function: 'SUM', column: 'amount' },
            conditional_thresholds: [{ operator: 'gte', value: 4000, tone: 'positive' }],
          },
          display_options: { number_format: { mode: 'currency_symbol', decimals: 2, prefix: '$' } },
        },
        data: kpiData,
      },
      {
        widget: {
          id: 'w-table',
          title: 'Region Table',
          widget_type: 'table',
          configuration: { columns: ['region', 'total'], show_row_numbers: true },
        },
        data: tableData,
      },
      {
        widget: {
          id: 'w-bar',
          title: 'Category Bar',
          widget_type: 'chart',
          chart_type: 'bar',
          configuration: { dimension_column: 'region', measures: [{ function: 'SUM', column: 'total' }] },
        },
        data: { labels: ['North', 'South'], series: [{ name: 'sum_total', data: [100, 50] }] },
      },
      {
        widget: { id: 'w-line', title: 'Monthly Line', widget_type: 'chart', chart_type: 'line' },
        data: { labels: ['2026-01', '2026-02'], series: [{ name: 'count', data: [10, 20] }] },
      },
      {
        widget: { id: 'w-area', title: 'Cumulative Area', widget_type: 'chart', chart_type: 'area' },
        data: { labels: ['2026-01', '2026-02'], series: [{ name: 'count', data: [10, 30] }] },
      },
      {
        widget: { id: 'w-pie', title: 'Share Pie', widget_type: 'chart', chart_type: 'pie' },
        data: { labels: ['A', 'B'], values: [60, 40] },
      },
      {
        widget: { id: 'w-donut', title: 'Share Donut', widget_type: 'chart', chart_type: 'donut' },
        data: { labels: ['X', 'Y'], values: [70, 30] },
      },
      {
        widget: { id: 'w-hist', title: 'Amount Histogram', widget_type: 'chart', chart_type: 'histogram' },
        data: {
          labels: ['0–50', '50–100'],
          series: [{ name: 'count', data: [12, 8] }],
          metadata: { mean: 42, median: 40, min: 5, max: 98 },
        },
      },
      {
        widget: { id: 'w-scat', title: 'Cost Scatter', widget_type: 'chart', chart_type: 'scatter' },
        data: { rows: [{ x: 1, y: 2 }, { x: 3, y: 4 }], metadata: { pearson_r: 0.99, total_valid_points: 2 } },
      },
      {
        widget: { id: 'w-hm', title: 'Corr Heatmap', widget_type: 'chart', chart_type: 'heatmap' },
        data: heatmapData,
      },
      {
        widget: { id: 'w-qual', title: 'Quality Overview', widget_type: 'quality' },
        data: qualityData,
      },
      {
        widget: {
          id: 'w-txt',
          title: 'Executive Note',
          widget_type: 'text',
          configuration: { content: 'All metrics deterministic <script>alert(1)</script>' },
        },
        data: {
          metadata: {
            content: 'All metrics deterministic',
            summary_bindings: [{ label: 'Total Rows', value: 120 }],
          },
        },
      },
    ];

    render(
      <div>
        {widgets.map((entry) => (
          <WidgetRenderer key={entry.widget.id} widget={entry.widget} data={entry.data} />
        ))}
      </div>,
    );

    expect(screen.getByText('Total Revenue')).toBeInTheDocument();
    expect(screen.getByText('$4,250.50')).toBeInTheDocument();
    expect(screen.getByText('North')).toBeInTheDocument();
    expect(screen.getAllByTestId('chart-bar')).toHaveLength(2); // bar + histogram
    expect(screen.getAllByTestId('chart-line')).toHaveLength(2); // line + area
    expect(screen.getByTestId('chart-pie')).toBeInTheDocument();
    expect(screen.getByTestId('chart-doughnut')).toBeInTheDocument();
    expect(screen.getByTestId('chart-scatter')).toBeInTheDocument();
    expect(screen.getAllByText('0.850')).toHaveLength(2);
    expect(screen.getByText('Null emails detected')).toBeInTheDocument();
    expect(screen.getByText('All metrics deterministic')).toBeInTheDocument();
    expect(screen.queryByText(/<script>/i)).not.toBeInTheDocument();
  });

  it('builds structured FilterGroup AST with numeric and list parsing via FilterBuilder', async () => {
    const user = userEvent.setup();
    let latestDraft = createEmptyFilterDraft();

    const cols = [
      { column_name: 'amount', inferred_type: 'DECIMAL', is_identifier_like: false },
      { column_name: 'region', inferred_type: 'TEXT', is_identifier_like: false },
    ];

    function Wrapper() {
      const [draft, setDraft] = useState(createEmptyFilterDraft());
      return (
        <FilterBuilder
          columns={cols}
          value={draft}
          onChange={(next) => {
            latestDraft = next;
            setDraft(next);
          }}
        />
      );
    }

    render(<Wrapper />);
    await user.click(screen.getByRole('button', { name: '+ Add Filter Rule' }));
    await user.selectOptions(screen.getByLabelText('Filter operator 1'), 'between');
    await user.type(screen.getByLabelText('Filter range start 1'), '10');
    await user.type(screen.getByLabelText('Filter range end 1'), '50');

    await user.click(screen.getByRole('button', { name: '+ Add Filter Rule' }));
    await user.selectOptions(screen.getByLabelText('Filter column 2'), 'region');
    await user.selectOptions(screen.getByLabelText('Filter operator 2'), 'in');
    await user.type(screen.getByLabelText('Filter values list 2'), 'North, West');

    const payload = buildFilterGroupPayload(latestDraft, cols);
    expect(payload).toEqual({
      logic: 'AND',
      conditions: [
        { column: 'amount', operator: 'between', values: [10, 50] },
        { column: 'region', operator: 'in', values: ['North', 'West'], case_sensitive: false },
      ],
    });
  });

  it('serializes Phase 7/9 dashboard filter contracts and binary exports accurately', async () => {
    const getSpy = vi.spyOn(clientModule.apiClient, 'get').mockResolvedValue({ data: { values: [1] } });
    const postSpy = vi.spyOn(clientModule.apiClient, 'post').mockResolvedValue({ data: { valid: true } });

    await getWidgetData('d1', 'w1', {
      snapshot: 'published',
      dashboard_filters: { f_region: { value: 'North' } },
    });
    expect(getSpy).toHaveBeenCalledWith(
      '/api/v1/dashboards/d1/widgets/w1/data',
      expect.objectContaining({
        params: {
          snapshot: 'published',
          dashboard_filters: '{"f_region":{"value":"North"}}',
        },
      }),
    );

    const specArr = [{ filter_id: 'f_region', label: 'Region', operator: 'equals', mappings: [{ dataset_id: 'ds1', column: 'region' }] }];
    await validateDashboardFilters('d1', specArr);
    expect(postSpy).toHaveBeenCalledWith(
      '/api/v1/dashboards/d1/filters/validate',
      specArr,
      expect.any(Object),
    );

    const dlSpy = vi.spyOn(clientModule, 'downloadBinaryPost').mockResolvedValue({
      blob: new Blob(['pdf']),
      filename: 'shared.pdf',
      headers: {},
    });
    const dlRes = await exportPublicSharedDashboard('tok_abc', { export_format: 'pdf' });
    expect(dlSpy).toHaveBeenCalledWith(
      '/api/v1/shared/dashboards/tok_abc/export',
      { export_format: 'pdf' },
      expect.any(Object),
    );
    expect(dlRes.filename).toBe('shared.pdf');
  });
});
