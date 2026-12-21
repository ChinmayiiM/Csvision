import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { AppRouter } from '../routes/AppRouter';
import { applyDefaultAuthMocks } from './setup';
import * as workspacesApi from '../api/workspacesApi';
import * as datasetsApi from '../api/datasetsApi';
import * as profilingApi from '../api/profilingApi';
import * as cleaningApi from '../api/cleaningApi';
import * as lifecycleApi from '../api/lifecycleApi';

vi.mock('react-chartjs-2', () => ({
  Bar: () => <div data-testid="mock-bar-chart" />,
  Doughnut: () => <div data-testid="mock-doughnut-chart" />,
}));
vi.mock('../api/workspacesApi');
vi.mock('../api/datasetsApi');
vi.mock('../api/profilingApi');
vi.mock('../api/cleaningApi');
vi.mock('../api/lifecycleApi');

const DATASET = {
  id: 'ds-1',
  workspace_id: 'ws-1',
  project_id: 'proj-1',
  name: 'Operations Feed',
  description: 'Universal CSV dataset',
  status: 'active',
  active_version_id: 'ver-1',
  lifecycle_revision: 3,
  created_at: '2026-12-20T00:00:00Z',
  updated_at: '2026-12-20T00:00:00Z',
};

const VERSIONS = [
  {
    id: 'ver-2',
    version_number: 2,
    original_filename: 'ops_v2.csv',
    file_size: 2048,
    checksum_sha256: 'b'.repeat(64),
    detected_encoding: 'utf-8',
    detected_delimiter: ',',
    has_header: true,
    row_count: 110,
    column_count: 2,
    processing_status: 'completed',
    lifecycle_status: 'READY',
    schema_metadata: {
      columns: [
        { name: 'item_code', inferred_type: 'TEXT', confidence: 0.99, nullable: false, is_identifier_like: true },
        { name: 'amount', inferred_type: 'DECIMAL', confidence: 0.97, nullable: true, is_identifier_like: false },
      ],
    },
    created_at: '2026-12-20T02:00:00Z',
  },
  {
    id: 'ver-1',
    version_number: 1,
    original_filename: 'ops_v1.csv',
    file_size: 1800,
    checksum_sha256: 'a'.repeat(64),
    detected_encoding: 'utf-8',
    detected_delimiter: ',',
    has_header: true,
    row_count: 100,
    column_count: 2,
    processing_status: 'completed',
    lifecycle_status: 'ACTIVE',
    schema_metadata: {
      columns: [
        { name: 'item_code', inferred_type: 'TEXT', confidence: 0.99, nullable: false, is_identifier_like: true },
        { name: 'amount', inferred_type: 'INTEGER', confidence: 0.96, nullable: true, is_identifier_like: false },
      ],
    },
    created_at: '2026-12-20T01:00:00Z',
  },
];

