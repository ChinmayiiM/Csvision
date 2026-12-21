import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { AppRouter } from '../routes/AppRouter';
import { applyDefaultAuthMocks } from './setup';
import * as workspacesApi from '../api/workspacesApi';
import * as projectsApi from '../api/projectsApi';
import * as datasetsApi from '../api/datasetsApi';
import * as cleaningApi from '../api/cleaningApi';
import * as analyticsApi from '../api/analyticsApi';

vi.mock('react-chartjs-2', () => ({
  Bar: ({ data }) => <div data-testid="studio-bar-chart" data-labels={JSON.stringify(data.labels)} />,
  Line: ({ data }) => <div data-testid="studio-line-chart" data-labels={JSON.stringify(data.labels)} />,
}));
vi.mock('../api/workspacesApi');
vi.mock('../api/projectsApi');
vi.mock('../api/datasetsApi');
vi.mock('../api/cleaningApi');
vi.mock('../api/analyticsApi');

const OVERVIEW = {
  dataset_id: 'ds-1',
  source_version_id: 'ver-1',
  source_cleaning_run_id: null,
  source_kind: 'dataset_version',
  source_checksum_sha256: 'a'.repeat(64),
  available_analysis_types: ['numeric_summary', 'grouped_aggregation', 'time_trend'],
  column_classifications: {
    numeric_measures: [{ column_name: 'revenue', inferred_type: 'DECIMAL', is_identifier_like: false }],
    categorical_dimensions: [{ column_name: 'category', inferred_type: 'TEXT', is_identifier_like: false }],
    temporal_dimensions: [{ column_name: 'order_date', inferred_type: 'DATE', is_identifier_like: false }],
    boolean_columns: [],
    identifier_columns: [{ column_name: 'row_id', inferred_type: 'INTEGER', is_identifier_like: true }],
  },
  saved_analyses: [],
  total_saved: 0,
};

