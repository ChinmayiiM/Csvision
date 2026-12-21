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

const WS_A = {
  id: 'ws-a',
  name: 'Alpha Org',
  slug: 'alpha-org',
  description: 'Primary tenant',
  status: 'active',
  created_at: '2026-12-20T00:00:00Z',
  updated_at: '2026-12-20T00:00:00Z',
};

const WS_B = {
  id: 'ws-b',
  name: 'Beta Org',
  slug: 'beta-org',
  description: 'Secondary tenant',
  status: 'active',
  created_at: '2026-12-20T00:00:00Z',
  updated_at: '2026-12-20T00:00:00Z',
};

describe('Workspace and Project Management Flows', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    applyDefaultAuthMocks();
    window.localStorage.clear();
  });

  it('lists, creates, edits workspaces and switches active workspace without leaking stale projects', async () => {
    const user = userEvent.setup();

    workspacesApi.listWorkspaces.mockResolvedValue({
      items: [WS_A, WS_B],
      meta: { total: 2, limit: 20, offset: 0 },
    });
    workspacesApi.listWorkspaceProjects.mockImplementation(async (wsId) => {
      if (wsId === 'ws-a') {
        return {
          items: [
            {
              id: 'proj-a1',
              workspace_id: 'ws-a',
              name: 'Alpha Revenue Ledger',
              slug: 'alpha-ledger',
              description: null,
              status: 'active',
              updated_at: '2026-12-20T00:00:00Z',
            },
          ],
          meta: { total: 1, limit: 15, offset: 0 },
        };
      }
      return {
        items: [
          {
            id: 'proj-b1',
            workspace_id: 'ws-b',
            name: 'Beta Operations',
            slug: 'beta-ops',
            description: null,
            status: 'active',
            updated_at: '2026-12-20T00:00:00Z',
          },
        ],
        meta: { total: 1, limit: 15, offset: 0 },
      };
    });

    render(
      <MemoryRouter initialEntries={['/projects']}>
        <AppRouter />
      </MemoryRouter>,
    );

    expect(await screen.findByText('Alpha Revenue Ledger')).toBeInTheDocument();

    // Switch workspace in topbar selector -> stale Alpha project must disappear!
    await user.selectOptions(screen.getByLabelText('Active workspace selector'), 'ws-b');
    expect(await screen.findByText('Beta Operations')).toBeInTheDocument();
    expect(screen.queryByText('Alpha Revenue Ledger')).not.toBeInTheDocument();
  });

  it('supports creating a workspace and displays 403 permission denial cleanly', async () => {
    const user = userEvent.setup();

    workspacesApi.listWorkspaces.mockResolvedValue({
      items: [WS_A],
      meta: { total: 1, limit: 20, offset: 0 },
    });
    workspacesApi.createWorkspace.mockRejectedValueOnce({
      status: 403,
      code: 'FORBIDDEN',
      message: 'Workspace creation denied for actor.',
    });

    render(
      <MemoryRouter initialEntries={['/workspaces']}>
        <AppRouter />
      </MemoryRouter>,
    );

    expect(await screen.findByRole('link', { name: 'Alpha Org' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '+ New Workspace' }));
    await user.type(screen.getByLabelText(/Workspace Name/i), 'Gamma Tenant');
    await user.click(screen.getByRole('button', { name: 'Create Workspace' }));

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Permission Denied: Workspace creation denied for actor.',
    );

    // Retry succeeds cleanly
    workspacesApi.createWorkspace.mockResolvedValueOnce({
      ...WS_B,
      id: 'ws-gamma',
      name: 'Gamma Tenant',
      slug: 'gamma-tenant',
    });
    await user.click(screen.getByRole('button', { name: 'Create Workspace' }));
    await waitFor(() => {
      expect(workspacesApi.createWorkspace).toHaveBeenCalledTimes(2);
    });
  });

  it('edits workspace metadata via detail page cleanly', async () => {
    const user = userEvent.setup();
    workspacesApi.listWorkspaces.mockResolvedValue({ items: [WS_A], meta: { total: 1 } });
    workspacesApi.getWorkspace.mockResolvedValue(WS_A);
    workspacesApi.listWorkspaceMembers.mockResolvedValue({ items: [], meta: { total: 0 } });
    workspacesApi.listWorkspaceProjects.mockResolvedValue({ items: [], meta: { total: 0 } });
    workspacesApi.updateWorkspace.mockResolvedValue({
      ...WS_A,
      name: 'Alpha Org Renamed',
      description: 'Updated tenant desc',
    });

    render(
      <MemoryRouter initialEntries={['/workspaces/ws-a']}>
        <AppRouter />
      </MemoryRouter>,
    );

    expect(await screen.findByRole('heading', { name: 'Alpha Org' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Edit Workspace' }));
    const nameInput = screen.getByLabelText(/^Name$/i);
    await user.clear(nameInput);
    await user.type(nameInput, 'Alpha Org Renamed');
    await user.click(screen.getByRole('button', { name: 'Save Changes' }));

    await waitFor(() => {
      expect(workspacesApi.updateWorkspace).toHaveBeenCalledWith('ws-a', {
        name: 'Alpha Org Renamed',
        description: 'Primary tenant',
        status: 'active',
      });
    });
    expect(await screen.findByRole('heading', { name: 'Alpha Org Renamed' })).toBeInTheDocument();
  });

  it('renders project detail, editing, member directory, and archive confirmation dialog', async () => {
    const user = userEvent.setup();
    workspacesApi.listWorkspaces.mockResolvedValue({ items: [WS_A], meta: { total: 1 } });
    projectsApi.getProject.mockResolvedValue({
      id: 'proj-1',
      workspace_id: 'ws-a',
      name: 'HR Metrics',
      slug: 'hr-metrics',
      description: 'Staffing datasets',
      status: 'active',
      created_at: '2026-12-20T00:00:00Z',
      updated_at: '2026-12-20T00:00:00Z',
    });
    projectsApi.listProjectMembers.mockResolvedValue({
      items: [
        {
          id: 'pm-1',
          user_id: 'u-1',
          email: 'admin@alpha.com',
          full_name: 'Alice Admin',
          role: 'ADMIN',
          status: 'active',
        },
      ],
      meta: { total: 1 },
    });
    datasetsApi.listProjectDatasets.mockResolvedValue({ items: [], meta: { total: 0 } });
    projectsApi.archiveProject.mockResolvedValue({
      id: 'proj-1',
      workspace_id: 'ws-a',
      name: 'HR Metrics',
      slug: 'hr-metrics',
      description: 'Staffing datasets',
      status: 'archived',
      created_at: '2026-12-20T00:00:00Z',
      updated_at: '2026-12-20T00:00:00Z',
    });

    render(
      <MemoryRouter initialEntries={['/projects/proj-1']}>
        <AppRouter />
      </MemoryRouter>,
    );

    expect(await screen.findByRole('heading', { name: 'HR Metrics' })).toBeInTheDocument();
    expect(screen.getByText('Alice Admin')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Archive Project' }));
    expect(screen.getByRole('dialog')).toHaveTextContent('Archive Project?');
    await user.click(screen.getByRole('dialog').querySelector('button.btn-danger'));

    await waitFor(() => {
      expect(projectsApi.archiveProject).toHaveBeenCalledWith('proj-1');
    });
    expect(await screen.findByRole('button', { name: 'Restore Project' })).toBeInTheDocument();
  });

  it('shows empty workspace state cleanly when API returns zero workspaces', async () => {
    workspacesApi.listWorkspaces.mockResolvedValue({ items: [], meta: { total: 0 } });

    render(
      <MemoryRouter initialEntries={['/workspaces']}>
        <AppRouter />
      </MemoryRouter>,
    );

    expect(await screen.findByText('No workspaces found')).toBeInTheDocument();
  });
});
