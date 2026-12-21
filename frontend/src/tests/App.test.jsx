import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { ErrorBoundary } from '../components/ErrorBoundary';
import { LoadingSpinner } from '../components/LoadingSpinner';
import { ErrorAlert } from '../components/ErrorAlert';
import { AppRouter } from '../routes/AppRouter';

vi.mock('../api/systemApi', () => ({
  fetchApiHealth: vi.fn().mockResolvedValue({
    status: 'ok',
    timestamp: '2026-12-20T00:00:00Z',
    application: {
      status: 'healthy',
      service: 'Csvision – Multi-Project CSV & Workflow Platform',
      version: '0.1.0',
      environment: 'test',
    },
    database: {
      status: 'healthy',
      latency_ms: 1.5,
      detail: 'Database connection verified.',
    },
    storage: {
      status: 'healthy',
      detail: 'Local filesystem storage is writable and readable.',
      metadata: { backend: 'local' },
    },
  }),
  fetchSystemInfo: vi.fn().mockResolvedValue({
    service: 'Csvision – Multi-Project CSV & Workflow Platform',
    version: '0.1.0',
    environment: 'test',
    api_prefix: '/api/v1',
    storage_backend: 'local',
    active_phase: 10,
    hierarchy: ['Platform', 'Company / Workspace'],
    capabilities: ['health_liveness_and_readiness'],
    roadmap: [{ phase: 1, name: 'Project Foundation and Architecture', status: 'completed' }],
  }),
}));

vi.mock('../api/workspacesApi', () => ({
  listWorkspaces: vi.fn().mockResolvedValue({
    items: [{ id: 'ws-1', name: 'Default Workspace', slug: 'default', status: 'active' }],
    meta: { total: 1, limit: 100, offset: 0 },
  }),
}));

describe('AppRouter, ErrorBoundary, and utility components', () => {
  it('renders AppShell, navigation items, and HomePage on root route', async () => {
    render(
      <MemoryRouter initialEntries={['/']}>
        <AppRouter />
      </MemoryRouter>,
    );

    expect(await screen.findByText('Platform Status')).toBeInTheDocument();
    expect(screen.getByText('Workspaces')).toBeInTheDocument();
    expect(screen.getByText('Projects')).toBeInTheDocument();
    expect(screen.getByText('Datasets')).toBeInTheDocument();
    expect(screen.getByText('Analytics')).toBeInTheDocument();
    expect(screen.getByText('Dashboards')).toBeInTheDocument();
    expect(screen.getByText('Reports')).toBeInTheDocument();
    expect(await screen.findByText('Platform Foundation Console')).toBeInTheDocument();
    expect(await screen.findByText('Default Workspace (active)')).toBeInTheDocument();
  });

  it('toggles responsive mobile sidebar navigation cleanly', async () => {
    const user = userEvent.setup();
    render(
      <MemoryRouter initialEntries={['/']}>
        <AppRouter />
      </MemoryRouter>,
    );

    await screen.findByText('Platform Foundation Console');
    const toggleBtn = screen.getByRole('button', { name: 'Toggle navigation menu' });
    expect(toggleBtn).toHaveAttribute('aria-expanded', 'false');

    await user.click(toggleBtn);
    expect(toggleBtn).toHaveAttribute('aria-expanded', 'true');

    await user.click(screen.getByRole('button', { name: 'Close navigation' }));
    expect(toggleBtn).toHaveAttribute('aria-expanded', 'false');
  });

  it('renders NotFoundPage on unknown routes', async () => {
    render(
      <MemoryRouter initialEntries={['/nonexistent']}>
        <AppRouter />
      </MemoryRouter>,
    );

    expect(await screen.findByText('Default Workspace (active)')).toBeInTheDocument();
    expect(screen.getByText('Page Not Found')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Return to Platform Status' })).toHaveAttribute('href', '/');
  });

  it('catches rendering errors inside ErrorBoundary', () => {
    const consoleSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    function Bomb() {
      throw new Error('Synthetic UI failure');
    }

    render(
      <ErrorBoundary>
        <Bomb />
      </ErrorBoundary>,
    );

    expect(screen.getByText('Application Error')).toBeInTheDocument();
    expect(screen.getByText('Synthetic UI failure')).toBeInTheDocument();
    consoleSpy.mockRestore();
  });

  it('renders LoadingSpinner and ErrorAlert components', () => {
    render(
      <>
        <LoadingSpinner label="Checking health..." />
        <ErrorAlert title="Failure" message="Something failed" />
      </>,
    );

    expect(screen.getByRole('status')).toHaveTextContent('Checking health...');
    expect(screen.getByRole('alert')).toHaveTextContent('Failure: Something failed');
  });
});
