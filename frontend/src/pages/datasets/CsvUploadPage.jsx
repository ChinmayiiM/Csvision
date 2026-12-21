import { useCallback, useEffect, useRef, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { isCanceledError } from '../../api/client';
import {
  listProjectDatasets,
  previewDatasetCsv,
  uploadDatasetCsv,
} from '../../api/datasetsApi';
import { promoteVersion } from '../../api/lifecycleApi';
import { getProject } from '../../api/projectsApi';
import { Breadcrumbs } from '../../components/Breadcrumbs';
import { ErrorAlert } from '../../components/ErrorAlert';
import { LoadingSpinner } from '../../components/LoadingSpinner';
import { PageHeader } from '../../components/PageHeader';
import { StatusBadge } from '../../components/StatusBadge';
import { useToast } from '../../context/ToastContext';
import { useWorkspaceContext } from '../../context/WorkspaceContext';
import { useLatestRequest } from '../../hooks/useLatestRequest';
import { formatBytes, formatNumber } from '../../utils/formatters';

const CLIENT_MAX_FILE_BYTES = 50 * 1024 * 1024;

export function CsvUploadPage() {
  const { projectId } = useParams();
  const [searchParams] = useSearchParams();
  const initialDatasetId = searchParams.get('datasetId') || '';

  const { selectProject, selectWorkspace } = useWorkspaceContext();
  const { notifySuccess, notifyWarning, notifyError } = useToast();

  const fileInputRef = useRef(null);
  const { begin: beginPreview, cancel: cancelPreview } = useLatestRequest();

  const [project, setProject] = useState(null);
  const [projectLoadError, setProjectLoadError] = useState(null);
  const [existingDatasets, setExistingDatasets] = useState([]);
  const [targetMode, setTargetMode] = useState(initialDatasetId ? 'version' : 'new');
  const [targetDatasetId, setTargetDatasetId] = useState(initialDatasetId);
  const [datasetName, setDatasetName] = useState('');
  const [datasetDescription, setDatasetDescription] = useState('');

  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [encodingOverride, setEncodingOverride] = useState('');
  const [delimiterOverride, setDelimiterOverride] = useState('');
  const [hasHeaderOverride, setHasHeaderOverride] = useState('');

  const [selectedFile, setSelectedFile] = useState(null);
  const [clientFileError, setClientFileError] = useState(null);
  const [dragging, setDragging] = useState(false);

  const [previewing, setPreviewing] = useState(false);
  const [previewError, setPreviewError] = useState(null);
  const [previewData, setPreviewData] = useState(null);

  const [uploading, setUploading] = useState(false);
  const [uploadProgressPct, setUploadProgressPct] = useState(0);
  const [uploadError, setUploadError] = useState(null);
  const [uploadOutcome, setUploadOutcome] = useState(null);

  useEffect(() => {
    if (!projectId) {
      return undefined;
    }
    selectProject(projectId);
    setProjectLoadError(null);
    const controller = new AbortController();
    Promise.all([
      getProject(projectId, { signal: controller.signal }),
      listProjectDatasets(
        projectId,
        { status: 'active', limit: 100, offset: 0 },
        { signal: controller.signal },
      ),
    ])
      .then(([projRes, dsRes]) => {
        if (controller.signal.aborted) {
          return;
        }
        setProject(projRes);
        if (projRes?.workspace_id) {
          selectWorkspace(projRes.workspace_id);
        }
        setExistingDatasets(dsRes.items || []);
      })
      .catch((err) => {
        if (!controller.signal.aborted && !isCanceledError(err)) {
          setProjectLoadError(err);
        }
      });
    return () => {
      controller.abort();
      cancelPreview();
    };
  }, [projectId, selectProject, selectWorkspace, cancelPreview]);

  const buildBaseFormData = useCallback(
    (file, enc, delim, hdr) => {
      const fd = new FormData();
      fd.append('file', file);
      if (enc) {
        fd.append('encoding', enc);
      }
      if (delim) {
        fd.append('delimiter', delim);
      }
      if (hdr === 'true' || hdr === 'false') {
        fd.append('has_header', hdr);
      }
      return fd;
    },
    [],
  );

  const runLivePreview = useCallback(
    async (file, enc, delim, hdr) => {
      if (!file || !projectId) {
        return;
      }
      const { signal, isCurrent, cleanup } = beginPreview();
      setPreviewing(true);
      setPreviewError(null);
      setPreviewData(null);
      try {
        const fd = buildBaseFormData(file, enc, delim, hdr);
        const data = await previewDatasetCsv(projectId, fd, { signal });
        if (isCurrent()) {
          setPreviewData(data);
        }
      } catch (err) {
        if (isCurrent() && !isCanceledError(err)) {
          setPreviewError(err);
        }
      } finally {
        cleanup();
        if (isCurrent()) {
          setPreviewing(false);
        }
      }
    },
    [beginPreview, buildBaseFormData, projectId],
  );

  // Re-run live preview whenever a file is chosen or advanced parsing overrides change.
  useEffect(() => {
    if (!selectedFile) {
      return;
    }
    runLivePreview(selectedFile, encodingOverride, delimiterOverride, hasHeaderOverride);
  }, [selectedFile, encodingOverride, delimiterOverride, hasHeaderOverride, runLivePreview]);

  const handleFileChosen = useCallback(
    (file) => {
      cancelPreview();
      setPreviewData(null);
      setPreviewError(null);
      setUploadError(null);
      setUploadOutcome(null);
      if (!file) {
        setSelectedFile(null);
        setClientFileError(null);
        return;
      }
      if (!file.name.toLowerCase().endsWith('.csv')) {
        setSelectedFile(null);
        setClientFileError('Only .csv files are permitted for upload.');
        return;
      }
      if (file.size === 0) {
        setSelectedFile(null);
        setClientFileError('Selected CSV file is empty (0 bytes).');
        return;
      }
      if (file.size > CLIENT_MAX_FILE_BYTES) {
        setSelectedFile(null);
        setClientFileError(
          `File exceeds ${formatBytes(CLIENT_MAX_FILE_BYTES)} client pre-check limit.`,
        );
        return;
      }
      setClientFileError(null);
      setDatasetName(file.name.replace(/\.csv$/i, '').replace(/[_-]+/g, ' ').trim().slice(0, 120));
      setSelectedFile(file);
    },
    [cancelPreview],
  );

  const handleUploadSubmit = async (e) => {
    e.preventDefault();
    if (!selectedFile || !projectId || uploading) {
      return;
    }
    if (targetMode === 'new' && datasetName.trim().length < 2) {
      setUploadError({ message: 'Dataset name (at least 2 characters) is required.' });
      return;
    }
    if (targetMode === 'version' && !targetDatasetId) {
      setUploadError({ message: 'Select an existing target dataset for this version.' });
      return;
    }

    setUploading(true);
    setUploadProgressPct(0);
    setUploadError(null);
    try {
      const fd = buildBaseFormData(
        selectedFile,
        encodingOverride,
        delimiterOverride,
        hasHeaderOverride,
      );
      if (targetMode === 'version') {
        fd.append('dataset_id', targetDatasetId);
      } else {
        fd.append('name', datasetName.trim());
        if (datasetDescription.trim()) {
          fd.append('description', datasetDescription.trim());
        }
      }
      const outcome = await uploadDatasetCsv(projectId, fd, {
        onUploadProgress: (evt) => {
          if (evt.total) {
            setUploadProgressPct(Math.min(95, Math.round((evt.loaded / evt.total) * 100)));
          }
        },
      });

      let finalStatus = outcome.version.lifecycle_status;
      if (outcome.version.lifecycle_status !== 'ACTIVE') {
        try {
          await promoteVersion(outcome.dataset.id, outcome.version.id, {
            reason: 'Auto-activated upon upload',
            expected_lifecycle_revision: outcome.dataset.lifecycle_revision,
          });
          finalStatus = 'ACTIVE';
        } catch (promoteErr) {
          notifyWarning(
            'Uploaded — Promotion Pending',
            promoteErr.message || 'Activate this version inside the Versions tab.',
          );
        }
      }

      setUploadProgressPct(100);
      setUploadOutcome({ ...outcome, activatedStatus: finalStatus });
      notifySuccess(
        'CSV Ready',
        `"${outcome.dataset.name}" v${outcome.version.version_number} uploaded (${finalStatus}).`,
      );
    } catch (err) {
      setUploadError(err);
      notifyError('CSV Upload Failed', err.message);
    } finally {
      setUploading(false);
    }
  };

  const previewSchema = previewData?.schema || previewData?.detected_schema || [];
  const canSubmit =
    Boolean(selectedFile) &&
    !previewing &&
    !uploading &&
    (!previewData || previewData.can_import !== false);

  return (
    <div className="container-fluid px-0">
      <Breadcrumbs
        items={[
          { label: 'Projects', to: '/projects' },
          ...(project ? [{ label: project.name, to: `/projects/${project.id}` }] : []),
          { label: 'CSV Datasets', to: `/projects/${projectId}/datasets` },
          { label: 'Upload CSV' },
        ]}
      />

      <PageHeader
        hero
        title="Upload CSV Dataset"
        subtitle="Drop a .csv file to preview columns instantly, then upload and activate it in one click."
        actions={
          <Link to={`/projects/${projectId}/datasets`} className="btn btn-outline-light btn-sm">
            &larr; Back to Datasets
          </Link>
        }
      />

      <ErrorAlert title="Project Access Error" error={projectLoadError} />

      {uploadOutcome ? (
        <div className="surface-card p-4 border-success">
          <div className="d-flex flex-wrap justify-content-between align-items-center gap-2 mb-3">
            <div>
              <h2 className="h5 fw-bold mb-1">CSV Uploaded &amp; Ready</h2>
              <p className="text-secondary small mb-0">
                Original file stored safely alongside analytical Parquet.
              </p>
            </div>
            <StatusBadge
              status={uploadOutcome.activatedStatus}
              label={`v${uploadOutcome.version.version_number} ${uploadOutcome.activatedStatus}`}
            />
          </div>

          <div className="row g-3 mb-3 small">
            <div className="col-md-4">
              <div className="surface-subtle p-3">
                <div className="text-muted">Dataset</div>
                <div className="fw-semibold">{uploadOutcome.dataset.name}</div>
              </div>
            </div>
            <div className="col-md-4">
              <div className="surface-subtle p-3">
                <div className="text-muted">Dimensions</div>
                <div className="fw-semibold font-mono">
                  {formatNumber(uploadOutcome.version.row_count)} rows &times;{' '}
                  {formatNumber(uploadOutcome.version.column_count)} cols
                </div>
              </div>
            </div>
            <div className="col-md-4">
              <div className="surface-subtle p-3">
                <div className="text-muted">Size</div>
                <div className="fw-semibold font-mono">
                  {formatBytes(uploadOutcome.version.file_size)}
                </div>
              </div>
            </div>
          </div>

          <div className="d-flex flex-wrap gap-2">
            <Link to={`/datasets/${uploadOutcome.dataset.id}`} className="btn btn-teal btn-sm">
              Open Dataset Studio
            </Link>
            <button
              type="button"
              className="btn btn-outline-secondary btn-sm"
              onClick={() => {
                setSelectedFile(null);
                setPreviewData(null);
                setUploadOutcome(null);
                setDatasetName('');
                setDatasetDescription('');
                if (fileInputRef.current) {
                  fileInputRef.current.value = '';
                }
              }}
            >
              Upload Another CSV
            </button>
          </div>
        </div>
      ) : (
        <form onSubmit={handleUploadSubmit} className="d-flex flex-column gap-4">
          <div className="surface-card p-3">
            <div
              className={`upload-dropzone ${dragging ? 'is-dragging' : ''}`}
              role="button"
              tabIndex={0}
              aria-label="Select or drop a CSV file"
              onClick={() => fileInputRef.current?.click()}
              onKeyDown={(e) => {
                if (e.key === 'Enter' || e.key === ' ') {
                  e.preventDefault();
                  fileInputRef.current?.click();
                }
              }}
              onDragOver={(e) => {
                e.preventDefault();
                setDragging(true);
              }}
              onDragLeave={() => setDragging(false)}
              onDrop={(e) => {
                e.preventDefault();
                setDragging(false);
                handleFileChosen(e.dataTransfer?.files?.[0] || null);
              }}
            >
              <input
                ref={fileInputRef}
                type="file"
                accept=".csv,text/csv"
                className="d-none"
                aria-label="CSV file input"
                onChange={(e) => handleFileChosen(e.target.files?.[0] || null)}
              />
              {selectedFile ? (
                <div>
                  <div className="fw-bold text-dark fs-6">{selectedFile.name}</div>
                  <div className="small text-secondary mt-1 font-mono">
                    {formatBytes(selectedFile.size)} &middot; Click to replace file
                  </div>
                </div>
              ) : (
                <div>
                  <div className="fw-bold fs-6 mb-1">Drop a .csv file here or click to browse</div>
                  <div className="small text-muted">
                    Name auto-fills and live preview runs immediately.
                  </div>
                </div>
              )}
            </div>

            {clientFileError && (
              <div className="alert alert-danger small mt-3 mb-0" role="alert">
                {clientFileError}
              </div>
            )}

            <div className="row g-3 mt-2">
              <div className="col-md-4">
                <label className="form-label small fw-semibold" htmlFor="upload-target-mode">
                  Save As
                </label>
                <select
                  id="upload-target-mode"
                  className="form-select form-select-sm"
                  value={targetMode}
                  onChange={(e) => setTargetMode(e.target.value)}
                >
                  <option value="new">New dataset</option>
                  <option value="version">New version of existing dataset</option>
                </select>
              </div>

              {targetMode === 'new' ? (
                <>
                  <div className="col-md-4">
                    <label className="form-label small fw-semibold" htmlFor="upload-dataset-name">
                      Dataset Name <span className="text-danger">*</span>
                    </label>
                    <input
                      id="upload-dataset-name"
                      type="text"
                      required
                      minLength={2}
                      maxLength={150}
                      className="form-control form-control-sm"
                      placeholder="Auto-filled from filename"
                      value={datasetName}
                      onChange={(e) => setDatasetName(e.target.value)}
                    />
                  </div>
                  <div className="col-md-4">
                    <label className="form-label small fw-semibold" htmlFor="upload-dataset-desc">
                      Description (optional)
                    </label>
                    <input
                      id="upload-dataset-desc"
                      type="text"
                      maxLength={2000}
                      className="form-control form-control-sm"
                      value={datasetDescription}
                      onChange={(e) => setDatasetDescription(e.target.value)}
                    />
                  </div>
                </>
              ) : (
                <div className="col-md-8">
                  <label className="form-label small fw-semibold" htmlFor="upload-existing-ds">
                    Target Dataset <span className="text-danger">*</span>
                  </label>
                  <select
                    id="upload-existing-ds"
                    required
                    className="form-select form-select-sm"
                    value={targetDatasetId}
                    onChange={(e) => setTargetDatasetId(e.target.value)}
                  >
                    <option value="">Select active dataset...</option>
                    {existingDatasets.map((ds) => (
                      <option key={ds.id} value={ds.id}>
                        {ds.name}
                      </option>
                    ))}
                  </select>
                </div>
              )}
            </div>

            <div className="mt-3">
              <button
                type="button"
                className="btn btn-link btn-sm p-0 text-decoration-none"
                aria-expanded={advancedOpen}
                onClick={() => setAdvancedOpen((prev) => !prev)}
              >
                {advancedOpen ? '▾ Hide Advanced options' : '▸ Advanced options'}
              </button>
              {advancedOpen && (
                <div className="row g-2 mt-2 p-3 surface-subtle">
                  <div className="col-md-4">
                    <label className="form-label small fw-semibold" htmlFor="upload-encoding">
                      Encoding Override
                    </label>
                    <select
                      id="upload-encoding"
                      className="form-select form-select-sm"
                      value={encodingOverride}
                      onChange={(e) => setEncodingOverride(e.target.value)}
                    >
                      <option value="">Auto-detect</option>
                      <option value="utf-8">UTF-8</option>
                      <option value="utf-8-sig">UTF-8 with BOM</option>
                      <option value="cp1252">Windows CP1252</option>
                    </select>
                  </div>
                  <div className="col-md-4">
                    <label className="form-label small fw-semibold" htmlFor="upload-delimiter">
                      Delimiter Override
                    </label>
                    <select
                      id="upload-delimiter"
                      className="form-select form-select-sm"
                      value={delimiterOverride}
                      onChange={(e) => setDelimiterOverride(e.target.value)}
                    >
                      <option value="">Auto-detect</option>
                      <option value=",">Comma (,)</option>
                      <option value=";">Semicolon (;)</option>
                      <option value={'\t'}>Tab (\t)</option>
                      <option value="|">Pipe (|)</option>
                    </select>
                  </div>
                  <div className="col-md-4">
                    <label className="form-label small fw-semibold" htmlFor="upload-has-header">
                      Header Row
                    </label>
                    <select
                      id="upload-has-header"
                      className="form-select form-select-sm"
                      value={hasHeaderOverride}
                      onChange={(e) => setHasHeaderOverride(e.target.value)}
                    >
                      <option value="">Auto-detect</option>
                      <option value="true">First row is header</option>
                      <option value="false">No header row</option>
                    </select>
                  </div>
                </div>
              )}
            </div>
          </div>

          <ErrorAlert title="Preview Error" error={previewError} />
          <ErrorAlert title="Upload Failed" error={uploadError} />

          {previewing && (
            <div className="surface-card p-4">
              <LoadingSpinner label="Analyzing CSV columns & sample rows..." />
            </div>
          )}

          {previewData && (
            <div className="surface-card p-3">
              <div className="d-flex flex-wrap justify-content-between align-items-center gap-2 mb-3">
                <div>
                  <h2 className="h6 fw-bold mb-0">Live Preview</h2>
                  <div className="small text-secondary font-mono">
                    {previewData.column_count} columns &middot; {previewData.detected_encoding} &middot;{' '}
                    {previewData.detected_delimiter === '\t'
                      ? 'TAB'
                      : `"${previewData.detected_delimiter}"`}
                  </div>
                </div>
                <StatusBadge
                  status={previewData.can_import ? 'ok' : 'error'}
                  label={previewData.can_import ? 'Ready to Upload' : 'Fix CSV Errors'}
                />
              </div>

              {previewData.errors?.length > 0 && (
                <div className="alert alert-danger small" role="alert">
                  <strong>Blocking Validation Errors:</strong>
                  <ul className="mb-0 mt-1 ps-3">
                    {previewData.errors.map((err, idx) => (
                      <li key={idx}>{err.message}</li>
                    ))}
                  </ul>
                </div>
              )}

              {previewData.warnings?.length > 0 && (
                <div className="alert alert-warning small" role="status">
                  {previewData.warnings.map((w) => w.message).join(' · ')}
                </div>
              )}

              <div className="d-flex flex-wrap gap-2 mb-3">
                {previewSchema.map((col) => (
                  <span
                    key={col.name}
                    className="badge text-bg-light border fw-normal px-2 py-1"
                  >
                    <strong className="me-1">{col.name}</strong>
                    <span className="text-muted font-mono">{col.inferred_type}</span>
                  </span>
                ))}
              </div>

              {previewData.sample_rows?.length > 0 && (
                <div className="table-scroll-container">
                  <table className="table table-sm table-striped mb-0 small">
                    <thead className="table-light">
                      <tr>
                        {previewSchema.map((c) => (
                          <th key={c.name}>{c.name}</th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {previewData.sample_rows.slice(0, 6).map((row, idx) => (
                        <tr key={idx}>
                          {previewSchema.map((c) => (
                            <td key={c.name}>{row[c.name] ?? ''}</td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          )}

          {uploading && (
            <div className="surface-card p-3">
              <div
                className="progress"
                role="progressbar"
                aria-valuenow={uploadProgressPct}
                aria-valuemin={0}
                aria-valuemax={100}
              >
                <div
                  className="progress-bar bg-success"
                  style={{ width: `${uploadProgressPct}%` }}
                >
                  {uploadProgressPct}%
                </div>
              </div>
            </div>
          )}

          <div className="d-flex justify-content-end gap-2">
            <button type="submit" className="btn btn-teal fw-semibold" disabled={!canSubmit}>
              {uploading ? 'Uploading & Activating...' : 'Upload & Activate CSV'}
            </button>
          </div>
        </form>
      )}
    </div>
  );
}
