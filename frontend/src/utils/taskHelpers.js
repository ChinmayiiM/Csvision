export const TASK_STATUSES = [
  { value: 'PENDING', label: 'Pending' },
  { value: 'IN_PROGRESS', label: 'In Progress' },
  { value: 'SUBMITTED', label: 'Submitted' },
  { value: 'REJECTED', label: 'Rejected' },
  { value: 'APPROVED', label: 'Approved' },
  { value: 'CANCELLED', label: 'Cancelled' },
];

export const TASK_PRIORITIES = [
  { value: 'LOW', label: 'Low' },
  { value: 'MEDIUM', label: 'Medium' },
  { value: 'HIGH', label: 'High' },
  { value: 'URGENT', label: 'Urgent' },
];

export const TASK_TYPES = [
  { value: 'GENERAL', label: 'General' },
  { value: 'ANALYTICS', label: 'Analytics' },
];

export const TASK_RESOURCE_TYPES = [
  { value: 'DATASET', label: 'Dataset' },
  { value: 'DATASET_VERSION', label: 'Dataset Version' },
  { value: 'DASHBOARD', label: 'Dashboard' },
  { value: 'REPORT', label: 'Report / Export Job' },
];

export const TASK_EVENT_TYPES = [
  { value: 'TASK_CREATED', label: 'Task Created' },
  { value: 'TASK_UPDATED', label: 'Task / Progress Updated' },
  { value: 'TASK_ASSIGNED', label: 'Assignment Changed' },
  { value: 'TASK_PRIORITY_CHANGED', label: 'Priority Changed' },
  { value: 'TASK_DEADLINE_CHANGED', label: 'Deadline Changed' },
  { value: 'TASK_STATUS_CHANGED', label: 'Status Changed' },
  { value: 'TASK_SUBMITTED', label: 'Work Submitted' },
  { value: 'TASK_APPROVED', label: 'Approved' },
  { value: 'TASK_REJECTED', label: 'Rejected' },
  { value: 'TASK_CANCELLED', label: 'Cancelled' },
  { value: 'COMMENT_ADDED', label: 'Comment Added' },
  { value: 'COMMENT_UPDATED', label: 'Comment Edited' },
];

export const KANBAN_COLUMNS = [
  { key: 'PENDING', title: 'Pending', badgeStatus: 'pending' },
  { key: 'IN_PROGRESS', title: 'In Progress', badgeStatus: 'in_progress' },
  { key: 'SUBMITTED', title: 'Submitted', badgeStatus: 'submitted' },
  { key: 'REJECTED', title: 'Rejected', badgeStatus: 'rejected' },
  { key: 'APPROVED', title: 'Approved', badgeStatus: 'approved' },
];

export function formatTaskStatusLabel(status) {
  const found = TASK_STATUSES.find((s) => s.value === status);
  return found ? found.label : status || 'Unknown';
}

export function isEligibleActiveMember(member) {
  if (!member) {
    return false;
  }
  const membershipStatus = String(member.status || '').toLowerCase();
  const userStatus = String(member.user?.status ?? member.user_status ?? 'active').toLowerCase();
  return membershipStatus === 'active' && userStatus === 'active';
}

export function formatMemberOptionLabel(member) {
  if (!member) {
    return '';
  }
  const uid = member.user_id || member.user?.id || '';
  const name = member.full_name || member.user?.full_name || member.email || uid;
  const email = member.email || member.user?.email || '';
  const roleLabel = String(member.role || member.workspace_role || 'member').toUpperCase();
  return `${name} (${roleLabel})${email ? ` — ${email}` : ''}`;
}

export function getEligibleActiveMembers(members = []) {
  const seen = new Set();
  const result = [];
  members.forEach((member) => {
    if (!isEligibleActiveMember(member)) {
      return;
    }
    const uid = member.user_id || member.user?.id;
    if (!uid || seen.has(uid)) {
      return;
    }
    seen.add(uid);
    result.push({
      ...member,
      id: uid,
      label: formatMemberOptionLabel(member),
    });
  });
  return result;
}

