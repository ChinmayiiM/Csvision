import { useCallback, useEffect, useMemo, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { isCanceledError } from '../../api/client';
import { listProjectDatasets } from '../../api/datasetsApi';
import {
  addProjectMember,
  archiveProject,
  getProject,
  listProjectMembers,
  removeProjectMember,
  updateProject,
  updateProjectMember,
} from '../../api/projectsApi';
import { listWorkspaceMembers } from '../../api/workspacesApi';
import { Breadcrumbs } from '../../components/Breadcrumbs';
import { ConfirmDialog } from '../../components/ConfirmDialog';
import { DataTable } from '../../components/DataTable';
import { ErrorAlert } from '../../components/ErrorAlert';
import { LoadingSpinner } from '../../components/LoadingSpinner';
import { PageHeader } from '../../components/PageHeader';
import { StatCard } from '../../components/StatCard';
import { StatusBadge } from '../../components/StatusBadge';
import { useToast } from '../../context/ToastContext';
import { useWorkspaceContext } from '../../context/WorkspaceContext';
import { useLatestRequest } from '../../hooks/useLatestRequest';
import { formatDateTime } from '../../utils/formatters';

export function ProjectDetailPage() {
  const { projectId } = useParams();
  const { isAdmin, isViewer, selectProject, selectWorkspace, refreshRoleContext } =
    useWorkspaceContext();
  const { notifySuccess, notifyError } = useToast();

  const [project, setProject] = useState(null);
  const [members, setMembers] = useState([]);
  const [membersTotal, setMembersTotal] = useState(0);
  const [workspaceMembers, setWorkspaceMembers] = useState([]);
  const [recentDatasets, setRecentDatasets] = useState([]);
  const [datasetTotal, setDatasetTotal] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const { begin: beginLoad, cancel: cancelLoad } = useLatestRequest();

  const [editOpen, setEditOpen] = useState(false);
  const [editName, setEditName] = useState('');
  const [editDesc, setEditDesc] = useState('');
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState(null);

  const [confirmArchiveOpen, setConfirmArchiveOpen] = useState(false);
  const [archiving, setArchiving] = useState(false);

  // Project role assignment state (Admin only)
  const [assignUserId, setAssignUserId] = useState('');
  const [assignRole, setAssignRole] = useState('EDITOR');
  const [assigning, setAssigning] = useState(false);
  const [roleError, setRoleError] = useState(null);
  const [busyMemberId, setBusyMemberId] = useState('');

  const loadProject = useCallback(
    async ({ signal: externalSignal } = {}) => {
      if (!projectId) {
        cancelLoad();
        setLoading(false);
        return;
      }
      const { signal, isCurrent, cleanup } = beginLoad(externalSignal);
      setLoading(true);
      setError(null);
      try {
        const [projData, membersData, datasetsData] = await Promise.all([
          getProject(projectId, { signal }),
          listProjectMembers(projectId, { limit: 50, offset: 0 }, { signal }),
          listProjectDatasets(projectId, { limit: 6, offset: 0 }, { signal }),
        ]);
        if (!isCurrent()) {
          return;
        }
        setProject(projData);
        setEditName(projData.name);
        setEditDesc(projData.description || '');
        setMembers(membersData.items || []);
        setMembersTotal(membersData.meta?.total ?? 0);
        setRecentDatasets(datasetsData.items || []);
        setDatasetTotal(datasetsData.meta?.total ?? 0);

        if (projData.workspace_id) {
          selectWorkspace(projData.workspace_id);
          const wsMemRes = await listWorkspaceMembers(
            projData.workspace_id,
            { limit: 100, offset: 0 },
            { signal },
          ).catch(() => null);
          if (isCurrent() && wsMemRes) {
            setWorkspaceMembers(wsMemRes.items || []);
          }
        }
        selectProject(projData.id);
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
    [beginLoad, cancelLoad, projectId, selectProject, selectWorkspace],
  );

  useEffect(() => {
    const controller = new AbortController();
    loadProject({ signal: controller.signal });
    return () => controller.abort();
  }, [loadProject]);

  const unassignedMembers = useMemo(() => {
    const assigned = new Set(members.map((m) => m.user_id));
    return workspaceMembers.filter(
      (wm) => wm.status === 'active' && !assigned.has(wm.user_id),
    );
  }, [members, workspaceMembers]);

  const handleSave = async (e) => {
    e.preventDefault();
    if (saving || !projectId) {
      return;
    }
    setSaving(true);
    setSaveError(null);
    try {
      const updated = await updateProject(projectId, {
        name: editName.trim(),
        description: editDesc.trim() || null,
      });
      setProject(updated);
      setEditOpen(false);
      notifySuccess('Project Updated', `Saved settings for "${updated.name}".`);
    } catch (err) {
      setSaveError(err);
      notifyError('Unable to Update Project', err.message);
    } finally {
      setSaving(false);
    }
  };

  const handleArchiveToggle = async () => {
    if (archiving || !project) {
      return;
    }
    setArchiving(true);
    try {
      const updated =
        project.status === 'active'
          ? await archiveProject(project.id)
          : await updateProject(project.id, { status: 'active' });
      setProject(updated);
      setConfirmArchiveOpen(false);
      notifySuccess(
        updated.status === 'archived' ? 'Project Archived' : 'Project Restored',
        `"${updated.name}" status is now ${updated.status}.`,
      );
    } catch (err) {
      notifyError('Lifecycle Change Failed', err.message);
    } finally {
      setArchiving(false);
    }
  };

  const handleAssignMember = async (e) => {
    e.preventDefault();
    if (!projectId || !assignUserId || assigning) {
      return;
    }
    setAssigning(true);
    setRoleError(null);
    try {
      const added = await addProjectMember(projectId, {
        user_id: assignUserId,
        role: assignRole,
      });
      setAssignUserId('');
      notifySuccess('Role Assigned', `${added.full_name} added as ${added.role}.`);
      await Promise.all([loadProject(), refreshRoleContext()]);
    } catch (err) {
      setRoleError(err);
      notifyError('Assignment Failed', err.message);
    } finally {
      setAssigning(false);
    }
  };

  const handleMemberRoleChange = async (member, nextRole) => {
    if (!projectId || busyMemberId || member.role === nextRole) {
      return;
    }
    setBusyMemberId(member.user_id);
    setRoleError(null);
    try {
      const updated = await updateProjectMember(projectId, member.user_id, {
        role: nextRole,
      });
      setMembers((prev) =>
        prev.map((m) => (m.user_id === member.user_id ? updated : m)),
      );
      notifySuccess('Role Updated', `${member.full_name} is now ${updated.role}.`);
      await refreshRoleContext();
    } catch (err) {
      setRoleError(err);
      notifyError('Role Update Failed', err.message);
    } finally {
      setBusyMemberId('');
    }
  };

  const handleRemoveMember = async (member) => {
    if (!projectId || busyMemberId) {
      return;
    }
    setBusyMemberId(member.user_id);
    setRoleError(null);
    try {
      await removeProjectMember(projectId, member.user_id);
      notifySuccess('Member Removed', `${member.full_name} removed from project.`);
      await Promise.all([loadProject(), refreshRoleContext()]);
    } catch (err) {
      setRoleError(err);
      notifyError('Remove Failed', err.message);
    } finally {
      setBusyMemberId('');
    }
  };

  if (loading && !project) {
    return (
      <div className="surface-card p-4">
        <LoadingSpinner label="Loading project workspace..." />
      </div>
    );
  }

  return (
    <div className="container-fluid px-0">
      <Breadcrumbs
        items={[
          { label: isAdmin ? 'Projects & Roles' : 'Projects', to: '/projects' },
          { label: project?.name || 'Project Details' },
        ]}
      />

      <PageHeader
        hero
        title={project?.name || 'Project Details'}
        subtitle={
          project?.description ||
          (isAdmin
            ? 'Assign team members as ADMIN, EDITOR, or VIEWER and manage datasets & dashboards.'
            : 'Project overview, datasets, and dashboards.')
        }
        badges={
          <>
            {project && <StatusBadge status={project.status} label={project.status} />}
            {isViewer && <span className="readonly-badge">Read-Only</span>}
          </>
        }
        actions={
          project && (
            <>
              {!isViewer && project.status === 'active' && (
                <Link
                  to={`/projects/${project.id}/datasets/upload`}
                  className="btn btn-light btn-sm fw-semibold"
                >
                  + Upload CSV
                </Link>
              )}
              {!isViewer && (
                <Link
                  to={`/projects/${project.id}/datasets`}
                  className="btn btn-outline-light btn-sm"
                >
                  CSV Datasets
                </Link>
              )}
              <Link
                to={`/projects/${project.id}/dashboards`}
                className={isViewer ? 'btn btn-dark btn-sm' : 'btn btn-outline-light btn-sm'}
              >
                Dashboards
              </Link>
              {isAdmin && (
                <>
                  <Link
                    to={`/projects/${project.id}/tasks`}
                    className="btn btn-outline-light btn-sm"
                  >
                    Tasks &amp; Alerts
                  </Link>
                  <button
                    type="button"
                    className="btn btn-outline-light btn-sm"
                    disabled={project.status === 'archived'}
                    onClick={() => setEditOpen((prev) => !prev)}
                  >
                    {editOpen ? 'Cancel Edit' : 'Edit'}
                  </button>
                  <button
                    type="button"
                    className="btn btn-outline-light btn-sm"
                    onClick={() => setConfirmArchiveOpen(true)}
                  >
                    {project.status === 'active' ? 'Archive Project' : 'Restore Project'}
                  </button>
                </>
              )}
            </>
          )
        }
      />

      <ErrorAlert error={error} onRetry={() => loadProject()} />

      {isAdmin && project && editOpen && (
        <div className="surface-card p-3 mb-4">
          <h2 className="h6 fw-bold mb-3">Edit Project Details</h2>
          <ErrorAlert title="Save Failed" error={saveError} />
          <form onSubmit={handleSave} className="row g-3">
            <div className="col-md-5">
              <label htmlFor="proj-edit-name" className="form-label small fw-semibold">
                Name
              </label>
              <input
                id="proj-edit-name"
                type="text"
                required
                minLength={2}
                maxLength={150}
                className="form-control form-control-sm"
                value={editName}
                onChange={(e) => setEditName(e.target.value)}
              />
            </div>
            <div className="col-md-7">
              <label htmlFor="proj-edit-desc" className="form-label small fw-semibold">
                Description
              </label>
              <input
                id="proj-edit-desc"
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

      {project && (
        <>
          <div className="row g-3 mb-4">
            <div className="col-md-4">
              <StatCard label="Project Slug" value={project.slug} subtitle="Workspace-unique identifier" />
            </div>
            <div className="col-md-4">
              <StatCard
                label="CSV Datasets"
                value={datasetTotal ?? '—'}
                subtitle="Datasets persisted in this project"
              />
            </div>
            <div className="col-md-4">
              <StatCard
                label="Assigned Members"
                value={membersTotal}
                subtitle={`Created ${formatDateTime(project.created_at)}`}
              />
            </div>
          </div>

          <div className="row g-4">
            <div className={isViewer ? 'col-12' : 'col-lg-7'}>
              <div className="d-flex justify-content-between align-items-center mb-2">
                <h2 className="h6 fw-bold mb-0">Project Roles &amp; Members</h2>
              </div>

              {isAdmin && (
                <div className="surface-card p-3 mb-3">
                  <div className="small fw-bold mb-2">Assign Workspace Member to Project</div>
                  <ErrorAlert title="Role Assignment Error" error={roleError} />
                  {unassignedMembers.length === 0 ? (
                    <div className="small text-muted">
                      All active workspace members are already assigned to this project. Add new
                      people in <Link to={`/workspaces/${project.workspace_id}`}>Workspaces &amp; Team</Link>.
                    </div>
                  ) : (
                    <form onSubmit={handleAssignMember} className="row g-2 align-items-end">
                      <div className="col-sm-6">
                        <label htmlFor="proj-assign-user" className="form-label small fw-semibold mb-1">
                          Workspace Member
                        </label>
                        <select
                          id="proj-assign-user"
                          required
                          className="form-select form-select-sm"
                          value={assignUserId}
                          onChange={(e) => setAssignUserId(e.target.value)}
                        >
                          <option value="">Select member...</option>
                          {unassignedMembers.map((wm) => (
                            <option key={wm.user_id} value={wm.user_id}>
                              {wm.full_name} ({wm.email})
                            </option>
                          ))}
                        </select>
                      </div>
                      <div className="col-sm-3">
                        <label htmlFor="proj-assign-role" className="form-label small fw-semibold mb-1">
                          Role
                        </label>
                        <select
                          id="proj-assign-role"
                          className="form-select form-select-sm"
                          value={assignRole}
                          onChange={(e) => setAssignRole(e.target.value)}
                        >
                          <option value="ADMIN">ADMIN</option>
                          <option value="EDITOR">EDITOR</option>
                          <option value="VIEWER">VIEWER</option>
                        </select>
                      </div>
                      <div className="col-sm-3 d-grid">
                        <button
                          type="submit"
                          className="btn btn-teal btn-sm"
                          disabled={assigning || !assignUserId}
                        >
                          {assigning ? 'Assigning...' : '+ Assign Role'}
                        </button>
                      </div>
                    </form>
                  )}
                </div>
              )}

              <DataTable
                loading={loading}
                rows={members}
                emptyTitle="No explicit project members"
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
                    key: 'role',
                    label: 'Project Role',
                    render: (m) =>
                      isAdmin ? (
                        <select
                          aria-label={`Project role for ${m.full_name}`}
                          className="form-select form-select-sm w-auto"
                          value={m.role}
                          disabled={busyMemberId === m.user_id}
                          onChange={(e) => handleMemberRoleChange(m, e.target.value)}
                        >
                          <option value="ADMIN">ADMIN</option>
                          <option value="EDITOR">EDITOR</option>
                          <option value="VIEWER">VIEWER</option>
                        </select>
                      ) : (
                        <StatusBadge status={m.role} label={m.role} />
                      ),
                  },
                  {
                    key: 'status',
                    label: 'Status',
                    render: (m) => <StatusBadge status={m.status} label={m.status} />,
                  },
                  ...(isAdmin
                    ? [
                        {
                          key: 'actions',
                          label: '',
                          headerClassName: 'text-end',
                          cellClassName: 'text-end',
                          render: (m) => (
                            <button
                              type="button"
                              className="btn btn-outline-danger btn-sm"
                              disabled={busyMemberId === m.user_id}
                              onClick={() => handleRemoveMember(m)}
                            >
                              Remove
                            </button>
                          ),
                        },
                      ]
                    : []),
                ]}
              />
            </div>

            {!isViewer && (
              <div className="col-lg-5">
                <div className="d-flex justify-content-between align-items-center mb-2">
                  <h2 className="h6 fw-bold mb-0">Recent CSV Datasets</h2>
                  <Link
                    to={`/projects/${project.id}/datasets`}
                    className="small text-decoration-none"
                  >
                    View All &rarr;
                  </Link>
                </div>
                <DataTable
                  loading={loading}
                  rows={recentDatasets}
                  emptyTitle="No datasets uploaded yet"
                  emptyDescription="Upload a CSV file to inspect schema, quality, and clean data."
                  columns={[
                    {
                      key: 'name',
                      label: 'Dataset',
                      render: (ds) => (
                        <Link to={`/datasets/${ds.id}`} className="fw-semibold text-decoration-none">
                          {ds.name}
                        </Link>
                      ),
                    },
                    {
                      key: 'status',
                      label: 'Status',
                      render: (ds) => <StatusBadge status={ds.status} label={ds.status} />,
                    },
                  ]}
                />
              </div>
            )}
          </div>
        </>
      )}

      {isAdmin && (
        <ConfirmDialog
          open={confirmArchiveOpen}
          title={project?.status === 'active' ? 'Archive Project?' : 'Restore Project?'}
          message={
            project?.status === 'active'
              ? `Archiving "${project?.name}" preserves all datasets, versions, and audit logs while blocking new uploads or mutations.`
              : `Restoring "${project?.name}" returns it to active status so datasets and workflows can resume.`
          }
          consequences={
            project?.status === 'active'
              ? [
                  'Uploaded datasets and immutable Parquet artifacts remain preserved.',
                  'CSV uploads, cleaning, and configuration mutations will be blocked until restored.',
                ]
              : ['Project returns to active operation for authorized members.']
          }
          confirmLabel={project?.status === 'active' ? 'Archive Project' : 'Restore Project'}
          confirmVariant={project?.status === 'active' ? 'danger' : 'primary'}
          loading={archiving}
          onConfirm={handleArchiveToggle}
          onCancel={() => setConfirmArchiveOpen(false)}
        />
      )}
    </div>
  );
}
