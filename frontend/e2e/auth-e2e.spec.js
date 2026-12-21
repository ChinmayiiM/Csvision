import { expect, test } from '@playwright/test';

const SUFFIX = `${Date.now()}_${Math.random().toString(36).slice(2, 6)}`;
const EMP_A_EMAIL = `e2e.auth.owner.${SUFFIX}@example.com`;
const EMP_B_EMAIL = `e2e.auth.other.${SUFFIX}@example.com`;
const PASSWORD = 'Analytics#Auth2026!';
const WS_A_NAME = `E2E Auth Tenant A ${SUFFIX}`;

test.describe('Phase 11 Authentication, Session Restoration & Multi-User Isolation', () => {
  test('protects routes, restores sessions across reload, isolates separate browser contexts, and signs out cleanly', async ({
    browser,
  }) => {
    const contextA = await browser.newContext();
    const contextB = await browser.newContext();
    const pageA = await contextA.newPage();
    const pageB = await contextB.newPage();

    try {
      // 1. Unauthenticated visit redirects to /login
      await pageA.goto('/workspaces');
      await expect(pageA).toHaveURL(/\/login$/);
      await expect(pageA.getByRole('heading', { name: 'Sign in' })).toBeVisible();

      // 2. Register Employee A in Context A
      await pageA.getByRole('link', { name: 'Create account' }).click();
      await pageA.getByLabel('Full Name').fill('E2E Auth Owner A');
      await pageA.getByLabel('Work Email').fill(EMP_A_EMAIL);
      await pageA.getByLabel('Password', { exact: true }).fill(PASSWORD);
      await pageA.getByLabel('Confirm Password').fill(PASSWORD);
      await pageA.getByRole('button', { name: 'Create account' }).click();

      await expect(pageA.getByRole('heading', { name: 'Platform Foundation Console' })).toBeVisible();
      await expect(pageA.getByText('E2E Auth Owner A')).toBeVisible();
      // Confirm no JWT token is written to localStorage or sessionStorage
      const storageDump = await pageA.evaluate(() => ({
        ls: JSON.stringify(window.localStorage),
        ss: JSON.stringify(window.sessionStorage),
      }));
      expect(storageDump.ls).not.toContain('eyJ');
      expect(storageDump.ss).not.toContain('eyJ');

      // 3. Reload restores session transparently via HttpOnly refresh cookie
      await pageA.reload();
      await expect(pageA.getByRole('heading', { name: 'Platform Foundation Console' })).toBeVisible();
      await expect(pageA.getByText('0012_auth_and_sessions', { exact: true })).toBeVisible();

      // 4. Employee A creates an isolated workspace (inline Create Workspace form)
      await pageA.goto('/workspaces');
      await pageA.getByRole('button', { name: /New Workspace|Create First Workspace/i }).first().click();
      await pageA.getByLabel(/Workspace Name/i).fill(WS_A_NAME);
      await pageA.getByRole('button', { name: 'Create Workspace' }).click();
      await expect(pageA.getByText(WS_A_NAME).first()).toBeVisible();

      // 5. Register independent Employee B in isolated Context B
      await pageB.goto('/register');
      await pageB.getByLabel('Full Name').fill('E2E Auth Other B');
      await pageB.getByLabel('Work Email').fill(EMP_B_EMAIL);
      await pageB.getByLabel('Password', { exact: true }).fill(PASSWORD);
      await pageB.getByLabel('Confirm Password').fill(PASSWORD);
      await pageB.getByRole('button', { name: 'Create account' }).click();
      await expect(pageB.getByText('E2E Auth Other B')).toBeVisible();

      // Employee B cannot see Employee A's workspace
      await pageB.goto('/workspaces');
      await expect(pageB.getByText(WS_A_NAME)).toHaveCount(0);
      await expect(pageB.getByText('E2E Auth Owner A')).toHaveCount(0);

      // 6. Employee A signs out -> protected route redirects back to /login
      await pageA.getByRole('button', { name: 'Sign out' }).click();
      await expect(pageA).toHaveURL(/\/login$/);
      await pageA.goto('/workspaces');
      await expect(pageA).toHaveURL(/\/login$/);

      // 7. Employee A signs back in cleanly
      await pageA.getByLabel('Work Email').fill(EMP_A_EMAIL);
      await pageA.getByLabel('Password', { exact: true }).fill(PASSWORD);
      await pageA.getByRole('button', { name: 'Sign in' }).click();
      await expect(pageA.getByText(WS_A_NAME).first()).toBeVisible();
    } finally {
      await contextA.close();
      await contextB.close();
    }
  });
});
