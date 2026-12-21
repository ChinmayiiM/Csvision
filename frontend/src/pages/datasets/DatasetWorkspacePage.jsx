import { useCallback, useEffect, useMemo, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { isCanceledError } from '../../api/client';
import { getDataset, listDatasetVersions } from '../../api/datasetsApi';
import { getActiveVersion } from '../../api/lifecycleApi';
import { Breadcrumbs } from '../../components/Breadcrumbs';
import { ErrorAlert } from '../../components/ErrorAlert';
import { LoadingSpinner } from '../../components/LoadingSpinner';
import { PageHeader } from '../../components/PageHeader';
import { StatusBadge } from '../../components/StatusBadge';
import { useWorkspaceContext } from '../../context/WorkspaceContext';
import { useLatestRequest } from '../../hooks/useLatestRequest';
import { DatasetCleaningTab } from './tabs/DatasetCleaningTab';
import { DatasetOverviewTab } from './tabs/DatasetOverviewTab';
import { DatasetProfileTab } from './tabs/DatasetProfileTab';
import { DatasetQualityTab } from './tabs/DatasetQualityTab';
import { DatasetVersionsTab } from './tabs/DatasetVersionsTab';

const BASE_TABS = [
  { id: 'overview', label: 'Overview' },
  { id: 'cleaning', label: 'Edit & Clean', editOnly: true },
  { id: 'profile', label: 'Data Profile' },
  { id: 'quality', label: 'Quality' },
  { id: 'versions', label: 'Versions' },
];

export function DatasetWorkspacePage() {
  const { datasetId, tab: routeTab } = useParams();
  const { canEdit, isViewer, selectProject, selectWorkspace } = useWorkspaceContext();

  const visibleTabs = useMemo(
    () => BASE_TABS.filter((t) => !t.editOnly || canEdit),
    [canEdit],
  );

  const [activeTab, setActiveTab] = useState(
    visibleTabs.some((t) => t.id === routeTab) ? routeTab : 'overview',
  );
  const [dataset, setDataset] = useState(null);
  const [versions, setVersions] = useState([]);
  const [activeVersionState, setActiveVersionState] = useState(null);
  const [selectedVersionId, setSelectedVersionId] = useState('');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const { begin: beginLoad, cancel: cancelLoad } = useLatestRequest();

  useEffect(() => {
    if (routeTab && visibleTabs.some((t) => t.id === routeTab)) {
      setActiveTab(routeTab);
    } else if (!visibleTabs.some((t) => t.id === activeTab)) {
      setActiveTab('overview');
    }
  }, [activeTab, routeTab, visibleTabs]);

  const loadDatasetContext = useCallback(
    async ({ signal: externalSignal } = {}) => {
      if (!datasetId) {
        cancelLoad();
        setLoading(false);
        return;
      }
      const { signal, isCurrent, cleanup } = beginLoad(externalSignal);
      setLoading(true);
      setError(null);
      try {
        const [dsRes, versRes, activeRes] = await Promise.all([
          getDataset(datasetId, { signal }),
          listDatasetVersions(datasetId, { limit: 50, offset: 0 }, { signal }),
          getActiveVersion(datasetId, { signal }),
        ]);
        if (!isCurrent()) {
          return;
        }
        const verList = versRes.items || [];
        setDataset(dsRes);
        setVersions(verList);
        setActiveVersionState(activeRes);

        setSelectedVersionId((prev) => {
          if (prev && verList.some((v) => v.id === prev)) {
            return prev;
          }
          return activeRes?.active_version?.id || verList[0]?.id || '';
        });

        if (dsRes.workspace_id) {
          selectWorkspace(dsRes.workspace_id);
        }
        if (dsRes.project_id) {
          selectProject(dsRes.project_id);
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
    [beginLoad, cancelLoad, datasetId, selectProject, selectWorkspace],
  );

  useEffect(() => {
    const controller = new AbortController();
    loadDatasetContext({ signal: controller.signal });
    return () => controller.abort();
  }, [loadDatasetContext]);

  if (loading && !dataset) {
    return (
      <div className="surface-card p-4">
        <LoadingSpinner label="Loading dataset workspace..." />
      </div>
    );
  }

  const selectedVersion =
    versions.find((v) => v.id === selectedVersionId) ||
    activeVersionState?.active_version ||
    versions[0] ||
    null;

  const showVersionPicker = ['profile', 'quality', 'cleaning'].includes(activeTab);

  return (
    <div className="container-fluid px-0">
      <Breadcrumbs
        items={[
          { label: 'CSV Datasets', to: dataset ? `/projects/${dataset.project_id}/datasets` : '/datasets' },
          { label: dataset?.name || 'Dataset Workspace' },
        ]}
      />

      <PageHeader
        hero
        title={dataset?.name || 'Dataset Workspace'}
        subtitle={
          dataset?.description ||
          'Overview, 1-click cleaning, data profile, quality checks, and versions.'
        }
        badges={
          dataset && (
            <>
              <StatusBadge status={dataset.status} label={dataset.status} />
              {activeVersionState?.has_active_version ? (
                <StatusBadge
                  status="active"
                  label={`Active: v${activeVersionState.active_version.version_number}`}
                />
              ) : (
                <StatusBadge status="neutral" label="No active version" />
              )}
              {isViewer && <span className="readonly-badge">Read-Only</span>}
            </>
          )
        }
        actions={
          dataset && (
            <>
              {canEdit && dataset.status === 'active' && (
                <Link
                  to={`/projects/${dataset.project_id}/datasets/upload?datasetId=${dataset.id}`}
                  className="btn btn-light btn-sm fw-semibold"
                >
                  + Upload Version
                </Link>
              )}
              <Link
                to={`/projects/${dataset.project_id}/datasets`}
                className="btn btn-outline-light btn-sm"
              >
                All Datasets
              </Link>
            </>
          )
        }
      />

      <ErrorAlert error={error} onRetry={() => loadDatasetContext()} />

      {dataset && (
        <>
          <div className="d-flex flex-wrap justify-content-between align-items-center gap-2 mb-3">
            <div className="nav-tabs-clean" role="tablist" aria-label="Dataset sections">
              {visibleTabs.map((t) => (
                <button
                  key={t.id}
                  type="button"
                  role="tab"
                  aria-selected={activeTab === t.id}
                  className={`tab-pill-btn ${activeTab === t.id ? 'active' : ''}`}
                  onClick={() => setActiveTab(t.id)}
                >
                  {t.label}
                </button>
              ))}
            </div>

            {showVersionPicker && versions.length > 0 && (
              <div className="d-flex align-items-center gap-2">
                <label htmlFor="target-version-select" className="small fw-semibold text-secondary mb-0">
                  Version:
                </label>
                <select
                  id="target-version-select"
                  className="form-select form-select-sm"
                  style={{ width: 'auto' }}
                  value={selectedVersion?.id || ''}
                  onChange={(e) => setSelectedVersionId(e.target.value)}
                >
                  {versions.map((v) => (
                    <option key={v.id} value={v.id}>
                      v{v.version_number} ({v.lifecycle_status})
                    </option>
                  ))}
                </select>
              </div>
            )}
          </div>

          {activeTab === 'overview' && (
            <DatasetOverviewTab
              dataset={dataset}
              activeVersionState={activeVersionState}
              versions={versions}
              onSelectTab={setActiveTab}
              canEdit={canEdit}
            />
          )}
          {activeTab === 'cleaning' && canEdit && (
            <DatasetCleaningTab
              datasetId={dataset.id}
              version={selectedVersion}
              isDatasetArchived={dataset.status === 'archived'}
            />
          )}
          {activeTab === 'profile' && (
            <DatasetProfileTab
              datasetId={dataset.id}
              version={selectedVersion}
              isDatasetArchived={dataset.status === 'archived'}
            />
          )}
          {activeTab === 'quality' && (
            <DatasetQualityTab datasetId={dataset.id} version={selectedVersion} />
          )}
          {activeTab === 'versions' && (
            <DatasetVersionsTab
              dataset={dataset}
              versions={versions}
              activeVersionState={activeVersionState}
              onReload={loadDatasetContext}
            />
          )}
        </>
      )}
    </div>
  );
}