describe('Analytics Studio and Auto Recommendations UI', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    applyDefaultAuthMocks();
    workspacesApi.listWorkspaces.mockResolvedValue({
      items: [{ id: 'ws-1', name: 'Workspace A', slug: 'ws-a', status: 'active' }],
      meta: { total: 1 },
    });
    workspacesApi.listWorkspaceProjects.mockResolvedValue({
      items: [{ id: 'proj-1', workspace_id: 'ws-1', name: 'Ops Project', status: 'active' }],
      meta: { total: 1 },
    });
    projectsApi.getProject.mockResolvedValue({
      id: 'proj-1',
      workspace_id: 'ws-1',
      name: 'Ops Project',
      status: 'active',
    });
    datasetsApi.listProjectDatasets.mockResolvedValue({
      items: [{ id: 'ds-1', name: 'Universal Metrics', status: 'active' }],
      meta: { total: 1 },
    });
    datasetsApi.listDatasetVersions.mockResolvedValue({
      items: [
        {
          id: 'ver-1',
          version_number: 1,
          row_count: 500,
          processing_status: 'completed',
          lifecycle_status: 'ACTIVE',
        },
      ],
      meta: { total: 1 },
    });
    cleaningApi.listCleaningRuns.mockResolvedValue({ items: [], meta: { total: 0 } });
    analyticsApi.getAnalyticsOverview.mockResolvedValue(OVERVIEW);
    analyticsApi.listAnalyticsHistory.mockResolvedValue({
      items: [
        {
          id: 'an-hist-1',
          analysis_type: 'numeric_summary',
          analysis_name: 'Saved Numeric Run',
          status: 'COMPLETED',
          created_at: '2026-12-20T10:00:00Z',
        },
      ],
      meta: { total: 1, limit: 10, offset: 0 },
    });
  });

  it('loads schema roles, runs automatic recommendations, and executes a recommended analysis', async () => {
    const user = userEvent.setup();
    analyticsApi.runAutoAnalysis.mockResolvedValue({
      analysis: {
        id: 'an-auto-1',
        analysis_type: 'auto_discovery',
        analysis_name: 'Automatic Dataset Discovery',
        engine_name: 'duckdb',
        source_checksum_sha256: 'a'.repeat(64),
      },
      persisted: true,
      result: {
        quality_context: { total_rows: 500, missing_percentage: 0.5, duplicate_rows: 0, columns_with_issues: 0, issue_count: 0 },
        recommended_analyses: [
          {
            analysis_type: 'grouped_aggregation',
            title: "Compare 'revenue' across 'category'",
            reason: 'Significant variance observed across category values.',
            config: { group_by: ['category'], metrics: [{ column: 'revenue', function: 'SUM' }] },
          },
        ],
        columns: [
          { column_name: 'revenue', inferred_type: 'DECIMAL', analytical_role: 'measure', is_identifier_like: false, distinct_count: 200, missing_percentage: 0 },
          { column_name: 'row_id', inferred_type: 'INTEGER', analytical_role: 'identifier', is_identifier_like: true, distinct_count: 500, missing_percentage: 0 },
        ],
        warnings: [],
      },
    });
    analyticsApi.runGroupedAggregation.mockResolvedValue({
      analysis: { id: 'an-agg-1', analysis_type: 'grouped_aggregation', analysis_name: "Compare 'revenue'" },
      persisted: true,
      result: {
        group_by: ['category'],
        metrics: [{ alias: 'sum_revenue', function: 'SUM', column: 'revenue' }],
        matched_rows: 500,
        rows: [
          { category: 'Alpha', _group_count: 300, sum_revenue: 1500 },
          { category: 'Beta', _group_count: 200, sum_revenue: 900 },
        ],
        warnings: [],
      },
    });

    render(
      <MemoryRouter initialEntries={['/projects/proj-1/analytics']}>
        <AppRouter />
      </MemoryRouter>,
    );

    expect(await screen.findByRole('heading', { name: 'Analytics Studio' })).toBeInTheDocument();
    await waitFor(() => expect(analyticsApi.getAnalyticsOverview).toHaveBeenCalled());
    expect(await screen.findByText(/Identifiers Excluded from Sums:/i)).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Run Automatic Analysis' }));
    expect(await screen.findByText("Compare 'revenue' across 'category'")).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Open & Run Analysis' }));
    await waitFor(() =>
      expect(analyticsApi.runGroupedAggregation).toHaveBeenCalledWith(
        'ds-1',
        'ver-1',
        expect.objectContaining({ group_by: ['category'] }),
      ),
    );
    expect(await screen.findByText('Alpha')).toBeInTheDocument();
  });

  it('retrieves saved analytical result from history and surfaces 403 permission errors cleanly', async () => {
    const user = userEvent.setup();
    analyticsApi.getAnalysisResult.mockResolvedValue({
      analysis: {
        id: 'an-hist-1',
        analysis_type: 'numeric_summary',
        analysis_name: 'Saved Numeric Run',
        engine_name: 'duckdb',
        source_checksum_sha256: 'a'.repeat(64),
      },
      result: {
        matched_rows: 500,
        columns: [
          {
            column_name: 'revenue',
            valid_count: 500,
            missing_count: 0,
            min: 10,
            mean: 125.5,
            median: 110,
            max: 900,
            stddev: 42.1,
            iqr: 80,
            outlier_count: 3,
          },
        ],
        warnings: [],
      },
    });

    render(
      <MemoryRouter initialEntries={['/projects/proj-1/analytics']}>
        <AppRouter />
      </MemoryRouter>,
    );

    expect(await screen.findByRole('heading', { name: 'Analytics Studio' })).toBeInTheDocument();
    expect(await screen.findByText('Saved Numeric Run')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'View Result' }));
    expect(await screen.findByText('125.5')).toBeInTheDocument();
    expect(screen.getByTestId('studio-bar-chart')).toBeInTheDocument();

    analyticsApi.runOutlierAnalysis.mockRejectedValue({
      status: 403,
      code: 'FORBIDDEN',
      message: 'Viewers cannot persist new analytical artifacts.',
    });
    await user.click(screen.getByRole('tab', { name: 'Outliers' }));
    await user.click(screen.getByRole('button', { name: 'Execute Analysis' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Viewers cannot persist new analytical artifacts.',
    );
  });
});
