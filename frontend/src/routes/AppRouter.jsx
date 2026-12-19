import { lazy, Suspense } from 'react';
import { Navigate, Route, Routes } from 'react-router-dom';
import { ProtectedRoute } from '../components/auth/ProtectedRoute';
import { LoadingSpinner } from '../components/LoadingSpinner';
import { ToastContainer } from '../components/ToastContainer';
import { AuthProvider } from '../context/AuthContext';
import { NotificationProvider } from '../context/NotificationContext';
import { ToastProvider } from '../context/ToastContext';
import { useWorkspaceContext, WorkspaceProvider } from '../context/WorkspaceContext';
import { AppShell } from '../layouts/AppShell';
import { NotFoundPage } from '../pages/NotFoundPage';
import { AcceptInvitationPage } from '../pages/auth/AcceptInvitationPage';
import { ForgotPasswordPage } from '../pages/auth/ForgotPasswordPage';
import { LoginPage } from '../pages/auth/LoginPage';
import { RegisterPage } from '../pages/auth/RegisterPage';
import { ResetPasswordPage } from '../pages/auth/ResetPasswordPage';
import { ProjectDetailPage } from '../pages/projects/ProjectDetailPage';
import { ProjectsPage } from '../pages/projects/ProjectsPage';
import { WorkspaceDetailPage } from '../pages/workspaces/WorkspaceDetailPage';
import { WorkspacesPage } from '../pages/workspaces/WorkspacesPage';

const DatasetsPage = lazy(() =>
  import('../pages/datasets/DatasetsPage').then((m) => ({ default: m.DatasetsPage })),
);
const CsvUploadPage = lazy(() =>
  import('../pages/datasets/CsvUploadPage').then((m) => ({ default: m.CsvUploadPage })),
);
const DatasetWorkspacePage = lazy(() =>
  import('../pages/datasets/DatasetWorkspacePage').then((m) => ({
    default: m.DatasetWorkspacePage,
  })),
);
const DashboardsPage = lazy(() =>
  import('../pages/dashboards/DashboardsPage').then((m) => ({ default: m.DashboardsPage })),
);
const DashboardDetailPage = lazy(() =>
  import('../pages/dashboards/DashboardDetailPage').then((m) => ({
    default: m.DashboardDetailPage,
  })),
);
const DashboardBuilderPage = lazy(() =>
  import('../pages/dashboards/DashboardBuilderPage').then((m) => ({
    default: m.DashboardBuilderPage,
  })),
);
const DashboardViewerPage = lazy(() =>
  import('../pages/dashboards/DashboardViewerPage').then((m) => ({
    default: m.DashboardViewerPage,
  })),
);
const DashboardSharingPage = lazy(() =>
  import('../pages/dashboards/DashboardSharingPage').then((m) => ({
    default: m.DashboardSharingPage,
  })),
);
const PublicSharedDashboardPage = lazy(() =>
  import('../pages/sharing/PublicSharedDashboardPage').then((m) => ({
    default: m.PublicSharedDashboardPage,
  })),
);
const TasksAlertsHubPage = lazy(() =>
  import('../pages/tasks/TasksAlertsHubPage').then((m) => ({ default: m.TasksAlertsHubPage })),
);
const MyTasksPage = lazy(() =>
  import('../pages/tasks/MyTasksPage').then((m) => ({ default: m.MyTasksPage })),
);
const TaskDetailPage = lazy(() =>
  import('../pages/tasks/TaskDetailPage').then((m) => ({ default: m.TaskDetailPage })),
);
const NotificationsPage = lazy(() =>
  import('../pages/notifications/NotificationsPage').then((m) => ({
    default: m.NotificationsPage,
  })),
);

function RoleLandingRedirect() {
  const { effectiveRole, roleResolved, loading } = useWorkspaceContext();
  if (loading || !roleResolved) {
    return (
      <div className="surface-card p-4">
        <LoadingSpinner label="Preparing your role workspace..." />
      </div>
    );
  }
  const target = effectiveRole === 'ADMIN' ? '/projects' : '/tasks/my';
  return <Navigate to={target} replace />;
}

function AdminOnlyRoute({ children }) {
  const { effectiveRole, roleResolved, loading } = useWorkspaceContext();
  if (loading || !roleResolved) {
    return (
      <div className="surface-card p-4">
        <LoadingSpinner label="Verifying access..." />
      </div>
    );
  }
  if (effectiveRole !== 'ADMIN') {
    return <Navigate to="/tasks/my" replace />;
  }
  return children;
}

function EditorOrAdminRoute({ children }) {
  const { effectiveRole, roleResolved, loading } = useWorkspaceContext();
  if (loading || !roleResolved) {
    return (
      <div className="surface-card p-4">
        <LoadingSpinner label="Verifying access..." />
      </div>
    );
  }
  if (effectiveRole === 'VIEWER') {
    return <Navigate to="/tasks/my" replace />;
  }
  return children;
}

