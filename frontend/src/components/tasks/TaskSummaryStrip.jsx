import { StatCard } from '../StatCard';
import { StatusBadge } from '../StatusBadge';

export function TaskSummaryStrip({ summary, loading = false }) {
  const s = summary || {
    total_tasks: loading ? '—' : 0,
    pending_tasks: loading ? '—' : 0,
    in_progress_tasks: loading ? '—' : 0,
    submitted_tasks: loading ? '—' : 0,
    approved_tasks: loading ? '—' : 0,
    rejected_tasks: loading ? '—' : 0,
    overdue_tasks: loading ? '—' : 0,
    due_soon_tasks: loading ? '—' : 0,
    cancelled_tasks: 0,
    completion_percentage: 0,
    due_soon_window_hours: 48,
  };

  return (
    <div className="row g-3 mb-4">
      <div className="col-6 col-md-3 col-xl">
        <StatCard
          label="Total Tasks"
          value={s.total_tasks}
          subtitle={`${s.cancelled_tasks ?? 0} cancelled excluded`}
        />
      </div>
      <div className="col-6 col-md-3 col-xl">
        <StatCard
          label="Pending"
          value={s.pending_tasks}
          badge={<StatusBadge status="pending" label="Queue" />}
        />
      </div>
      <div className="col-6 col-md-3 col-xl">
        <StatCard
          label="In Progress"
          value={s.in_progress_tasks}
          badge={<StatusBadge status="in_progress" label="Active" />}
        />
      </div>
      <div className="col-6 col-md-3 col-xl">
        <StatCard
          label="Awaiting Review"
          value={s.submitted_tasks}
          badge={<StatusBadge status="submitted" label="Submitted" />}
        />
      </div>
      <div className="col-6 col-md-3 col-xl">
        <StatCard
          label="Approved"
          value={s.approved_tasks}
          subtitle={`${Number(s.completion_percentage ?? 0).toFixed(1)}% complete`}
          badge={<StatusBadge status="approved" label="Done" />}
        />
      </div>
      <div className="col-6 col-md-3 col-xl">
        <StatCard
          label="Rejected"
          value={s.rejected_tasks}
          badge={<StatusBadge status="rejected" label="Rework" />}
        />
      </div>
      <div className="col-6 col-md-3 col-xl">
        <StatCard
          label="Overdue"
          value={s.overdue_tasks}
          badge={<StatusBadge status="error" label="Past Due" />}
        />
      </div>
      <div className="col-6 col-md-3 col-xl">
        <StatCard
          label="Due Soon"
          value={s.due_soon_tasks}
          subtitle={`Next ${s.due_soon_window_hours || 48}h`}
          badge={<StatusBadge status="warning" label="Soon" />}
        />
      </div>
    </div>
  );
}
