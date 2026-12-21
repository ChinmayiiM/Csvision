import { useCallback, useEffect, useMemo, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { isCanceledError } from '../../api/client';
import { listProjectDatasets } from '../../api/datasetsApi';
import { sendCustomNotification } from '../../api/notificationsApi';
import {
  approveTask,
  assignTask,
  cancelTask,
  createProjectTask,
  listWorkspaceTasks,
  rejectTask,
} from '../../api/tasksApi';
import { listWorkspaceMembers, listWorkspaceProjects } from '../../api/workspacesApi';
import { EmptyState } from '../../components/EmptyState';
import { ErrorAlert } from '../../components/ErrorAlert';
import { LoadingSpinner } from '../../components/LoadingSpinner';
import { PageHeader } from '../../components/PageHeader';
import { StatusBadge } from '../../components/StatusBadge';
import { useNotificationContext } from '../../context/NotificationContext';
import { useToast } from '../../context/ToastContext';
import { useWorkspaceContext } from '../../context/WorkspaceContext';
import { useLatestRequest } from '../../hooks/useLatestRequest';
import { formatDateTime } from '../../utils/formatters';
import {
  formatTaskStatusLabel,
  TASK_PRIORITIES,
  toUtcIsoFromLocalInput,
} from '../../utils/taskHelpers';

export function TasksAlertsHubPage() {
  const { projectId: routeProjectId } = useParams();
  const { activeWorkspaceId, activeWorkspace, activeProjectId, selectProject } =
    useWorkspaceContext();
  const { refreshNotifications } = useNotificationContext();
  const { notifySuccess, notifyError } = useToast();

  const [projects, setProjects] = useState([]);
  const [members, setMembers] = useState([]);
  const [datasets, setDatasets] = useState([]);
  const [tasks, setTasks] = useState([]);
  const [selectedProjectId, setSelectedProjectId] = useState(
    routeProjectId || activeProjectId || '',
  );

  // Bulk CSV task assignment state
  const [selectedDatasetIds, setSelectedDatasetIds] = useState([]);
  const [bulkAssigneeId, setBulkAssigneeId] = useState('');
  const [bulkPriority, setBulkPriority] = useState('MEDIUM');
  const [bulkDueLocal, setBulkDueLocal] = useState('');
  const [bulkNote, setBulkNote] = useState('');
  const [assigningBulk, setAssigningBulk] = useState(false);

  // Active task table controls
  const [statusFilter, setStatusFilter] = useState('');
  const [showRemoved, setShowRemoved] = useState(false);
  const [busyTaskId, setBusyTaskId] = useState('');
  const [rejectDraftById, setRejectDraftById] = useState({});
  const [rejectOpenId, setRejectOpenId] = useState('');

  // Custom Notification composer
  const [notifRecipients, setNotifRecipients] = useState([]);
  const [notifTitle, setNotifTitle] = useState('');
  const [notifMessage, setNotifMessage] = useState('');
  const [notifProjectId, setNotifProjectId] = useState('');
  const [sendingNotif, setSendingNotif] = useState(false);

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const { begin } = useLatestRequest();

  useEffect(() => {
    if (routeProjectId) {
      setSelectedProjectId(routeProjectId);
      selectProject(routeProjectId);
    }
  }, [routeProjectId, selectProject]);

  const loadWorkspaceData = useCallback(
    async ({ signal: externalSignal } = {}) => {
      if (!activeWorkspaceId) {
        setLoading(false);
        return;
      }
      const { signal, isCurrent, cleanup } = begin(externalSignal);
      setLoading(true);
      setError(null);
      try {
        const [projRes, memRes, taskRes] = await Promise.all([
          listWorkspaceProjects(activeWorkspaceId, { limit: 100, offset: 0 }, { signal }),
          listWorkspaceMembers(activeWorkspaceId, { limit: 100, offset: 0 }, { signal }),
          listWorkspaceTasks(
            activeWorkspaceId,
            {
              limit: 100,
              offset: 0,
              status: statusFilter || undefined,
              sort_by: 'created_at',
              sort_order: 'desc',
            },
            { signal },
          ),
        ]);
        if (!isCurrent()) {
          return;
        }
        const projItems = projRes.items || [];
        const memItems = (memRes.items || []).filter((m) => m.status === 'active');
        setProjects(projItems);
        setMembers(memItems);
        setTasks(taskRes.items || []);

        setSelectedProjectId((prev) => {
          if (prev && projItems.some((p) => p.id === prev)) {
            return prev;
          }
          const firstActive = projItems.find((p) => p.status === 'active') || projItems[0];
          return firstActive?.id || '';
        });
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
    [activeWorkspaceId, begin, statusFilter],
  );

  useEffect(() => {
    const controller = new AbortController();
    loadWorkspaceData({ signal: controller.signal });
    return () => controller.abort();
  }, [loadWorkspaceData]);

  useEffect(() => {
    if (!selectedProjectId) {
      setDatasets([]);
      setSelectedDatasetIds([]);
      return undefined;
    }
    const controller = new AbortController();
    listProjectDatasets(
      selectedProjectId,
      { status: 'active', limit: 100, offset: 0 },
      { signal: controller.signal },
    )
      .then((res) => {
        if (!controller.signal.aborted) {
          setDatasets(res.items || []);
          setSelectedDatasetIds([]);
        }
      })
      .catch(() => {
        if (!controller.signal.aborted) {
          setDatasets([]);
        }
      });
    return () => controller.abort();
  }, [selectedProjectId]);

  const visibleTasks = useMemo(() => {
    if (showRemoved || statusFilter === 'CANCELLED') {
      return tasks;
    }
    return tasks.filter((t) => t.status !== 'CANCELLED');
  }, [showRemoved, statusFilter, tasks]);

  const toggleDatasetSelection = (id) => {
    setSelectedDatasetIds((prev) =>
      prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id],
    );
  };

  const handleBulkAssign = async (e) => {
    e.preventDefault();
    if (!selectedProjectId || !bulkAssigneeId || selectedDatasetIds.length === 0 || assigningBulk) {
      return;
    }
    setAssigningBulk(true);
    setError(null);
    const chosen = datasets.filter((d) => selectedDatasetIds.includes(d.id));
    const dueIso = bulkDueLocal ? toUtcIsoFromLocalInput(bulkDueLocal) : null;
    try {
      const results = await Promise.allSettled(
        chosen.map((ds) =>
          createProjectTask(selectedProjectId, {
            title: `Review & Clean CSV: ${ds.name}`,
            description:
              bulkNote.trim() ||
              `Inspect, clean, and verify the "${ds.name}" CSV dataset.`,
            task_type: 'ANALYTICS',
            priority: bulkPriority,
            assignee_id: bulkAssigneeId,
            ...(dueIso ? { due_at: dueIso } : {}),
            resource_type: 'DATASET',
            resource_id: ds.id,
          }),
        ),
      );
      const okCount = results.filter((r) => r.status === 'fulfilled').length;
      const failCount = results.length - okCount;
      if (okCount > 0) {
        const assigneeName =
          members.find((m) => m.user_id === bulkAssigneeId)?.full_name || 'assignee';
        notifySuccess(
          'Bulk Tasks Assigned',
          `Assigned ${okCount} CSV dataset task(s) to ${assigneeName} and sent in-app alerts.`,
        );
        setSelectedDatasetIds([]);
        setBulkNote('');
        await Promise.all([loadWorkspaceData(), refreshNotifications({ silent: true })]);
      }
      if (failCount > 0) {
        notifyError('Partial Assignment Failure', `${failCount} task(s) could not be created.`);
      }
    } finally {
      setAssigningBulk(false);
    }
  };

  const handleInlineReassign = async (task, nextUserId) => {
    if (busyTaskId) {
      return;
    }
    setBusyTaskId(task.id);
    try {
      await assignTask(task.id, {
        assignee_id: nextUserId || null,
        expected_version: task.version_number,
      });
      notifySuccess('Task Reassigned', `Updated assignee for "${task.title}".`);
      await loadWorkspaceData();
    } catch (err) {
      notifyError('Reassign Failed', err.message);
    } finally {
      setBusyTaskId('');
    }
  };

  const handleApprove = async (task) => {
    if (busyTaskId) {
      return;
    }
    setBusyTaskId(task.id);
    try {
      await approveTask(task.id, {
        review_note: 'Approved from Tasks & Alerts Hub',
        expected_version: task.version_number,
      });
      notifySuccess('Task Approved', `"${task.title}" approved.`);
      await loadWorkspaceData();
    } catch (err) {
      notifyError('Approve Failed', err.message);
    } finally {
      setBusyTaskId('');
    }
  };

  const handleReject = async (task) => {
    const reason = (rejectDraftById[task.id] || '').trim();
    if (!reason) {
      notifyError('Reason Required', 'Enter a short rejection reason before rejecting.');
      return;
    }
    setBusyTaskId(task.id);
    try {
      await rejectTask(task.id, {
        rejection_reason: reason,
        expected_version: task.version_number,
      });
      setRejectOpenId('');
      setRejectDraftById((prev) => ({ ...prev, [task.id]: '' }));
      notifySuccess('Task Rejected', `Rework requested on "${task.title}".`);
      await loadWorkspaceData();
    } catch (err) {
      notifyError('Reject Failed', err.message);
    } finally {
      setBusyTaskId('');
    }
  };

  const handleRemoveTask = async (task) => {
    if (busyTaskId) {
      return;
    }
    setBusyTaskId(task.id);
    try {
      await cancelTask(task.id, {
        reason: 'Removed by admin',
        expected_version: task.version_number,
      });
      notifySuccess('Task Removed', `"${task.title}" removed from active queue.`);
      await loadWorkspaceData();
    } catch (err) {
      notifyError('Remove Failed', err.message);
    } finally {
      setBusyTaskId('');
    }
  };

  const toggleNotifRecipient = (uid) => {
    setNotifRecipients((prev) =>
      prev.includes(uid) ? prev.filter((id) => id !== uid) : [...prev, uid],
    );
  };

  const handleSendNotification = async (e) => {
    e.preventDefault();
    if (!activeWorkspaceId || notifRecipients.length === 0 || sendingNotif) {
      return;
    }
    setSendingNotif(true);
    setError(null);
    try {
      const res = await sendCustomNotification({
        workspace_id: activeWorkspaceId,
        recipient_user_ids: notifRecipients,
        title: notifTitle.trim(),
        message: notifMessage.trim(),
        ...(notifProjectId ? { project_id: notifProjectId } : {}),
      });
      setNotifTitle('');
      setNotifMessage('');
      setNotifRecipients([]);
      notifySuccess(
        'Custom Alert Sent',
        `Delivered notification to ${res.sent_count} team member(s).`,
      );
      await refreshNotifications({ silent: true });
    } catch (err) {
      setError(err);
      notifyError('Send Failed', err.message);
    } finally {
      setSendingNotif(false);
    }
  };

  if (!activeWorkspaceId) {
    return (
      <EmptyState
        title="No Workspace Selected"
        description="Select or create a workspace before assigning tasks or sending alerts."
        action={
          <Link to="/workspaces" className="btn btn-teal btn-sm">
            Go to Workspaces &amp; Team
          </Link>
        }
      />
    );
  }

  return (
    <div className="container-fluid px-0 d-flex flex-column gap-4">
      <PageHeader
        hero
        title="Tasks & Alerts Hub"
        subtitle={
          activeWorkspace
            ? `Bulk-assign CSV datasets, reassign or approve submissions, and message members inside "${activeWorkspace.name}".`
            : 'Coordinate team tasks and send direct in-app alerts.'
        }
      />

      <ErrorAlert error={error} onRetry={() => loadWorkspaceData()} />

      <div className="row g-4">
        {/* Bulk CSV-to-Person Task Assignment */}
        <div className="col-xl-7">
          <section className="surface-card p-3 h-100">
            <div className="d-flex flex-wrap justify-content-between align-items-center gap-2 mb-3">
              <div>
                <h2 className="h6 fw-bold mb-0">Bulk CSV-to-Person Assignment</h2>
                <div className="small text-secondary">
                  Multi-select CSV datasets and assign them all as tasks in one click.
                </div>
              </div>
              <select
                aria-label="Project for bulk assignment"
                className="form-select form-select-sm w-auto"
                value={selectedProjectId}
                onChange={(e) => {
                  setSelectedProjectId(e.target.value);
                  selectProject(e.target.value);
                }}
              >
                <option value="">Select project...</option>
                {projects.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </div>

            {datasets.length === 0 ? (
              <div className="surface-subtle p-3 small text-secondary text-center">
                No active CSV datasets in this project yet.{' '}
                {selectedProjectId && (
                  <Link to={`/projects/${selectedProjectId}/datasets/upload`}>Upload a CSV</Link>
                )}
              </div>
            ) : (
              <form onSubmit={handleBulkAssign} className="d-flex flex-column gap-3">
                <div className="d-flex flex-wrap align-items-center gap-2">
                  <button
                    type="button"
                    className="btn btn-outline-secondary btn-sm"
                    onClick={() => setSelectedDatasetIds(datasets.slice(0, 5).map((d) => d.id))}
                  >
                    First 5
                  </button>
                  <button
                    type="button"
                    className="btn btn-outline-secondary btn-sm"
                    onClick={() => setSelectedDatasetIds(datasets.map((d) => d.id))}
                  >
                    All ({datasets.length})
                  </button>
                  <button
                    type="button"
                    className="btn btn-outline-secondary btn-sm"
                    onClick={() => setSelectedDatasetIds([])}
                  >
                    Clear
                  </button>
                  <span className="small text-muted ms-auto font-mono">
                    {selectedDatasetIds.length} selected
                  </span>
                </div>

                <div
                  className="border rounded p-2"
                  style={{ maxHeight: 200, overflowY: 'auto' }}
                >
                  {datasets.map((ds) => {
                    const checked = selectedDatasetIds.includes(ds.id);
                    return (
                      <label
                        key={ds.id}
                        className="d-flex align-items-center gap-2 py-1 px-2 rounded small"
                        style={{
                          cursor: 'pointer',
                          background: checked ? 'var(--accent-primary-soft)' : 'transparent',
                        }}
                      >
                        <input
                          type="checkbox"
                          className="form-check-input mt-0"
                          checked={checked}
                          onChange={() => toggleDatasetSelection(ds.id)}
                        />
                        <span className="fw-medium text-truncate">{ds.name}</span>
                        <span className="ms-auto">
                          <StatusBadge status={ds.status} label={ds.status} />
                        </span>
                      </label>
                    );
                  })}
                </div>

                <div className="row g-2">
                  <div className="col-md-5">
                    <label htmlFor="bulk-assignee" className="form-label small fw-semibold mb-1">
                      Assign To <span className="text-danger">*</span>
                    </label>
                    <select
                      id="bulk-assignee"
                      required
                      className="form-select form-select-sm"
                      value={bulkAssigneeId}
                      onChange={(e) => setBulkAssigneeId(e.target.value)}
                    >
                      <option value="">Select team member...</option>
                      {members.map((m) => (
                        <option key={m.user_id} value={m.user_id}>
                          {m.full_name} ({m.workspace_role})
                        </option>
                      ))}
                    </select>
                  </div>
                  <div className="col-md-3">
                    <label htmlFor="bulk-priority" className="form-label small fw-semibold mb-1">
                      Priority
                    </label>
                    <select
                      id="bulk-priority"
                      className="form-select form-select-sm"
                      value={bulkPriority}
                      onChange={(e) => setBulkPriority(e.target.value)}
                    >
                      {TASK_PRIORITIES.map((p) => (
                        <option key={p.value} value={p.value}>
                          {p.label}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div className="col-md-4">
                    <label htmlFor="bulk-due" className="form-label small fw-semibold mb-1">
                      Due Date (optional)
                    </label>
                    <input
                      id="bulk-due"
                      type="datetime-local"
                      className="form-control form-control-sm"
                      value={bulkDueLocal}
                      onChange={(e) => setBulkDueLocal(e.target.value)}
                    />
                  </div>
                  <div className="col-12">
                    <input
                      type="text"
                      className="form-control form-control-sm"
                      placeholder="Optional task instructions for all selected CSVs..."
                      value={bulkNote}
                      onChange={(e) => setBulkNote(e.target.value)}
                    />
                  </div>
                </div>

                <div className="d-flex justify-content-end">
                  <button
                    type="submit"
                    className="btn btn-teal btn-sm fw-semibold"
                    disabled={
                      assigningBulk ||
                      !bulkAssigneeId ||
                      selectedDatasetIds.length === 0
                    }
                  >
                    {assigningBulk
                      ? 'Assigning CSV Tasks...'
                      : `Assign ${selectedDatasetIds.length || ''} Selected CSV${
                          selectedDatasetIds.length === 1 ? '' : 's'
                        } in 1 Click`}
                  </button>
                </div>
              </form>
            )}
          </section>
        </div>

        {/* Send Custom Notification Form */}
        <div className="col-xl-5">
          <section className="surface-card p-3 h-100">
            <h2 className="h6 fw-bold mb-1">Send Custom Notification</h2>
            <p className="small text-secondary mb-3">
              Send a direct in-app alert to selected workspace members (backed by{' '}
              <code>POST /api/v1/notifications/send</code>).
            </p>
            <form onSubmit={handleSendNotification} className="d-flex flex-column gap-2">
              <div className="d-flex justify-content-between align-items-center">
                <span className="small fw-semibold">Recipients *</span>
                <div className="d-flex gap-2">
                  <button
                    type="button"
                    className="btn btn-link btn-sm p-0 text-decoration-none"
                    onClick={() => setNotifRecipients(members.map((m) => m.user_id))}
                  >
                    Select All
                  </button>
                  <button
                    type="button"
                    className="btn btn-link btn-sm p-0 text-decoration-none"
                    onClick={() => setNotifRecipients([])}
                  >
                    Clear
                  </button>
                </div>
              </div>
              <div
                className="border rounded p-2"
                style={{ maxHeight: 118, overflowY: 'auto' }}
              >
                {members.map((m) => (
                  <label
                    key={m.user_id}
                    className="d-flex align-items-center gap-2 small py-1"
                    style={{ cursor: 'pointer' }}
                  >
                    <input
                      type="checkbox"
                      className="form-check-input mt-0"
                      checked={notifRecipients.includes(m.user_id)}
                      onChange={() => toggleNotifRecipient(m.user_id)}
                    />
                    <span className="fw-medium">{m.full_name}</span>
                    <span className="text-muted font-mono ms-auto" style={{ fontSize: '0.72rem' }}>
                      {m.email}
                    </span>
                  </label>
                ))}
              </div>
              <div>
                <label htmlFor="notif-project-scope" className="form-label small fw-semibold mb-1">
                  Project Scope (optional)
                </label>
                <select
                  id="notif-project-scope"
                  className="form-select form-select-sm"
                  value={notifProjectId}
                  onChange={(e) => setNotifProjectId(e.target.value)}
                >
                  <option value="">Workspace-wide</option>
                  {projects.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label htmlFor="notif-title" className="form-label small fw-semibold mb-1">
                  Title *
                </label>
                <input
                  id="notif-title"
                  type="text"
                  required
                  minLength={2}
                  maxLength={200}
                  className="form-control form-control-sm"
                  placeholder="e.g. Updated Q1 deadline"
                  value={notifTitle}
                  onChange={(e) => setNotifTitle(e.target.value)}
                />
              </div>
              <div>
                <label htmlFor="notif-message" className="form-label small fw-semibold mb-1">
                  Message *
                </label>
                <textarea
                  id="notif-message"
                  rows={3}
                  required
                  maxLength={2000}
                  className="form-control form-control-sm"
                  placeholder="Write a clear message for your team..."
                  value={notifMessage}
                  onChange={(e) => setNotifMessage(e.target.value)}
                />
              </div>
              <div className="d-flex justify-content-end mt-1">
                <button
                  type="submit"
                  className="btn btn-teal btn-sm fw-semibold"
                  disabled={
                    sendingNotif ||
                    notifRecipients.length === 0 ||
                    notifTitle.trim().length < 2 ||
                    !notifMessage.trim()
                  }
                >
                  {sendingNotif
                    ? 'Sending...'
                    : `Send Notification (${notifRecipients.length})`}
                </button>
              </div>
            </form>
          </section>
        </div>
      </div>

      {/* Team Tasks Queue with Inline Reassign, Approve/Reject & 1-click Remove */}
      <section className="surface-card p-3">
        <div className="d-flex flex-wrap justify-content-between align-items-center gap-2 mb-3">
          <h2 className="h6 fw-bold mb-0">Assigned Team Tasks ({visibleTasks.length})</h2>
          <div className="d-flex flex-wrap align-items-center gap-2">
            <select
              aria-label="Filter tasks by status"
              className="form-select form-select-sm w-auto"
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
            >
              <option value="">All active statuses</option>
              <option value="PENDING">Pending</option>
              <option value="IN_PROGRESS">In Progress</option>
              <option value="SUBMITTED">Submitted (Needs Review)</option>
              <option value="APPROVED">Approved</option>
              <option value="REJECTED">Rejected</option>
              <option value="CANCELLED">Removed</option>
            </select>
            <div className="form-check form-check-inline mb-0 small">
              <input
                id="show-removed-tasks"
                type="checkbox"
                className="form-check-input"
                checked={showRemoved}
                onChange={(e) => setShowRemoved(e.target.checked)}
              />
              <label htmlFor="show-removed-tasks" className="form-check-label">
                Show removed
              </label>
            </div>
          </div>
        </div>

        {loading && tasks.length === 0 ? (
          <LoadingSpinner label="Loading team tasks..." />
        ) : visibleTasks.length === 0 ? (
          <div className="surface-subtle p-4 text-center small text-secondary">
            No tasks match your current filters. Select CSV datasets above to assign work in 1 click.
          </div>
        ) : (
          <div className="table-scroll-container">
            <table className="table table-hover table-sm align-middle mb-0 small">
              <thead className="table-light">
                <tr>
                  <th>Task</th>
                  <th>Status</th>
                  <th>Priority</th>
                  <th>Assignee (Inline)</th>
                  <th>Due</th>
                  <th className="text-end">Actions</th>
                </tr>
              </thead>
              <tbody>
                {visibleTasks.map((task) => {
                  const busy = busyTaskId === task.id;
                  const canMutate = !['APPROVED', 'CANCELLED'].includes(task.status);
                  return (
                    <tr key={task.id}>
                      <td>
                        <Link to={`/tasks/${task.id}`} className="fw-semibold text-decoration-none">
                          {task.title}
                        </Link>
                        {task.resource_type === 'DATASET' && task.resource_id && (
                          <div className="text-muted">
                            <Link to={`/datasets/${task.resource_id}`} className="text-decoration-none">
                              Open CSV &rarr;
                            </Link>
                          </div>
                        )}
                      </td>
                      <td>
                        <StatusBadge status={task.status} label={formatTaskStatusLabel(task.status)} />
                      </td>
                      <td>
                        <StatusBadge status={task.priority} label={task.priority} />
                      </td>
                      <td>
                        <select
                          aria-label={`Assignee for ${task.title}`}
                          className="form-select form-select-sm"
                          style={{ minWidth: 155 }}
                          disabled={busy || !canMutate}
                          value={task.assignee_id || ''}
                          onChange={(e) => handleInlineReassign(task, e.target.value)}
                        >
                          <option value="">Unassigned</option>
                          {members.map((m) => (
                            <option key={m.user_id} value={m.user_id}>
                              {m.full_name}
                            </option>
                          ))}
                        </select>
                      </td>
                      <td className="text-secondary">
                        {task.due_at ? formatDateTime(task.due_at) : '—'}
                      </td>
                      <td className="text-end">
                        <div className="d-inline-flex flex-wrap justify-content-end gap-1">
                          {task.status === 'SUBMITTED' && (
                            <>
                              <button
                                type="button"
                                className="btn btn-success btn-sm"
                                disabled={busy}
                                onClick={() => handleApprove(task)}
                              >
                                Approve
                              </button>
                              <button
                                type="button"
                                className="btn btn-outline-warning btn-sm"
                                disabled={busy}
                                onClick={() =>
                                  setRejectOpenId((prev) => (prev === task.id ? '' : task.id))
                                }
                              >
                                Reject
                              </button>
                            </>
                          )}
                          {canMutate && (
                            <button
                              type="button"
                              className="btn btn-outline-danger btn-sm"
                              disabled={busy}
                              onClick={() => handleRemoveTask(task)}
                            >
                              Remove
                            </button>
                          )}
                        </div>
                        {rejectOpenId === task.id && (
                          <div className="d-flex gap-1 mt-1 justify-content-end">
                            <input
                              type="text"
                              className="form-control form-control-sm"
                              style={{ maxWidth: 200 }}
                              placeholder="Reason for rework..."
                              value={rejectDraftById[task.id] || ''}
                              onChange={(e) =>
                                setRejectDraftById((prev) => ({
                                  ...prev,
                                  [task.id]: e.target.value,
                                }))
                              }
                            />
                            <button
                              type="button"
                              className="btn btn-danger btn-sm"
                              disabled={busy}
                              onClick={() => handleReject(task)}
                            >
                              Confirm
                            </button>
                          </div>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