function TenantApplicationRoutes() {
  return (
    <WorkspaceProvider>
      <NotificationProvider>
        <AppShell>
          <Suspense
            fallback={
              <div className="surface-card p-4">
                <LoadingSpinner label="Loading workspace module..." />
              </div>
            }
          >
            <Routes>
              <Route path="/" element={<RoleLandingRedirect />} />

              {/* Admin Workspaces & Team */}
              <Route
                path="/workspaces"
                element={
                  <AdminOnlyRoute>
                    <WorkspacesPage />
                  </AdminOnlyRoute>
                }
              />
              <Route
                path="/workspaces/:workspaceId"
                element={
                  <AdminOnlyRoute>
                    <WorkspaceDetailPage />
                  </AdminOnlyRoute>
                }
              />
              <Route
                path="/workspaces/:workspaceId/projects"
                element={
                  <AdminOnlyRoute>
                    <ProjectsPage />
                  </AdminOnlyRoute>
                }
              />

              {/* Projects & Roles */}
              <Route path="/projects" element={<ProjectsPage />} />
              <Route path="/projects/:projectId" element={<ProjectDetailPage />} />

              {/* CSV Datasets & Edit/Clean Studio */}
              <Route
                path="/projects/:projectId/datasets"
                element={
                  <EditorOrAdminRoute>
                    <DatasetsPage />
                  </EditorOrAdminRoute>
                }
              />
              <Route
                path="/projects/:projectId/datasets/upload"
                element={
                  <EditorOrAdminRoute>
                    <CsvUploadPage />
                  </EditorOrAdminRoute>
                }
              />
              <Route
                path="/datasets"
                element={
                  <EditorOrAdminRoute>
                    <DatasetsPage />
                  </EditorOrAdminRoute>
                }
              />
              <Route
                path="/datasets/:datasetId"
                element={
                  <EditorOrAdminRoute>
                    <DatasetWorkspacePage />
                  </EditorOrAdminRoute>
                }
              />
              <Route
                path="/datasets/:datasetId/:tab"
                element={
                  <EditorOrAdminRoute>
                    <DatasetWorkspacePage />
                  </EditorOrAdminRoute>
                }
              />

              {/* Dashboards (Live Viewer accessible to all roles; Builder/Sharing hidden for Viewers) */}
              <Route path="/projects/:projectId/dashboards" element={<DashboardsPage />} />
              <Route path="/dashboards" element={<DashboardsPage />} />
              <Route path="/dashboards/:dashboardId/view" element={<DashboardViewerPage />} />
              <Route
                path="/dashboards/:dashboardId"
                element={
                  <EditorOrAdminRoute>
                    <DashboardDetailPage />
                  </EditorOrAdminRoute>
                }
              />
              <Route
                path="/dashboards/:dashboardId/builder"
                element={
                  <EditorOrAdminRoute>
                    <DashboardBuilderPage />
                  </EditorOrAdminRoute>
                }
              />
              <Route
                path="/dashboards/:dashboardId/sharing"
                element={
                  <EditorOrAdminRoute>
                    <DashboardSharingPage />
                  </EditorOrAdminRoute>
                }
              />

              {/* Tasks & Alerts */}
              <Route
                path="/tasks"
                element={
                  <AdminOnlyRoute>
                    <TasksAlertsHubPage />
                  </AdminOnlyRoute>
                }
              />
              <Route
                path="/projects/:projectId/tasks"
                element={
                  <AdminOnlyRoute>
                    <TasksAlertsHubPage />
                  </AdminOnlyRoute>
                }
              />
              <Route path="/tasks/my" element={<MyTasksPage />} />
              <Route path="/tasks/:taskId" element={<TaskDetailPage />} />

              {/* Topbar Notification Bell deep link */}
              <Route path="/notifications" element={<NotificationsPage />} />

              <Route path="*" element={<NotFoundPage />} />
            </Routes>
          </Suspense>
        </AppShell>
      </NotificationProvider>
    </WorkspaceProvider>
  );
}

export function AppRouter() {
  return (
    <ToastProvider>
      <AuthProvider>
        <Suspense
          fallback={
            <div className="container py-5">
              <div className="surface-card p-4">
                <LoadingSpinner label="Loading page..." />
              </div>
            </div>
          }
        >
          <Routes>
            <Route path="/shared/dashboards/:token" element={<PublicSharedDashboardPage />} />
            <Route path="/shared/:token" element={<PublicSharedDashboardPage />} />
            <Route path="/login" element={<LoginPage />} />
            <Route path="/register" element={<RegisterPage />} />
            <Route path="/activate" element={<AcceptInvitationPage mode="activation" />} />
            <Route path="/accept-invitation" element={<AcceptInvitationPage mode="invitation" />} />
            <Route path="/forgot-password" element={<ForgotPasswordPage />} />
            <Route path="/reset-password" element={<ResetPasswordPage />} />
            <Route
              path="*"
              element={
                <ProtectedRoute>
                  <TenantApplicationRoutes />
                </ProtectedRoute>
              }
            />
          </Routes>
        </Suspense>
      </AuthProvider>
      <ToastContainer />
    </ToastProvider>
  );
}
