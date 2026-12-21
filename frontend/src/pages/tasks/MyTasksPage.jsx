import { useCallback, useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { isCanceledError } from '../../api/client';
import {
  addTaskComment,
  getWorkspaceTaskSummary,
  getWorkspaceWorkload,
  listWorkspaceMemberTasks,
  listWorkspaceTasks,
  submitTask,
  updateTaskProgress,
  updateTaskStatus,
} from '../../api/tasksApi';
import { listWorkspaceMembers, listWorkspaceProjects } from '../../api/workspacesApi';
import { ErrorAlert } from '../../components/ErrorAlert';
import { LoadingSpinner } from '../../components/LoadingSpinner';
import { PageHeader } from '../../components/PageHeader';
import { PaginationControls } from '../../components/PaginationControls';
import { SearchFilterBar } from '../../components/SearchFilterBar';
import { StatusBadge } from '../../components/StatusBadge';
import { TaskSummaryStrip } from '../../components/tasks/TaskSummaryStrip';
import { useToast } from '../../context/ToastContext';
import { useWorkspaceContext } from '../../context/WorkspaceContext';
import { useLatestRequest } from '../../hooks/useLatestRequest';
import { useWorkspaceSwitchReset } from '../../hooks/useWorkspaceSwitchReset';
import { formatDateTime } from '../../utils/formatters';
import {
  formatTaskStatusLabel,
  getResourceLinkTarget,
  isOptimisticConflict,
  isTaskDueSoon,
  TASK_PRIORITIES,
  TASK_STATUSES,
  TASK_TYPES,
  toUtcIsoFromLocalInput,
} from '../../utils/taskHelpers';

const PAGE_LIMIT = 20;

export function MyTasksPage() {
  const {
    workspaces,
    activeWorkspaceId,
    activeWorkspace,
    isAdmin,
    isViewer,
    selectWorkspace,
    workspaceEpoch,
  } = useWorkspaceContext();
  const { notifySuccess, notifyWarning, notifyError } = useToast();

  const [projects, setProjects] = useState([]);
  const [members, setMembers] = useState([]);
  const [summary, setSummary] = useState(null);
  const [selfWorkload, setSelfWorkload] = useState(null);

  const [tasks, setTasks] = useState([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);

  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [priorityFilter, setPriorityFilter] = useState('');
  const [projectFilter, setProjectFilter] = useState('');
  const [taskTypeFilter, setTaskTypeFilter] = useState('');
  const [selectedMemberId, setSelectedMemberId] = useState('');
  const [dueBeforeLocal, setDueBeforeLocal] = useState('');
  const [overdueOnly, setOverdueOnly] = useState(false);
  const [dueSoonOnly, setDueSoonOnly] = useState(false);
  const [sortBy, setSortBy] = useState('due_at');
  const [sortOrder, setSortOrder] = useState('asc');

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [actionBusyId, setActionBusyId] = useState(null);
  const [actionError, setActionError] = useState(null);
  const [progressDrafts, setProgressDrafts] = useState({});
  const [commentTaskId, setCommentTaskId] = useState(null);
  const [commentDraft, setCommentDraft] = useState('');

  const { begin } = useLatestRequest();
  const { begin: beginMeta } = useLatestRequest();
  const isWorkspaceResetting = useWorkspaceSwitchReset(activeWorkspaceId, () => {
    setProjectFilter('');
    setSelectedMemberId('');
    setSearch('');
    setStatusFilter('');
    setPriorityFilter('');
    setTaskTypeFilter('');
    setDueBeforeLocal('');
    setOverdueOnly(false);
    setDueSoonOnly(false);
    setOffset(0);
    setTasks([]);
    setSummary(null);
    setSelfWorkload(null);
  });

  const projectNameById = useMemo(() => {
    const map = {};
    projects.forEach((p) => {
      map[p.id] = p.name;
    });
    return map;
  }, [projects]);

  const loadWorkspaceScope = useCallback(
    async ({ signal: externalSignal } = {}) => {
      if (!activeWorkspaceId) {
        return;
      }
      const { signal, isCurrent, cleanup } = beginMeta(externalSignal);
      try {
        const [projRes, memRes, sumRes, workRes] = await Promise.all([
          listWorkspaceProjects(activeWorkspaceId, { limit: 100, offset: 0 }, { signal }),
          listWorkspaceMembers(activeWorkspaceId, { limit: 100, offset: 0 }, { signal }),
          getWorkspaceTaskSummary(activeWorkspaceId, {}, { signal }),
          getWorkspaceWorkload(activeWorkspaceId, { limit: 20, offset: 0 }, { signal }),
        ]);
        if (!isCurrent()) {
          return;
        }
        setProjects(projRes.items || []);
        setMembers(memRes.items || []);
        setSummary(sumRes);
        if (workRes.scope === 'workspace_member_self' && workRes.items?.length === 1) {
          setSelfWorkload(workRes.items[0]);
        } else {
          setSelfWorkload(null);
        }
      } catch (err) {
        if (isCurrent() && !isCanceledError(err)) {
          setError(err);
        }
      } finally {
        cleanup();
      }
    },
    [activeWorkspaceId, beginMeta],
  );

  useEffect(() => {
    if (isWorkspaceResetting) {
      return undefined;
    }
    const controller = new AbortController();
    loadWorkspaceScope({ signal: controller.signal });
    return () => controller.abort();
  }, [isWorkspaceResetting, loadWorkspaceScope, workspaceEpoch]);

  const loadTasks = useCallback(
    async ({ signal: externalSignal } = {}) => {
      if (!activeWorkspaceId) {
        setLoading(false);
        return;
      }
      const { signal, isCurrent, cleanup } = begin(externalSignal);
      setLoading(true);
      setError(null);

      const queryParams = {
        limit: PAGE_LIMIT,
        offset,
        search: search.trim() || undefined,
        status: statusFilter || undefined,
        priority: priorityFilter || undefined,
        project_id: projectFilter || undefined,
        task_type: taskTypeFilter || undefined,
        due_before: dueBeforeLocal ? toUtcIsoFromLocalInput(dueBeforeLocal) || undefined : undefined,
        overdue_only: overdueOnly || undefined,
        due_soon_only: dueSoonOnly || undefined,
        sort_by: sortBy,
        sort_order: sortOrder,
      };

      try {
        const res = selectedMemberId
          ? await listWorkspaceMemberTasks(activeWorkspaceId, selectedMemberId, queryParams, { signal })
          : await listWorkspaceTasks(activeWorkspaceId, queryParams, { signal });
        if (!isCurrent()) {
          return;
        }
        const items = res.items || [];
        setTasks(items);
        setTotal(res.meta?.total ?? 0);
        const initialDrafts = {};
        items.forEach((t) => {
          initialDrafts[t.id] = String(t.progress_percent ?? 0);
        });
        setProgressDrafts(initialDrafts);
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
    [
      activeWorkspaceId,
      begin,
      dueBeforeLocal,
      dueSoonOnly,
      offset,
      overdueOnly,
      priorityFilter,
      projectFilter,
      search,
      selectedMemberId,
      sortBy,
      sortOrder,
      statusFilter,
      taskTypeFilter,
    ],
  );

  useEffect(() => {
    if (isWorkspaceResetting) {
      return undefined;
    }
    const controller = new AbortController();
    loadTasks({ signal: controller.signal });
    return () => controller.abort();
  }, [isWorkspaceResetting, loadTasks, workspaceEpoch]);

  const refreshAll = async () => {
    await Promise.all([loadWorkspaceScope(), loadTasks()]);
  };

  const runQuickAction = async (task, fn, successTitle) => {
    if (actionBusyId) {
      return;
    }
    setActionBusyId(task.id);
    setActionError(null);
    try {
      await fn();
      notifySuccess(successTitle, `"${task.title}" updated.`);
      await refreshAll();
    } catch (err) {
      if (isOptimisticConflict(err)) {
        notifyWarning(
          'Task Updated Elsewhere',
          'Reloading the latest task version after a concurrent edit.',
        );
        await refreshAll();
      } else {
        setActionError(err);
        notifyError('Action Failed', err.message);
      }
    } finally {
      setActionBusyId(null);
    }
  };

  const applyQuickPreset = (preset) => {
    setOffset(0);
    if (preset === 'ALL') {
      setStatusFilter('');
      setOverdueOnly(false);
      setDueSoonOnly(false);
    } else if (preset === 'OVERDUE') {
      setStatusFilter('');
      setOverdueOnly(true);
      setDueSoonOnly(false);
    } else if (preset === 'DUE_SOON') {
      setStatusFilter('');
      setOverdueOnly(false);
      setDueSoonOnly(true);
    } else {
      setStatusFilter(preset);
      setOverdueOnly(false);
      setDueSoonOnly(false);
    }
  };

  const memberOptions = useMemo(() => {
    const seen = new Set();
    const list = [];
    members.forEach((m) => {
      const uid = m.user_id || m.user?.id;
      if (!uid || seen.has(uid)) {
        return;
      }
      seen.add(uid);
      list.push({
        value: uid,
        label: m.full_name || m.user?.full_name || m.email || m.user?.email || uid,
      });
    });
    return list;
  }, [members]);

  return (
    <div>
      <PageHeader
        hero
        title={isViewer ? 'Tasks To Do' : 'My Tasks'}
        subtitle={
          isViewer
            ? 'Read-only checklist of tasks assigned to you and linked live dashboards.'
            : 'Track assigned deliverables, update progress, and submit completed work.'
        }
        badges={
          <>
            {isViewer && <span className="readonly-badge">Read-Only</span>}
            {selfWorkload ? (
              <StatusBadge
                status="active"
                label={`${selfWorkload.full_name} (${selfWorkload.active_tasks} active)`}
              />
            ) : null}
          </>
        }
        actions={
          isAdmin ? (
            <Link to="/tasks" className="btn btn-light btn-sm fw-semibold">
              Tasks &amp; Alerts Hub
            </Link>
          ) : null
        }
      />

      {workspaces.length > 0 && (
        <div className="surface-card p-3 mb-3 d-flex flex-wrap align-items-end gap-3">
          <div>
            <label htmlFor="mytasks-workspace-select" className="form-label small fw-semibold text-secondary mb-1">
              Workspace
            </label>
            <select
              id="mytasks-workspace-select"
              className="form-select form-select-sm"
              style={{ minWidth: '220px' }}
              value={activeWorkspaceId || ''}
              onChange={(e) => selectWorkspace(e.target.value)}
            >
              {workspaces.map((ws) => (
                <option key={ws.id} value={ws.id}>
                  {ws.name}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label htmlFor="mytasks-member-select" className="form-label small fw-semibold text-secondary mb-1">
              Assigned Member Filter
            </label>
            <select
              id="mytasks-member-select"
              className="form-select form-select-sm"
              style={{ minWidth: '220px' }}
              value={selectedMemberId}
              onChange={(e) => {
                setSelectedMemberId(e.target.value);
                setOffset(0);
              }}
            >
              <option value="">All Accessible Tasks</option>
              {memberOptions.map((m) => (
                <option key={m.value} value={m.value}>
                  {m.label}
                </option>
              ))}
            </select>
          </div>

          <div className="d-flex flex-wrap gap-1 ms-auto">
            {[
              { key: 'ALL', label: 'All' },
              { key: 'PENDING', label: 'Pending' },
              { key: 'IN_PROGRESS', label: 'In Progress' },
              { key: 'SUBMITTED', label: 'Submitted' },
              { key: 'REJECTED', label: 'Rejected' },
              { key: 'APPROVED', label: 'Approved' },
              { key: 'OVERDUE', label: 'Overdue' },
              { key: 'DUE_SOON', label: 'Upcoming Deadlines' },
            ].map((tab) => {
              const active =
                (tab.key === 'ALL' && !statusFilter && !overdueOnly && !dueSoonOnly) ||
                (tab.key === 'OVERDUE' && overdueOnly) ||
                (tab.key === 'DUE_SOON' && dueSoonOnly) ||
                statusFilter === tab.key;
              return (
                <button
                  key={tab.key}
                  type="button"
                  className={`btn btn-sm ${active ? 'btn-primary' : 'btn-outline-secondary'}`}
                  onClick={() => applyQuickPreset(tab.key)}
                >
                  {tab.label}
                </button>
              );
            })}
          </div>
        </div>
      )}

      <TaskSummaryStrip summary={summary} loading={loading && !summary} />

      <SearchFilterBar
        search={search}
        onSearchChange={(val) => {
          setSearch(val);
          setOffset(0);
        }}
        searchPlaceholder="Search assigned tasks..."
        filters={[
          {
            id: 'mytasks-project',
            label: 'Project',
            value: projectFilter,
            onChange: (val) => {
              setProjectFilter(val);
              setOffset(0);
            },
            options: [
              { value: '', label: 'All Projects' },
              ...projects.map((p) => ({ value: p.id, label: p.name })),
            ],
          },
          {
            id: 'mytasks-status',
            label: 'Status',
            value: statusFilter,
            onChange: (val) => {
              setStatusFilter(val);
              setOffset(0);
            },
            options: [{ value: '', label: 'All Statuses' }, ...TASK_STATUSES],
          },
          {
            id: 'mytasks-priority',
            label: 'Priority',
            value: priorityFilter,
            onChange: (val) => {
              setPriorityFilter(val);
              setOffset(0);
            },
            options: [{ value: '', label: 'All Priorities' }, ...TASK_PRIORITIES],
          },
          {
            id: 'mytasks-type',
            label: 'Type',
            value: taskTypeFilter,
            onChange: (val) => {
              setTaskTypeFilter(val);
              setOffset(0);
            },
            options: [{ value: '', label: 'All Types' }, ...TASK_TYPES],
          },
        ]}
        onReset={() => {
          setSearch('');
          setStatusFilter('');
          setPriorityFilter('');
          setProjectFilter('');
          setTaskTypeFilter('');
          setSelectedMemberId('');
          setDueBeforeLocal('');
          setOverdueOnly(false);
          setDueSoonOnly(false);
          setSortBy('due_at');
          setSortOrder('asc');
          setOffset(0);
        }}
      />

      <div className="surface-card p-3 mb-3 d-flex flex-wrap align-items-end gap-3">
        <div>
          <label htmlFor="mytasks-due-before" className="form-label small fw-semibold text-secondary mb-1">
            Deadline Before
          </label>
          <input
            id="mytasks-due-before"
            type="datetime-local"
            className="form-control form-control-sm"
            value={dueBeforeLocal}
            onChange={(e) => {
              setDueBeforeLocal(e.target.value);
              setOffset(0);
            }}
          />
        </div>
        <div>
          <label htmlFor="mytasks-sort" className="form-label small fw-semibold text-secondary mb-1">
            Sort Order
          </label>
          <select
            id="mytasks-sort"
            className="form-select form-select-sm"
            value={`${sortBy}:${sortOrder}`}
            onChange={(e) => {
              const [sb, so] = e.target.value.split(':');
              setSortBy(sb);
              setSortOrder(so);
              setOffset(0);
            }}
          >
            <option value="due_at:asc">Upcoming Deadline First</option>
            <option value="priority:desc">Highest Priority First</option>
            <option value="updated_at:desc">Recently Updated</option>
            <option value="status:asc">Workflow Status</option>
            <option value="progress:asc">Lowest Progress First</option>
          </select>
        </div>
      </div>

      <ErrorAlert error={error} onRetry={() => loadTasks()} />
      <ErrorAlert error={actionError} />

      {loading && tasks.length === 0 ? (
        <div className="surface-card p-4 text-center">
          <LoadingSpinner label="Loading tasks..." />
        </div>
      ) : tasks.length === 0 ? (
        <div className="surface-card p-4 text-center">
          <h2 className="h6 fw-semibold mb-1">No matching tasks found</h2>
          <p className="text-secondary small mb-3">
            Adjust status or member filters, or inspect All Tasks in the workspace board.
          </p>
          <div className="d-flex justify-content-center gap-2">
            {(search ||
              statusFilter ||
              priorityFilter ||
              projectFilter ||
              taskTypeFilter ||
              selectedMemberId ||
              dueBeforeLocal ||
              overdueOnly ||
              dueSoonOnly) && (
              <button
                type="button"
                className="btn btn-outline-secondary btn-sm"
                onClick={() => {
                  setSearch('');
                  setStatusFilter('');
                  setPriorityFilter('');
                  setProjectFilter('');
                  setTaskTypeFilter('');
                  setSelectedMemberId('');
                  setDueBeforeLocal('');
                  setOverdueOnly(false);
                  setDueSoonOnly(false);
                  setOffset(0);
                }}
              >
                Reset Filters
              </button>
            )}
            {isAdmin && (
              <Link to="/tasks" className="btn btn-outline-primary btn-sm">
                Open Tasks &amp; Alerts Hub
              </Link>
            )}
          </div>
        </div>
      ) : (
        <div className="row g-3">
          {tasks.map((task) => {
            const busy = actionBusyId === task.id;
            const dueSoon = isTaskDueSoon(task);
            const scopeLabel = task.project_id
              ? projectNameById[task.project_id] || 'Project Task'
              : activeWorkspace?.name
                ? `${activeWorkspace.name} (Workspace)`
                : 'Workspace Task';
            const draftVal = progressDrafts[task.id] ?? String(task.progress_percent ?? 0);
            const resourceTarget = getResourceLinkTarget(task);
            const commentOpen = commentTaskId === task.id;

            return (
              <div key={task.id} className="col-12 col-xl-6">
                <article className="surface-card p-3 h-100 d-flex flex-column gap-2">
                  <div className="d-flex flex-wrap justify-content-between align-items-start gap-2">
                    <div className="min-w-0">
                      <h2 className="h6 fw-bold mb-1">
                        <Link to={`/tasks/${task.id}`} className="text-decoration-none text-dark">
                          {task.title}
                        </Link>
                      </h2>
                      <div className="small text-secondary">
                        {scopeLabel} · {task.assignee ? `Assigned to ${task.assignee.full_name}` : 'Unassigned'}
                      </div>
                    </div>
                    <div className="d-flex flex-wrap gap-1">
                      <StatusBadge status={task.status} label={formatTaskStatusLabel(task.status)} />
                      <StatusBadge status={task.priority} label={task.priority} />
                      <StatusBadge status={task.task_type} label={task.task_type} />
                    </div>
                  </div>

                  {task.description && (
                    <p className="small text-secondary mb-0">{task.description}</p>
                  )}

                  {task.resource_type && task.resource_id && (
                    <div className="small text-secondary d-flex flex-wrap align-items-center gap-2">
                      <span>
                        <strong>Resource:</strong> {task.resource_type}
                      </span>
                      {resourceTarget && (
                        <Link to={resourceTarget} className="text-decoration-none">
                          Open {task.resource_type.replace(/_/g, ' ')}
                        </Link>
                      )}
                    </div>
                  )}

                  {task.status === 'REJECTED' && task.rejection_reason && (
                    <div className="alert alert-danger py-1 px-2 small mb-0">
                      <strong>Rejection Reason:</strong> {task.rejection_reason}
                    </div>
                  )}

                  <div>
                    <div className="d-flex justify-content-between small mb-1">
                      <span className="text-secondary">Completion Progress</span>
                      <span className="fw-semibold">{task.progress_percent}%</span>
                    </div>
                    <div className="progress" style={{ height: '7px' }}>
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

                  <div className="d-flex flex-wrap justify-content-between align-items-center gap-2 small pt-1">
                    <div>
                      <span className="text-secondary">Deadline: </span>
                      {task.due_at ? (
                        <span className={task.is_overdue ? 'text-danger fw-semibold' : ''}>
                          {formatDateTime(task.due_at)}
                        </span>
                      ) : (
                        <span className="text-muted">None</span>
                      )}{' '}
                      {task.is_overdue && <StatusBadge status="error" label="Overdue" />}
                      {!task.is_overdue && dueSoon && <StatusBadge status="warning" label="Due Soon" />}
                    </div>

                    <div className="d-flex flex-wrap align-items-center gap-2 ms-auto">
                      {!isViewer && task.status === 'PENDING' && (
                        <button
                          type="button"
                          className="btn btn-outline-primary btn-sm"
                          disabled={busy}
                          onClick={() =>
                            runQuickAction(
                              task,
                              () =>
                                updateTaskStatus(task.id, {
                                  status: 'IN_PROGRESS',
                                  expected_version: task.version_number,
                                }),
                              'Task Started',
                            )
                          }
                        >
                          Start Work
                        </button>
                      )}

                      {!isViewer && task.status === 'REJECTED' && (
                        <button
                          type="button"
                          className="btn btn-outline-primary btn-sm"
                          disabled={busy}
                          onClick={() =>
                            runQuickAction(
                              task,
                              () =>
                                updateTaskStatus(task.id, {
                                  status: 'IN_PROGRESS',
                                  expected_version: task.version_number,
                                }),
                              'Rework Started',
                            )
                          }
                        >
                          Resume Rework
                        </button>
                      )}

                      {!isViewer && task.status === 'IN_PROGRESS' && (
                        <>
                          <div className="input-group input-group-sm" style={{ width: '150px' }}>
                            <input
                              type="number"
                              min={0}
                              max={100}
                              aria-label={`Progress percent for ${task.title}`}
                              className="form-control"
                              value={draftVal}
                              onChange={(e) =>
                                setProgressDrafts((prev) => ({ ...prev, [task.id]: e.target.value }))
                              }
                            />
                            <button
                              type="button"
                              className="btn btn-outline-secondary"
                              disabled={busy}
                              onClick={() => {
                                const parsed = Math.min(100, Math.max(0, Math.round(Number(draftVal))));
                                if (Number.isNaN(parsed)) {
                                  return;
                                }
                                runQuickAction(
                                  task,
                                  () =>
                                    updateTaskProgress(task.id, {
                                      progress_percent: parsed,
                                      expected_version: task.version_number,
                                    }),
                                  'Progress Saved',
                                );
                              }}
                            >
                              Save %
                            </button>
                          </div>
                          <button
                            type="button"
                            className="btn btn-teal btn-sm"
                            disabled={busy}
                            onClick={() =>
                              runQuickAction(
                                task,
                                () =>
                                  submitTask(task.id, {
                                    progress_percent: 100,
                                    expected_version: task.version_number,
                                  }),
                                'Work Submitted',
                              )
                            }
                          >
                            Submit
                          </button>
                        </>
                      )}

                      {!isViewer && (
                        <button
                          type="button"
                          className="btn btn-outline-secondary btn-sm"
                          disabled={busy}
                          onClick={() => {
                            setCommentTaskId((prev) => (prev === task.id ? null : task.id));
                            setCommentDraft('');
                          }}
                        >
                          {commentOpen ? 'Close Comment' : 'Comment'}
                        </button>
                      )}

                      <Link to={`/tasks/${task.id}`} className="btn btn-outline-secondary btn-sm">
                        Details
                      </Link>
                    </div>
                  </div>

                  {!isViewer && commentOpen && (
                    <form
                      className="border-top pt-2 mt-1 d-flex gap-2"
                      onSubmit={(e) => {
                        e.preventDefault();
                        const trimmed = commentDraft.trim();
                        if (!trimmed) {
                          return;
                        }
                        runQuickAction(
                          task,
                          async () => {
                            await addTaskComment(task.id, { body: trimmed });
                            setCommentDraft('');
                            setCommentTaskId(null);
                          },
                          'Comment Added',
                        );
                      }}
                    >
                      <input
                        type="text"
                        aria-label={`Comment for ${task.title}`}
                        className="form-control form-control-sm"
                        placeholder="Add status update or question..."
                        value={commentDraft}
                        onChange={(e) => setCommentDraft(e.target.value)}
                      />
                      <button type="submit" className="btn btn-teal btn-sm" disabled={busy || !commentDraft.trim()}>
                        Post
                      </button>
                    </form>
                  )}
                </article>
              </div>
            );
          })}
        </div>
      )}

      <PaginationControls
        total={total}
        limit={PAGE_LIMIT}
        offset={offset}
        onPageChange={setOffset}
      />
    </div>
  );
}