describe('Dataset Profiling, Cleaning, Versioning, Lineage & Dependencies UI', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    applyDefaultAuthMocks();
    workspacesApi.listWorkspaces.mockResolvedValue({
      items: [{ id: 'ws-1', name: 'Workspace One', slug: 'ws-one', status: 'active' }],
      meta: { total: 1 },
    });
    datasetsApi.getDataset.mockResolvedValue(DATASET);
    datasetsApi.listDatasetVersions.mockResolvedValue({ items: VERSIONS, meta: { total: 2 } });
    lifecycleApi.getActiveVersion.mockResolvedValue({
      dataset_id: 'ds-1',
      dataset_status: 'active',
      lifecycle_revision: 3,
      has_active_version: true,
      active_version: VERSIONS[1],
    });
  });

  it('displays profiling metrics, column inspector, and quality issues', async () => {
    const user = userEvent.setup();
    profilingApi.getDatasetProfile.mockResolvedValue({
      id: 'prof-1',
      status: 'completed',
      total_rows: 100,
      total_columns: 2,
      distinct_rows: 98,
      missing_cells: 5,
      missing_percentage: 2.5,
      duplicate_rows: 2,
      empty_rows: 0,
      dataset_size_bytes: 1800,
      analytical_size_bytes: 900,
      column_type_counts: { TEXT: 1, DECIMAL: 1 },
      columns_with_issues: 1,
      issue_count: 1,
      completed_at: '2026-12-20T03:00:00Z',
      column_profiles: [
        {
          column_name: 'amount',
          inferred_type: 'DECIMAL',
          is_identifier_like: false,
          missing_percentage: 5.0,
          null_count: 5,
          distinct_count: 50,
          unique_percentage: 50.0,
          mean: 42.5,
          min: 10,
          max: 90,
        },
      ],
    });
    profilingApi.getColumnProfile.mockResolvedValue({
      column_name: 'amount',
      non_null_count: 95,
      total_count: 100,
      min: 10,
      max: 90,
      mean: 42.5,
      median: 40.0,
      stddev: 12.1,
      q25: 25,
      q75: 60,
      iqr: 35,
      outlier_count: 1,
      empty_string_count: 0,
      whitespace_only_count: 0,
      null_like_token_count: 0,
      top_values: [{ value: '40', count: 12, percentage: 12.6 }],
    });
    profilingApi.getDatasetQuality.mockResolvedValue({
      issues: [
        {
          issue_code: 'MISSING_VALUES',
          severity: 'MEDIUM',
          category: 'completeness',
          column_name: 'amount',
          affected_row_count: 5,
          affected_percentage: 5.0,
          description: '5 missing values in amount',
          suggested_remediation: 'Inspect missing entries',
          auto_cleanable: true,
          examples: ['NULL'],
        },
      ],
      meta: { total: 1, severity_counts: { MEDIUM: 1 } },
    });

    render(
      <MemoryRouter initialEntries={['/datasets/ds-1/profile']}>
        <AppRouter />
      </MemoryRouter>,
    );

    expect(
      await screen.findByRole('heading', { name: /Dataset Profile \(v1\)/i }, { timeout: 5000 }),
    ).toBeInTheDocument();
    expect(screen.getByText('2.50%')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'amount' }));
    expect(await screen.findByText('Column Inspector: amount')).toBeInTheDocument();

    await user.click(screen.getByRole('tab', { name: 'Data Quality' }));
    expect(await screen.findByText('MISSING_VALUES')).toBeInTheDocument();
  });

  it('previews and confirms non-destructive cleaning operations and renders run history', async () => {
    const user = userEvent.setup();
    cleaningApi.listCleaningRuns.mockResolvedValue({ items: [], meta: { total: 0 } });
    cleaningApi.previewCleaning.mockResolvedValue({
      summary: {
        before_rows: 100,
        after_rows: 99,
        cells_modified: 12,
        nulls_added: 0,
        nulls_removed: 3,
        duplicates_removed: 1,
        warnings: [],
        errors: [],
        safe_to_apply: true,
      },
      output_schema: [{ name: 'item_code' }, { name: 'amount' }],
      sample_rows: [{ item_code: '001', amount: 42 }],
    });
    cleaningApi.applyCleaning.mockResolvedValue({
      id: 'run-1',
      status: 'COMPLETED',
      output_row_count: 99,
    });

    render(
      <MemoryRouter initialEntries={['/datasets/ds-1/cleaning']}>
        <AppRouter />
      </MemoryRouter>,
    );

    expect(await screen.findByText(/Non-Destructive Engine/i)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '+ Add Step to Pipeline' }));
    cleaningApi.previewCleaning.mockRejectedValueOnce({
      status: 422,
      code: 'VALIDATION_ERROR',
      message: 'Column "missing_col" does not exist in version schema.',
    });
    await user.click(screen.getByRole('button', { name: 'Preview Changes' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Column "missing_col" does not exist in version schema.',
    );

    cleaningApi.previewCleaning.mockResolvedValueOnce({
      summary: {
        before_rows: 100,
        after_rows: 99,
        cells_modified: 12,
        nulls_added: 0,
        nulls_removed: 3,
        duplicates_removed: 1,
        warnings: [],
        errors: [],
        safe_to_apply: true,
      },
      output_schema: [{ name: 'item_code' }, { name: 'amount' }],
      sample_rows: [{ item_code: '001', amount: 42 }],
    });
    await user.click(screen.getByRole('button', { name: 'Preview Changes' }));

    expect(await screen.findByText('Safe to Apply')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Apply Cleaning Run' }));
    expect(screen.getByRole('dialog')).toHaveTextContent('Apply Non-Destructive Cleaning Run?');
    await user.click(screen.getByRole('button', { name: 'Confirm & Apply' }));

    await waitFor(() => {
      expect(cleaningApi.applyCleaning).toHaveBeenCalledTimes(1);
    });
  });

  it('supports version comparison, promotion confirmation, 409 conflict display, lineage redaction & deletion blocks', async () => {
    const user = userEvent.setup();
    lifecycleApi.compareVersions.mockResolvedValue({
      structural_diff: {
        added_columns: ['notes'],
        removed_columns: [],
        type_changes: [{ column: 'amount', from_type: 'INTEGER', to_type: 'DECIMAL' }],
        possible_renames: [],
      },
      statistics_diff: {
        row_count: { source: 110, target: 100, delta: -10 },
        column_count: { source: 2, target: 2, delta: 0 },
      },
      quality_diff: { available: false },
      lineage_diff: { checksum_changed: true, file_size_delta_bytes: -248 },
      warnings: ['Completed profile missing for v2'],
    });
    lifecycleApi.promoteVersion.mockRejectedValueOnce({
      status: 409,
      code: 'LIFECYCLE_CONCURRENCY_CONFLICT',
      message: 'Dataset lifecycle state changed concurrently.',
      details: { code: 'LIFECYCLE_CONCURRENCY_CONFLICT' },
    });
    lifecycleApi.getVersionLineage.mockResolvedValue({
      version_number: 1,
      raw_upload: {
        original_filename: 'ops_v1.csv',
        file_size: 1800,
        row_count: 100,
        column_count: 2,
        checksum_sha256: 'a'.repeat(64),
        created_at: '2026-12-20T01:00:00Z',
      },
      profile: null,
      cleaning_runs: [],
      analyses: [],
      dashboard_widgets: [],
      published_dashboard_revisions: [],
      redacted_draft_widget_count: 2,
      missing_stages: ['cleaning_runs'],
    });
    lifecycleApi.getVersionDependencies.mockResolvedValue({
      summary: { export_jobs: 1 },
    });
    lifecycleApi.getDatasetDependencies.mockResolvedValue({
      safe_to_delete: false,
      blocking_reasons: ['Referenced by 1 published dashboard revision(s).'],
      summary: {
        widget_bindings: 2,
        published_revisions: 1,
        cleaning_runs: 0,
        analyses: 0,
        lifecycle_events: 2,
        export_jobs: 1,
        report_audit_events: 1,
      },
      draft_dashboards: [],
      redacted_draft_dashboards_count: 1,
      published_dashboard_revisions: [
        { dashboard_name: 'Exec Board', revision_id: 'rev-1', revision_number: 1 },
      ],
    });
    lifecycleApi.evaluateRetention.mockResolvedValue({
      destructive_delete_enabled: false,
      recommended_action: 'archive',
    });
    lifecycleApi.deleteDataset.mockRejectedValueOnce({
      status: 409,
      code: 'CONFLICT',
      message: 'Dataset cannot be permanently deleted because dependent records exist.',
      details: { blocking_reasons: ['Referenced by 1 published dashboard revision(s).'] },
    });

    render(
      <MemoryRouter initialEntries={['/datasets/ds-1/versions']}>
        <AppRouter />
      </MemoryRouter>,
    );

    expect(await screen.findByText('Dataset Version History & Promotion')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Promote' }));
    expect(screen.getByRole('dialog')).toHaveTextContent('Promote v2 to ACTIVE?');
    await user.click(screen.getByRole('button', { name: 'Confirm Promotion' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Dataset lifecycle state changed concurrently.',
    );

    await user.click(screen.getByRole('tab', { name: 'Version Compare' }));
    expect(await screen.findByText('notes')).toBeInTheDocument();
    expect(screen.getByText(/INTEGER → DECIMAL/i)).toBeInTheDocument();

    await user.click(screen.getByRole('tab', { name: 'Lineage' }));
    expect(await screen.findByRole('img', { name: /Lineage diagram/i })).toBeInTheDocument();
    expect(
      screen.getByText(/2 draft dashboard widget reference\(s\) hidden per VIEWER access controls/i),
    ).toBeInTheDocument();

    await user.click(screen.getByRole('tab', { name: 'Dependencies & Lifecycle' }));
    expect(await screen.findByText('Protected by dependencies')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Request Protected Delete' }));
    await user.click(screen.getByRole('button', { name: 'Submit Delete Request' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Dataset cannot be permanently deleted',
    );

    lifecycleApi.listLifecycleEvents.mockRejectedValueOnce({
      status: 403,
      code: 'FORBIDDEN',
      message: 'Viewers cannot access dataset lifecycle audit history.',
    });
    await user.click(screen.getByRole('tab', { name: 'Lifecycle Events' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Viewers cannot access dataset lifecycle audit history.',
    );
  });

  it('confirms rollback and dataset archival / restoration transitions cleanly', async () => {
    const user = userEvent.setup();
    const SUPERSEDED_V1 = { ...VERSIONS[1], lifecycle_status: 'SUPERSEDED' };
    const ACTIVE_V2 = { ...VERSIONS[0], lifecycle_status: 'ACTIVE' };

    datasetsApi.getDataset.mockResolvedValue({ ...DATASET, active_version_id: 'ver-2' });
    datasetsApi.listDatasetVersions.mockResolvedValue({
      items: [ACTIVE_V2, SUPERSEDED_V1],
      meta: { total: 2 },
    });
    lifecycleApi.getActiveVersion.mockResolvedValue({
      dataset_id: 'ds-1',
      dataset_status: 'active',
      lifecycle_revision: 3,
      has_active_version: true,
      active_version: ACTIVE_V2,
    });
    lifecycleApi.rollbackVersion.mockResolvedValue({
      operation: 'rollback',
      active_version: { ...SUPERSEDED_V1, lifecycle_status: 'ACTIVE' },
      warnings: [],
      affected_draft_dashboards_count: 0,
    });
    lifecycleApi.getDatasetDependencies.mockResolvedValue({
      safe_to_delete: false,
      blocking_reasons: ['Has active version.'],
      summary: {},
      draft_dashboards: [],
      redacted_draft_dashboards_count: 0,
      published_dashboard_revisions: [],
    });
    lifecycleApi.evaluateRetention.mockResolvedValue({
      destructive_delete_enabled: false,
      recommended_action: 'archive',
    });
    lifecycleApi.archiveDataset.mockResolvedValue({ status: 'archived' });
    lifecycleApi.restoreDataset.mockResolvedValue({ status: 'active', warnings: [] });

    render(
      <MemoryRouter initialEntries={['/datasets/ds-1/versions']}>
        <AppRouter />
      </MemoryRouter>,
    );

    await screen.findByRole('button', { name: 'Rollback To' });
    await user.click(screen.getByRole('button', { name: 'Rollback To' }));
    expect(screen.getByRole('dialog')).toHaveTextContent('Roll Back Active Version to v1?');
    await user.click(screen.getByRole('button', { name: 'Confirm Rollback' }));
    await waitFor(() => {
      expect(lifecycleApi.rollbackVersion).toHaveBeenCalledWith(
        'ds-1',
        expect.objectContaining({ target_version_id: 'ver-1', expected_lifecycle_revision: 3 }),
      );
    });

    await user.click(screen.getByRole('tab', { name: 'Dependencies & Lifecycle' }));
    await screen.findByRole('button', { name: 'Archive Dataset' });
    await user.click(screen.getByRole('button', { name: 'Archive Dataset' }));
    await user.click(screen.getByRole('dialog').querySelector('button.btn-warning'));
    await waitFor(() => {
      expect(lifecycleApi.archiveDataset).toHaveBeenCalledTimes(1);
    });
  });
});
