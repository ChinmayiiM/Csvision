import { describe, expect, it, vi } from 'vitest';
import { apiClient, downloadBinary, isCanceledError, normalizeApiError } from '../api/client';

describe('API client configuration and error normalization', () => {
  it('configures default timeout and attaches X-Request-ID while clearing FormData Content-Type', () => {
    expect(apiClient.defaults.timeout).toBe(30000);
    const handler = apiClient.interceptors.request.handlers[0].fulfilled;

    const jsonReq = handler({ headers: { 'Content-Type': 'application/json' }, data: { a: 1 } });
    expect(jsonReq.headers['X-Request-ID']).toBeTruthy();
    expect(jsonReq.headers['Content-Type']).toBe('application/json');

    const fd = new FormData();
    const multipartReq = handler({ headers: { 'Content-Type': 'application/json' }, data: fd });
    expect(multipartReq.headers['Content-Type']).toBeUndefined();
    expect(multipartReq.headers['X-Request-ID']).toBeTruthy();
  });

  it('extracts standardized backend error envelopes for 403, 404, 409, 413, and 422', () => {
    for (const [status, code, msg] of [
      [403, 'FORBIDDEN', 'Role missing permission'],
      [404, 'NOT_FOUND', 'Missing item'],
      [409, 'OPTIMISTIC_LOCK_CONFLICT', 'Concurrent update conflict'],
      [413, 'PAYLOAD_TOO_LARGE', 'File exceeds limit'],
      [422, 'VALIDATION_ERROR', 'Invalid column specification'],
    ]) {
      const normalized = normalizeApiError({
        response: {
          status,
          headers: { 'x-request-id': 'hdr-1' },
          data: {
            error: {
              code,
              message: msg,
              details: { status },
              request_id: `req-${status}`,
            },
          },
        },
      });
      expect(normalized).toEqual({
        status,
        code,
        message: msg,
        details: { status },
        requestId: `req-${status}`,
      });
    }
  });

  it('extracts FastAPI Pydantic 422 list validation errors cleanly', () => {
    const normalized = normalizeApiError({
      response: {
        status: 422,
        data: { detail: [{ loc: ['body', 'name'], msg: 'String should have at least 2 characters' }] },
      },
    });
    expect(normalized.status).toBe(422);
    expect(normalized.message).toBe('name: String should have at least 2 characters');
  });

  it('handles canceled, timeout, 401/500 fallbacks, and network errors cleanly', () => {
    const canceled = normalizeApiError({ code: 'ERR_CANCELED', name: 'CanceledError' });
    expect(isCanceledError(canceled)).toBe(true);
    expect(isCanceledError({ code: 'ERR_CANCELED', name: 'CanceledError' })).toBe(true);
    expect(isCanceledError({ code: 'REQUEST_CANCELLED' })).toBe(true);
    expect(isCanceledError({ name: 'AbortError' })).toBe(true);
    expect(canceled.canceled).toBe(true);
    expect(canceled.code).toBe('REQUEST_CANCELED');

    const timeout = normalizeApiError({ code: 'ECONNABORTED' });
    expect(timeout.code).toBe('REQUEST_TIMEOUT');
    expect(isCanceledError(timeout)).toBe(false);

    const network = normalizeApiError({ request: {} });
    expect(network.code).toBe('NETWORK_ERROR');
    expect(network.status).toBe(0);
    expect(isCanceledError(network)).toBe(false);

    const unauth = normalizeApiError({ response: { status: 401, data: {} } });
    expect(unauth.message).toContain('Authentication or active development identity');
    expect(isCanceledError(unauth)).toBe(false);

    const serverErr = normalizeApiError({ response: { status: 500, data: 'raw traceback leak' } });
    expect(serverErr.details).toBeNull();
    expect(serverErr.message).toContain('unexpected server error');
    expect(isCanceledError(serverErr)).toBe(false);
  });

  it('downloads binary responses cleanly and extracts filename', async () => {
    const getSpy = vi.spyOn(apiClient, 'get').mockResolvedValueOnce({
      data: new Blob(['csv']),
      headers: { 'content-disposition': 'attachment; filename="export.csv"' },
    });
    const res = await downloadBinary('/api/v1/exports/1/download');
    expect(res.filename).toBe('export.csv');
    expect(res.blob).toBeInstanceOf(Blob);
    getSpy.mockRestore();
  });

  it('extracts backend error envelopes cleanly from failed Blob binary responses (HTTP 410)', async () => {
    const errBlob = new Blob([
      JSON.stringify({
        error: {
          code: 'EXPORT_ARTIFACT_EXPIRED',
          message: 'Export artifact exceeded retention window.',
        },
      }),
    ]);
    const getSpy = vi.spyOn(apiClient, 'get').mockRejectedValueOnce({
      response: {
        status: 410,
        headers: {},
        data: errBlob,
      },
    });
    await expect(downloadBinary('/api/v1/exports/1/download')).rejects.toMatchObject({
      status: 410,
      code: 'EXPORT_ARTIFACT_EXPIRED',
      message: 'Export artifact exceeded retention window.',
    });
    getSpy.mockRestore();
  });
});
