import { useCallback, useEffect, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { isCanceledError } from '../../api/client';
import {
  addWorkspaceMember,
  getWorkspace,
  listWorkspaceMembers,
  listWorkspaceProjects,
  removeWorkspaceMember,
  updateWorkspace,
  updateWorkspaceMember,
} from '../../api/workspacesApi';
import { Breadcrumbs } from '../../components/Breadcrumbs';
import { DataTable } from '../../components/DataTable';
import { ErrorAlert } from '../../components/ErrorAlert';
import { LoadingSpinner } from '../../components/LoadingSpinner';
import { PageHeader } from '../../components/PageHeader';
import { PaginationControls } from '../../components/PaginationControls';
import { StatCard } from '../../components/StatCard';
import { StatusBadge } from '../../components/StatusBadge';
import { useAuth } from '../../context/AuthContext';
import { useToast } from '../../context/ToastContext';
import { useWorkspaceContext } from '../../context/WorkspaceContext';
import { useLatestRequest } from '../../hooks/useLatestRequest';
import { formatDateTime } from '../../utils/formatters';

export function WorkspaceDetailPage() {
  const { workspaceId } = useParams();
  const { user } = useAuth();
  const { selectWorkspace, refreshWorkspaces, refreshRoleContext } = useWorkspaceContext();
  const { notifySuccess, notifyError } = useToast();

  const [workspace, setWorkspace] = useState(null);
  const [members, setMembers] = useState([]);
  const [membersTotal, setMembersTotal] = useState(0);
  const [membersOffset, setMembersOffset] = useState(0);
  const [projects, setProjects] = useState([]);
  const [projectsTotal, setProjectsTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const { begin: beginLoad, cancel: cancelLoad } = useLatestRequest();

  // Workspace metadata edit
  const [editOpen, setEditOpen] = useState(false);
  const [editName, setEditName] = useState('');
  const [editDesc, setEditDesc] = useState('');
  const [editStatus, setEditStatus] = useState('active');
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState(null);

  // Add member form
  const [memberName, setMemberName] = useState('');
  const [memberEmail, setMemberEmail] = useState('');
  const [memberRole, setMemberRole] = useState('MEMBER');
  const [addingMember, setAddingMember] = useState(false);
  const [memberActionError, setMemberActionError] = useState(null);
  const [busyUserId, setBusyUserId] = useState('');

  useEffect(() => {
    setWorkspace(null);
    setMembers([]);
    setProjects([]);
    setMembersOffset(0);
    if (workspaceId) {
      selectWorkspace(workspaceId);
    }
  }, [workspaceId, selectWorkspace]);

  const loadWorkspaceData = useCallback(
    async ({ signal: externalSignal } = {}) => {
      if (!workspaceId) {
        cancelLoad();
        setLoading(false);
        return;
      }
      const { signal, isCurrent, cleanup } = beginLoad(externalSignal);
      setLoading(true);
      setError(null);
      try {
        const [wsRes, memRes, projRes] = await Promise.all([
          getWorkspace(workspaceId, { signal }),
          listWorkspaceMembers(workspaceId, { limit: 20, offset: membersOffset }, { signal }),
          listWorkspaceProjects(workspaceId, { limit: 10, offset: 0 }, { signal }),
        ]);
        if (!isCurrent()) {
          return;
        }
        setWorkspace(wsRes);
        setEditName(wsRes.name);
        setEditDesc(wsRes.description || '');
        setEditStatus(wsRes.status);
        setMembers(memRes.items || []);
        setMembersTotal(memRes.meta?.total ?? 0);
        setProjects(projRes.items || []);
        setProjectsTotal(projRes.meta?.total ?? 0);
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
    [beginLoad, cancelLoad, workspaceId, membersOffset],
  );

  useEffect(() => {
    const controller = new AbortController();
    loadWorkspaceData({ signal: controller.signal });
    return () => controller.abort();
  }, [loadWorkspaceData]);

  const handleSave = async (e) => {
    e.preventDefault();
    if (saving || !workspaceId) {
      return;
    }
    setSaving(true);
    setSaveError(null);
    try {
      const updated = await updateWorkspace(workspaceId, {
        name: editName.trim(),
        description: editDesc.trim() || null,
        status: editStatus,
      });
      setWorkspace(updated);
      setEditOpen(false);
      await refreshWorkspaces();
      notifySuccess('Workspace Updated', `Saved changes for "${updated.name}".`);
    } catch (err) {
      setSaveError(err);
      notifyError('Update Failed', err.message);
    } finally {
      setSaving(false);
    }
  };

  const handleAddMember = async (e) => {
    e.preventDefault();
    if (addingMember || !workspaceId || !memberEmail.trim()) {
      return;
    }
    setAddingMember(true);
    setMemberActionError(null);
    try {
      const added = await addWorkspaceMember(workspaceId, {
        email: memberEmail.trim(),
        ...(memberName.trim() ? { full_name: memberName.trim() } : {}),
        workspace_role: memberRole,
      });
      setMemberName('');
      setMemberEmail('');
      setMemberRole('MEMBER');
      notifySuccess('Member Added', `${added.full_name} joined as ${added.workspace_role}.`);
      await Promise.all([loadWorkspaceData(), refreshRoleContext()]);
    } catch (err) {
      setMemberActionError(err);
      notifyError('Unable to Add Member', err.message);
    } finally {
      setAddingMember(false);
    }
  };

  const handleRoleChange = async (member, nextRole) => {
    if (!workspaceId || busyUserId || member.workspace_role === nextRole) {
      return;
    }
    setBusyUserId(member.user_id);
    setMemberActionError(null);
    try {
      const updated = await updateWorkspaceMember(workspaceId, member.user_id, {
        workspace_role: nextRole,
      });
      setMembers((prev) =>
        prev.map((m) => (m.user_id === member.user_id ? updated : m)),
      );
      notifySuccess('Role Updated', `${member.full_name} is now ${updated.workspace_role}.`);
      await refreshRoleContext();
    } catch (err) {
      setMemberActionError(err);
      notifyError('Role Update Failed', err.message);
    } finally {
      setBusyUserId('');
    }
  };

  const handleRemoveMember = async (member) => {
    if (!workspaceId || busyUserId) {
      return;
    }
    setBusyUserId(member.user_id);
    setMemberActionError(null);
    try {
      await removeWorkspaceMember(workspaceId, member.user_id);
      notifySuccess('Member Removed', `Removed ${member.full_name} from workspace.`);
      await Promise.all([loadWorkspaceData(), refreshRoleContext()]);
    } catch (err) {
      setMemberActionError(err);
      notifyError('Remove Failed', err.message);
    } finally {
      setBusyUserId('');
    }
  };

  if (loading && !workspace) {
    return (
      <div className="surface-card p-4">
        <LoadingSpinner label="Loading workspace team..." />
      </div>
    );
  }

  return (
    <div className="container-fluid px-0">
      <Breadcrumbs
        items={[
          { label: 'Workspaces & Team', to: '/workspaces' },
          { label: workspace?.name || 'Workspace Details' },
        ]}
      />

      <PageHeader
        hero
        title={workspace?.name || 'Workspace Team'}
        subtitle={workspace?.description || 'Add team members, update OWNER/MEMBER roles inline, and manage workspace settings.'}
        badges={workspace && <StatusBadge status={workspace.status} label={workspace.status} />}
        actions={
          workspace && (
            <>
              <button
                type="button"
                className="btn btn-outline-light btn-sm"
                onClick={() => setEditOpen((prev) => !prev)}
              >
                {editOpen ? 'Cancel Edit' : 'Edit Workspace'}
              </button>
              <Link to={`/workspaces/${workspace.id}/projects`} className="btn btn-light btn-sm fw-semibold">
                Projects &amp; Roles
              </Link>
              <Link to="/tasks" className="btn btn-outline-light btn-sm">
                Tasks &amp; Alerts
              </Link>
            </>
          )
        }
      />

      <ErrorAlert error={error} onRetry={() => loadWorkspaceData()} />

      {workspace && editOpen && (
        <div className="surface-card p-3 mb-4">
          <h2 className="h6 fw-bold mb-3">Edit Workspace Settings</h2>
          <ErrorAlert title="Save Failed" error={saveError} />
          <form onSubmit={handleSave} className="row g-3">
            <div className="col-md-5">
              <label htmlFor="ws-edit-name" className="form-label small fw-semibold">
                Name
              </label>
              <input
                id="ws-edit-name"
                type="text"
                required
                minLength={2}
                maxLength={120}
                className="form-control form-control-sm"
                value={editName}
                onChange={(e) => setEditName(e.target.value)}
              />
            </div>
            <div className="col-md-3">
              <label htmlFor="ws-edit-status" className="form-label small fw-semibold">
                Status
              </label>
              <select
                id="ws-edit-status"
                className="form-select form-select-sm"
                value={editStatus}
                onChange={(e) => setEditStatus(e.target.value)}
              >
                <option value="active">Active</option>
                <option value="suspended">Suspended</option>
              </select>
            </div>
            <div className="col-md-4">
              <label htmlFor="ws-edit-desc" className="form-label small fw-semibold">
                Description
              </label>
              <input
                id="ws-edit-desc"
                type="text"
                maxLength={2000}
                className="form-control form-control-sm"
                value={editDesc}
                onChange={(e) => setEditDesc(e.target.value)}
              />
            </div>
            <div className="col-12 d-flex justify-content-end gap-2">
              <button
                type="button"
                className="btn btn-outline-secondary btn-sm"
                disabled={saving}
                onClick={() => setEditOpen(false)}
              >
                Cancel
              </button>
              <button type="submit" className="btn btn-teal btn-sm" disabled={saving}>
                {saving ? 'Saving...' : 'Save Changes'}
              </button>
            </div>
          </form>
        </div>
      )}

      {workspace && (
        <>
          <div className="row g-3 mb-4">
            <div className="col-md-4">
              <StatCard label="Workspace Slug" value={workspace.slug} subtitle="Unique tenant identifier" />
            </div>
            <div className="col-md-4">
              <StatCard
                label="Projects"
                value={projectsTotal}
                subtitle="Projects inside this workspace"
              />
            </div>
            <div className="col-md-4">
              <StatCard
                label="Team Members"
                value={membersTotal}
                subtitle={`Last updated ${formatDateTime(workspace.updated_at)}`}
              />
            </div>
          </div>

          <div className="surface-card p-3 mb-4">
            <h2 className="h6 fw-bold mb-2">Add Team Member</h2>
            <p className="small text-secondary mb-3">
              Add an existing account or create a new member entry by name and email.
            </p>
            <ErrorAlert title="Membership Error" error={memberActionError} />
            <form onSubmit={handleAddMember} className="row g-2 align-items-end">
              <div className="col-md-4">
                <label htmlFor="ws-member-name" className="form-label small fw-semibold mb-1">
                  Full Name
                </label>
                <input
                  id="ws-member-name"
                  type="text"
                  className="form-control form-control-sm"
                  placeholder="Jane Analyst"
                  value={memberName}
                  onChange={(e) => setMemberName(e.target.value)}
                />
              </div>
              <div className="col-md-4">
                <label htmlFor="ws-member-email" className="form-label small fw-semibold mb-1">
                  Email <span className="text-danger">*</span>
                </label>
                <input
                  id="ws-member-email"
                  type="email"
                  required
                  className="form-control form-control-sm"
                  placeholder="jane@company.com"
                  value={memberEmail}
                  onChange={(e) => setMemberEmail(e.target.value)}
                />
              </div>
              <div className="col-md-2">
                <label htmlFor="ws-member-role" className="form-label small fw-semibold mb-1">
                  Workspace Role
                </label>
                <select
                  id="ws-member-role"
                  className="form-select form-select-sm"
                  value={memberRole}
                  onChange={(e) => setMemberRole(e.target.value)}
                >
                  <option value="MEMBER">MEMBER</option>
                  <option value="OWNER">OWNER</option>
                </select>
              </div>
              <div className="col-md-2 d-grid">
                <button type="submit" className="btn btn-teal btn-sm" disabled={addingMember}>
                  {addingMember ? 'Adding...' : '+ Add Member'}
                </button>
              </div>
            </form>
          </div>

          <div className="row g-4">
            <div className="col-lg-7">
              <h2 className="h6 fw-bold mb-2">Workspace Members</h2>
              <DataTable
                loading={loading}
                rows={members}
                rowKey={(m) => m.id}
                emptyTitle="No workspace members listed"
                columns={[
                  {
                    key: 'full_name',
                    label: 'Member',
                    render: (m) => (
                      <div>
                        <div className="fw-semibold">{m.full_name}</div>
                        <div className="text-muted small font-mono">{m.email}</div>
                      </div>
                    ),
                  },
                  {
                    key: 'workspace_role',
                    label: 'Role',
                    render: (m) => (
                      <select
                        aria-label={`Workspace role for ${m.full_name}`}
                        className="form-select form-select-sm w-auto"
                        value={m.workspace_role}
                        disabled={busyUserId === m.user_id}
                        onChange={(e) => handleRoleChange(m, e.target.value)}
                      >
                        <option value="OWNER">OWNER</option>
                        <option value="MEMBER">MEMBER</option>
                      </select>
                    ),
                  },
                  {
                    key: 'status',
                    label: 'Status',
                    render: (m) => <StatusBadge status={m.status} label={m.status} />,
                  },
                  {
                    key: 'actions',
                    label: '',
                    headerClassName: 'text-end',
                    cellClassName: 'text-end',
                    render: (m) => (
                      <button
                        type="button"
                        className="btn btn-outline-danger btn-sm"
                        disabled={busyUserId === m.user_id || m.user_id === user?.id}
                        title={
                          m.user_id === user?.id
                            ? 'Cannot remove your own account'
                            : 'Remove from workspace'
                        }
                        onClick={() => handleRemoveMember(m)}
                      >
                        Remove
                      </button>
                    ),
                  },
                ]}
              />
              <PaginationControls
                total={membersTotal}
                limit={20}
                offset={membersOffset}
                onPageChange={setMembersOffset}
              />
            </div>

            <div className="col-lg-5">
              <div className="d-flex justify-content-between align-items-center mb-2">
                <h2 className="h6 fw-bold mb-0">Workspace Projects</h2>
                <Link to={`/workspaces/${workspace.id}/projects`} className="small text-decoration-none">
                  Open Projects &amp; Roles &rarr;
                </Link>
              </div>
              <DataTable
                loading={loading}
                rows={projects}
                emptyTitle="No projects yet"
                emptyDescription="Create a project to assign Admin, Editor, and Viewer roles."
                columns={[
                  {
                    key: 'name',
                    label: 'Project',
                    render: (p) => (
                      <div>
                        <Link to={`/projects/${p.id}`} className="fw-semibold text-decoration-none">
                          {p.name}
                        </Link>
                        <div className="text-muted small font-mono">{p.slug}</div>
                      </div>
                    ),
                  },
                  {
                    key: 'status',
                    label: 'Status',
                    render: (p) => <StatusBadge status={p.status} label={p.status} />,
                  },
                ]}
              />
            </div>
          </div>
        </>
      )}
    </div>
  );
}
