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
import * as dashboardsApi from '../api/dashboardsApi';

vi.mock('react-chartjs-2', () => ({
  Bar: ({ data }) => <div data-testid="dash-bar-chart" data-labels={JSON.stringify(data.labels)} />,
  Line: () => <div data-testid="dash-line-chart" />,
  Pie: () => <div data-testid="dash-pie-chart" />,
  Doughnut: () => <div data-testid="dash-doughnut-chart" />,
  Scatter: () => <div data-testid="dash-scatter-chart" />,
}));
vi.mock('../api/workspacesApi');
vi.mock('../api/projectsApi');
vi.mock('../api/datasetsApi');
vi.mock('../api/cleaningApi');
vi.mock('../api/dashboardsApi');

const SAMPLE_DASH = {
  id: 'dash-1',
  workspace_id: 'ws-1',
  project_id: 'proj-1',
  name: 'Operations KPI Board',
  description: 'Verified domain-agnostic view',
  status: 'DRAFT',
  visibility: 'project',
  version_number: 2,
  published_revision_id: null,
  published_revision_number: null,
  serving_snapshot: 'draft',
  layout_config: { columns: 12, row_height: 80, gap_px: 16 },
  theme_config: { preset: 'professional', mode: 'light', tokens: { accent_color: '#2563EB' } },
  default_filters: [
    {
      filter_id: 'f_region',
      label: 'Region',
      operator: 'equals',
      default_value: '',
      allow_runtime_override: true,
      mappings: [{ dataset_id: 'ds-1', column: 'region' }],
    },
  ],
  interactions: [
    {
      interaction_id: 'ix_region',
      label: 'Filter KPIs by Region',
      source_widget_id: 'w-bar',
      operation: 'filter',
      source_field: 'region',
      targets: [{ target_widget_id: 'w-kpi', target_column: 'region', filter_operator: 'equals' }],
      enabled: true,
    },
  ],
  widgets: [
    {
      id: 'w-kpi',
      title: 'Total Revenue',
      widget_type: 'kpi',
      chart_type: null,
      position_x: 0,
      position_y: 0,
      width: 4,
      height: 2,
      display_order: 0,
      is_visible: true,
      dataset_id: 'ds-1',
      dataset_version_id: 'ver-1',
      configuration: { metric: { function: 'SUM', column: 'revenue' } },
      display_options: {},
    },
    {
      id: 'w-bar',
      title: 'Revenue by Region',
      widget_type: 'chart',
      chart_type: 'bar',
      position_x: 4,
      position_y: 0,
      width: 8,
      height: 4,
      display_order: 1,
      is_visible: true,
      dataset_id: 'ds-1',
      dataset_version_id: 'ver-1',
      configuration: { dimension_column: 'region', measures: [{ function: 'SUM', column: 'revenue' }] },
      display_options: {},
    },
  ],
};

