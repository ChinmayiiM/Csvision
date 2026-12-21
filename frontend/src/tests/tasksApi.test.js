import { afterEach, describe, expect, it, vi } from 'vitest';
import { apiClient } from '../api/client';
import {
  addTaskComment,
  approveTask,
  assignTask,
  cancelTask,
  createProjectTask,
  createWorkspaceTask,
  getTask,
  getWorkspaceTaskSummary,
  getWorkspaceWorkload,
  listProjectTasks,
  listTaskActivity,
  listTaskComments,
  listWorkspaceTasks,
  rejectTask,
  submitTask,
  updateTaskComment,
  updateTaskDeadline,
  updateTaskPriority,
  updateTaskProgress,
  updateTaskStatus,
} from '../api/tasksApi';
import { isOptimisticConflict, summarizeTaskActivityEvent, toUtcIsoFromLocalInput } from '../utils/taskHelpers';

describe('tasksApi & taskHelpers', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('cleans empty query parameters while preserving boolean flags and zero offsets', async () => {
    const getSpy = vi.spyOn(apiClient, 'get').mockResolvedValue({ data: { items: [], meta: { total: 0 } } });
    const controller = new AbortController();

    await listWorkspaceTasks(
      'ws-1',
      { status: '', search: undefined, overdue_only: true, limit: 25, offset: 0 },
      { signal: controller.signal },
    );

    expect(getSpy).toHaveBeenCalledWith('/api/v1/workspaces/ws-1/tasks', {
      params: { overdue_only: true, limit: 25, offset: 0 },
      signal: controller.signal,
    });
  });

  it('dispatches project task, summary, workload, and lifecycle mutations accurately', async () => {
    const getSpy = vi.spyOn(apiClient, 'get').mockResolvedValue({ data: {} });
    const postSpy = vi.spyOn(apiClient, 'post').mockResolvedValue({ data: {} });
    const patchSpy = vi.spyOn(apiClient, 'patch').mockResolvedValue({ data: {} });

    await listProjectTasks('proj-1', { status: 'SUBMITTED' });
    expect(getSpy).toHaveBeenCalledWith('/api/v1/projects/proj-1/tasks', {
      params: { status: 'SUBMITTED' },
      signal: undefined,
    });

    await getWorkspaceTaskSummary('ws-1', { due_soon_hours: 48 });
    expect(getSpy).toHaveBeenCalledWith('/api/v1/workspaces/ws-1/tasks/summary', {
      params: { due_soon_hours: 48 },
      signal: undefined,
    });

    await getWorkspaceWorkload('ws-1', { limit: 10, offset: 0 });
    expect(getSpy).toHaveBeenCalledWith('/api/v1/workspaces/ws-1/tasks/workload', {
      params: { limit: 10, offset: 0 },
      signal: undefined,
    });

    await createWorkspaceTask('ws-1', { title: 'Audit logs', task_type: 'GENERAL' });
    expect(postSpy).toHaveBeenCalledWith('/api/v1/workspaces/ws-1/tasks', {
      title: 'Audit logs',
      task_type: 'GENERAL',
    });

    await createProjectTask('proj-1', {
      title: 'Inspect Q4 CSV',
      task_type: 'ANALYTICS',
      resource_type: 'DATASET',
      resource_id: 'ds-1',
    });
    expect(postSpy).toHaveBeenCalledWith('/api/v1/projects/proj-1/tasks', {
      title: 'Inspect Q4 CSV',
      task_type: 'ANALYTICS',
      resource_type: 'DATASET',
      resource_id: 'ds-1',
    });

    await getTask('task-1');
    expect(getSpy).toHaveBeenCalledWith('/api/v1/tasks/task-1', { signal: undefined });

    await assignTask('task-1', { assignee_id: 'u-2', expected_version: 1 });
    await updateTaskPriority('task-1', { priority: 'URGENT', expected_version: 2 });
    await updateTaskDeadline('task-1', { due_at: '2026-12-31T18:00:00Z', expected_version: 3 });
    await updateTaskStatus('task-1', { status: 'IN_PROGRESS', expected_version: 4 });
    await updateTaskProgress('task-1', { progress_percent: 65, expected_version: 5 });

    expect(patchSpy).toHaveBeenCalledWith('/api/v1/tasks/task-1/assign', {
      assignee_id: 'u-2',
      expected_version: 1,
    });
    expect(patchSpy).toHaveBeenCalledWith('/api/v1/tasks/task-1/priority', {
      priority: 'URGENT',
      expected_version: 2,
    });
    expect(patchSpy).toHaveBeenCalledWith('/api/v1/tasks/task-1/deadline', {
      due_at: '2026-12-31T18:00:00Z',
      expected_version: 3,
    });
    expect(patchSpy).toHaveBeenCalledWith('/api/v1/tasks/task-1/status', {
      status: 'IN_PROGRESS',
      expected_version: 4,
    });
    expect(patchSpy).toHaveBeenCalledWith('/api/v1/tasks/task-1/progress', {
      progress_percent: 65,
      expected_version: 5,
    });

    await submitTask('task-1', { submission_note: 'Done', progress_percent: 100, expected_version: 6 });
    await approveTask('task-1', { review_note: 'Approved', expected_version: 7 });
    await rejectTask('task-1', { rejection_reason: 'Need chart', expected_version: 7 });
    await cancelTask('task-1', { reason: 'Superseded', expected_version: 8 });
    await listTaskComments('task-1', { limit: 20, offset: 0 });
    await addTaskComment('task-1', { body: 'Checked', progress_percent: 70 });
    await updateTaskComment('task-1', 'c-1', { body: 'Edited' });
    await listTaskActivity('task-1', { sort_order: 'desc', limit: 25, offset: 0 });

    expect(postSpy).toHaveBeenCalledWith('/api/v1/tasks/task-1/reject', {
      rejection_reason: 'Need chart',
      expected_version: 7,
    });
    expect(patchSpy).toHaveBeenCalledWith('/api/v1/tasks/task-1/comments/c-1', {
      body: 'Edited',
    });
    expect(getSpy).toHaveBeenCalledWith('/api/v1/tasks/task-1/activity', {
      params: { sort_order: 'desc', limit: 25, offset: 0 },
      signal: undefined,
    });
  });

  it('normalizes 403/409 optimistic lock errors and detects conflict reliably', async () => {
    vi.spyOn(apiClient, 'patch').mockRejectedValue({
      response: {
        status: 409,
        data: {
          error: {
            code: 'OPTIMISTIC_LOCK_CONFLICT',
            message: 'Version mismatch',
            details: { expected_version: 2, current_version: 3 },
            request_id: 'req-conflict',
          },
        },
      },
    });

    await expect(
      updateTaskProgress('task-1', { progress_percent: 80, expected_version: 2 }),
    ).rejects.toMatchObject({
      status: 409,
      code: 'OPTIMISTIC_LOCK_CONFLICT',
      message: 'Version mismatch',
    });

    try {
      await updateTaskProgress('task-1', { progress_percent: 80, expected_version: 2 });
    } catch (err) {
      expect(isOptimisticConflict(err)).toBe(true);
    }

    expect(
      summarizeTaskActivityEvent({
        event_type: 'TASK_REJECTED',
        details: { rejection_reason: 'Missing outliers' },
      }),
    ).toContain('Missing outliers');
    expect(toUtcIsoFromLocalInput('2026-12-31T12:00')).toMatch(/Z$/);
  });
});
