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
  Bar: () => <div data-testid="workload-bar-chart" />,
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
const PROJ_1 = { id: 'proj-1', workspace_id: 'ws-a', name: 'Finance Ops', status: 'active' };

const MEMBER_OWNER = {
  id: 'wm-1',
  user_id: 'u-1',
  full_name: 'Alice Manager',
  email: 'alice@example.com',
  workspace_role: 'owner',
  status: 'active',
};
const MEMBER_ANALYST = {
  id: 'pm-1',
  user_id: 'u-2',
  full_name: 'Bob Analyst',
  email: 'bob@example.com',
  workspace_role: 'member',
  role: 'editor',
  status: 'active',
};

const SUMMARY_A = {
  workspace_id: 'ws-a',
  scope: 'workspace',
  total_tasks: 5,
  assigned_tasks: 5,
  unassigned_tasks: 0,
  pending_tasks: 1,
  in_progress_tasks: 1,
  submitted_tasks: 1,
  approved_tasks: 1,
  rejected_tasks: 1,
  cancelled_tasks: 0,
  active_tasks: 4,
  overdue_tasks: 1,
  due_soon_tasks: 2,
  due_soon_window_hours: 48,
  completion_percentage: 20.0,
  as_of: '2026-12-20T12:00:00Z',
};

const SAMPLE_TASKS = [
  {
    id: 'task-1',
    workspace_id: 'ws-a',
    project_id: 'proj-1',
    title: 'Validate ledger anomalies',
    description: 'Check outlier thresholds on active version.',
    task_type: 'ANALYTICS',
    priority: 'HIGH',
    status: 'IN_PROGRESS',
    progress_percent: 40,
    version_number: 2,
    is_active: true,
    is_overdue: false,
    assignee_id: 'u-2',
    assignee: { user_id: 'u-2', full_name: 'Bob Analyst', email: 'bob@example.com', status: 'active' },
    created_by: 'u-1',
    creator: { user_id: 'u-1', full_name: 'Alice Manager', email: 'alice@example.com', status: 'active' },
    submitted_by: null,
    submitter: null,
    reviewer_id: null,
    reviewer: null,
    due_at: '2026-12-28T18:00:00Z',
    started_at: '2026-12-19T09:00:00Z',
    submitted_at: null,
    submission_note: null,
    reviewed_at: null,
    review_note: null,
    rejection_reason: null,
    cancelled_at: null,
    cancellation_reason: null,
    resource_type: 'DATASET',
    resource_id: 'ds-1',
    resource_metadata: { name: 'Ledger CSV' },
    created_at: '2026-12-18T10:00:00Z',
    updated_at: '2026-12-20T10:00:00Z',
  },
  {
    id: 'task-2',
    workspace_id: 'ws-a',
    project_id: null,
    title: 'Quarterly access review',
    description: 'Audit workspace member roles.',
    task_type: 'GENERAL',
    priority: 'URGENT',
    status: 'SUBMITTED',
    progress_percent: 100,
    version_number: 4,
    is_active: true,
    is_overdue: true,
    assignee_id: 'u-2',
    assignee: { user_id: 'u-2', full_name: 'Bob Analyst', email: 'bob@example.com', status: 'active' },
    created_by: 'u-1',
    creator: { user_id: 'u-1', full_name: 'Alice Manager', email: 'alice@example.com', status: 'active' },
    submitted_by: 'u-2',
    submitter: { user_id: 'u-2', full_name: 'Bob Analyst', email: 'bob@example.com', status: 'active' },
    reviewer_id: null,
    reviewer: null,
    due_at: '2026-12-10T18:00:00Z',
    started_at: '2026-12-08T10:00:00Z',
    submitted_at: '2026-12-19T14:00:00Z',
    submission_note: 'Reviewed all 4 workspace members.',
    reviewed_at: null,
    review_note: null,
    rejection_reason: null,
    cancelled_at: null,
    cancellation_reason: null,
    resource_type: null,
    resource_id: null,
    resource_metadata: {},
    created_at: '2026-12-05T10:00:00Z',
    updated_at: '2026-12-19T14:00:00Z',
  },
];

