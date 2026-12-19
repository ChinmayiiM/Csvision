import { useCallback, useEffect, useState } from 'react';
import { isCanceledError } from '../../api/client';
import { addTaskComment, listTaskComments, updateTaskComment } from '../../api/tasksApi';
import { useToast } from '../../context/ToastContext';
import { useLatestRequest } from '../../hooks/useLatestRequest';
import { formatDateTime } from '../../utils/formatters';
import { ErrorAlert } from '../ErrorAlert';
import { LoadingSpinner } from '../LoadingSpinner';
import { PaginationControls } from '../PaginationControls';

export function TaskCommentsSection({
  taskId,
  taskIsActive = true,
  onProgressCommentApplied = null,
}) {
  const { notifySuccess, notifyError } = useToast();

  const [comments, setComments] = useState([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  const [body, setBody] = useState('');
  const [progressInput, setProgressInput] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState(null);

  const [editingId, setEditingId] = useState(null);
  const [editBody, setEditBody] = useState('');
  const [savingEdit, setSavingEdit] = useState(false);
  const [editError, setEditError] = useState(null);

  const limit = 20;
  const { begin } = useLatestRequest();

  const loadComments = useCallback(
    async ({ signal: externalSignal } = {}) => {
      if (!taskId) {
        return;
      }
      const { signal, isCurrent, cleanup } = begin(externalSignal);
      setLoading(true);
      setError(null);
      try {
        const res = await listTaskComments(taskId, { limit, offset }, { signal });
        if (!isCurrent()) {
          return;
        }
        setComments(res.items || []);
        setTotal(res.meta?.total ?? 0);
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
    [begin, offset, taskId],
  );

  useEffect(() => {
    const controller = new AbortController();
    loadComments({ signal: controller.signal });
    return () => controller.abort();
  }, [loadComments]);

  const handleAddComment = async (e) => {
    e.preventDefault();
    if (submitting || !taskId) {
      return;
    }
    const trimmed = body.trim();
    if (!trimmed) {
      setSubmitError({ message: 'Enter a comment message before posting.' });
      return;
    }

    const payload = { body: trimmed };
    if (progressInput !== '') {
      const parsed = Number(progressInput);
      if (Number.isNaN(parsed) || parsed < 0 || parsed > 100) {
        setSubmitError({ message: 'Optional progress percentage must be between 0 and 100.' });
        return;
      }
      payload.progress_percent = Math.round(parsed);
    }

    setSubmitting(true);
    setSubmitError(null);
    try {
      await addTaskComment(taskId, payload);
      setBody('');
      setProgressInput('');
      notifySuccess('Comment Added', 'Your discussion update was saved.');
      await loadComments();
      if (payload.progress_percent != null && onProgressCommentApplied) {
        onProgressCommentApplied();
      }
    } catch (err) {
      setSubmitError(err);
      notifyError('Comment Failed', err.message);
    } finally {
      setSubmitting(false);
    }
  };

  const handleStartEdit = (comment) => {
    setEditingId(comment.id);
    setEditBody(comment.body);
    setEditError(null);
  };

  const handleSaveEdit = async (e) => {
    e.preventDefault();
    if (savingEdit || !editingId) {
      return;
    }
    const trimmed = editBody.trim();
    if (!trimmed) {
      setEditError({ message: 'Comment body cannot be empty.' });
      return;
    }
    setSavingEdit(true);
    setEditError(null);
    try {
      await updateTaskComment(taskId, editingId, { body: trimmed });
      setEditingId(null);
      notifySuccess('Comment Updated', 'Saved edited comment.');
      await loadComments();
    } catch (err) {
      setEditError(err);
      notifyError('Edit Denied / Failed', err.message);
    } finally {
      setSavingEdit(false);
    }
  };

  return (
    <div className="surface-card p-3">
      <div className="d-flex justify-content-between align-items-center mb-3">
        <h2 className="h6 fw-bold mb-0">Discussion &amp; Comments ({total})</h2>
      </div>

      <ErrorAlert title="Unable to Load Comments" error={error} onRetry={() => loadComments()} />
      <ErrorAlert title="Comment Action Failed" error={submitError} />
      <ErrorAlert title="Unable to Edit Comment" error={editError} />

      <form onSubmit={handleAddComment} className="surface-subtle p-3 mb-3">
        <div className="row g-2">
          <div className="col-12">
            <label htmlFor="task-comment-body" className="form-label small fw-semibold">
              Add Comment
            </label>
            <textarea
              id="task-comment-body"
              rows={2}
              maxLength={4000}
              aria-invalid={Boolean(submitError && !body.trim())}
              className="form-control form-control-sm"
              placeholder="Share findings, questions, or review feedback..."
              value={body}
              onChange={(e) => setBody(e.target.value)}
            />
          </div>
          {taskIsActive && (
            <div className="col-md-5">
              <label htmlFor="task-comment-progress" className="form-label small fw-semibold">
                Optional Progress % (assignee only)
              </label>
              <input
                id="task-comment-progress"
                type="number"
                min={0}
                max={100}
                aria-invalid={Boolean(submitError && progressInput !== '')}
                className="form-control form-control-sm"
                placeholder="0-100"
                value={progressInput}
                onChange={(e) => setProgressInput(e.target.value)}
              />
            </div>
          )}
          <div className="col-md-7 d-flex align-items-end justify-content-end">
            <button type="submit" className="btn btn-teal btn-sm" disabled={submitting}>
              {submitting ? 'Posting...' : 'Post Comment'}
            </button>
          </div>
        </div>
      </form>

      {loading && comments.length === 0 ? (
        <LoadingSpinner label="Loading comment history..." />
      ) : comments.length === 0 ? (
        <div className="text-muted small py-3 text-center">No comments posted yet.</div>
      ) : (
        <div className="d-flex flex-column gap-2">
          {comments.map((c) => (
            <div key={c.id} className="surface-subtle p-3">
              <div className="d-flex flex-wrap justify-content-between align-items-center gap-2 mb-1">
                <div className="small">
                  <strong className="text-dark">{c.author?.full_name || c.author_id}</strong>
                  {c.author?.email && (
                    <span className="text-muted ms-1">({c.author.email})</span>
                  )}
                  {c.progress_percent != null && (
                    <span className="badge text-bg-info ms-2">Progress: {c.progress_percent}%</span>
                  )}
                </div>
                <div className="d-flex align-items-center gap-2 small text-muted">
                  <span>{formatDateTime(c.created_at)}</span>
                  {c.edited_at && <span>(edited)</span>}
                  {editingId !== c.id && (
                    <button
                      type="button"
                      title="Edit own comment"
                      className="btn btn-link btn-sm p-0 text-decoration-none"
                      onClick={() => handleStartEdit(c)}
                    >
                      Edit
                    </button>
                  )}
                </div>
              </div>

              {editingId === c.id ? (
                <form onSubmit={handleSaveEdit} className="mt-2">
                  <textarea
                    rows={2}
                    className="form-control form-control-sm mb-2"
                    aria-label="Edit comment text"
                    value={editBody}
                    onChange={(e) => setEditBody(e.target.value)}
                  />
                  <div className="d-flex justify-content-end gap-2">
                    <button
                      type="button"
                      className="btn btn-outline-secondary btn-sm"
                      disabled={savingEdit}
                      onClick={() => setEditingId(null)}
                    >
                      Cancel
                    </button>
                    <button type="submit" className="btn btn-teal btn-sm" disabled={savingEdit}>
                      {savingEdit ? 'Saving...' : 'Save Edit'}
                    </button>
                  </div>
                </form>
              ) : (
                <div className="small text-dark" style={{ whiteSpace: 'pre-wrap' }}>
                  {c.body}
                </div>
              )}
            </div>
          ))}
        </div>
      )}

      <PaginationControls
        total={total}
        limit={limit}
        offset={offset}
        onPageChange={(nextOffset) => setOffset(nextOffset)}
      />
    </div>
  );
}
