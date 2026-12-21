import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { apiClient } from '../api/client';
import * as notificationsApi from '../api/notificationsApi';
import * as tasksApi from '../api/tasksApi';
import * as workspacesApi from '../api/workspacesApi';
import * as projectsApi from '../api/projectsApi';
import { NotificationBell } from '../components/notifications/NotificationBell';
import { NotificationProvider } from '../context/NotificationContext';
import { ToastProvider } from '../context/ToastContext';
import { WorkspaceProvider } from '../context/WorkspaceContext';
import { AppRouter } from '../routes/AppRouter';
import { applyDefaultAuthMocks } from './setup';

vi.mock('../api/workspacesApi');
vi.mock('../api/projectsApi');
vi.mock('../api/tasksApi');

const WS_A = { id: 'ws-a', name: 'Workspace Alpha', status: 'active' };
const WS_B = { id: 'ws-b', name: 'Workspace Beta', status: 'active' };

const NOTIF_UNREAD_ASSIGN = {
  id: 'notif-1',
  recipient_user_id: 'u-1',
  workspace_id: 'ws-a',
  project_id: 'proj-1',
  task_id: 'task-101',
  notification_type: 'TASK_ASSIGNED',
  title: 'Task assigned: Audit CSV partitions',
  message: 'Alice Manager assigned you to "Audit CSV partitions" (HIGH priority).',
  is_read: false,
  read_at: null,
  metadata: { task_id: 'task-101' },
  created_at: '2026-12-21T10:00:00Z',
  updated_at: '2026-12-21T10:00:00Z',
};

const NOTIF_UNREAD_BETA_DUE = {
  id: 'notif-2',
  recipient_user_id: 'u-1',
  workspace_id: 'ws-b',
  project_id: null,
  task_id: 'task-202',
  notification_type: 'TASK_DUE_SOON',
  title: 'Upcoming deadline (24h window): Compliance Checklist',
  message: 'Task "Compliance Checklist" is due within 24h.',
  is_read: false,
  read_at: null,
  metadata: { task_id: 'task-202' },
  created_at: '2026-12-21T11:00:00Z',
  updated_at: '2026-12-21T11:00:00Z',
};

const NOTIF_READ_COMMENT = {
  id: 'notif-3',
  recipient_user_id: 'u-1',
  workspace_id: 'ws-a',
  project_id: 'proj-1',
  task_id: 'task-101',
  notification_type: 'TASK_COMMENT_ADDED',
  title: 'New comment on "Audit CSV partitions"',
  message: 'Bob commented: "Missing-value threshold checked."',
  is_read: true,
  read_at: '2026-12-21T09:30:00Z',
  metadata: { task_id: 'task-101' },
  created_at: '2026-12-21T09:00:00Z',
  updated_at: '2026-12-21T09:30:00Z',
};

const SAMPLE_TASK_101 = {
  id: 'task-101',
  workspace_id: 'ws-a',
  project_id: 'proj-1',
  title: 'Audit CSV partitions',
  description: 'Review partition integrity.',
  task_type: 'GENERAL',
  priority: 'HIGH',
  status: 'IN_PROGRESS',
  progress_percent: 45,
  version_number: 2,
  is_active: true,
  is_overdue: false,
  assignee_id: 'u-1',
  assignee: { user_id: 'u-1', full_name: 'Owner User', email: 'owner@example.com', status: 'active' },
  created_by: 'u-1',
  creator: { user_id: 'u-1', full_name: 'Owner User', email: 'owner@example.com', status: 'active' },
  created_at: '2026-12-20T10:00:00Z',
  updated_at: '2026-12-21T10:00:00Z',
};

