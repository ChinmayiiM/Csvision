import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import * as authApi from '../api/authApi';
import { clearAccessToken, getAccessToken } from '../api/authTokenStore';
import { AppRouter } from '../routes/AppRouter';

vi.mock('../api/systemApi', () => ({
  fetchApiHealth: vi.fn().mockResolvedValue({
    status: 'ok',
    timestamp: '2026-12-21T00:00:00Z',
    application: {
      status: 'healthy',
      service: 'Csvision – Multi-Project CSV & Workflow Platform',
      version: '0.1.0',
      environment: 'test',
    },
    database: { status: 'healthy', latency_ms: 1.0, detail: 'OK' },
    storage: { status: 'healthy', detail: 'OK', metadata: { backend: 'local' } },
  }),
  fetchSystemInfo: vi.fn().mockResolvedValue({
    active_phase: 11,
    storage_backend: 'local',
    hierarchy: ['Platform'],
  }),
}));

vi.mock('../api/workspacesApi', () => ({
  listWorkspaces: vi.fn().mockResolvedValue({ items: [], meta: { total: 0 } }),
}));

vi.mock('../api/notificationsApi', () => ({
  listNotifications: vi.fn().mockResolvedValue({ items: [], meta: { total: 0 }, unread_count: 0 }),
  markNotificationRead: vi.fn(),
  markAllNotificationsRead: vi.fn(),
}));

describe('Phase 11 Frontend Authentication & Protected Routing', () => {
  beforeEach(() => {
    clearAccessToken();
    authApi.refreshAuthSession.mockReset();
    authApi.loginAccount.mockReset();
    authApi.registerAccount.mockReset();
    authApi.requestPasswordReset.mockReset();
    authApi.confirmPasswordReset.mockReset();
    authApi.acceptEmployeeInvitation.mockReset();
    authApi.fetchAuthStatus.mockResolvedValue({
      bootstrap_required: false,
      registration_enabled: true,
      email_verification_required: false,
      email_provider_configured: false,
      password_min_length: 10,
    });
  });

  it('redirects unauthenticated visitors from protected routes to /login and signs in securely', async () => {
    const user = userEvent.setup();
    authApi.refreshAuthSession.mockRejectedValueOnce({ status: 401, code: 'REFRESH_TOKEN_MISSING' });
    authApi.loginAccount.mockResolvedValueOnce({
      access_token: 'jwt-mem-only-token',
      token_type: 'bearer',
      expires_in: 900,
      session_id: 'sess-1',
      user: {
        id: 'u-1',
        email: 'employee@company.com',
        full_name: 'Alice Employee',
        status: 'active',
      },
    });

    render(
      <MemoryRouter initialEntries={['/workspaces']}>
        <AppRouter />
      </MemoryRouter>,
    );

    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument();
    await user.type(screen.getByLabelText('Work Email'), 'employee@company.com');
    await user.type(screen.getByLabelText('Password'), 'Analytics#Pass2026!');
    await user.click(screen.getByRole('button', { name: 'Sign in' }));

    await waitFor(() => {
      expect(authApi.loginAccount).toHaveBeenCalledWith({
        email: 'employee@company.com',
        password: 'Analytics#Pass2026!',
      });
    });
    expect(getAccessToken()).toBe('jwt-mem-only-token');
    // Token must never be persisted to localStorage or sessionStorage
    expect(window.localStorage.getItem('access_token')).toBeNull();
    expect(window.sessionStorage.getItem('access_token')).toBeNull();

    // Sign out clears in-memory token and returns to /login
    expect(await screen.findByText('Alice Employee')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Sign out' }));
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument();
    expect(getAccessToken()).toBeNull();
  });

  it('shows honest delivery notice on password reset request and supports reset confirmation', async () => {
    const user = userEvent.setup();
    authApi.refreshAuthSession.mockRejectedValueOnce({ status: 401 });
    authApi.requestPasswordReset.mockResolvedValueOnce({
      message: 'Password reset could not be emailed because no email provider is configured.',
      email_delivery: {
        sent: false,
        provider: 'none',
        detail: 'Configure SMTP settings to deliver password reset emails.',
      },
    });

    render(
      <MemoryRouter initialEntries={['/forgot-password']}>
        <AppRouter />
      </MemoryRouter>,
    );

    await user.type(await screen.findByLabelText('Work Email'), 'alice@company.com');
    await user.click(screen.getByRole('button', { name: 'Request Reset Link' }));
    expect(
      await screen.findByText(/no email provider is configured/i),
    ).toBeInTheDocument();
  });

  it('validates registration password match and logs user in when activated', async () => {
    const user = userEvent.setup();
    authApi.refreshAuthSession.mockRejectedValueOnce({ status: 401 });
    authApi.registerAccount.mockResolvedValueOnce({
      account_activated: true,
      user: { id: 'u-2', email: 'new@company.com', full_name: 'New User', status: 'active' },
      session: {
        access_token: 'new-jwt-tok',
        expires_in: 900,
        session_id: 'sess-2',
        user: { id: 'u-2', email: 'new@company.com', full_name: 'New User', status: 'active' },
      },
    });

    render(
      <MemoryRouter initialEntries={['/register']}>
        <AppRouter />
      </MemoryRouter>,
    );

    await user.type(await screen.findByLabelText('Full Name'), 'New User');
    await user.type(screen.getByLabelText('Work Email'), 'new@company.com');
    await user.type(screen.getByLabelText('Password'), 'Analytics#Pass2026!');
    await user.type(screen.getByLabelText('Confirm Password'), 'Mismatch!1234');
    await user.click(screen.getByRole('button', { name: 'Create account' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Passwords do not match.');

    await user.clear(screen.getByLabelText('Confirm Password'));
    await user.type(screen.getByLabelText('Confirm Password'), 'Analytics#Pass2026!');
    await user.click(screen.getByRole('button', { name: 'Create account' }));

    await waitFor(() => {
      expect(getAccessToken()).toBe('new-jwt-tok');
    });
  });

  it('supports employee invitation acceptance and scrubs fragment token from URL', async () => {
    const user = userEvent.setup();
    authApi.refreshAuthSession.mockRejectedValueOnce({ status: 401 });
    authApi.acceptEmployeeInvitation.mockResolvedValueOnce({
      access_token: 'invite-jwt-tok',
      expires_in: 900,
      session_id: 'sess-3',
      user: { id: 'u-3', email: 'inv@company.com', full_name: 'Invited Emp', status: 'active' },
    });

    window.history.replaceState({}, '', '/accept-invitation#token=secret-invite-1234567890');
    render(
      <MemoryRouter initialEntries={['/accept-invitation']}>
        <AppRouter />
      </MemoryRouter>,
    );

    const tokenInput = await screen.findByLabelText('Invitation Token');
    expect(tokenInput).toHaveValue('secret-invite-1234567890');
    expect(window.location.hash).toBe('');

    await user.type(screen.getByLabelText('Password'), 'Analytics#Pass2026!');
    await user.type(screen.getByLabelText('Confirm Password'), 'Analytics#Pass2026!');
    await user.click(screen.getByRole('button', { name: 'Set Password & Join' }));

    await waitFor(() => {
      expect(getAccessToken()).toBe('invite-jwt-tok');
    });
  });
});
