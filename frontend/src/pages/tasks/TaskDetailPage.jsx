import { useCallback, useEffect, useMemo, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { isCanceledError } from '../../api/client';
import { getProject, listProjectMembers } from '../../api/projectsApi';
import {
  approveTask,
  assignTask,
  cancelTask,
  getTask,
  rejectTask,
  submitTask,
  updateTask,
  updateTaskDeadline,
  updateTaskPriority,
  updateTaskProgress,
  updateTaskStatus,
} from '../../api/tasksApi';
import { getWorkspace, listWorkspaceMembers } from '../../api/workspacesApi';
import { Breadcrumbs } from '../../components/Breadcrumbs';
import { ConfirmDialog } from '../../components/ConfirmDialog';
import { ErrorAlert } from '../../components/ErrorAlert';
import { LoadingSpinner } from '../../components/LoadingSpinner';
import { PageHeader } from '../../components/PageHeader';
import { StatusBadge } from '../../components/StatusBadge';
import { TaskActivityTimeline } from '../../components/tasks/TaskActivityTimeline';
import { TaskCommentsSection } from '../../components/tasks/TaskCommentsSection';
import { useToast } from '../../context/ToastContext';
import { useWorkspaceContext } from '../../context/WorkspaceContext';
import { useLatestRequest } from '../../hooks/useLatestRequest';
import { formatDateTime } from '../../utils/formatters';
import {
  formatTaskStatusLabel,
  getEligibleActiveMembers,
  getResourceLinkTarget,
  isOptimisticConflict,
  isTaskDueSoon,
  TASK_PRIORITIES,
  TASK_TYPES,
  toLocalInputFromIso,
  toUtcIsoFromLocalInput,
} from '../../utils/taskHelpers';

export function TaskDetailPage() {
  const { taskId } = useParams();
  const { isAdmin, isViewer, selectWorkspace } = useWorkspaceContext();
  const { notifySuccess, notifyWarning, notifyError } = useToast();

  const [task, setTask] = useState(null);
  const [workspaceName, setWorkspaceName] = useState('');
  const [projectName, setProjectName] = useState('');
  const [members, setMembers] = useState([]);

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [mutationError, setMutationError] = useState(null);
  const [conflictBanner, setConflictBanner] = useState(false);
  const [busy, setBusy] = useState(false);
  const [activityRefresh, setActivityRefresh] = useState(0);

  // Employee progress & submit forms
  const [progressValue, setProgressValue] = useState('0');
  const [progressNote, setProgressNote] = useState('');
  const [submissionNote, setSubmissionNote] = useState('');

  // Manager review form
  const [reviewNote, setReviewNote] = useState('');
  const [rejectionReason, setRejectionReason] = useState('');

  // Admin metadata / assignment / priority / deadline forms
  const [editTitle, setEditTitle] = useState('');
  const [editDescription, setEditDescription] = useState('');
  const [editType, setEditType] = useState('GENERAL');
  const [assigneeId, setAssigneeId] = useState('');
  const [assignNote, setAssignNote] = useState('');
  const [priorityValue, setPriorityValue] = useState('MEDIUM');
  const [deadlineLocal, setDeadlineLocal] = useState('');

  const [cancelOpen, setCancelOpen] = useState(false);
  const [cancelReason, setCancelReason] = useState('');
  const [unassignConfirmOpen, setUnassignConfirmOpen] = useState(false);
  const [clearDeadlineConfirmOpen, setClearDeadlineConfirmOpen] = useState(false);

  const { begin } = useLatestRequest();

  const syncFormState = (t) => {
    setProgressValue(String(t.progress_percent ?? 0));
    setProgressNote('');
    setSubmissionNote('');
    setReviewNote('');
    setRejectionReason('');
    setEditTitle(t.title || '');
    setEditDescription(t.description || '');
    setEditType(t.task_type || 'GENERAL');
    setAssigneeId(t.assignee_id || '');
    setAssignNote('');
    setPriorityValue(t.priority || 'MEDIUM');
    setDeadlineLocal(toLocalInputFromIso(t.due_at));
  };

  const loadTask = useCallback(
    async ({ signal: externalSignal } = {}) => {
      if (!taskId) {
        return;
      }
      const { signal, isCurrent, cleanup } = begin(externalSignal);
      setLoading(true);
      setError(null);

      try {
        const fetchedTask = await getTask(taskId, { signal });
        if (!isCurrent()) {
          return;
        }
        setTask(fetchedTask);
        syncFormState(fetchedTask);
        selectWorkspace(fetchedTask.workspace_id);

        const [wsRes, projRes, memRes] = await Promise.allSettled([
          getWorkspace(fetchedTask.workspace_id, { signal }),
          fetchedTask.project_id
            ? getProject(fetchedTask.project_id, { signal })
            : Promise.resolve(null),
          fetchedTask.project_id
            ? listProjectMembers(fetchedTask.project_id, { limit: 100, offset: 0 }, { signal })
            : listWorkspaceMembers(fetchedTask.workspace_id, { limit: 100, offset: 0 }, { signal }),
        ]);

        if (!isCurrent()) {
          return;
        }
        if (wsRes.status === 'fulfilled' && wsRes.value) {
          setWorkspaceName(wsRes.value.name);
        }
        if (projRes.status === 'fulfilled' && projRes.value) {
          setProjectName(projRes.value.name);
        } else {
          setProjectName('');
        }
        if (memRes.status === 'fulfilled' && memRes.value) {
          setMembers(memRes.value.items || []);
        }
      } catch (err) {
        if (isCurrent() && !isCanceledError(err)) {
          setError(err);
        }
      } finally {
        cleanup();
        if (isCurrent()) {
          setLoading(false);
        }
      }
    },
    [begin, selectWorkspace, taskId],
  );

  useEffect(() => {
    const controller = new AbortController();
    loadTask({ signal: controller.signal });
    return () => controller.abort();
  }, [loadTask]);

  const executeTaskMutation = async (fn, successTitle, successMsg) => {
    if (!task || busy) {
      return;
    }
    setBusy(true);
    setMutationError(null);
    setConflictBanner(false);
    try {
      const updated = await fn(task);
      setTask(updated);
      syncFormState(updated);
      setActivityRefresh((n) => n + 1);
      notifySuccess(successTitle, successMsg);
    } catch (err) {
      if (isOptimisticConflict(err)) {
        setConflictBanner(true);
        notifyWarning(
          'Version Conflict Detected',
          'Another user updated this task. Reloaded latest task state.',
        );
        await loadTask();
      } else {
        setMutationError(err);
        notifyError('Update Failed', err.message);
      }
    } finally {
      setBusy(false);
    }
  };

  const eligibleMembers = useMemo(() => getEligibleActiveMembers(members), [members]);

  if (loading && !task) {
    return (
      <div className="surface-card p-4 text-center">
        <LoadingSpinner label="Loading task workspace details..." />
      </div>
    );
  }

  if (error && !task) {
    return (
      <div>
        <Breadcrumbs items={[{ label: isViewer ? 'Tasks To Do' : 'My Tasks', to: '/tasks/my' }, { label: 'Task Detail' }]} />
        <PageHeader
          title="Task Unavailable"
          subtitle="Unable to load the requested task in your current workspace or permission scope."
          actions={
            <>
              {isAdmin && (
                <Link to="/tasks" className="btn btn-outline-secondary btn-sm">
                  Tasks &amp; Alerts
                </Link>
              )}
              <Link to="/tasks/my" className="btn btn-teal btn-sm">
                {isViewer ? 'Tasks To Do' : 'My Tasks'}
              </Link>
            </>
          }
        />
        <ErrorAlert error={error} onRetry={() => loadTask()} />
      </div>
    );
  }

  if (!task) {
    return null;
  }

  const resourceTarget = getResourceLinkTarget(task);
  const dueSoon = isTaskDueSoon(task);

  return (
    <div>
      <Breadcrumbs
        items={[
          {
            label: isAdmin ? 'Tasks & Alerts' : isViewer ? 'Tasks To Do' : 'My Tasks',
            to: isAdmin ? '/tasks' : '/tasks/my',
          },
          { label: task.title },
        ]}
      />

      <PageHeader
        title={task.title}
        subtitle={`${
          task.project_id ? `Project: ${projectName || task.project_id}` : `Workspace: ${workspaceName || task.workspace_id}`
        } · Version ${task.version_number}`}
        badges={
          <>
            <StatusBadge status={task.status} label={formatTaskStatusLabel(task.status)} />
            <StatusBadge status={task.priority} label={task.priority} />
            <StatusBadge status={task.task_type} label={task.task_type} />
            {!task.assignee && (
              <StatusBadge status={task.is_active ? 'warning' : 'neutral'} label="Unassigned" />
            )}
            {task.is_overdue && <StatusBadge status="error" label="Overdue" />}
            {!task.is_overdue && dueSoon && <StatusBadge status="warning" label="Due Soon" />}
          </>
        }
        actions={
          <>
            <Link to="/tasks/my" className="btn btn-outline-secondary btn-sm">
              {isViewer ? 'Tasks To Do' : 'My Tasks'}
            </Link>
            {isAdmin && (
              <Link
                to={task.project_id ? `/projects/${task.project_id}/tasks` : '/tasks'}
                className="btn btn-outline-secondary btn-sm"
              >
                Tasks &amp; Alerts Hub
              </Link>
            )}
          </>
        }
      />

      {conflictBanner && (
        <div className="alert alert-warning d-flex justify-content-between align-items-center" role="alert">
          <div>
            <strong>Optimistic Lock Conflict (v{task.version_number}):</strong> This task was modified
            concurrently. Latest data has been reloaded — review state before retrying.
          </div>
          <button
            type="button"
            className="btn-close"
            aria-label="Dismiss conflict notice"
            onClick={() => setConflictBanner(false)}
          />
        </div>
      )}

      <ErrorAlert error={mutationError} />

      {task.status === 'REJECTED' && task.rejection_reason && (
        <div className="alert alert-danger" role="alert">
          <strong>Submission Rejected:</strong> {task.rejection_reason}
          {task.review_note && <div className="small mt-1">Reviewer note: {task.review_note}</div>}
        </div>
      )}

      {task.status === 'CANCELLED' && (
        <div className="alert alert-secondary" role="status">
          <strong>Task Cancelled</strong> on {formatDateTime(task.cancelled_at)}.
          {task.cancellation_reason && ` Reason: ${task.cancellation_reason}`}
        </div>
      )}

      <div className="row g-3 mb-4">
        <div className="col-12 col-lg-8 d-flex flex-column gap-3">
          <section className="surface-card p-3" aria-label="Task Overview and Progress">
            <h2 className="h6 fw-bold mb-2">Description &amp; Progress</h2>
            <p className="text-secondary small mb-3">
              {task.description || 'No description provided for this task.'}
            </p>

            <div className="mb-3">
              <div className="d-flex justify-content-between small mb-1">
                <span className="fw-semibold">Completion Progress</span>
                <span className="fw-bold">{task.progress_percent}%</span>
              </div>
              <div className="progress" style={{ height: '10px' }}>
                <div
                  className="progress-bar bg-success"
                  role="progressbar"
                  aria-label={`Completion progress for ${task.title}`}
                  aria-valuenow={task.progress_percent}
                  aria-valuemin={0}
                  aria-valuemax={100}
                  style={{ width: `${task.progress_percent}%` }}
                />
              </div>
            </div>

            {task.submission_note && (
              <div className="border rounded p-2 bg-light small mb-2">
                <strong>Latest Submission Note:</strong> {task.submission_note}
              </div>
            )}
            {task.review_note && task.status === 'APPROVED' && (
              <div className="border rounded p-2 bg-success-subtle small mb-2">
                <strong>Approval Note:</strong> {task.review_note}
              </div>
            )}
          </section>

          {task.is_active && (
            <section className="surface-card p-3" aria-label="Execution Actions">
              <h2 className="h6 fw-bold mb-3">Employee Execution &amp; Submission</h2>

              {task.status === 'PENDING' && (
                <div className="d-flex align-items-center justify-content-between gap-2">
                  <span className="small text-secondary">
                    Move task into progress to begin tracking completion percentage.
                  </span>
                  <button
                    type="button"
                    className="btn btn-primary btn-sm"
                    disabled={busy}
                    onClick={() =>
                      executeTaskMutation(
                        (t) =>
                          updateTaskStatus(t.id, {
                            status: 'IN_PROGRESS',
                            expected_version: t.version_number,
                          }),
                        'Task Started',
                        'Task moved to IN_PROGRESS.',
                      )
                    }
                  >
                    Start Task
                  </button>
                </div>
              )}

              {task.status === 'REJECTED' && (
                <div className="d-flex align-items-center justify-content-between gap-2">
                  <span className="small text-secondary">
                    Resume work to address the rejection feedback and re-submit.
                  </span>
                  <button
                    type="button"
                    className="btn btn-primary btn-sm"
                    disabled={busy}
                    onClick={() =>
                      executeTaskMutation(
                        (t) =>
                          updateTaskStatus(t.id, {
                            status: 'IN_PROGRESS',
                            expected_version: t.version_number,
                          }),
                        'Rework Started',
                        'Task moved back to IN_PROGRESS.',
                      )
                    }
                  >
                    Resume Rework
                  </button>
                </div>
              )}

              {task.status === 'IN_PROGRESS' && (
                <div className="d-flex flex-column gap-3">
                  <form
                    className="row g-2 align-items-end"
                    onSubmit={(e) => {
                      e.preventDefault();
                      const pct = Number(progressValue);
                      if (Number.isNaN(pct) || pct < 0 || pct > 100) {
                        setMutationError({ message: 'Progress must be between 0 and 100.' });
                        return;
                      }
                      executeTaskMutation(
                        (t) =>
                          updateTaskProgress(t.id, {
                            progress_percent: Math.round(pct),
                            note: progressNote.trim() || undefined,
                            expected_version: t.version_number,
                          }),
                        'Progress Updated',
                        `Recorded ${Math.round(pct)}% progress.`,
                      );
                    }}
                  >
                    <div className="col-12 col-sm-3">
                      <label htmlFor="detail-progress-pct" className="form-label small fw-semibold mb-1">
                        Progress %
                      </label>
                      <input
                        id="detail-progress-pct"
                        type="number"
                        min={0}
                        max={100}
                        aria-invalid={Boolean(
                          mutationError &&
                            (Number.isNaN(Number(progressValue)) ||
                              Number(progressValue) < 0 ||
                              Number(progressValue) > 100),
                        )}
                        className="form-control form-control-sm"
                        value={progressValue}
                        onChange={(e) => setProgressValue(e.target.value)}
                      />
                    </div>
                    <div className="col-12 col-sm-6">
                      <label htmlFor="detail-progress-note" className="form-label small fw-semibold mb-1">
                        Progress Note (optional)
                      </label>
                      <input
                        id="detail-progress-note"
                        type="text"
                        maxLength={1000}
                        className="form-control form-control-sm"
                        placeholder="What milestone was completed?"
                        value={progressNote}
                        onChange={(e) => setProgressNote(e.target.value)}
                      />
                    </div>
                    <div className="col-12 col-sm-3">
                      <button type="submit" className="btn btn-outline-primary btn-sm w-100" disabled={busy}>
                        Update Progress
                      </button>
                    </div>
                  </form>

                  <form
                    className="border-top pt-3 d-flex flex-column gap-2"
                    onSubmit={(e) => {
                      e.preventDefault();
                      executeTaskMutation(
                        (t) =>
                          submitTask(t.id, {
                            submission_note: submissionNote.trim() || undefined,
                            progress_percent: 100,
                            expected_version: t.version_number,
                          }),
                        'Task Submitted',
                        'Work submitted for manager review.',
                      );
                    }}
                  >
                    <label htmlFor="detail-submit-note" className="form-label small fw-semibold mb-0">
                      Submit Completed Work for Review
                    </label>
                    <textarea
                      id="detail-submit-note"
                      rows={2}
                      maxLength={2000}
                      className="form-control form-control-sm"
                      placeholder="Summarize completed deliverables, checks, or artifacts..."
                      value={submissionNote}
                      onChange={(e) => setSubmissionNote(e.target.value)}
                    />
                    <div className="d-flex justify-content-end">
                      <button type="submit" className="btn btn-teal btn-sm" disabled={busy}>
                        Submit Work (100%)
                      </button>
                    </div>
                  </form>
                </div>
              )}

              {task.status === 'SUBMITTED' && (
                <div className="small text-secondary">
                  This task is awaiting reviewer approval or rejection.
                </div>
              )}
            </section>
          )}

          {task.status === 'SUBMITTED' && (
            <section className="surface-card p-3 border-primary-subtle" aria-label="Manager Review Controls">
              <h2 className="h6 fw-bold mb-3">Manager Review &amp; Approval</h2>
              <div className="d-flex flex-column gap-2">
                <div>
                  <label htmlFor="detail-review-note" className="form-label small fw-semibold mb-1">
                    Review Note (optional)
                  </label>
                  <input
                    id="detail-review-note"
                    type="text"
                    maxLength={2000}
                    className="form-control form-control-sm"
                    placeholder="Feedback or verification notes..."
                    value={reviewNote}
                    onChange={(e) => setReviewNote(e.target.value)}
                  />
                </div>
                <div>
                  <label htmlFor="detail-reject-reason" className="form-label small fw-semibold mb-1">
                    Rejection Reason (mandatory when rejecting, min 3 chars)
                  </label>
                  <textarea
                    id="detail-reject-reason"
                    rows={2}
                    maxLength={2000}
                    aria-invalid={Boolean(mutationError && rejectionReason.trim().length < 3)}
                    className="form-control form-control-sm"
                    placeholder="Explain what must be corrected..."
                    value={rejectionReason}
                    onChange={(e) => setRejectionReason(e.target.value)}
                  />
                </div>
                <div className="d-flex flex-wrap justify-content-end gap-2 pt-1">
                  <button
                    type="button"
                    className="btn btn-outline-danger btn-sm"
                    disabled={busy}
                    onClick={() => {
                      const trimmed = rejectionReason.trim();
                      if (trimmed.length < 3) {
                        setMutationError({
                          message: 'Enter a rejection reason (at least 3 characters) before rejecting.',
                        });
                        return;
                      }
                      executeTaskMutation(
                        (t) =>
                          rejectTask(t.id, {
                            rejection_reason: trimmed,
                            review_note: reviewNote.trim() || undefined,
                            expected_version: t.version_number,
                          }),
                        'Task Rejected',
                        'Returned submission to assignee for rework.',
                      );
                    }}
                  >
                    Reject Submission
                  </button>
                  <button
                    type="button"
                    className="btn btn-success btn-sm"
                    disabled={busy}
                    onClick={() =>
                      executeTaskMutation(
                        (t) =>
                          approveTask(t.id, {
                            review_note: reviewNote.trim() || undefined,
                            expected_version: t.version_number,
                          }),
                        'Task Approved',
                        'Submission approved and completed.',
                      )
                    }
                  >
                    Approve Submission
                  </button>
                </div>
              </div>
            </section>
          )}

          <TaskCommentsSection
            taskId={task.id}
            taskIsActive={task.is_active}
            onProgressCommentApplied={() => {
              setActivityRefresh((n) => n + 1);
              loadTask();
            }}
          />

          <TaskActivityTimeline taskId={task.id} refreshTrigger={activityRefresh} />
        </div>

        <div className="col-12 col-lg-4 d-flex flex-column gap-3">
          <section className="surface-card p-3" aria-label="Task Metadata">
            <h2 className="h6 fw-bold mb-3">Assignment &amp; Lineage</h2>
            <dl className="row small mb-0">
              <dt className="col-5 text-secondary">Assignee</dt>
              <dd className="col-7">
                {task.assignee ? (
                  task.assignee.full_name
                ) : (
                  <StatusBadge status={task.is_active ? 'warning' : 'neutral'} label="Unassigned" />
                )}
              </dd>

              <dt className="col-5 text-secondary">Created By</dt>
              <dd className="col-7">{task.creator ? task.creator.full_name : task.created_by}</dd>

              <dt className="col-5 text-secondary">Deadline</dt>
              <dd className="col-7">{task.due_at ? formatDateTime(task.due_at) : 'None'}</dd>

              <dt className="col-5 text-secondary">Started At</dt>
              <dd className="col-7">{formatDateTime(task.started_at)}</dd>

              <dt className="col-5 text-secondary">Submitted</dt>
              <dd className="col-7">
                {task.submitted_at
                  ? `${formatDateTime(task.submitted_at)}${
                      task.submitter ? ` (${task.submitter.full_name})` : ''
                    }`
                  : '—'}
              </dd>

              <dt className="col-5 text-secondary">Reviewed</dt>
              <dd className="col-7">
                {task.reviewed_at
                  ? `${formatDateTime(task.reviewed_at)}${
                      task.reviewer ? ` (${task.reviewer.full_name})` : ''
                    }`
                  : '—'}
              </dd>

              <dt className="col-5 text-secondary">Updated</dt>
              <dd className="col-7">{formatDateTime(task.updated_at)}</dd>
            </dl>

            {task.resource_type && task.resource_id && (
              <div className="border-top mt-3 pt-3 small">
                <div className="fw-semibold mb-1">Linked Analytics Resource</div>
                <div className="text-secondary mb-2">
                  Type: <span className="fw-medium text-dark">{task.resource_type}</span>
                </div>
                {resourceTarget && (
                  <Link to={resourceTarget} className="btn btn-outline-primary btn-sm">
                    Open {task.resource_type.replace(/_/g, ' ')}
                  </Link>
                )}
              </div>
            )}
          </section>

          {task.is_active && (
            <section className="surface-card p-3 d-flex flex-column gap-3" aria-label="Administrator Controls">
              <h2 className="h6 fw-bold mb-0">Admin / Manager Controls</h2>

              <form
                className="d-flex flex-column gap-2"
                onSubmit={(e) => {
                  e.preventDefault();
                  if (task.assignee_id && !assigneeId) {
                    setUnassignConfirmOpen(true);
                    return;
                  }
                  executeTaskMutation(
                    (t) =>
                      assignTask(t.id, {
                        assignee_id: assigneeId || null,
                        note: assignNote.trim() || undefined,
                        expected_version: t.version_number,
                      }),
                    assigneeId && task.assignee_id
                      ? 'Task Reassigned'
                      : assigneeId
                        ? 'Task Assigned'
                        : 'Assignee Cleared',
                    assigneeId ? 'Task assigned to member.' : 'Task unassigned.',
                  );
                }}
              >
                <label htmlFor="admin-assignee" className="form-label small fw-semibold mb-0">
                  {task.assignee_id ? 'Reassign Employee' : 'Assign Employee'}
                </label>
                <select
                  id="admin-assignee"
                  className="form-select form-select-sm"
                  value={assigneeId}
                  onChange={(e) => setAssigneeId(e.target.value)}
                >
                  <option value="">Unassigned</option>
                  {eligibleMembers.map((m) => (
                    <option key={m.id} value={m.id}>
                      {m.label}
                    </option>
                  ))}
                </select>
                {eligibleMembers.length === 0 && (
                  <div className="form-text text-warning">
                    No active eligible members available. Suspended or inactive members cannot be assigned tasks.
                  </div>
                )}
                <input
                  type="text"
                  className="form-control form-control-sm"
                  placeholder="Optional assignment note..."
                  value={assignNote}
                  onChange={(e) => setAssignNote(e.target.value)}
                />
                <button type="submit" className="btn btn-outline-secondary btn-sm" disabled={busy}>
                  {task.assignee_id ? 'Reassign Task' : 'Assign Task'}
                </button>
              </form>

              <form
                className="border-top pt-2 d-flex gap-2 align-items-end"
                onSubmit={(e) => {
                  e.preventDefault();
                  executeTaskMutation(
                    (t) =>
                      updateTaskPriority(t.id, {
                        priority: priorityValue,
                        expected_version: t.version_number,
                      }),
                    'Priority Updated',
                    `Priority set to ${priorityValue}.`,
                  );
                }}
              >
                <div className="flex-grow-1">
                  <label htmlFor="admin-priority" className="form-label small fw-semibold mb-1">
                    Priority
                  </label>
                  <select
                    id="admin-priority"
                    className="form-select form-select-sm"
                    value={priorityValue}
                    onChange={(e) => setPriorityValue(e.target.value)}
                  >
                    {TASK_PRIORITIES.map((p) => (
                      <option key={p.value} value={p.value}>
                        {p.label}
                      </option>
                    ))}
                  </select>
                </div>
                <button type="submit" className="btn btn-outline-secondary btn-sm" disabled={busy}>
                  Save
                </button>
              </form>

              <form
                className="border-top pt-2 d-flex flex-column gap-2"
                onSubmit={(e) => {
                  e.preventDefault();
                  const dueIso = deadlineLocal ? toUtcIsoFromLocalInput(deadlineLocal) : null;
                  executeTaskMutation(
                    (t) =>
                      updateTaskDeadline(t.id, {
                        due_at: dueIso,
                        expected_version: t.version_number,
                      }),
                    'Deadline Updated',
                    dueIso ? 'Saved UTC deadline.' : 'Cleared deadline.',
                  );
                }}
              >
                <label htmlFor="admin-deadline" className="form-label small fw-semibold mb-0">
                  Deadline (Local -&gt; UTC)
                </label>
                <input
                  id="admin-deadline"
                  type="datetime-local"
                  className="form-control form-control-sm"
                  value={deadlineLocal}
                  onChange={(e) => setDeadlineLocal(e.target.value)}
                />
                <div className="d-flex gap-2">
                  <button type="submit" className="btn btn-outline-secondary btn-sm flex-grow-1" disabled={busy}>
                    Save Deadline
                  </button>
                  <button
                    type="button"
                    className="btn btn-outline-secondary btn-sm"
                    disabled={busy || !task.due_at}
                    onClick={() => setClearDeadlineConfirmOpen(true)}
                  >
                    Clear
                  </button>
                </div>
              </form>

              <form
                className="border-top pt-2 d-flex flex-column gap-2"
                onSubmit={(e) => {
                  e.preventDefault();
                  const trimmed = editTitle.trim();
                  if (trimmed.length < 2) {
                    setMutationError({ message: 'Task title must be at least 2 characters.' });
                    return;
                  }
                  executeTaskMutation(
                    (t) =>
                      updateTask(t.id, {
                        title: trimmed,
                        description: editDescription.trim() || null,
                        task_type: t.project_id ? editType : undefined,
                        expected_version: t.version_number,
                      }),
                    'Details Updated',
                    'Task title and description saved.',
                  );
                }}
              >
                <label htmlFor="admin-edit-title" className="form-label small fw-semibold mb-0">
                  Edit Task Details
                </label>
                <input
                  id="admin-edit-title"
                  type="text"
                  maxLength={200}
                  aria-invalid={Boolean(mutationError && editTitle.trim().length < 2)}
                  className="form-control form-control-sm"
                  value={editTitle}
                  onChange={(e) => setEditTitle(e.target.value)}
                />
                <textarea
                  rows={2}
                  maxLength={4000}
                  aria-label="Edit task description"
                  className="form-control form-control-sm"
                  value={editDescription}
                  onChange={(e) => setEditDescription(e.target.value)}
                />
                {task.project_id && (
                  <select
                    aria-label="Edit task type"
                    className="form-select form-select-sm"
                    value={editType}
                    onChange={(e) => setEditType(e.target.value)}
                  >
                    {TASK_TYPES.map((tt) => (
                      <option key={tt.value} value={tt.value}>
                        {tt.label}
                      </option>
                    ))}
                  </select>
                )}
                <button type="submit" className="btn btn-outline-primary btn-sm" disabled={busy}>
                  Save Metadata
                </button>
              </form>

              <div className="border-top pt-2">
                <button
                  type="button"
                  className="btn btn-outline-danger btn-sm w-100"
                  disabled={busy}
                  onClick={() => setCancelOpen(true)}
                >
                  Cancel Task
                </button>
              </div>
            </section>
          )}
        </div>
      </div>

      <ConfirmDialog
        open={cancelOpen}
        title="Cancel Task"
        message={`Cancel "${task.title}"? Cancelled tasks cannot be restarted or modified.`}
        consequences={[
          'Marks the task as terminal (CANCELLED).',
          'Excludes the task from overdue counts and completion denominators.',
        ]}
        confirmLabel="Confirm Cancellation"
        confirmVariant="danger"
        loading={busy}
        onCancel={() => setCancelOpen(false)}
        onConfirm={() => {
          setCancelOpen(false);
          executeTaskMutation(
            (t) =>
              cancelTask(t.id, {
                reason: cancelReason.trim() || undefined,
                expected_version: t.version_number,
              }),
            'Task Cancelled',
            'Task marked as cancelled.',
          );
        }}
      >
        <div className="mt-2">
          <label htmlFor="cancel-task-reason" className="form-label small fw-semibold mb-1">
            Cancellation Reason (optional)
          </label>
          <input
            id="cancel-task-reason"
            type="text"
            className="form-control form-control-sm"
            value={cancelReason}
            onChange={(e) => setCancelReason(e.target.value)}
          />
        </div>
      </ConfirmDialog>
      <ConfirmDialog
        open={unassignConfirmOpen}
        title="Remove Task Assignee"
        message={`Clear the current assignee (${task.assignee?.full_name || 'current owner'}) from "${task.title}"?`}
        consequences={[
          'Returns this task to the Unassigned queue.',
          'Removes current employee execution access until reassigned.',
        ]}
        confirmLabel="Confirm Unassign"
        confirmVariant="warning"
        loading={busy}
        onCancel={() => setUnassignConfirmOpen(false)}
        onConfirm={() => {
          setUnassignConfirmOpen(false);
          executeTaskMutation(
            (t) =>
              assignTask(t.id, {
                assignee_id: null,
                note: assignNote.trim() || undefined,
                expected_version: t.version_number,
              }),
            'Assignee Cleared',
            'Task unassigned.',
          );
        }}
      />

      <ConfirmDialog
        open={clearDeadlineConfirmOpen}
        title="Clear Task Deadline"
        message={`Remove the due date from "${task.title}"?`}
        consequences={[
          'Clears due date and removes overdue / due-soon flags.',
          'Recorded permanently in the task activity timeline.',
        ]}
        confirmLabel="Clear Deadline"
        confirmVariant="warning"
        loading={busy}
        onCancel={() => setClearDeadlineConfirmOpen(false)}
        onConfirm={() => {
          setClearDeadlineConfirmOpen(false);
          executeTaskMutation(
            (t) =>
              updateTaskDeadline(t.id, {
                due_at: null,
                expected_version: t.version_number,
              }),
            'Deadline Cleared',
            'Deadline removed from task.',
          );
        }}
      />
    </div>
  );
}
