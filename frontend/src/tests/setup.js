import '@testing-library/jest-dom/vitest';
import { configure } from '@testing-library/react';
import { beforeEach, vi } from 'vitest';

configure({ asyncUtilTimeout: 4000 });

vi.mock('../api/authApi', () => ({
  fetchAuthStatus: vi.fn(),
  refreshAuthSession: vi.fn(),
  loginAccount: vi.fn(),
  registerAccount: vi.fn(),
  activateAccount: vi.fn(),
  logoutAccount: vi.fn(),
  logoutAllSessions: vi.fn(),
  fetchCurrentUser: vi.fn(),
  createWorkspaceInvitation: vi.fn(),
  acceptEmployeeInvitation: vi.fn(),
  requestPasswordReset: vi.fn(),
  confirmPasswordReset: vi.fn(),
}));

import * as authApi from '../api/authApi';

export const DEFAULT_TEST_USER = {
  id: '00000000-0000-0000-0000-000000000001',
  email: 'test.owner@example.com',
  full_name: 'Test Workspace Owner',
  status: 'active',
};

export function applyDefaultAuthMocks() {
  authApi.fetchAuthStatus.mockResolvedValue({
    bootstrap_required: false,
    registration_enabled: true,
    email_verification_required: false,
    email_provider_configured: false,
    password_min_length: 10,
  });
  authApi.refreshAuthSession.mockResolvedValue({
    access_token: 'test-access-token',
    token_type: 'bearer',
    expires_in: 900,
    session_id: '00000000-0000-0000-0000-000000000099',
    user: DEFAULT_TEST_USER,
  });
  authApi.logoutAccount.mockResolvedValue({
    message: 'Signed out successfully.',
    revoked_sessions: 1,
  });
}

beforeEach(() => {
  applyDefaultAuthMocks();
});
