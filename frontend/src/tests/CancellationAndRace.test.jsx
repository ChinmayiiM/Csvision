import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { apiClient, normalizeApiError } from '../api/client';
import { ErrorAlert } from '../components/ErrorAlert';
import { AppRouter } from '../routes/AppRouter';

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

describe('Request Cancellation, StrictMode Remount & Stale Request Guards', () => {
  beforeEach(() => {
    window.localStorage.clear();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('does not display REQUEST_CANCELED when React.StrictMode aborts initial mount and remount returns HTTP 200', async () => {
    const getSpy = vi.spyOn(apiClient, 'get').mockImplementation((url, config = {}) => {
      const signal = config?.signal;
      return new Promise((resolve, reject) => {
        if (signal?.aborted) {
          setTimeout(() => reject({ code: 'ERR_CANCELED', name: 'CanceledError' }), 5);
          return;
        }
        const onAbort = () => {
          // Reject asynchronously after Mount #2 has run setError(null), reproducing browser StrictMode race
          setTimeout(() => reject({ code: 'ERR_CANCELED', name: 'CanceledError' }), 5);
        };
        signal?.addEventListener('abort', onAbort, { once: true });

        setTimeout(() => {
          if (signal?.aborted) return;
          signal?.removeEventListener('abort', onAbort);
          if (url === '/api/v1/workspaces') {
            resolve({
              data: {
                items: [
                  {
                    id: 'ws-strict-1',
                    name: 'StrictMode Verified Workspace',
                    slug: 'strict-ws',
                    description: 'Survived strict mode cancel + remount',
                    status: 'active',
                    created_at: '2026-12-21T00:00:00Z',
                  },
                ],
                meta: { total: 1, limit: 15, offset: 0 },
              },
            });
            return;
          }
          resolve({ data: { items: [], meta: { total: 0 } } });
        }, 15);
      });
    });

    render(
      <React.StrictMode>
        <MemoryRouter initialEntries={['/workspaces']}>
          <AppRouter />
        </MemoryRouter>
      </React.StrictMode>,
    );

    expect(
      await screen.findByRole('link', { name: 'StrictMode Verified Workspace' }),
    ).toBeInTheDocument();

    // Wait long enough for any aborted request promises to settle
    await act(async () => {
      await new Promise((r) => setTimeout(r, 40));
    });

    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.queryByText(/REQUEST_CANCELED/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Request was canceled/i)).not.toBeInTheDocument();
    expect(getSpy).toHaveBeenCalled();
  });

  it('prevents an older slower workspace project response from overwriting a newer selection or clearing loading prematurely', async () => {
    const user = userEvent.setup();
    const projADeferred = deferred();
    const projBDeferred = deferred();

    vi.spyOn(apiClient, 'get').mockImplementation((url, config = {}) => {
      if (url === '/api/v1/workspaces') {
        return Promise.resolve({
          data: {
            items: [
              { id: 'ws-a', name: 'Workspace Alpha', slug: 'ws-a', status: 'active' },
              { id: 'ws-b', name: 'Workspace Beta', slug: 'ws-b', status: 'active' },
            ],
            meta: { total: 2, limit: 100, offset: 0 },
          },
        });
      }
      if (url === '/api/v1/workspaces/ws-a/projects') {
        return new Promise((resolve, reject) => {
          config?.signal?.addEventListener(
            'abort',
            () => {
              // Reject later as normalized REQUEST_CANCELED while Beta is still pending
              setTimeout(() => reject({ code: 'ERR_CANCELED', name: 'CanceledError' }), 10);
            },
            { once: true },
          );
          projADeferred.promise.then(resolve, reject);
        });
      }
      if (url === '/api/v1/workspaces/ws-b/projects') {
        return projBDeferred.promise;
      }
      return Promise.resolve({ data: { items: [], meta: { total: 0 } } });
    });

    const { container } = render(
      <MemoryRouter initialEntries={['/projects']}>
        <AppRouter />
      </MemoryRouter>,
    );

    const wsSelector = await screen.findByLabelText('Active workspace selector');
    await waitFor(() => expect(wsSelector).not.toBeDisabled());

    // Switch to Workspace Beta while Workspace Alpha project request is still in-flight
    await user.selectOptions(wsSelector, 'ws-b');

    // Resolve stale Alpha response AFTER switching to Beta -> must NOT overwrite Beta or hide loading skeleton
    await act(async () => {
      projADeferred.resolve({
        data: {
          items: [
            {
              id: 'proj-stale-a',
              workspace_id: 'ws-a',
              name: 'Stale Alpha Project',
              slug: 'stale-a',
              status: 'active',
              updated_at: '2026-12-21T00:00:00Z',
            },
          ],
          meta: { total: 1, limit: 15, offset: 0 },
        },
      });
      await new Promise((r) => setTimeout(r, 25));
    });

    // Loading state stays active while Workspace Beta request is still in-flight
    expect(container.querySelector('[aria-busy="true"]')).toBeInTheDocument();
    expect(screen.queryByText('Stale Alpha Project')).not.toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();

    // Now resolve Workspace Beta -> Beta project renders and loading stops cleanly
    await act(async () => {
      projBDeferred.resolve({
        data: {
          items: [
            {
              id: 'proj-fresh-b',
              workspace_id: 'ws-b',
              name: 'Fresh Beta Project',
              slug: 'fresh-b',
              status: 'active',
              updated_at: '2026-12-21T00:00:00Z',
            },
          ],
          meta: { total: 1, limit: 15, offset: 0 },
        },
      });
    });

    expect(await screen.findByText('Fresh Beta Project')).toBeInTheDocument();
    expect(screen.queryByText('Stale Alpha Project')).not.toBeInTheDocument();
    expect(container.querySelector('[aria-busy="true"]')).not.toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('keeps genuine HTTP 500 errors visible and recovers cleanly via Retry', async () => {
    const user = userEvent.setup();
    let pageListAttempt = 0;

    vi.spyOn(apiClient, 'get').mockImplementation((url, config = {}) => {
      if (url === '/api/v1/workspaces') {
        if (config?.params?.limit === 15) {
          pageListAttempt += 1;
          if (pageListAttempt === 1) {
            return Promise.reject({
              response: {
                status: 500,
                headers: {},
                data: { error: { code: 'INTERNAL_SERVER_ERROR', message: 'Database unavailable' } },
              },
            });
          }
        }
        return Promise.resolve({
          data: {
            items: [
              {
                id: 'ws-retry',
                name: 'Recovered Workspace',
                slug: 'recovered-ws',
                status: 'active',
                created_at: '2026-12-21T00:00:00Z',
              },
            ],
            meta: { total: 1, limit: config?.params?.limit || 15, offset: 0 },
          },
        });
      }
      return Promise.resolve({ data: { items: [], meta: { total: 0 } } });
    });

    render(
      <MemoryRouter initialEntries={['/workspaces']}>
        <AppRouter />
      </MemoryRouter>,
    );

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Database unavailable');
    expect(alert).toHaveTextContent('INTERNAL_SERVER_ERROR');

    await user.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByRole('link', { name: 'Recovered Workspace' })).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
  });

  it('keeps ErrorAlert honest if explicitly given a normalized cancellation object', () => {
    const normalized = normalizeApiError({ code: 'ERR_CANCELED', name: 'CanceledError' });
    render(<ErrorAlert error={normalized} />);
    const alert = screen.getByRole('alert');
    expect(alert).toHaveTextContent('Request was canceled.');
    expect(alert).toHaveTextContent('REQUEST_CANCELED');
  });
});
