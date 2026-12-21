import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { AppRouter } from '../routes/AppRouter';
import { applyDefaultAuthMocks } from './setup';
import * as workspacesApi from '../api/workspacesApi';
import * as projectsApi from '../api/projectsApi';
import * as datasetsApi from '../api/datasetsApi';
import * as dashboardsApi from '../api/dashboardsApi';
import * as exportsApi from '../api/exportsApi';
import * as tasksApi from '../api/tasksApi';

vi.mock('react-chartjs-2', () => ({
  Bar: () => <div data-testid="mock-bar-chart" />,
  Line: () => <div data-testid="mock-line-chart" />,
  Pie: () => <div data-testid="mock-pie-chart" />,
  Doughnut: () => <div data-testid="mock-doughnut-chart" />,
  Scatter: () => <div data-testid="mock-scatter-chart" />,
}));
vi.mock('../api/workspacesApi');
vi.mock('../api/projectsApi');
vi.mock('../api/datasetsApi');
vi.mock('../api/dashboardsApi');
vi.mock('../api/exportsApi');
vi.mock('../api/tasksApi');

const WS_A = { id: 'ws-a', name: 'Workspace Alpha', status: 'active' };
const WS_B = { id: 'ws-b', name: 'Workspace Beta', status: 'active' };
const PROJ_1 = { id: 'proj-1', workspace_id: 'ws-a', name: 'Revenue Ops', status: 'active' };

const WS_MEMBERS_A = [
  {
    id: 'wm-1',
    user_id: 'u-1',
    full_name: 'Alice Owner',
    email: 'alice@example.com',
    workspace_role: 'owner',
    status: 'active',
  },
  {
    id: 'wm-2',
    user_id: 'u-2',
    full_name: 'Bob Analyst',
    email: 'bob@example.com',
    workspace_role: 'member',
    status: 'active',
  },
  {
    id: 'wm-3',
    user_id: 'u-3',
    full_name: 'Cara Suspended',
    email: 'cara@example.com',
    workspace_role: 'member',
    status: 'suspended',
  },
];

const WORKLOAD_A = {
  workspace_id: 'ws-a',
  scope: 'workspace',
  due_soon_window_hours: 48,
  as_of: '2026-12-21T12:00:00Z',
  summary: {
    total_tasks: 4,
    assigned_tasks: 3,
    unassigned_tasks: 1,
    pending_tasks: 1,
    in_progress_tasks: 1,
    submitted_tasks: 1,
    approved_tasks: 1,
    rejected_tasks: 0,
    cancelled_tasks: 0,
    active_tasks: 3,
    overdue_tasks: 1,
    due_soon_tasks: 1,
    due_soon_window_hours: 48,
    completion_percentage: 25.0,
  },
  meta: { total: 2, limit: 100, offset: 0 },
  items: [
    {
      user_id: 'u-1',
      email: 'alice@example.com',
      full_name: 'Alice Owner',
      user_status: 'active',
      workspace_role: 'owner',
      workspace_membership_status: 'active',
      total_assigned_tasks: 1,
      pending_tasks: 0,
      in_progress_tasks: 0,
      submitted_tasks: 0,
      approved_tasks: 1,
      rejected_tasks: 0,
      cancelled_tasks: 0,
      active_tasks: 0,
      overdue_tasks: 0,
      due_soon_tasks: 0,
      completion_percentage: 100.0,
    },
    {
      user_id: 'u-2',
      email: 'bob@example.com',
      full_name: 'Bob Analyst',
      user_status: 'active',
      workspace_role: 'member',
      workspace_membership_status: 'active',
      project_role: 'editor',
      total_assigned_tasks: 3,
      pending_tasks: 1,
      in_progress_tasks: 1,
      submitted_tasks: 1,
      approved_tasks: 0,
      rejected_tasks: 0,
      cancelled_tasks: 0,
      active_tasks: 3,
      overdue_tasks: 1,
      due_soon_tasks: 1,
      completion_percentage: 0.0,
    },
  ],
};

