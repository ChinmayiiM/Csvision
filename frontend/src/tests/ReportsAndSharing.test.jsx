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
import * as exportsApi from '../api/exportsApi';
import * as sharesApi from '../api/sharesApi';
import * as downloadUtils from '../utils/download';

vi.mock('react-chartjs-2', () => ({
  Bar: () => <div data-testid="rep-bar-chart" />,
  Line: () => <div data-testid="rep-line-chart" />,
  Pie: () => <div data-testid="rep-pie-chart" />,
  Doughnut: () => <div data-testid="rep-doughnut-chart" />,
  Scatter: () => <div data-testid="rep-scatter-chart" />,
}));
vi.mock('../api/workspacesApi');
vi.mock('../api/projectsApi');
vi.mock('../api/datasetsApi');
vi.mock('../api/cleaningApi');
vi.mock('../api/dashboardsApi');
vi.mock('../api/exportsApi');
vi.mock('../api/sharesApi');

describe('Reports, Exports, Sharing Management & Public Shared Viewer', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    applyDefaultAuthMocks();
    window.localStorage.clear();
    window.sessionStorage.clear();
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
      items: [
        {
          id: 'ver-1',
          version_number: 1,
          row_count: 250,
          processing_status: 'completed',
          lifecycle_status: 'ACTIVE',
          schema_metadata: { columns: [{ name: 'category', inferred_type: 'TEXT' }, { name: 'amount', inferred_type: 'DECIMAL' }] },
        },
      ],
      meta: { total: 1 },
    });
    cleaningApi.listCleaningRuns.mockResolvedValue({ items: [], meta: { total: 0 } });
    dashboardsApi.listProjectDashboards.mockResolvedValue({
      items: [{ id: 'dash-1', name: 'Executive Snapshot', status: 'PUBLISHED' }],
      meta: { total: 1 },
    });
  });

  it('previews dataset export, triggers binary download, and displays 403 on audit events for restricted roles', async () => {
    const user = userEvent.setup();
    const dlHelperSpy = vi.spyOn(downloadUtils, 'triggerBlobDownload').mockImplementation(() => {});

    exportsApi.listProjectExports.mockResolvedValue({
      items: [
        {
          id: 'exp-1',
          export_type: 'dataset_rows',
          export_format: 'csv',
          status: 'COMPLETED',
          output_filename: 'ledger_rows.csv',
          download_path: '/api/v1/exports/exp-1/download',
          artifact_size_bytes: 2048,
          artifact_checksum_sha256: 'c'.repeat(64),
          row_count: 250,
          created_at: '2026-12-20T12:00:00Z',
        },
      ],
      meta: { total: 1, limit: 20, offset: 0 },
    });
    exportsApi.previewDatasetExport.mockResolvedValue({
      valid: true,
      estimated_row_count: 250,
      estimated_size_bytes: 1800,
      recommended_execution_mode: 'synchronous',
      source_checksum_sha256: 'a'.repeat(64),
      warnings: [],
      errors: [],
    });
    exportsApi.downloadExportArtifact.mockResolvedValue({
      blob: new Blob(['a,b\n1,2'], { type: 'text/csv' }),
      filename: 'ledger_rows.csv',
      headers: {},
    });
    exportsApi.listReportAuditEvents.mockRejectedValue({
      status: 403,
      code: 'FORBIDDEN',
      message: 'Only ADMIN or Workspace OWNER can read report audit events.',
    });

    render(
      <MemoryRouter initialEntries={['/projects/proj-1/reports']}>
        <AppRouter />
      </MemoryRouter>,
    );

    expect(await screen.findByText('ledger_rows.csv')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Preview Export Estimate' }));
    expect(await screen.findByText('synchronous')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Download' }));
    await waitFor(() =>
      expect(dlHelperSpy).toHaveBeenCalledWith(expect.any(Blob), 'ledger_rows.csv'),
    );

    await user.click(screen.getByRole('tab', { name: 'Audit Events' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Only ADMIN or Workspace OWNER can read report audit events.',
    );
  });

  it('creates one-time dashboard share link without persisting raw token in browser storage and supports revocation', async () => {
    const user = userEvent.setup();
    dashboardsApi.getDashboard.mockResolvedValue({
      id: 'dash-1',
      project_id: 'proj-1',
      name: 'Executive Snapshot',
      status: 'PUBLISHED',
      published_revision_id: 'rev-1',
    });
    sharesApi.listDashboardShares.mockResolvedValue({
      items: [
        {
          id: 'sh-1',
          label: 'Existing Partner Link',
          status: 'ACTIVE',
          allow_exports: false,
          max_accesses: 50,
          access_count: 3,
          expires_at: '2026-12-30T00:00:00Z',
        },
      ],
      meta: { total: 1, limit: 20, offset: 0 },
    });
    sharesApi.createDashboardShare.mockResolvedValue({
      id: 'sh-2',
      label: 'Board Deck Link',
      status: 'ACTIVE',
      allow_exports: true,
      share_token: 'secret_once_tok_xyz',
      public_path: '/api/v1/shared/dashboards/secret_once_tok_xyz',
    });
    sharesApi.revokeDashboardShare.mockResolvedValue({ id: 'sh-1', status: 'REVOKED' });

    render(
      <MemoryRouter initialEntries={['/dashboards/dash-1/sharing']}>
        <AppRouter />
      </MemoryRouter>,
    );

    expect(await screen.findByText('Existing Partner Link')).toBeInTheDocument();
    await user.type(screen.getByLabelText('Label'), 'Board Deck Link');
    await user.click(screen.getByRole('button', { name: 'Create Share Link' }));

    expect(await screen.findByText(/secret_once_tok_xyz/)).toBeInTheDocument();
    // Security guarantee: raw share tokens MUST NOT be saved in browser storage
    expect(window.localStorage.getItem('share_token')).toBeNull();
    expect(JSON.stringify(window.localStorage)).not.toContain('secret_once_tok_xyz');
    expect(JSON.stringify(window.sessionStorage)).not.toContain('secret_once_tok_xyz');

    await user.click(screen.getByRole('button', { name: 'Revoke' }));
    await user.click(screen.getByRole('button', { name: 'Revoke Link' }));
    await waitFor(() => expect(sharesApi.revokeDashboardShare).toHaveBeenCalledWith('dash-1', 'sh-1'));
  });

  it('renders isolated PublicSharedDashboardPage without calling workspace APIs and supports permitted export', async () => {
    const user = userEvent.setup();
    const dlSpy = vi.spyOn(downloadUtils, 'triggerBlobDownload').mockImplementation(() => {});

    sharesApi.getPublicSharedDashboard.mockResolvedValue({
      share_label: 'Board Preview',
      dashboard_name: 'Public Metrics View',
      dashboard_description: 'Published snapshot',
      published_revision_number: 4,
      published_at: '2026-12-20T12:00:00Z',
      allow_exports: true,
      layout_config: { columns: 12, gap_px: 16 },
      theme_config: { mode: 'light' },
      default_filters: [],
      widgets: [
        {
          widget_id: 'pw-1',
          title: 'Total Records',
          widget_type: 'kpi',
          width: 6,
          height: 2,
          labels: ['count'],
          values: [250],
          metadata: { matched_rows: 250 },
        },
      ],
      warnings: [],
    });
    sharesApi.exportPublicSharedDashboard.mockResolvedValue({
      blob: new Blob(['%PDF-1.4']),
      filename: 'public-metrics.pdf',
      headers: {},
    });

    render(
      <MemoryRouter initialEntries={['/shared/dashboards/pub-token-1']}>
        <AppRouter />
      </MemoryRouter>,
    );

    expect(await screen.findByText('Public Metrics View')).toBeInTheDocument();
    expect(screen.getByText('250')).toBeInTheDocument();
    expect(screen.getByText('Published Rev #4')).toBeInTheDocument();
    // Must not execute tenant workspace calls when opening an unauthenticated public link
    expect(workspacesApi.listWorkspaces).not.toHaveBeenCalled();

    await user.click(screen.getByRole('button', { name: 'Export Snapshot' }));
    await waitFor(() =>
      expect(sharesApi.exportPublicSharedDashboard).toHaveBeenCalledWith(
        'pub-token-1',
        expect.objectContaining({ export_format: 'pdf' }),
      ),
    );
    expect(dlSpy).toHaveBeenCalledWith(expect.any(Blob), 'public-metrics.pdf');
  });
});
