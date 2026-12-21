import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { HomePage } from '../pages/HomePage';
import * as systemApi from '../api/systemApi';
import {
  clearRecentApiErrors,
  recordApiErrorDiagnostic,
  sanitizeDiagnosticPath,
} from '../utils/errorDiagnostics';

vi.mock('../api/systemApi');

describe('HomePage', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    clearRecentApiErrors();
  });

  it('renders separate application health, database connectivity, and hierarchy without Delivery Roadmap', async () => {
    systemApi.fetchApiHealth.mockResolvedValue({
      status: 'ok',
      timestamp: '2026-12-20T00:00:00Z',
      application: {
        status: 'healthy',
        service: 'Csvision – Multi-Project CSV & Workflow Platform',
        version: '0.1.0',
        environment: 'development',
      },
      database: {
        status: 'healthy',
        latency_ms: 2.34,
        detail: 'Database connection verified.',
      },
      storage: {
        status: 'healthy',
        detail: 'Local filesystem storage is writable and readable.',
        metadata: { backend: 'local' },
      },
    });
    systemApi.fetchSystemInfo.mockResolvedValue({
      active_phase: 1,
      storage_backend: 'local',
      hierarchy: ['Platform', 'Company / Workspace', 'Users & Projects'],
      roadmap: [
        { phase: 1, name: 'Project Foundation and Architecture', status: 'in_progress' },
        { phase: 2, name: 'Authentication and Multi-Tenant User Management', status: 'planned' },
      ],
    });

    render(<HomePage />);

    expect(await screen.findByText('Online')).toBeInTheDocument();
    expect(screen.getByText('2.34 ms')).toBeInTheDocument();
    expect(screen.getByText('local')).toBeInTheDocument();
    expect(screen.getByText('Company / Workspace')).toBeInTheDocument();
    expect(screen.queryByText('Delivery Roadmap')).not.toBeInTheDocument();
    expect(screen.queryByText('Project Foundation and Architecture')).not.toBeInTheDocument();
  });

  it('displays degraded database connectivity status separately while application remains online', async () => {
    systemApi.fetchApiHealth.mockResolvedValue({
      status: 'degraded',
      timestamp: '2026-12-20T00:00:00Z',
      application: {
        status: 'healthy',
        service: 'Csvision – Multi-Project CSV & Workflow Platform',
        version: '0.1.0',
        environment: 'development',
      },
      database: {
        status: 'unhealthy',
        detail: 'Database connection probe failed.',
      },
      storage: {
        status: 'healthy',
        detail: 'Local filesystem storage is writable and readable.',
        metadata: { backend: 'local' },
      },
    });
    systemApi.fetchSystemInfo.mockResolvedValue({
      active_phase: 1,
      storage_backend: 'local',
      hierarchy: ['Platform'],
      roadmap: [{ phase: 1, name: 'Project Foundation and Architecture', status: 'in_progress' }],
    });

    render(<HomePage />);

    expect(await screen.findByText('Online')).toBeInTheDocument();
    expect(screen.getByText('unhealthy')).toBeInTheDocument();
    expect(screen.getByText('Database connection probe failed.')).toBeInTheDocument();
  });

  it('displays error banner and supports retrying when backend is unreachable', async () => {
    const user = userEvent.setup();
    systemApi.fetchApiHealth.mockRejectedValueOnce(new Error('Network down'));
    systemApi.fetchSystemInfo.mockRejectedValueOnce(new Error('Network down'));

    render(<HomePage />);

    expect(await screen.findByRole('alert')).toHaveTextContent('Network down');

    systemApi.fetchApiHealth.mockResolvedValueOnce({
      status: 'ok',
      timestamp: '2026-12-20T00:00:00Z',
      application: {
        status: 'healthy',
        service: 'Csvision – Multi-Project CSV & Workflow Platform',
        version: '0.1.0',
        environment: 'development',
      },
      database: { status: 'healthy', latency_ms: 1.1, detail: 'OK' },
      storage: { status: 'healthy', detail: 'OK', metadata: { backend: 'local' } },
    });
    systemApi.fetchSystemInfo.mockResolvedValueOnce({
      active_phase: 1,
      storage_backend: 'local',
      hierarchy: ['Platform'],
      roadmap: [{ phase: 1, name: 'Project Foundation and Architecture', status: 'in_progress' }],
    });

    await user.click(screen.getByRole('button', { name: 'Retry' }));

    await waitFor(() => {
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });
    expect(screen.getByText('Online')).toBeInTheDocument();
  });

  it('renders extended operational diagnostics, degraded recovery hints, and sanitized client errors', async () => {
    const user = userEvent.setup();
    recordApiErrorDiagnostic(
      {
        status: 503,
        code: 'DATABASE_UNAVAILABLE',
        message: 'Database service is temporarily unavailable.',
        requestId: 'req-diag-503',
      },
      {
        method: 'get',
        url: '/api/v1/workspaces/11111111-1111-1111-1111-111111111111/tasks?secret=xyz',
      },
    );

    expect(
      sanitizeDiagnosticPath('/api/v1/shared/dashboards/secretTokenValue12345?foo=bar'),
    ).toBe('/api/v1/shared/dashboards/[redacted]');

    systemApi.fetchApiHealth.mockResolvedValue({
      status: 'ok',
      timestamp: '2026-12-21T14:00:00Z',
      application: {
        status: 'healthy',
        service: 'Csvision – Multi-Project CSV & Workflow Platform',
        version: '0.1.0',
        environment: 'development',
      },
      database: { status: 'healthy', latency_ms: 1.8, detail: 'Database connection verified.' },
      storage: {
        status: 'healthy',
        detail: 'Storage backend is writable and readable.',
        metadata: { backend: 'local' },
      },
      diagnostics: {
        status: 'degraded',
        service: 'Csvision – Multi-Project CSV & Workflow Platform',
        version: '0.1.0',
        environment: 'development',
        timestamp: '2026-12-21T14:00:00Z',
        uptime_seconds: 125,
        components: {
          api: { status: 'healthy', detail: 'API process is responsive.' },
          database: { status: 'healthy', latency_ms: 1.8, detail: 'Database connection verified.' },
          migrations: {
            status: 'degraded',
            detail: 'Database migration revision does not match application head.',
            remediation: "Apply 'alembic upgrade head'.",
            metadata: {
              current_revision: '0010_task_optimistic_locking',
              expected_head: '0011_notifications',
              tracked: true,
              at_head: false,
            },
          },
          schema: {
            status: 'healthy',
            detail: 'All required tables are present.',
            metadata: { required_tables: 14, present_tables: 14, missing_tables: [] },
          },
          storage: {
            status: 'healthy',
            detail: 'Storage backend is writable and readable.',
            metadata: { backend: 'local' },
          },
          background_workers: {
            status: 'healthy',
            detail: 'Export processing and reminder scheduler are healthy.',
          },
          exports: {
            status: 'healthy',
            detail: 'Export processing engine is operational.',
            metadata: {
              temp_dir_writable: true,
              job_counts: { pending: 1, processing: 0, failed: 2, stale: 0 },
              recovered_stale_jobs: 1,
            },
          },
          task_reminder_worker: {
            status: 'healthy',
            detail: 'In-process reminder thread is disabled.',
            metadata: { mode: 'external_or_disabled' },
          },
          notifications: {
            status: 'healthy',
            detail: 'Notification inbox storage is accessible.',
            metadata: {
              in_app_enabled: true,
              reminder_windows_hours: [24, 2],
              overdue_reminders_enabled: true,
            },
          },
        },
      },
    });
    systemApi.fetchSystemInfo.mockResolvedValue({
      active_phase: 10,
      storage_backend: 'local',
      hierarchy: ['Platform'],
    });

    render(<HomePage />);

    expect(await screen.findByText('System: Degraded')).toBeInTheDocument();
    expect(screen.getByText(/Operational Attention Required/i)).toBeInTheDocument();
    expect(screen.getByText(/Apply 'alembic upgrade head'/i)).toBeInTheDocument();
    expect(screen.getByText('0010_task_optimistic_locking')).toBeInTheDocument();
    expect(screen.getByText('14 / 14 core tables')).toBeInTheDocument();
    expect(screen.getByText('Disabled (External Worker)')).toBeInTheDocument();
    expect(screen.getByText('In-App Inbox Ready')).toBeInTheDocument();
    expect(screen.getByText('DATABASE_UNAVAILABLE')).toBeInTheDocument();
    expect(screen.getByText('GET /api/v1/workspaces/:id/tasks')).toBeInTheDocument();
    expect(screen.queryByText(/secret=xyz/i)).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Clear Log' }));
    expect(screen.getByText('No API errors recorded during this session.')).toBeInTheDocument();
  });
});