const TASK_UNASSIGNED = {
  id: 'task-unassigned',
  workspace_id: 'ws-a',
  project_id: null,
  title: 'Unassigned Security Audit',
  description: 'Review workspace export permissions.',
  task_type: 'GENERAL',
  priority: 'HIGH',
  status: 'PENDING',
  progress_percent: 0,
  version_number: 1,
  is_active: true,
  is_overdue: false,
  assignee_id: null,
  assignee: null,
  created_by: 'u-1',
  due_at: '2026-12-30T12:00:00Z',
  resource_type: null,
  resource_id: null,
  created_at: '2026-12-20T10:00:00Z',
  updated_at: '2026-12-20T10:00:00Z',
};

const TASK_BOB_ACTIVE = {
  id: 'task-bob-1',
  workspace_id: 'ws-a',
  project_id: 'proj-1',
  title: 'Analyze Revenue Dataset',
  description: 'Validate Q4 revenue clean run.',
  task_type: 'ANALYTICS',
  priority: 'URGENT',
  status: 'IN_PROGRESS',
  progress_percent: 50,
  version_number: 2,
  is_active: true,
  is_overdue: false,
  assignee_id: 'u-2',
  assignee: { user_id: 'u-2', full_name: 'Bob Analyst', email: 'bob@example.com', status: 'active' },
  created_by: 'u-1',
  due_at: '2026-12-28T12:00:00Z',
  resource_type: 'DATASET',
  resource_id: 'ds-1',
  created_at: '2026-12-19T10:00:00Z',
  updated_at: '2026-12-21T10:00:00Z',
};

const TASK_SUBMITTED = {
  id: 'task-sub-1',
  workspace_id: 'ws-a',
  project_id: 'proj-1',
  title: 'Submit Churn Summary',
  description: 'Final retention cohort report.',
  task_type: 'GENERAL',
  priority: 'MEDIUM',
  status: 'SUBMITTED',
  progress_percent: 100,
  version_number: 4,
  is_active: true,
  is_overdue: false,
  assignee_id: 'u-2',
  assignee: { user_id: 'u-2', full_name: 'Bob Analyst', email: 'bob@example.com', status: 'active' },
  submitter: { user_id: 'u-2', full_name: 'Bob Analyst', email: 'bob@example.com', status: 'active' },
  submission_note: 'All cohort splits verified.',
  submitted_at: '2026-12-21T11:00:00Z',
  created_by: 'u-1',
  resource_type: null,
  resource_id: null,
  created_at: '2026-12-19T10:00:00Z',
  updated_at: '2026-12-21T11:00:00Z',
};

function renderRoute(initialEntry) {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <AppRouter />
    </MemoryRouter>,
  );
}