describe('Phase 9 In-App Notifications API & UI', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    applyDefaultAuthMocks();
    window.localStorage.clear();
    workspacesApi.listWorkspaces.mockResolvedValue({ items: [WS_A, WS_B], meta: { total: 2 } });
    workspacesApi.getWorkspace.mockResolvedValue(WS_A);
    workspacesApi.listWorkspaceProjects.mockResolvedValue({ items: [], meta: { total: 0 } });
    workspacesApi.listWorkspaceMembers.mockResolvedValue({ items: [], meta: { total: 0 } });
    projectsApi.getProject.mockResolvedValue({ id: 'proj-1', workspace_id: 'ws-a', name: 'Core', status: 'active' });
    tasksApi.getTask.mockResolvedValue(SAMPLE_TASK_101);
    tasksApi.listTaskComments.mockResolvedValue({ items: [], meta: { total: 0, limit: 20, offset: 0 } });
    tasksApi.listTaskActivity.mockResolvedValue({ items: [], meta: { total: 0, limit: 25, offset: 0 } });
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('notificationsApi serializes filter params and read endpoints cleanly', async () => {
    const getSpy = vi.spyOn(apiClient, 'get').mockResolvedValue({ data: { items: [], meta: { total: 0 }, unread_count: 0 } });
    const postSpy = vi.spyOn(apiClient, 'post').mockResolvedValue({ data: { marked_count: 2 } });

    await notificationsApi.listNotifications({
      workspace_id: 'ws-a',
      notification_type: '',
      is_read: false,
      limit: 20,
      offset: 0,
    });
    expect(getSpy).toHaveBeenCalledWith('/api/v1/notifications', {
      params: { workspace_id: 'ws-a', is_read: false, limit: 20, offset: 0 },
      signal: undefined,
    });

    await notificationsApi.listUnreadNotifications({ limit: 5 });
    expect(getSpy).toHaveBeenCalledWith('/api/v1/notifications/unread', {
      params: { limit: 5 },
      signal: undefined,
    });

    await notificationsApi.getUnreadNotificationCount({ workspace_id: 'ws-a' });
    expect(getSpy).toHaveBeenCalledWith('/api/v1/notifications/unread-count', {
      params: { workspace_id: 'ws-a' },
      signal: undefined,
    });

    await notificationsApi.markNotificationRead('notif-1');
    expect(postSpy).toHaveBeenCalledWith('/api/v1/notifications/notif-1/read', {});

    await notificationsApi.markAllNotificationsRead({ workspace_id: 'ws-a', notification_type: '' });
    expect(postSpy).toHaveBeenCalledWith('/api/v1/notifications/read-all', { workspace_id: 'ws-a' });
  });

  it('renders topbar NotificationBell unread badge, marks individual item read, navigates to task, and supports Escape', async () => {
    const user = userEvent.setup();
    vi.spyOn(notificationsApi, 'listNotifications').mockResolvedValue({
      items: [NOTIF_UNREAD_ASSIGN, NOTIF_READ_COMMENT],
      meta: { total: 2, limit: 8, offset: 0 },
      unread_count: 1,
    });
    const markReadSpy = vi
      .spyOn(notificationsApi, 'markNotificationRead')
      .mockResolvedValue({ ...NOTIF_UNREAD_ASSIGN, is_read: true, read_at: '2026-12-21T12:00:00Z' });

    render(
      <MemoryRouter initialEntries={['/workspaces']}>
        <AppRouter />
      </MemoryRouter>,
    );

    const badge = await screen.findByTestId('notification-unread-badge');
    expect(badge).toHaveTextContent('1');

    const bellBtn = screen.getByRole('button', { name: /Notifications \(1 unread\)/i });
    await user.click(bellBtn);

    const dialog = await screen.findByRole('dialog', { name: 'Recent notifications' });
    expect(within(dialog).getByText('Task assigned: Audit CSV partitions')).toBeInTheDocument();
    expect(within(dialog).getByText('New comment on "Audit CSV partitions"')).toBeInTheDocument();

    // Mark single unread item read from bell dropdown
    await user.click(within(dialog).getByRole('button', { name: 'Mark read' }));
    await waitFor(() => {
      expect(markReadSpy).toHaveBeenCalledWith('notif-1');
    });

    // Escape closes dropdown cleanly and restores focus to bell button
    await user.keyboard('{Escape}');
    await waitFor(() => {
      expect(screen.queryByRole('dialog', { name: 'Recent notifications' })).not.toBeInTheDocument();
    });
    expect(bellBtn).toHaveFocus();

    // Reopen and click notification item -> navigates to /tasks/task-101
    await user.click(bellBtn);
    const dialog2 = await screen.findByRole('dialog', { name: 'Recent notifications' });
    await user.click(within(dialog2).getByText('Task assigned: Audit CSV partitions'));
    expect(await screen.findByRole('heading', { name: 'Audit CSV partitions' })).toBeInTheDocument();
  });

  it('supports Notification Center filters, workspace switch context, mark all read, empty & error states', async () => {
    const user = userEvent.setup();
    const listSpy = vi.spyOn(notificationsApi, 'listNotifications').mockImplementation(async (params = {}) => {
      if (params.is_read === false) {
        return {
          items: [NOTIF_UNREAD_ASSIGN, NOTIF_UNREAD_BETA_DUE],
          meta: { total: 2, limit: 20, offset: 0 },
          unread_count: 2,
        };
      }
      if (params.workspace_id === 'ws-b') {
        return {
          items: [NOTIF_UNREAD_BETA_DUE],
          meta: { total: 1, limit: 20, offset: 0 },
          unread_count: 1,
        };
      }
      if (params.notification_type === 'TASK_REJECTED') {
        return { items: [], meta: { total: 0, limit: 20, offset: 0 }, unread_count: 2 };
      }
      return {
        items: [NOTIF_UNREAD_ASSIGN, NOTIF_UNREAD_BETA_DUE, NOTIF_READ_COMMENT],
        meta: { total: 3, limit: 20, offset: 0 },
        unread_count: 2,
      };
    });
    const markAllSpy = vi.spyOn(notificationsApi, 'markAllNotificationsRead').mockResolvedValue({
      marked_count: 2,
      workspace_id: null,
      notification_type: null,
      read_at: '2026-12-21T12:10:00Z',
    });

    render(
      <MemoryRouter initialEntries={['/notifications']}>
        <AppRouter />
      </MemoryRouter>,
    );

    expect(await screen.findByRole('heading', { name: 'Notification Center' })).toBeInTheDocument();
    expect(screen.getByText(/Deferred Authentication Notice/i)).toBeInTheDocument();
    expect(screen.getByText('Task assigned: Audit CSV partitions')).toBeInTheDocument();
    expect(screen.getByText('Upcoming deadline (24h window): Compliance Checklist')).toBeInTheDocument();

    // Unread filter tab
    await user.click(screen.getByRole('button', { name: 'Unread' }));
    await waitFor(() => {
      expect(listSpy).toHaveBeenCalledWith(
        expect.objectContaining({ is_read: false }),
        expect.any(Object),
      );
    });
    expect(screen.queryByText('New comment on "Audit CSV partitions"')).not.toBeInTheDocument();

    // Workspace filter
    await user.click(screen.getByRole('button', { name: 'All' }));
    await user.selectOptions(screen.getByLabelText('Workspace'), 'ws-b');
    await waitFor(() => {
      expect(listSpy).toHaveBeenCalledWith(
        expect.objectContaining({ workspace_id: 'ws-b' }),
        expect.any(Object),
      );
    });
    expect(screen.queryByText('Task assigned: Audit CSV partitions')).not.toBeInTheDocument();

    // Empty state for unused type filter -> Reset restores list
    await user.selectOptions(screen.getByLabelText('Workspace'), '');
    await user.selectOptions(screen.getByLabelText('Notification Type'), 'TASK_REJECTED');
    expect(await screen.findByRole('heading', { name: 'No matching notifications' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Reset Filters' }));
    expect(await screen.findByText('Task assigned: Audit CSV partitions')).toBeInTheDocument();

    // Mark all as read button
    await user.click(screen.getByRole('button', { name: 'Mark all as read' }));
    await waitFor(() => {
      expect(markAllSpy).toHaveBeenCalled();
    });

    // Error state & retry
    listSpy.mockRejectedValueOnce({ status: 503, code: 'SERVICE_UNAVAILABLE', message: 'Inbox offline' });
    await user.click(screen.getByRole('button', { name: 'Unread' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Inbox offline');
    listSpy.mockResolvedValueOnce({ items: [NOTIF_UNREAD_ASSIGN], meta: { total: 1, limit: 20, offset: 0 }, unread_count: 1 });
    await user.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('Task assigned: Audit CSV partitions')).toBeInTheDocument();
  });

  it('polls on configurable interval and aborts/cleans timers cleanly on unmount', async () => {
    vi.useFakeTimers();
    let capturedSignal = null;
    let callCount = 0;
    const listSpy = vi.spyOn(notificationsApi, 'listNotifications').mockImplementation((_p, { signal } = {}) => {
      callCount += 1;
      capturedSignal = signal;
      if (callCount >= 3) {
        return new Promise(() => {});
      }
      return Promise.resolve({ items: [], meta: { total: 0 }, unread_count: 0 });
    });

    const { unmount } = render(
      <MemoryRouter>
        <ToastProvider>
          <WorkspaceProvider>
            <NotificationProvider pollIntervalMs={1000}>
              <NotificationBell />
            </NotificationProvider>
          </WorkspaceProvider>
        </ToastProvider>
      </MemoryRouter>,
    );

    await act(async () => {
      await Promise.resolve();
    });
    expect(listSpy).toHaveBeenCalledTimes(1);

    await act(async () => {
      vi.advanceTimersByTime(1000);
      await Promise.resolve();
    });
    expect(listSpy).toHaveBeenCalledTimes(2);

    // Trigger an in-flight polling request and verify unmount aborts it cleanly
    await act(async () => {
      vi.advanceTimersByTime(1000);
    });
    expect(listSpy).toHaveBeenCalledTimes(3);

    unmount();
    expect(capturedSignal?.aborted).toBe(true);

    // No further polling after unmount
    await act(async () => {
      vi.advanceTimersByTime(3000);
    });
    expect(listSpy).toHaveBeenCalledTimes(3);
  });
});