const WORKLOAD_RES = {
  workspace_id: 'ws-a',
  scope: 'workspace',
  due_soon_window_hours: 48,
  as_of: '2026-12-20T12:00:00Z',
  summary: SUMMARY_A,
  meta: { total: 1, limit: 25, offset: 0 },
  items: [
    {
      user_id: 'u-2',
      email: 'bob@example.com',
      full_name: 'Bob Analyst',
      user_status: 'active',
      workspace_role: 'member',
      workspace_membership_status: 'active',
      project_role: 'editor',
      project_membership_status: 'active',
      total_assigned_tasks: 5,
      pending_tasks: 1,
      in_progress_tasks: 1,
      submitted_tasks: 1,
      approved_tasks: 1,
      rejected_tasks: 1,
      cancelled_tasks: 0,
      active_tasks: 4,
      overdue_tasks: 1,
      due_soon_tasks: 2,
      completion_percentage: 20.0,
    },
  ],
};

function renderRoute(initialEntry) {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <AppRouter />
    </MemoryRouter>,
  );
}

describe('Phase 4 Team & Task Management Frontend', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    applyDefaultAuthMocks();
    window.localStorage.clear();
    window.sessionStorage.clear();

    workspacesApi.listWorkspaces.mockResolvedValue({ items: [WS_A, WS_B], meta: { total: 2 } });
    workspacesApi.getWorkspace.mockResolvedValue(WS_A);
    workspacesApi.listWorkspaceProjects.mockResolvedValue({ items: [PROJ_1], meta: { total: 1 } });
    workspacesApi.listWorkspaceMembers.mockResolvedValue({
      items: [MEMBER_OWNER, MEMBER_ANALYST],
      meta: { total: 2 },
    });
    projectsApi.getProject.mockResolvedValue(PROJ_1);
    projectsApi.listProjectMembers.mockResolvedValue({
      items: [MEMBER_ANALYST],
      meta: { total: 1 },
    });
    datasetsApi.listProjectDatasets.mockResolvedValue({
      items: [{ id: 'ds-1', name: 'Ledger CSV', status: 'active' }],
      meta: { total: 1 },
    });
    datasetsApi.listDatasetVersions.mockResolvedValue({ items: [], meta: { total: 0 } });
    dashboardsApi.listProjectDashboards.mockResolvedValue({ items: [], meta: { total: 0 } });
    exportsApi.listProjectExports.mockResolvedValue({ items: [], meta: { total: 0 } });

    tasksApi.getWorkspaceTaskSummary.mockResolvedValue(SUMMARY_A);
    tasksApi.getProjectTaskSummary.mockResolvedValue({ ...SUMMARY_A, project_id: 'proj-1', scope: 'project' });
    tasksApi.getWorkspaceWorkload.mockResolvedValue(WORKLOAD_RES);
    tasksApi.getProjectWorkload.mockResolvedValue({ ...WORKLOAD_RES, project_id: 'proj-1', scope: 'project' });
    tasksApi.listWorkspaceTasks.mockResolvedValue({ items: SAMPLE_TASKS, meta: { total: 2, limit: 25, offset: 0 } });
    tasksApi.listProjectTasks.mockResolvedValue({ items: [SAMPLE_TASKS[0]], meta: { total: 1, limit: 25, offset: 0 } });
    tasksApi.listWorkspaceOverdueTasks.mockResolvedValue({ items: [SAMPLE_TASKS[1]], meta: { total: 1 } });
    tasksApi.listProjectOverdueTasks.mockResolvedValue({ items: [], meta: { total: 0 } });
    tasksApi.listWorkspaceMemberTasks.mockResolvedValue({ items: [SAMPLE_TASKS[0]], meta: { total: 1 } });
    tasksApi.listTaskComments.mockResolvedValue({
      items: [
        {
          id: 'c-1',
          workspace_id: 'ws-a',
          task_id: 'task-1',
          author_id: 'u-2',
          author: { user_id: 'u-2', full_name: 'Bob Analyst', email: 'bob@example.com', status: 'active' },
          body: 'Checked Q4 ledger partitions.',
          progress_percent: 40,
          edited_at: null,
          created_at: '2026-12-20T09:00:00Z',
          updated_at: '2026-12-20T09:00:00Z',
        },
      ],
      meta: { total: 1, limit: 20, offset: 0 },
    });
    tasksApi.listTaskActivity.mockResolvedValue({
      items: [
        {
          id: 'ev-1',
          workspace_id: 'ws-a',
          project_id: 'proj-1',
          task_id: 'task-1',
          sequence_number: 1,
          actor_id: 'u-1',
          actor: { user_id: 'u-1', full_name: 'Alice Manager', email: 'alice@example.com', status: 'active' },
          event_type: 'TASK_CREATED',
          from_status: null,
          to_status: 'PENDING',
          details: { task_type: 'ANALYTICS', priority: 'HIGH' },
          created_at: '2026-12-18T10:00:00Z',
        },
      ],
      meta: { total: 1, limit: 25, offset: 0 },
    });
  });

  it('renders Team & Task navigation links and backend-aggregated Team Overview metrics', async () => {
    renderRoute('/tasks');

    expect(await screen.findByRole('heading', { name: 'Team & Task Overview' })).toBeInTheDocument();
    const teamNav = screen.getByRole('navigation', { name: 'Team management' });
    const myWorkNav = screen.getByRole('navigation', { name: 'My work' });
    expect(within(teamNav).getByRole('link', { name: /Team Overview/i })).toBeInTheDocument();
    expect(within(teamNav).getByRole('link', { name: /Employees/i })).toBeInTheDocument();
    expect(within(teamNav).getByRole('link', { name: /All Tasks/i })).toBeInTheDocument();
    expect(within(teamNav).getByRole('link', { name: /Workload/i })).toBeInTheDocument();
    expect(within(teamNav).getByRole('link', { name: /Review Queue/i })).toBeInTheDocument();
    expect(within(myWorkNav).getByRole('link', { name: /My Tasks/i })).toBeInTheDocument();

    expect(await screen.findByText('20.0% complete')).toBeInTheDocument();
    expect(screen.getByText('Total Employees')).toBeInTheDocument();
    expect(screen.getByText('Active Employees')).toBeInTheDocument();
    expect(screen.getByText('Unassigned Tasks')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Employee Workload Overview' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Project-Wise Summary' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Awaiting Review' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Overdue Tasks' })).toBeInTheDocument();
    expect(tasksApi.getWorkspaceTaskSummary).toHaveBeenCalled();
    expect(tasksApi.getWorkspaceWorkload).toHaveBeenCalled();
  });

  it('validates and creates an ANALYTICS project task with real dataset linkage via TaskCreateModal', async () => {
    const user = userEvent.setup();
    tasksApi.createProjectTask.mockResolvedValue({ ...SAMPLE_TASKS[0], id: 'task-new' });

    renderRoute('/tasks/all');

    await screen.findByRole('heading', { name: 'All Tasks & Kanban Board' });
    await user.click(screen.getByRole('button', { name: '+ Create Task' }));

    const dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: 'Create Task' }));
    expect(
      await within(dialog).findByText(/at least 2 non-whitespace characters/i),
    ).toBeInTheDocument();

    await user.type(within(dialog).getByLabelText('Title'), 'Audit Q4 Dataset Outliers');
    await user.selectOptions(within(dialog).getByLabelText(/Project \(Optional/i), 'proj-1');
    await user.selectOptions(within(dialog).getByLabelText('Task Type'), 'ANALYTICS');
    await user.selectOptions(within(dialog).getByLabelText('Priority'), 'URGENT');

    await waitFor(() => {
      expect(datasetsApi.listProjectDatasets).toHaveBeenCalledWith('proj-1', expect.any(Object), expect.any(Object));
      expect(within(dialog).getByRole('option', { name: /Ledger CSV/i })).toBeInTheDocument();
    });

    await user.selectOptions(within(dialog).getByLabelText(/Assign Employee/i), 'u-2');
    await user.selectOptions(within(dialog).getByLabelText('Target Resource'), 'ds-1');
    await user.click(within(dialog).getByRole('button', { name: 'Create Task' }));

    await waitFor(() => {
      expect(tasksApi.createProjectTask).toHaveBeenCalledWith(
        'proj-1',
        expect.objectContaining({
          title: 'Audit Q4 Dataset Outliers',
          task_type: 'ANALYTICS',
          priority: 'URGENT',
          assignee_id: 'u-2',
          resource_type: 'DATASET',
          resource_id: 'ds-1',
        }),
      );
    });
  });

  it('switches between Kanban board and Table view with filters and pagination', async () => {
    const user = userEvent.setup();
    renderRoute('/tasks/all');

    expect(await screen.findByLabelText('Task status Kanban board')).toBeInTheDocument();
    expect(screen.getByText('Validate ledger anomalies')).toBeInTheDocument();

    await user.selectOptions(screen.getByLabelText('Status'), 'IN_PROGRESS');
    await waitFor(() => {
      expect(tasksApi.listWorkspaceTasks).toHaveBeenLastCalledWith(
        'ws-a',
        expect.objectContaining({ status: 'IN_PROGRESS', limit: 25, offset: 0 }),
        expect.any(Object),
      );
    });

    await user.click(screen.getByRole('button', { name: 'Table View' }));
    expect(await screen.findByRole('table')).toBeInTheDocument();
  });

  it('updates progress, handles comments and activity timeline, and recovers from 409 conflict on TaskDetailPage', async () => {
    const user = userEvent.setup();
    let currentTask = { ...SAMPLE_TASKS[0], version_number: 2 };
    tasksApi.getTask.mockImplementation(async () => currentTask);
    tasksApi.updateTaskProgress.mockResolvedValueOnce({
      ...currentTask,
      progress_percent: 75,
      version_number: 3,
    });
    tasksApi.addTaskComment.mockResolvedValue({ id: 'c-2', body: 'Verified partition count' });
    tasksApi.updateTaskComment.mockRejectedValue({
      status: 403,
      code: 'FORBIDDEN',
      message: 'You may only edit your own comments.',
    });

    renderRoute('/tasks/task-1');

    expect(await screen.findByRole('heading', { name: 'Validate ledger anomalies' })).toBeInTheDocument();
    expect(screen.getByText('Open DATASET')).toBeInTheDocument();

    const pctInput = screen.getByLabelText('Progress %');
    await user.clear(pctInput);
    await user.type(pctInput, '75');
    await user.type(screen.getByLabelText(/Progress Note/i), 'Outliers inspected');
    await user.click(screen.getByRole('button', { name: 'Update Progress' }));

    await waitFor(() => {
      expect(tasksApi.updateTaskProgress).toHaveBeenCalledWith('task-1', {
        progress_percent: 75,
        note: 'Outliers inspected',
        expected_version: 2,
      });
    });

    // Test own/foreign comment edit 403 handling
    await user.click(screen.getByRole('button', { name: 'Edit' }));
    await user.click(screen.getByRole('button', { name: 'Save Edit' }));
    expect(
      (await screen.findAllByText(/You may only edit your own comments/i)).length,
    ).toBeGreaterThanOrEqual(1);

    // Test optimistic concurrency 409 recovery
    currentTask = { ...currentTask, version_number: 9 };
    tasksApi.submitTask.mockRejectedValueOnce({
      status: 409,
      code: 'OPTIMISTIC_LOCK_CONFLICT',
      message: 'Concurrent update detected',
    });
    await user.click(screen.getByRole('button', { name: /Submit Work/i }));
    expect(await screen.findByText(/Optimistic Lock Conflict \(v9\)/i)).toBeInTheDocument();
  });

  it('supports My Tasks inline workflow actions and filters', async () => {
    const user = userEvent.setup();
    tasksApi.updateTaskProgress.mockResolvedValue({ ...SAMPLE_TASKS[0], progress_percent: 80, version_number: 3 });

    renderRoute('/tasks/my');

    expect(await screen.findByRole('heading', { name: 'My Tasks' })).toBeInTheDocument();
    expect(screen.getByText(/Deferred Authentication Notice/i)).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Overdue' }));
    await waitFor(() => {
      expect(tasksApi.listWorkspaceTasks).toHaveBeenLastCalledWith(
        'ws-a',
        expect.objectContaining({ overdue_only: true }),
        expect.any(Object),
      );
    });

    await user.click(screen.getByRole('button', { name: 'Save %' }));
    await waitFor(() => {
      expect(tasksApi.updateTaskProgress).toHaveBeenCalledWith('task-1', {
        progress_percent: 40,
        expected_version: 2,
      });
    });
  });

  it('renders EmployeeWorkloadPage chart and table cleanly', async () => {
    renderRoute('/tasks/workload');

    expect(await screen.findByRole('heading', { name: 'Employee Workload & Capacity' })).toBeInTheDocument();
    expect(screen.getByTestId('workload-bar-chart')).toBeInTheDocument();
    expect(screen.getByText('Bob Analyst')).toBeInTheDocument();
  });

  it('enforces mandatory rejection reason and approves/rejects submissions in TaskReviewPage', async () => {
    const user = userEvent.setup();
    tasksApi.listWorkspaceTasks.mockResolvedValue({
      items: [SAMPLE_TASKS[1]],
      meta: { total: 1, limit: 15, offset: 0 },
    });
    tasksApi.rejectTask.mockResolvedValue({ ...SAMPLE_TASKS[1], status: 'REJECTED', version_number: 5 });

    renderRoute('/tasks/review');

    expect(await screen.findByRole('heading', { name: 'Task Review & Approval Queue' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Reject with Reason' }));
    expect(
      await screen.findByText(/Rejection reason must be at least 3 characters/i),
    ).toBeInTheDocument();

    await user.type(screen.getByLabelText(/Rejection Reason/i), 'Include region filters');
    await user.click(screen.getByRole('button', { name: 'Reject with Reason' }));

    await waitFor(() => {
      expect(tasksApi.rejectTask).toHaveBeenCalledWith('task-2', {
        rejection_reason: 'Include region filters',
        review_note: undefined,
        expected_version: 4,
      });
    });
  });

  it('cancels in-flight requests and prevents stale workspace data leaks on workspace switch', async () => {
    const user = userEvent.setup();
    let abortedSignal = null;
    let resolveStaleWsA = null;
    tasksApi.listWorkspaceTasks.mockImplementation((wsId, _params, { signal } = {}) => {
      if (wsId === 'ws-a') {
        abortedSignal = signal;
        return new Promise((resolve) => {
          resolveStaleWsA = resolve;
        });
      }
      return Promise.resolve({
        items: [
          {
            ...SAMPLE_TASKS[0],
            id: 'task-b',
            workspace_id: 'ws-b',
            title: 'Beta Only Deliverable',
            project_id: null,
          },
        ],
        meta: { total: 1, limit: 25, offset: 0 },
      });
    });

    renderRoute('/tasks/all');

    await waitFor(() => {
      expect(abortedSignal).toBeTruthy();
    });

    const switcher = await screen.findByLabelText(/Active Workspace/i);
    await user.selectOptions(switcher, 'ws-b');

    await waitFor(() => {
      expect(abortedSignal.aborted).toBe(true);
    });
    expect(await screen.findByText('Beta Only Deliverable')).toBeInTheDocument();

    // Even if the superseded ws-a promise resolves late, it must not overwrite ws-b state
    resolveStaleWsA({ items: SAMPLE_TASKS, meta: { total: 2, limit: 25, offset: 0 } });
    await Promise.resolve();

    expect(screen.getByText('Beta Only Deliverable')).toBeInTheDocument();
    expect(screen.queryByText('Validate ledger anomalies')).not.toBeInTheDocument();
    expect(screen.queryByText(/REQUEST_CANCELLED/i)).not.toBeInTheDocument();
  });

  it('requires confirmation before clearing deadline on TaskDetailPage', async () => {
    const user = userEvent.setup();
    tasksApi.getTask.mockResolvedValueOnce(SAMPLE_TASKS[0]);
    tasksApi.updateTaskDeadline.mockResolvedValueOnce({
      ...SAMPLE_TASKS[0],
      due_at: null,
      version_number: 3,
    });

    renderRoute('/tasks/task-1');
    expect(await screen.findByRole('heading', { name: 'Validate ledger anomalies' })).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Clear' }));
    expect(await screen.findByRole('heading', { name: 'Clear Task Deadline' })).toBeInTheDocument();
    expect(tasksApi.updateTaskDeadline).not.toHaveBeenCalled();

    await user.click(screen.getByRole('button', { name: 'Clear Deadline' }));
    await waitFor(() => {
      expect(tasksApi.updateTaskDeadline).toHaveBeenCalledWith('task-1', {
        due_at: null,
        expected_version: 2,
      });
    });
  });

  it('renders sticky Workload table semantics and Inspect Tasks action link cleanly', async () => {
    renderRoute('/tasks/workload');
    await screen.findByRole('heading', { name: 'Employee Workload & Capacity' });
    const inspectLink = screen.getByRole('link', { name: 'Inspect tasks for Bob Analyst' });
    expect(inspectLink).toHaveAttribute('href', '/tasks/all?assignee_id=u-2');
    expect(inspectLink.closest('td')).toHaveClass('table-sticky-right');
  });

  it('provides recovery navigation links on direct 404 task lookup', async () => {
    tasksApi.getTask.mockRejectedValueOnce({
      status: 404,
      code: 'NOT_FOUND',
      message: 'Task not found in current workspace.',
    });
    renderRoute('/tasks/missing-id');
    expect(await screen.findByRole('heading', { name: 'Task Unavailable' })).toBeInTheDocument();
    expect(screen.getByText(/Resource Not Found/i)).toBeInTheDocument();
    expect(screen.getAllByRole('link', { name: 'Team Overview' }).length).toBeGreaterThanOrEqual(1);
    expect(screen.getByRole('link', { name: /All Tasks & Board/i })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'My Tasks' })).toBeInTheDocument();
  });
});