describe('Phase 6 Admin Workspace, Employee Directory & Assignment', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    applyDefaultAuthMocks();
    window.localStorage.clear();
    window.sessionStorage.clear();

    workspacesApi.listWorkspaces.mockResolvedValue({ items: [WS_A, WS_B], meta: { total: 2 } });
    workspacesApi.getWorkspace.mockResolvedValue(WS_A);
    workspacesApi.listWorkspaceProjects.mockResolvedValue({ items: [PROJ_1], meta: { total: 1 } });
    workspacesApi.listWorkspaceMembers.mockResolvedValue({ items: WS_MEMBERS_A, meta: { total: 3 } });

    projectsApi.getProject.mockResolvedValue(PROJ_1);
    projectsApi.listProjectMembers.mockResolvedValue({
      items: [
        {
          id: 'pm-1',
          user_id: 'u-2',
          full_name: 'Bob Analyst',
          email: 'bob@example.com',
          role: 'editor',
          status: 'active',
        },
      ],
      meta: { total: 1 },
    });

    datasetsApi.listProjectDatasets.mockResolvedValue({ items: [], meta: { total: 0 } });
    datasetsApi.listDatasetVersions.mockResolvedValue({ items: [], meta: { total: 0 } });
    dashboardsApi.listProjectDashboards.mockResolvedValue({ items: [], meta: { total: 0 } });
    exportsApi.listProjectExports.mockResolvedValue({ items: [], meta: { total: 0 } });

    tasksApi.getWorkspaceTaskSummary.mockResolvedValue(WORKLOAD_A.summary);
    tasksApi.getProjectTaskSummary.mockResolvedValue(WORKLOAD_A.summary);
    tasksApi.getWorkspaceWorkload.mockResolvedValue(WORKLOAD_A);
    tasksApi.getProjectWorkload.mockResolvedValue(WORKLOAD_A);
    tasksApi.listWorkspaceTasks.mockResolvedValue({
      items: [TASK_UNASSIGNED, TASK_BOB_ACTIVE],
      meta: { total: 2, limit: 25, offset: 0 },
    });
    tasksApi.listWorkspaceOverdueTasks.mockResolvedValue({ items: [], meta: { total: 0 } });
    tasksApi.getWorkspaceMemberWorkload.mockResolvedValue(WORKLOAD_A.items[1]);
    tasksApi.listWorkspaceMemberTasks.mockResolvedValue({
      items: [TASK_BOB_ACTIVE],
      meta: { total: 1, limit: 10, offset: 0 },
    });
    tasksApi.listTaskComments.mockResolvedValue({ items: [], meta: { total: 0 } });
    tasksApi.listTaskActivity.mockResolvedValue({
      items: [
        {
          id: 'ev-1',
          workspace_id: 'ws-a',
          task_id: 'task-sub-1',
          sequence_number: 1,
          actor_id: 'u-1',
          actor: { user_id: 'u-1', full_name: 'Alice Owner', email: 'alice@example.com', status: 'active' },
          event_type: 'TASK_ASSIGNED',
          from_status: 'PENDING',
          to_status: 'PENDING',
          details: { to_assignee_id: 'u-2', note: 'Initial assignment' },
          created_at: '2026-12-20T09:00:00Z',
        },
      ],
      meta: { total: 1, limit: 25, offset: 0 },
    });
  });

  it('loads real Employee Directory with project roles, workload counters, filters, and detail panel', async () => {
    const user = userEvent.setup();
    renderRoute('/team/employees');

    expect(await screen.findByRole('heading', { name: 'Workspace Employees Directory' })).toBeInTheDocument();
    expect(await screen.findByText('Alice Owner')).toBeInTheDocument();
    expect(screen.getByText('Bob Analyst')).toBeInTheDocument();
    expect(screen.getByText('Cara Suspended')).toBeInTheDocument();
    expect(screen.getByText(/Revenue Ops: EDITOR/i)).toBeInTheDocument();

    // Filter by membership status = suspended
    await user.selectOptions(screen.getByLabelText('Membership Status'), 'suspended');
    expect(screen.queryByText('Alice Owner')).not.toBeInTheDocument();
    expect(screen.getByText('Cara Suspended')).toBeInTheDocument();

    // Reset & open Bob Analyst employee detail panel
    await user.click(screen.getByRole('button', { name: 'Reset' }));
    await user.type(screen.getByLabelText('Search Employees'), 'Bob');
    expect(screen.getByText('Bob Analyst')).toBeInTheDocument();
    expect(screen.queryByText('Alice Owner')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Details' }));
    expect(
      await screen.findByRole('region', { name: 'Employee workload and assigned tasks detail panel' }),
    ).toBeInTheDocument();
    expect(await screen.findByText('Analyze Revenue Dataset')).toBeInTheDocument();
    expect(tasksApi.getWorkspaceMemberWorkload).toHaveBeenCalledWith('ws-a', 'u-2', {}, expect.any(Object));
    expect(tasksApi.listWorkspaceMemberTasks).toHaveBeenCalledWith(
      'ws-a',
      'u-2',
      expect.objectContaining({ limit: 10, offset: 0 }),
      expect.any(Object),
    );
  });

  it('assigns task to specific employee from Employee Directory via pre-populated TaskCreateModal', async () => {
    const user = userEvent.setup();
    tasksApi.createWorkspaceTask.mockResolvedValue({ ...TASK_BOB_ACTIVE, id: 'task-created', assignee_id: 'u-2' });

    renderRoute('/team/employees');
    await screen.findByText('Bob Analyst');

    const bobRow = screen.getByRole('button', { name: 'Bob Analyst' }).closest('tr');
    await user.click(within(bobRow).getByRole('button', { name: '+ Assign Task' }));

    const dialog = await screen.findByRole('dialog');
    await waitFor(() => {
      expect(within(dialog).getByLabelText(/Assign Employee/i).value).toBe('u-2');
    });

    await user.type(within(dialog).getByLabelText('Title'), 'Prepare Weekly Cohort Report');
    await user.click(within(dialog).getByRole('button', { name: 'Create Task' }));

    await waitFor(() => {
      expect(tasksApi.createWorkspaceTask).toHaveBeenCalledWith(
        'ws-a',
        expect.objectContaining({
          title: 'Prepare Weekly Cohort Report',
          assignee_id: 'u-2',
        }),
      );
    });
  });

  it('assigns an unassigned task on Team Overview and reassigns existing task on All Tasks board', async () => {
    const user = userEvent.setup();
    tasksApi.assignTask.mockResolvedValue({
      ...TASK_UNASSIGNED,
      assignee_id: 'u-2',
      assignee: { user_id: 'u-2', full_name: 'Bob Analyst', email: 'bob@example.com' },
      version_number: 2,
    });

    renderRoute('/tasks');

    expect(await screen.findByRole('heading', { name: 'Unassigned Tasks (1)' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Assign Unassigned Task' }));

    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('Unassigned Security Audit')).toBeInTheDocument();
    await waitFor(() => {
      expect(within(dialog).getByRole('option', { name: /Bob Analyst/i })).toBeInTheDocument();
    });

    await user.selectOptions(within(dialog).getByLabelText(/Select Eligible Employee/i), 'u-2');
    await user.type(within(dialog).getByLabelText(/Assignment Note/i), 'Owner assigned');
    await user.click(within(dialog).getByRole('button', { name: 'Confirm Assignment' }));

    await waitFor(() => {
      expect(tasksApi.assignTask).toHaveBeenCalledWith('task-unassigned', {
        assignee_id: 'u-2',
        note: 'Owner assigned',
        expected_version: 1,
      });
    });

    // Now navigate via All Tasks Table View and trigger Reassign
    const teamNav = screen.getByRole('navigation', { name: 'Team management' });
    await user.click(within(teamNav).getByRole('link', { name: /All Tasks/i }));
    await screen.findByRole('heading', { name: 'All Tasks & Kanban Board' });
    await user.click(screen.getByRole('button', { name: 'Table View' }));

    const bobTaskRow = (await screen.findByText('Analyze Revenue Dataset')).closest('tr');
    await user.click(within(bobTaskRow).getByRole('button', { name: 'Reassign' }));

    const reassignDialog = await screen.findByRole('dialog');
    expect(within(reassignDialog).getByRole('heading', { name: 'Reassign Task' })).toBeInTheDocument();
  });

  it('handles 403 permission denial on assignment without crashing', async () => {
    const user = userEvent.setup();
    tasksApi.assignTask.mockRejectedValueOnce({
      status: 403,
      code: 'FORBIDDEN',
      message: 'Only workspace owners or project admins can assign tasks.',
    });

    renderRoute('/tasks');
    await screen.findByRole('heading', { name: 'Unassigned Tasks (1)' });
    await user.click(screen.getByRole('button', { name: 'Assign Unassigned Task' }));

    const dialog = await screen.findByRole('dialog');
    await waitFor(() => {
      expect(within(dialog).getByRole('option', { name: /Bob Analyst/i })).toBeInTheDocument();
    });
    await user.selectOptions(within(dialog).getByLabelText(/Select Eligible Employee/i), 'u-2');
    await user.click(within(dialog).getByRole('button', { name: 'Confirm Assignment' }));

    expect(
      (await within(dialog).findAllByText(/Only workspace owners or project admins can assign tasks/i)).length,
    ).toBeGreaterThanOrEqual(1);
  });

  it('displays linked analytics resource and posts quick comment on My Tasks, and renders activity timeline in Review Queue', async () => {
    const user = userEvent.setup();
    tasksApi.listWorkspaceTasks.mockResolvedValue({
      items: [TASK_BOB_ACTIVE],
      meta: { total: 1, limit: 20, offset: 0 },
    });
    tasksApi.addTaskComment.mockResolvedValue({ id: 'c-new', body: 'Dataset quality verified' });

    renderRoute('/tasks/my');
    expect(await screen.findByText('Open DATASET')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Comment' }));
    await user.type(screen.getByLabelText('Comment for Analyze Revenue Dataset'), 'Dataset quality verified');
    await user.click(screen.getByRole('button', { name: 'Post' }));

    await waitFor(() => {
      expect(tasksApi.addTaskComment).toHaveBeenCalledWith('task-bob-1', {
        body: 'Dataset quality verified',
      });
    });

    // Review Queue includes immutable activity & reassignment history timeline
    tasksApi.listWorkspaceTasks.mockResolvedValue({
      items: [TASK_SUBMITTED],
      meta: { total: 1, limit: 15, offset: 0 },
    });
    renderRoute('/tasks/review');
    expect(await screen.findByRole('heading', { name: /Immutable Activity Timeline/i })).toBeInTheDocument();
    expect(await screen.findByText(/Initial assignment/i)).toBeInTheDocument();
  });

  it('handles loading, empty, error states and cancels in-flight Employee Directory requests on workspace switch', async () => {
    const user = userEvent.setup();
    let abortedSignal = null;
    let resolveStaleMembers = null;

    workspacesApi.listWorkspaceMembers.mockImplementation((wsId, _params, { signal } = {}) => {
      if (wsId === 'ws-a') {
        abortedSignal = signal;
        return new Promise((resolve) => {
          resolveStaleMembers = resolve;
        });
      }
      return Promise.resolve({
        items: [
          {
            id: 'wm-b',
            user_id: 'u-b1',
            full_name: 'Beta Lead',
            email: 'betalead@example.com',
            workspace_role: 'owner',
            status: 'active',
          },
        ],
        meta: { total: 1 },
      });
    });

    renderRoute('/team/employees');
    await waitFor(() => {
      expect(abortedSignal).toBeTruthy();
    });

    const switcher = await screen.findByLabelText('Active workspace selector');
    await user.selectOptions(switcher, 'ws-b');

    await waitFor(() => {
      expect(abortedSignal.aborted).toBe(true);
    });
    expect(await screen.findByText('Beta Lead')).toBeInTheDocument();

    resolveStaleMembers({ items: WS_MEMBERS_A, meta: { total: 3 } });
    await Promise.resolve();
    expect(screen.queryByText('Alice Owner')).not.toBeInTheDocument();
    expect(screen.queryByText(/REQUEST_CANCELLED/i)).not.toBeInTheDocument();

    // Error state check
    workspacesApi.listWorkspaceMembers.mockRejectedValueOnce({
      status: 500,
      code: 'INTERNAL_ERROR',
      message: 'Backend unavailable',
    });
    await user.selectOptions(switcher, 'ws-a');
    expect((await screen.findAllByText(/Backend unavailable/i)).length).toBeGreaterThanOrEqual(1);
  });

  it('excludes suspended/inactive members and closes TaskCreateModal cleanly with Escape restoring focus', async () => {
    const user = userEvent.setup();
    renderRoute('/team/employees');
    await screen.findByText('Bob Analyst');

    const createBtn = screen.getByRole('button', { name: '+ Create Task' });
    await user.click(createBtn);

    const dialog = await screen.findByRole('dialog');
    await waitFor(() => {
      expect(within(dialog).getByRole('option', { name: /Bob Analyst/i })).toBeInTheDocument();
    });
    expect(within(dialog).queryByRole('option', { name: /Cara Suspended/i })).not.toBeInTheDocument();

    await user.keyboard('{Escape}');
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    expect(createBtn).toHaveFocus();
  });

  it('requires confirmation before unassigning an assigned task in TaskAssignModal', async () => {
    const user = userEvent.setup();
    tasksApi.assignTask.mockResolvedValue({
      ...TASK_BOB_ACTIVE,
      assignee_id: null,
      assignee: null,
      version_number: 3,
    });

    renderRoute('/tasks/all');
    await screen.findByRole('heading', { name: 'All Tasks & Kanban Board' });
    await user.click(screen.getByRole('button', { name: 'Table View' }));
    const bobTaskRow = (await screen.findByText('Analyze Revenue Dataset')).closest('tr');
    await user.click(within(bobTaskRow).getByRole('button', { name: 'Reassign' }));

    const assignDialog = await screen.findByRole('dialog');
    await waitFor(() => {
      expect(within(assignDialog).getByRole('option', { name: /Bob Analyst/i })).toBeInTheDocument();
    });
    await user.selectOptions(within(assignDialog).getByLabelText(/Select Eligible Employee/i), '');
    await user.click(within(assignDialog).getByRole('button', { name: 'Confirm Reassignment' }));

    expect(await screen.findByRole('heading', { name: 'Remove Task Assignee' })).toBeInTheDocument();
    expect(tasksApi.assignTask).not.toHaveBeenCalled();

    await user.click(screen.getByRole('button', { name: 'Confirm Unassign' }));
    await waitFor(() => {
      expect(tasksApi.assignTask).toHaveBeenCalledWith('task-bob-1', {
        assignee_id: null,
        note: undefined,
        expected_version: 2,
      });
    });
  });

  it('clears stale member selection and filters when switching workspace on EmployeesPage', async () => {
    const user = userEvent.setup();
    renderRoute('/team/employees?member=u-2');
    expect(
      await screen.findByRole('region', { name: 'Employee workload and assigned tasks detail panel' }),
    ).toBeInTheDocument();

    workspacesApi.listWorkspaceMembers.mockResolvedValueOnce({
      items: [
        {
          id: 'wm-b',
          user_id: 'u-b1',
          full_name: 'Beta Owner',
          email: 'betaowner@example.com',
          workspace_role: 'OWNER',
          status: 'active',
        },
      ],
      meta: { total: 1 },
    });
    tasksApi.getWorkspaceWorkload.mockResolvedValueOnce({
      ...WORKLOAD_A,
      workspace_id: 'ws-b',
      items: [],
      meta: { total: 0 },
    });

    const switcher = await screen.findByLabelText('Active workspace selector');
    await user.selectOptions(switcher, 'ws-b');

    expect(await screen.findByText('Beta Owner')).toBeInTheDocument();
    expect(
      screen.queryByRole('region', { name: 'Employee workload and assigned tasks detail panel' }),
    ).not.toBeInTheDocument();
    // Stale Workspace A employee detail lookup must NOT run for Workspace B after switch
    expect(tasksApi.getWorkspaceMemberWorkload).not.toHaveBeenCalledWith(
      'ws-b',
      'u-2',
      expect.anything(),
      expect.anything(),
    );
  });
});
