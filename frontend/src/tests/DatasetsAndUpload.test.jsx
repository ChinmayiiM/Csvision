import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { AppRouter } from '../routes/AppRouter';
import { applyDefaultAuthMocks } from './setup';
import * as workspacesApi from '../api/workspacesApi';
import * as projectsApi from '../api/projectsApi';
import * as datasetsApi from '../api/datasetsApi';

vi.mock('../api/workspacesApi');
vi.mock('../api/projectsApi');
vi.mock('../api/datasetsApi');

describe('Datasets Listing and CSV Upload Workflow', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    applyDefaultAuthMocks();
    workspacesApi.listWorkspaces.mockResolvedValue({
      items: [{ id: 'ws-1', name: 'Workspace One', slug: 'ws-one', status: 'active' }],
      meta: { total: 1 },
    });
    workspacesApi.listWorkspaceProjects.mockResolvedValue({
      items: [{ id: 'proj-1', workspace_id: 'ws-1', name: 'Core Analytics', status: 'active' }],
      meta: { total: 1 },
    });
    projectsApi.getProject.mockResolvedValue({
      id: 'proj-1',
      workspace_id: 'ws-1',
      name: 'Core Analytics',
      status: 'active',
    });
  });

  it('lists datasets with search, pagination, and active version counts', async () => {
    const user = userEvent.setup();
    datasetsApi.listProjectDatasets.mockResolvedValue({
      items: [
        {
          id: 'ds-1',
          workspace_id: 'ws-1',
          project_id: 'proj-1',
          name: 'Inventory Ledger',
          description: 'Warehouse snapshots',
          status: 'active',
          active_version_id: 'ver-1',
          lifecycle_revision: 2,
          updated_at: '2026-12-20T00:00:00Z',
        },
      ],
      meta: { total: 22, limit: 15, offset: 0 },
    });
    datasetsApi.getDatasetVersion.mockResolvedValue({
      id: 'ver-1',
      version_number: 1,
      row_count: 1500,
      column_count: 8,
    });

    render(
      <MemoryRouter initialEntries={['/projects/proj-1/datasets']}>
        <AppRouter />
      </MemoryRouter>,
    );

    expect(await screen.findByText('Inventory Ledger')).toBeInTheDocument();
    expect(screen.getByText(/v1 ACTIVE/)).toBeInTheDocument();
    expect(screen.getByText(/1,500/)).toBeInTheDocument();

    await user.type(screen.getByLabelText('Search Datasets'), 'Ledger');
    await waitFor(() => {
      expect(datasetsApi.listProjectDatasets).toHaveBeenCalledWith(
        'proj-1',
        expect.objectContaining({ search: 'Ledger', offset: 0 }),
        expect.any(Object),
      );
    });

    await user.click(screen.getByRole('button', { name: 'Next' }));
    await waitFor(() => {
      expect(datasetsApi.listProjectDatasets).toHaveBeenCalledWith(
        'proj-1',
        expect.objectContaining({ offset: 15 }),
        expect.any(Object),
      );
    });
  });

  it('previews CSV format without auto-uploading and requires explicit confirmation before upload', async () => {
    const user = userEvent.setup();
    datasetsApi.listProjectDatasets.mockResolvedValue({ items: [], meta: { total: 0 } });
    datasetsApi.previewDatasetCsv.mockResolvedValue({
      filename: 'staff.csv',
      detected_encoding: 'utf-8',
      detected_delimiter: ',',
      has_header: true,
      column_count: 3,
      row_count_sampled: 2,
      sample_rows: [{ emp_id: '0042', dept: 'Ops', score: '95.5' }],
      schema: [
        {
          name: 'emp_id',
          inferred_type: 'TEXT',
          confidence: 0.99,
          nullable: false,
          is_identifier_like: true,
          notes: ['Leading zeros detected'],
        },
        {
          name: 'dept',
          inferred_type: 'TEXT',
          confidence: 0.95,
          nullable: false,
          is_identifier_like: false,
          notes: [],
        },
        {
          name: 'score',
          inferred_type: 'DECIMAL',
          confidence: 0.98,
          nullable: false,
          is_identifier_like: false,
          notes: [],
        },
      ],
      warnings: [{ code: 'SMALL_SAMPLE', message: 'Only 2 rows sampled' }],
      errors: [],
      can_import: true,
    });
    datasetsApi.uploadDatasetCsv.mockResolvedValue({
      dataset: { id: 'ds-new', name: 'Staff Scores', status: 'active' },
      version: {
        id: 'ver-new',
        version_number: 1,
        original_filename: 'staff.csv',
        row_count: 2,
        column_count: 3,
        file_size: 120,
        checksum_sha256: 'a'.repeat(64),
        lifecycle_status: 'READY',
      },
      job: { id: 'job-new', status: 'COMPLETED', progress: 100 },
    });

    render(
      <MemoryRouter initialEntries={['/projects/proj-1/datasets/upload']}>
        <AppRouter />
      </MemoryRouter>,
    );

    const fileInput = await screen.findByLabelText('CSV file input');
    const csvFile = new File(['emp_id,dept,score\n0042,Ops,95.5\n'], 'staff.csv', {
      type: 'text/csv',
    });
    await user.upload(fileInput, csvFile);

    // Selecting file must NOT trigger upload automatically!
    expect(datasetsApi.uploadDatasetCsv).not.toHaveBeenCalled();

    await user.click(screen.getByRole('button', { name: 'Preview Format & Schema' }));
    expect(await screen.findByText('Valid for Import')).toBeInTheDocument();
    expect(screen.getByText('SMALL_SAMPLE')).toBeInTheDocument();
    expect(screen.getAllByText('emp_id').length).toBeGreaterThanOrEqual(2);

    const uploadBtn = screen.getByRole('button', { name: 'Confirm & Upload CSV' });
    expect(uploadBtn).toBeDisabled();

    await user.click(screen.getByLabelText(/I reviewed the detected encoding/i));
    expect(uploadBtn).toBeEnabled();
    await user.click(uploadBtn);

    expect(await screen.findByText('Ingestion Succeeded')).toBeInTheDocument();
    expect(screen.getByText(/Version: READY/)).toBeInTheDocument();
    expect(datasetsApi.uploadDatasetCsv).toHaveBeenCalledTimes(1);
  });

  it('displays 413 oversized payload and preview validation failures cleanly', async () => {
    const user = userEvent.setup();
    datasetsApi.listProjectDatasets.mockResolvedValue({ items: [], meta: { total: 0 } });
    datasetsApi.previewDatasetCsv.mockRejectedValueOnce({
      status: 413,
      code: 'FILE_TOO_LARGE',
      message: 'Uploaded file exceeds maximum allowed size.',
    });

    render(
      <MemoryRouter initialEntries={['/projects/proj-1/datasets/upload']}>
        <AppRouter />
      </MemoryRouter>,
    );

    const fileInput = await screen.findByLabelText('CSV file input');
    await user.upload(fileInput, new File(['a,b\n1,2\n'], 'big.csv', { type: 'text/csv' }));
    await user.click(screen.getByRole('button', { name: 'Preview Format & Schema' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Uploaded file exceeds maximum allowed size.');
  });
});
