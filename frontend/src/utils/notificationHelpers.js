export const NOTIFICATION_TYPES = [
  { value: 'TASK_ASSIGNED', label: 'Task Assigned' },
  { value: 'TASK_REASSIGNED', label: 'Task Reassigned' },
  { value: 'TASK_UNASSIGNED', label: 'Task Unassigned' },
  { value: 'TASK_SUBMITTED', label: 'Submitted for Review' },
  { value: 'TASK_APPROVED', label: 'Task Approved' },
  { value: 'TASK_REJECTED', label: 'Task Rejected' },
  { value: 'TASK_COMMENT_ADDED', label: 'New Comment' },
  { value: 'TASK_DEADLINE_CHANGED', label: 'Deadline Changed' },
  { value: 'TASK_CANCELLED', label: 'Task Cancelled' },
  { value: 'TASK_DUE_SOON', label: 'Upcoming Deadline' },
  { value: 'TASK_OVERDUE', label: 'Overdue Task' },
  { value: 'ADMIN_MESSAGE', label: 'Admin Message' },
];

export function formatNotificationTypeLabel(type) {
  const match = NOTIFICATION_TYPES.find((item) => item.value === type);
  return match ? match.label : type || 'Notification';
}