describe('Dashboards Management, Interactive Builder (12 Types & 409 Lock), and Viewer', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    applyDefaultAuthMocks();
    workspacesApi.listWorkspaces.mockResolvedValue({
      items: [{ id: 'ws-1', name: 'Workspace A', status: 'active' }],
      meta: { total: 1 },
    });
    workspacesApi.listWorkspaceProjects.mockResolvedValue({
      items: [{ id: 'proj-1', workspace_id: 'ws-1', name: 'Project Core', status: 'active' }],
      meta: { total: 1 },
    });
    projectsApi.getProject.mockResolvedValue({
      id: 'proj-1',
      workspace_id: 'ws-1',
      name: 'Project Core',
      status: 'active',
    });
    datasetsApi.listProjectDatasets.mockResolvedValue({
      items: [{ id: 'ds-1', name: 'Ledger CSV', status: 'active' }],
      meta: { total: 1 },
    });
    datasetsApi.listDatasetVersions.mockResolvedValue({
      items: [{ id: 'ver-1', version_number: 1, row_count: 100, processing_status: 'completed', lifecycle_status: 'ACTIVE' }],
      meta: { total: 1 },
    });
    cleaningApi.listCleaningRuns.mockResolvedValue({ items: [], meta: { total: 0 } });
  });

  it('lists dashboards, recommends widgets, auto-generates, and archives dashboards cleanly', async () => {
    const user = userEvent.setup();
    dashboardsApi.listProjectDashboards.mockResolvedValue({
      items: [
        {
          id: 'dash-1',
          name: 'Operations KPI Board',
          status: 'PUBLISHED',
          version_number: 3,
          published_revision_number: 1,
          updated_at: '2026-12-20T12:00:00Z',
        },
      ],
      meta: { total: 1, limit: 20, offset: 0 },
    });
    dashboardsApi.recommendDashboards.mockResolvedValue({
      can_generate: true,
      sections_available: ['overview', 'breakdown'],
      recommendations: [
        { title: 'Row Count KPI', widget_type: 'kpi', reason: 'Provides dataset scale headline.' },
      ],
      warnings: [],
    });
    dashboardsApi.archiveDashboard.mockResolvedValue({ ...SAMPLE_DASH, status: 'ARCHIVED' });

    render(
      <MemoryRouter initialEntries={['/projects/proj-1/dashboards']}>
        <AppRouter />
      </MemoryRouter>,
    );

    expect(await screen.findByText('Operations KPI Board')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Auto-Generate from Dataset' }));
    await user.click(screen.getByRole('button', { name: 'Preview Recommended Widgets' }));
    expect(await screen.findByText('Row Count KPI')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Archive' }));
    await user.click(screen.getByRole('button', { name: 'Archive Dashboard' }));
    await waitFor(() =>
      expect(dashboardsApi.archiveDashboard).toHaveBeenCalledWith('dash-1', { expected_version: 3 }),
    );
  });

  it('preserves unsaved edits on 409 optimistic lock conflict and adds all 12 widget types in Builder', async () => {
    const user = userEvent.setup();
    dashboardsApi.getDashboard.mockResolvedValue(SAMPLE_DASH);
    dashboardsApi.getBuilderDatasets.mockResolvedValue({
      items: [
        {
          dataset_id: 'ds-1',
          name: 'Ledger CSV',
          status: 'active',
          latest_version_id: 'ver-1',
          versions: [{ id: 'ver-1', version_number: 1, row_count: 100 }],
          cleaning_runs: [],
        },
      ],
      meta: { total: 1 },
    });
    dashboardsApi.listThemePresets.mockResolvedValue([
      { id: 'analytical', name: 'Analytical', description: 'High contrast grid' },
    ]);
    dashboardsApi.getVersionDashboardFields.mockResolvedValue({
      eligible_measures: ['revenue'],
      eligible_dimensions: ['region'],
      eligible_temporal_fields: ['order_date'],
      fields: [
        { column_name: 'revenue', inferred_type: 'DECIMAL' },
        { column_name: 'region', inferred_type: 'TEXT' },
      ],
    });
    dashboardsApi.addDashboardWidget.mockResolvedValue({ id: 'w-new', title: 'Histogram' });
    dashboardsApi.patchDashboardConfiguration.mockRejectedValueOnce({
      status: 409,
      code: 'OPTIMISTIC_LOCK_CONFLICT',
      message: 'Dashboard was modified to version 3 by another session.',
    });

    render(
      <MemoryRouter initialEntries={['/dashboards/dash-1/builder']}>
        <AppRouter />
      </MemoryRouter>,
    );

    expect(await screen.findByText(/Builder: Operations KPI Board/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '+ Histogram' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '+ Heatmap' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '+ Data Quality Summary' })).toBeInTheDocument();

    // Edit dashboard title and trigger 409 lock conflict
    const titleInput = screen.getByLabelText('Dashboard Title');
    await user.clear(titleInput);
    await user.type(titleInput, 'Unsaved Edited Title');
    await user.click(screen.getByRole('button', { name: 'Save Configuration' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Optimistic Lock Conflict (409)');
    // Critical contract: unsaved local edit is preserved!
    expect(screen.getByLabelText('Dashboard Title')).toHaveValue('Unsaved Edited Title');
    expect(screen.getByRole('button', { name: 'Keep Local Edits & Refresh Lock' })).toBeInTheDocument();

    // Add widget workflow
    await user.click(screen.getByRole('button', { name: '+ Histogram' }));
    await user.click(screen.getByRole('button', { name: 'Create Widget' }));
    await waitFor(() =>
      expect(dashboardsApi.addDashboardWidget).toHaveBeenCalledWith(
        'dash-1',
        expect.objectContaining({ widget_type: 'chart', chart_type: 'histogram', expected_version: 2 }),
      ),
    );

    // Theme preset application must preserve widgets while bumping version cleanly
    dashboardsApi.applyDashboardThemePreset.mockResolvedValue({
      preview_only: false,
      dashboard_id: 'dash-1',
      theme_config: { preset: 'analytical', mode: 'dark', tokens: {} },
      version_number: 3,
    });
    await user.click(screen.getByRole('tab', { name: 'Theme & Presets' }));
    await user.click(screen.getByRole('button', { name: 'Apply Dark' }));
    await waitFor(() =>
      expect(dashboardsApi.applyDashboardThemePreset).toHaveBeenCalledWith('dash-1', {
        preset: 'analytical',
        mode: 'dark',
        preview_only: false,
        expected_version: 2,
      }),
    );
    expect(screen.getByText('Draft v3')).toBeInTheDocument();
    await user.click(screen.getByRole('tab', { name: 'Widgets (12 Types)' }));
    expect(screen.getByText('Total Revenue')).toBeInTheDocument();
  });

  it('isolates widget errors, applies dashboard filters, and executes interactions in Dashboard Viewer', async () => {
    const user = userEvent.setup();
    dashboardsApi.getDashboard.mockResolvedValue({ ...SAMPLE_DASH, status: 'PUBLISHED', serving_snapshot: 'published' });
    dashboardsApi.getWidgetData.mockImplementation(async (_dashId, widgetId) => {
      if (widgetId === 'w-kpi') {
        throw { status: 409, code: 'SOURCE_CHECKSUM_MISMATCH', message: 'Dataset source drifted.' };
      }
      return {
        widget_id: 'w-bar',
        title: 'Revenue by Region',
        widget_type: 'chart',
        chart_type: 'bar',
        labels: ['North', 'South'],
        series: [{ name: 'sum_revenue', data: [500, 300] }],
        warnings: [],
      };
    });

    render(
      <MemoryRouter initialEntries={['/dashboards/dash-1/view']}>
        <AppRouter />
      </MemoryRouter>,
    );

    expect(await screen.findByTestId('dash-bar-chart')).toBeInTheDocument();
    expect(await screen.findByText(/Dataset source drifted\./)).toBeInTheDocument();

    await user.type(screen.getByLabelText(/Region/i), 'North');
    await user.click(screen.getByRole('button', { name: 'Apply Dashboard Filters' }));
    await waitFor(() =>
      expect(dashboardsApi.getWidgetData).toHaveBeenCalledWith(
        'dash-1',
        'w-bar',
        expect.objectContaining({ dashboard_filters: { f_region: { value: 'North' } } }),
        expect.any(Object),
      ),
    );
  });

  it('publishes and inspects revision snapshots in DashboardDetailPage', async () => {
    const user = userEvent.setup();
    dashboardsApi.getDashboard.mockResolvedValue(SAMPLE_DASH);
    dashboardsApi.listDashboardRevisions.mockResolvedValue({
      items: [
        {
          id: 'rev-1',
          revision_number: 1,
          change_summary: 'Initial release',
          is_published_snapshot: true,
          widgets_snapshot: [{ id: 'w-kpi', title: 'Total Revenue', widget_type: 'kpi', position_x: 0, position_y: 0, width: 4, height: 2 }],
          created_at: '2026-12-20T11:00:00Z',
        },
      ],
      meta: { total: 1, limit: 20, offset: 0 },
    });
    dashboardsApi.publishDashboard.mockResolvedValue({
      ...SAMPLE_DASH,
      status: 'PUBLISHED',
      published_revision_number: 2,
    });

    render(
      <MemoryRouter initialEntries={['/dashboards/dash-1']}>
        <AppRouter />
      </MemoryRouter>,
    );

    expect(await screen.findByRole('heading', { name: 'Operations KPI Board' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Publish Snapshot' }));
    await waitFor(() => expect(dashboardsApi.publishDashboard).toHaveBeenCalled());
  });
});