export function isTaskDueSoon(task, hoursWindow = 48) {
  if (!task?.due_at || !task?.is_active || task?.is_overdue) {
    return false;
  }
  const dueMs = new Date(task.due_at).getTime();
  if (Number.isNaN(dueMs)) {
    return false;
  }
  const nowMs = Date.now();
  return dueMs >= nowMs && dueMs <= nowMs + hoursWindow * 3600 * 1000;
}

export function toUtcIsoFromLocalInput(localValue) {
  if (!localValue) {
    return null;
  }
  const date = new Date(localValue);
  if (Number.isNaN(date.getTime())) {
    return null;
  }
  return date.toISOString();
}

export function toLocalInputFromIso(isoString) {
  if (!isoString) {
    return '';
  }
  const d = new Date(isoString);
  if (Number.isNaN(d.getTime())) {
    return '';
  }
  const pad = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function getResourceLinkTarget(task) {
  if (!task?.resource_type || !task?.resource_id) {
    return null;
  }
  if (task.resource_type === 'DATASET') {
    return `/datasets/${task.resource_id}`;
  }
  if (task.resource_type === 'DATASET_VERSION') {
    const dsId = task.resource_metadata?.dataset_id;
    return dsId ? `/datasets/${dsId}/versions` : null;
  }
  if (task.resource_type === 'DASHBOARD') {
    return `/dashboards/${task.resource_id}/view`;
  }
  return null;
}

export function isOptimisticConflict(error) {
  return (
    error?.status === 409 &&
    (error?.code === 'OPTIMISTIC_LOCK_CONFLICT' ||
      error?.details?.code === 'OPTIMISTIC_LOCK_CONFLICT')
  );
}

export function summarizeTaskActivityEvent(event) {
  const details = event?.details || {};
  switch (event?.event_type) {
    case 'TASK_CREATED':
      return `Created ${details.task_type || 'GENERAL'} task (${details.priority || 'MEDIUM'} priority)`;
    case 'TASK_ASSIGNED':
      return details.to_assignee_id
        ? `Assigned task (${details.note || 'reassignment'})`
        : 'Cleared task assignee';
    case 'TASK_PRIORITY_CHANGED':
      return `Priority ${details.from_priority || '?'} -> ${details.to_priority || '?'}`;
    case 'TASK_DEADLINE_CHANGED':
      return details.to_due_at ? 'Updated task deadline' : 'Cleared task deadline';
    case 'TASK_STATUS_CHANGED':
      return `Status ${event.from_status || '?'} -> ${event.to_status || '?'}${
        details.progress_percent != null ? ` (${details.progress_percent}%)` : ''
      }`;
    case 'TASK_UPDATED':
      if (details.progress_percent) {
        return `Progress ${details.progress_percent.from}% -> ${details.progress_percent.to}%${
          details.note ? ` — ${details.note}` : ''
        }`;
      }
      return 'Updated task configuration';
    case 'TASK_SUBMITTED':
      return `Submitted completed work (${details.progress_percent ?? 100}%)${
        details.submission_note ? ` — ${details.submission_note}` : ''
      }`;
    case 'TASK_APPROVED':
      return `Approved submission${details.review_note ? ` — ${details.review_note}` : ''}`;
    case 'TASK_REJECTED':
      return `Rejected submission: ${details.rejection_reason || 'Reason recorded'}`;
    case 'TASK_CANCELLED':
      return `Cancelled task${details.reason ? `: ${details.reason}` : ''}`;
    case 'COMMENT_ADDED':
      return `Added comment${
        details.progress_percent != null ? ` (progress ${details.progress_percent}%)` : ''
      }`;
    case 'COMMENT_UPDATED':
      return 'Edited own comment';
    default:
      return event?.event_type || 'Task event';
  }
}
