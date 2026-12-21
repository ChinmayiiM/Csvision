import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { expect, test } from '@playwright/test';

const STATE_FILE =
  process.env.E2E_STATE_FILE ||
  'C:\\Users\\chinm\\.gemini\\antigravity\\brain\\a539a0db-ef88-41a6-a266-7eba1147e9fa\\scratch\\e2e_state.json';
const SCREENSHOT_DIR =
  process.env.E2E_SCREENSHOT_DIR ||
  'C:\\Users\\chinm\\.gemini\\antigravity\\brain\\a539a0db-ef88-41a6-a266-7eba1147e9fa\\scratch\\e2e_screenshots';
const SEED_MANAGER =
  'C:\\Users\\chinm\\.gemini\\antigravity\\brain\\a539a0db-ef88-41a6-a266-7eba1147e9fa\\scratch\\e2e_seed_manager.py';
const PYTHON_EXE = 'D:\\Analytics\\backend\\.venv\\Scripts\\python.exe';

const state = JSON.parse(fs.readFileSync(STATE_FILE, 'utf-8'));
fs.mkdirSync(SCREENSHOT_DIR, { recursive: true });

function shotPath(filename) {
  return path.join(SCREENSHOT_DIR, filename);
}

function runHelper(args) {
  return execFileSync(PYTHON_EXE, [SEED_MANAGER, ...args], {
    cwd: 'D:\\Analytics\\backend',
    encoding: 'utf-8',
  });
}

async function selectWorkspaceInUi(page, workspaceId) {
  const select = page.getByLabel('Active workspace selector');
  await expect(select).toBeVisible();
  await expect(select.locator(`option[value="${workspaceId}"]`)).toBeAttached();
  if ((await select.inputValue()) !== workspaceId) {
    await select.selectOption(workspaceId);
  }
}

test.describe('Phase 7 Team & Task Management Live Browser E2E', () => {
  test.beforeEach(async ({ page }) => {
    page._unexpectedErrors = [];
    page._pageErrors = [];

    page.on('pageerror', (err) => {
      page._pageErrors.push(err.message);
    });
    page.on('response', (res) => {
      if (res.status() >= 500) {
        page._unexpectedErrors.push(`HTTP ${res.status()} ${res.url()}`);
      }
    });

    await page.addInitScript((wsId) => {
      window.localStorage.setItem('analytics_active_workspace_id', wsId);
    }, state.ws_a.id);
  });

  test.afterEach(async ({ page }) => {
    expect(page._pageErrors, 'Uncaught page errors').toEqual([]);
    expect(page._unexpectedErrors, 'Server 5xx errors').toEqual([]);
  });

  test('1. Admin Employee Directory: search, role/status/project filters, pagination & detail panel', async ({
    page,
  }) => {
    await page.goto('/tasks');
    await selectWorkspaceInUi(page, state.ws_a.id);

    const teamNav = page.getByRole('navigation', { name: 'Team management' });
    const myWorkNav = page.getByRole('navigation', { name: 'My work' });
    await expect(teamNav.getByRole('link', { name: /Team Overview/i })).toBeVisible();
    await expect(teamNav.getByRole('link', { name: /Employees/i })).toBeVisible();
    await expect(teamNav.getByRole('link', { name: /All Tasks/i })).toBeVisible();
    await expect(teamNav.getByRole('link', { name: /Workload/i })).toBeVisible();
    await expect(teamNav.getByRole('link', { name: /Review Queue/i })).toBeVisible();
    await expect(myWorkNav.getByRole('link', { name: /My Tasks/i })).toBeVisible();

    await teamNav.getByRole('link', { name: /Employees/i }).click();
    await expect(page).toHaveURL(/\/team\/employees$/);
    await expect(page.getByRole('heading', { name: 'Workspace Employees Directory' })).toBeVisible();
    await expect(page.getByText(state.ws_a.name).first()).toBeVisible();

    // Verify 23 total / 22 active / 1 owner / 1 suspended from seeded PostgreSQL members
    await expect(page.getByText('QA Test Analyst')).toBeVisible();
    await expect(page.getByText('QA Project Alpha: EDITOR').first()).toBeVisible();
    await expect(page.getByText('QA Project Beta: VIEWER')).toBeVisible();

    // Verify real 2-page pagination (23 members, limit 20)
    await expect(page.getByText(/Showing 1–20 of 23/i)).toBeVisible();
    await page.getByRole('button', { name: 'Next' }).click();
    await expect(page.getByText(/Showing 21–23 of 23/i)).toBeVisible();
    await page.getByRole('button', { name: 'Previous' }).click();
    await expect(page.getByText(/Showing 1–20 of 23/i)).toBeVisible();

    // Membership status filter = suspended -> disables + Assign Task
    await page.getByLabel('Membership Status').selectOption('suspended');
    await expect(page.getByText('QA Suspended Member')).toBeVisible();
    await expect(page.getByText('QA Test Analyst')).not.toBeVisible();
    const suspendedRow = page.locator('tr', { hasText: 'QA Suspended Member' });
    await expect(suspendedRow.getByRole('button', { name: '+ Assign Task' })).toBeDisabled();

    // Reset + Role filter = project:editor
    await page.getByRole('button', { name: 'Reset' }).click();
    await page.getByLabel('Role').selectOption('project:editor');
    await expect(page.getByText('QA Test Analyst')).toBeVisible();
    await expect(page.getByText('QA Peer Editor')).toBeVisible();
    await expect(page.getByText('Development Workspace Owner')).not.toBeVisible();

    // Project filter = QA Project Beta
    await page.getByLabel('Role').selectOption('');
    await page.getByLabel('Project').selectOption(state.proj_a2.id);
    await expect(page.getByText('QA Test Analyst')).toBeVisible();
    await expect(page.getByText('QA Peer Editor')).not.toBeVisible();

    // Search + Open Employee Detail Panel
    await page.getByRole('button', { name: 'Reset' }).click();
    await page.getByLabel('Search Employees').fill('QA Test Analyst');
    await expect(page.getByText('QA Test Analyst')).toBeVisible();
    const analystRow = page.locator('tr', { hasText: 'QA Test Analyst' });
    await analystRow.getByRole('button', { name: 'Details' }).click();

    const detailRegion = page.getByRole('region', {
      name: 'Employee workload and assigned tasks detail panel',
    });
    await expect(detailRegion).toBeVisible();
    await expect(detailRegion.getByText('QA Analyst Submission Review Target')).toBeVisible();
    await page.screenshot({ path: shotPath('01-employees-directory-detail.png'), fullPage: true });

    // Phase 8 check: + Create Task excludes suspended member & closes via Escape restoring trigger focus
    const createBtn = page.getByRole('button', { name: '+ Create Task' });
    await createBtn.click();
    const modal = page.getByRole('dialog');
    await expect(modal.getByRole('option', { name: /QA Test Analyst/i })).toBeAttached();
    await expect(modal.getByRole('option', { name: /QA Suspended Member/i })).not.toBeAttached();
    await page.keyboard.press('Escape');
    await expect(modal).not.toBeVisible();
    await expect(createBtn).toBeFocused();
  });

  test('2. Admin Team Overview, unassigned assignment, task creation, employee task check, reassignment & 403 boundary', async ({
    page,
  }) => {
    await page.goto('/tasks');
    await selectWorkspaceInUi(page, state.ws_a.id);

    await expect(page.getByRole('heading', { name: 'Team & Task Overview' })).toBeVisible();
    await expect(page.getByText('Total Employees')).toBeVisible();
    await expect(page.getByText('Active Employees')).toBeVisible();
    await expect(page.getByText('Unassigned Tasks', { exact: true })).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Unassigned Tasks (1)' })).toBeVisible();
    await expect(page.getByText('QA Unassigned Queue Item').first()).toBeVisible();
    await page.screenshot({ path: shotPath('02-team-overview.png'), fullPage: true });

    // 1. Assign existing unassigned task -> QA Peer Editor
    await page.getByRole('button', { name: 'Assign Unassigned Task' }).click();
    const assignDialog = page.getByRole('dialog');
    await expect(assignDialog.getByText('Current Assignee:')).toBeVisible();
    await expect(assignDialog.getByText('Unassigned').first()).toBeVisible();
    await assignDialog.getByLabel(/Select Eligible Employee/i).selectOption(state.peer.user_id);
    await assignDialog.getByLabel(/Assignment Note/i).fill('Assigning to QA Peer Editor');
    await assignDialog.getByRole('button', { name: 'Confirm Assignment' }).click();
    await expect(assignDialog).not.toBeVisible();
    await expect(page.getByRole('heading', { name: 'Unassigned Tasks (0)' })).toBeVisible();

    // Verify 403 Forbidden if non-assignee dev.owner tries to Start task assigned to QA Peer Editor
    await page.goto(`/tasks/${state.t_unassigned.id}`);
    await page.getByRole('button', { name: 'Start Task' }).click();
    await expect(page.getByRole('alert').filter({ hasText: /FORBIDDEN|Permission Denied/i }).first()).toBeVisible();

    // Verify destructive unassign confirmation guard on TaskDetailPage (cancel preserves QA Peer Editor)
    await page.getByLabel('Reassign Employee').selectOption('');
    await page.getByRole('button', { name: 'Reassign Task' }).click();
    await expect(page.getByRole('heading', { name: 'Remove Task Assignee' })).toBeVisible();
    await page.getByRole('dialog').getByRole('button', { name: 'Cancel' }).click();
    await expect(page.getByRole('heading', { name: 'Remove Task Assignee' })).not.toBeVisible();

    // 2. Return to Team Overview -> Create Task (GENERAL, assigned to QA Test Analyst)
    await page.goto('/tasks');
    await page.getByRole('button', { name: '+ Create Task' }).first().click();
    const createDialog = page.getByRole('dialog');

    // Validation on empty title
    await createDialog.getByRole('button', { name: 'Create Task', exact: true }).click();
    await expect(createDialog.getByText(/at least 2 non-whitespace characters/i)).toBeVisible();

    await createDialog.getByLabel('Title').fill('E2E Admin Assigned Deliverable');
    await createDialog.getByLabel('Description').fill('Created during Playwright live E2E test');
    await createDialog.getByLabel('Priority').selectOption('HIGH');
    await createDialog.getByLabel('Deadline (UTC converted)').fill('2026-12-30T15:30');
    await createDialog.getByLabel(/Assign Employee/i).selectOption(state.analyst.user_id);
    await createDialog.getByRole('button', { name: 'Create Task', exact: true }).click();
    await expect(createDialog).not.toBeVisible();

    // 3. Verify task appears in All Tasks -> Table View with QA Test Analyst
    await page.getByRole('navigation', { name: 'Team management' }).getByRole('link', { name: /All Tasks/i }).click();
    await page.getByRole('button', { name: 'Table View' }).click();
    const createdRow = page.locator('tr', { hasText: 'E2E Admin Assigned Deliverable' });
    await expect(createdRow).toBeVisible();
    await expect(createdRow.getByText('QA Test Analyst')).toBeVisible();

    // 4. Open Employee Profile (/team/employees/:analystId) -> verify task appears & reassign to dev.owner
    await page.goto(`/team/employees/${state.analyst.user_id}`);
    const detailRegion = page.getByRole('region', {
      name: 'Employee workload and assigned tasks detail panel',
    });
    const detailRow = detailRegion.locator('tr', { hasText: 'E2E Admin Assigned Deliverable' });
    await expect(detailRow).toBeVisible();
    await detailRow.getByRole('button', { name: 'Reassign' }).click();

    const reassignModal = page.getByRole('dialog');
    await expect(reassignModal.getByRole('heading', { name: 'Reassign Task' })).toBeVisible();
    await reassignModal.getByLabel(/Select Eligible Employee/i).selectOption(state.dev_owner_id);
    await reassignModal.getByLabel(/Assignment Note/i).fill('Reassigned to Development Owner for completion');
    await reassignModal.getByRole('button', { name: 'Confirm Reassignment' }).click();
    await expect(reassignModal).not.toBeVisible();
    await expect(detailRegion.getByText('E2E Admin Assigned Deliverable')).not.toBeVisible();
  });

  test('3. Task lifecycle (My Tasks -> Detail -> 409 lock -> Self-Review 403 -> Reject -> Rework -> Approve), Workload & Project pages', async ({
    page,
  }) => {
    // 1. My Tasks: Start Work -> Save % -> Comment -> Submit
    await page.goto('/tasks/my');
    await selectWorkspaceInUi(page, state.ws_a.id);

    const myCard = page.locator('article', { hasText: 'E2E Admin Assigned Deliverable' });
    await expect(myCard).toBeVisible();
    await myCard.getByRole('button', { name: 'Start Work' }).click();
    await expect(myCard.getByText('In Progress').first()).toBeVisible();

    const pctInput = myCard.getByLabel(/Progress percent for E2E Admin Assigned Deliverable/i);
    await pctInput.fill('55');
    await myCard.getByRole('button', { name: 'Save %' }).click();
    await expect(myCard.getByText('55%')).toBeVisible();

    await myCard.getByRole('button', { name: 'Comment' }).click();
    await myCard.getByLabel('Comment for E2E Admin Assigned Deliverable').fill('Live E2E My Tasks comment');
    await myCard.getByRole('button', { name: 'Post' }).click();
    await page.screenshot({ path: shotPath('03-my-tasks.png'), fullPage: true });

    await myCard.getByRole('button', { name: 'Submit' }).click();
    await expect(myCard.getByText('Submitted').first()).toBeVisible();

    // 2. Open Detail of E2E Admin Assigned Deliverable to verify comments & timeline
    await myCard.getByRole('link', { name: 'Details' }).click();
    await expect(page.getByText('Live E2E My Tasks comment')).toBeVisible();
    await expect(page.getByRole('heading', { name: /Immutable Activity Timeline/i })).toBeVisible();

    // 3. Test real 409 Optimistic Lock Conflict on a fresh IN_PROGRESS task
    await page.goto('/tasks/all');
    await page.getByRole('button', { name: '+ Create Task' }).click();
    const createDlg = page.getByRole('dialog');
    await createDlg.getByLabel('Title').fill('QA Lock Conflict Check Task');
    await createDlg.getByLabel(/Assign Employee/i).selectOption(state.dev_owner_id);
    await createDlg.getByRole('button', { name: 'Create Task', exact: true }).click();
    await expect(createDlg).not.toBeVisible();

    await page.getByRole('link', { name: 'QA Lock Conflict Check Task' }).click();
    await page.getByRole('button', { name: 'Start Task' }).click();
    await expect(page.getByText(/Version 2/i)).toBeVisible();

    const conflictTaskUrl = page.url();
    const conflictTaskId = conflictTaskUrl.split('/tasks/')[1];
    runHelper(['bump_version', conflictTaskId]);

    await page.getByLabel('Progress %', { exact: true }).fill('70');
    await page.getByRole('button', { name: 'Update Progress' }).click();
    await expect(page.getByText(/Optimistic Lock Conflict \(v3\)/i)).toBeVisible();

    // 4. Review Queue: verify Self-Review 403 on own submission, then Reject -> Rework -> Approve teammate submission
    await page.goto('/tasks/review');
    await page.getByRole('button', { name: /E2E Admin Assigned Deliverable/i }).click();
    await page.getByRole('button', { name: 'Approve Work' }).click();
    await expect(page.getByRole('alert').filter({ hasText: /FORBIDDEN|Permission Denied/i }).first()).toBeVisible();

    await page.getByRole('button', { name: /QA Analyst Submission Review Target/i }).click();
    // Mandatory rejection reason check
    await page.getByRole('button', { name: 'Reject with Reason' }).click();
    await expect(page.getByText(/Rejection reason must be at least 3 characters/i)).toBeVisible();

    await page.getByLabel(/Rejection Reason/i).fill('Include regional variance chart');
    await page.getByRole('button', { name: 'Reject with Reason' }).click();
    await expect(
      page.getByRole('button', { name: /QA Analyst Submission Review Target/i }),
    ).not.toBeVisible();

    // Simulate teammate resuming rejected task, updating progress, and resubmitting in PostgreSQL
    runHelper(['teammate_rework', state.t_review_target_id]);
    await page.reload();
    await page.getByRole('button', { name: /QA Analyst Submission Review Target/i }).click();
    await expect(page.getByText('Resubmitted after rework').first()).toBeVisible();
    await expect(page.getByRole('heading', { name: /Immutable Activity Timeline/i })).toBeVisible();
    await page.getByLabel(/Review Note/i).fill('Verified after rework');
    await page.getByRole('button', { name: 'Approve Work' }).click();

    await page.getByRole('button', { name: 'Approved History' }).click();
    await expect(page.getByRole('button', { name: /QA Analyst Submission Review Target/i })).toBeVisible();
    await page.screenshot({ path: shotPath('04-review-queue.png'), fullPage: true });

    // 5. Workload page & Chart.js canvas + Phase 8 unclipped sticky Inspect Tasks button check
    await page.goto('/tasks/workload');
    await expect(page.getByRole('heading', { name: 'Employee Workload & Capacity' })).toBeVisible();
    await expect(page.locator('canvas')).toBeVisible();
    const inspectBtn = page.getByRole('link', { name: /Inspect tasks for QA Test Analyst/i });
    await expect(inspectBtn).toBeVisible();
    const inspectBox = await inspectBtn.boundingBox();
    expect(inspectBox).toBeTruthy();
    expect(inspectBox.x + inspectBox.width).toBeLessThanOrEqual(1440);
    await page.screenshot({ path: shotPath('05-workload.png'), fullPage: true });

    await inspectBtn.click();
    await expect(page).toHaveURL(new RegExp(`/tasks/all\\?assignee_id=${state.analyst.user_id}`));
    await expect(page.getByText('QA Analyst Submission Review Target')).toBeVisible();

    // 6. All Project-scoped Task routes + Analytics route sanity check
    for (const url of [
      `/projects/${state.proj_a1.id}/tasks`,
      `/projects/${state.proj_a1.id}/tasks/overview`,
      `/projects/${state.proj_a1.id}/tasks/workload`,
      `/projects/${state.proj_a1.id}/tasks/review`,
      `/projects/${state.proj_a1.id}/analytics`,
    ]) {
      await page.goto(url);
      await expect(page.getByText(/relation "tasks" does not exist/i)).not.toBeVisible();
      await expect(page.locator('h1')).toBeVisible();
    }
  });

  test('4. Workspace isolation, direct URL refresh, and browser back/forward navigation', async ({
    page,
  }) => {
    await page.goto('/tasks/all');
    await selectWorkspaceInUi(page, state.ws_a.id);
    await expect(page.getByText('QA Unassigned Queue Item')).toBeVisible();

    // Switch to Workspace B -> zero leakage, zero REQUEST_CANCELLED
    await selectWorkspaceInUi(page, state.ws_b.id);
    await expect(page.getByText('QA Workspace B Isolated Task')).toBeVisible();
    await expect(page.getByText('QA Unassigned Queue Item')).not.toBeVisible();
    await expect(page.getByText(/REQUEST_CANCELLED/i)).not.toBeVisible();

    // Switch back to Workspace A via Team Management nav + test Back/Forward & Reload
    await selectWorkspaceInUi(page, state.ws_a.id);
    await page.goto(`/team/employees/${state.analyst.user_id}`);
    await page.reload();
    await expect(page.getByRole('heading', { name: 'QA Test Analyst' })).toBeVisible();

    await page.goto(`/tasks/${state.t_review_target_id}`);
    await expect(page.getByRole('heading', { name: 'QA Analyst Submission Review Target' })).toBeVisible();
    await page.goBack();
    await expect(page).toHaveURL(new RegExp(`/team/employees/${state.analyst.user_id}`));
    await page.goForward();
    await expect(page).toHaveURL(new RegExp(`/tasks/${state.t_review_target_id}`));

    // Phase 8: switching workspace on EmployeesPage with ?member=... must clear detail panel cleanly (no 404)
    await page.goto(`/team/employees?member=${state.analyst.user_id}`);
    await expect(page.getByRole('region', { name: 'Employee workload and assigned tasks detail panel' })).toBeVisible();
    await selectWorkspaceInUi(page, state.ws_b.id);
    await expect(page.getByRole('region', { name: 'Employee workload and assigned tasks detail panel' })).not.toBeVisible();
    await expect(page.getByText(/Resource Not Found/i)).not.toBeVisible();

    // Direct invalid task UUID 404 renders recovery navigation cleanly
    await selectWorkspaceInUi(page, state.ws_a.id);
    await page.goto('/tasks/00000000-0000-0000-0000-000000000000');
    await expect(page.getByRole('heading', { name: 'Task Unavailable' })).toBeVisible();
    await expect(page.getByText(/Resource Not Found/i)).toBeVisible();
    await expect(page.getByRole('link', { name: /All Tasks & Board/i })).toBeVisible();
  });

  test('5. Visual and responsive layout QA across Desktop, Tablet, and Mobile viewports', async ({
    page,
  }) => {
    const viewports = [
      { name: 'desktop', width: 1440, height: 900 },
      { name: 'tablet', width: 768, height: 1024 },
      { name: 'mobile', width: 390, height: 844 },
    ];
    const routes = [
      '/tasks',
      '/team/employees',
      '/tasks/all',
      '/tasks/workload',
      '/tasks/review',
      '/notifications',
    ];

    for (const vp of viewports) {
      await page.setViewportSize({ width: vp.width, height: vp.height });
      for (const route of routes) {
        await page.goto(route);
        await selectWorkspaceInUi(page, state.ws_a.id);
        await expect(page.locator('h1')).toBeVisible();
        await page.waitForLoadState('networkidle');

        const overflowInfo = await page.evaluate(() => {
          const overflowPx = document.documentElement.scrollWidth - window.innerWidth;
          const offenders = [];
          if (overflowPx > 2) {
            document.querySelectorAll('*').forEach((el) => {
              const r = el.getBoundingClientRect();
              if (r.right > window.innerWidth + 2) {
                offenders.push(`${el.tagName}.${String(el.className).slice(0, 40)}:${Math.round(r.right)}`);
              }
            });
          }
          return { overflowPx, offenders: offenders.slice(0, 5) };
        });
        expect(
          overflowInfo.overflowPx,
          `Page overflow on ${vp.name} ${route}: ${overflowInfo.offenders.join(', ')}`,
        ).toBeLessThanOrEqual(2);
      }
    }

    // Mobile drawer toggle + Create Modal fit check
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto('/team/employees');
    await selectWorkspaceInUi(page, state.ws_a.id);
    await expect(page.getByText('QA Test Analyst')).toBeVisible();
    await page.screenshot({ path: shotPath('06-mobile-employees.png'), fullPage: true });

    const menuBtn = page.getByRole('button', { name: 'Toggle navigation menu' });
    await expect(menuBtn).toBeVisible();
    await menuBtn.click();
    await expect(page.locator('#platform-sidebar')).toHaveClass(/is-open/);
    await page.getByRole('button', { name: 'Close navigation' }).click();
    await expect(page.locator('#platform-sidebar')).not.toHaveClass(/is-open/);

    await page.getByRole('button', { name: '+ Create Task' }).click();
    const dlg = page.getByRole('dialog');
    const box = await dlg.boundingBox();
    expect(box.width).toBeLessThanOrEqual(390);
    await dlg.getByRole('button', { name: 'Cancel' }).click();

    // Phase 8 check: mobile Workload page shows horizontal scroll indicator and zero page overflow
    await page.goto('/tasks/workload');
    await expect(page.getByText(/Horizontal scroll active/i)).toBeVisible();

    await page.goto('/tasks/all');
    await expect(page.getByLabel('Task status Kanban board')).toBeVisible();
    await page.screenshot({ path: shotPath('07-mobile-kanban.png'), fullPage: true });

    await page.setViewportSize({ width: 768, height: 1024 });
    await page.goto('/tasks');
    await selectWorkspaceInUi(page, state.ws_a.id);
    await expect(page.getByRole('heading', { name: 'Team & Task Overview' })).toBeVisible();
    await page.waitForLoadState('networkidle');
    await page.screenshot({ path: shotPath('08-tablet-overview.png'), fullPage: true });
  });

  test('6. In-app Notification Bell, Notification Center, filters, mark read & deadline reminders', async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto('/tasks');
    await selectWorkspaceInUi(page, state.ws_a.id);

    // Create a due-soon task assigned to dev.owner and run real UTC reminder cycle in PostgreSQL
    await page.getByRole('button', { name: '+ Create Task' }).first().click();
    const dlg = page.getByRole('dialog');
    await dlg.getByLabel('Title').fill('QA Notification Reminder Deliverable');
    await dlg.getByLabel('Description').fill('Testing Phase 9 reminder scheduler and in-app notification center');
    await dlg.getByLabel('Priority').selectOption('URGENT');
    await dlg.getByLabel(/Assign Employee/i).selectOption(state.dev_owner_id);
    await dlg.getByRole('button', { name: 'Create Task', exact: true }).click();
    await expect(dlg).not.toBeVisible();

    await page.getByRole('navigation', { name: 'Team management' }).getByRole('link', { name: /All Tasks/i }).click();
    await page.getByRole('link', { name: 'QA Notification Reminder Deliverable' }).click();
    await expect(page).toHaveURL(/\/tasks\/[0-9a-f-]+$/);
    const reminderTaskId = page.url().split('/tasks/')[1];

    const remOut = runHelper(['run_reminders', reminderTaskId]);
    expect(remOut).toContain('REMINDER_CYCLE_COMPLETE');

    await page.reload();
    const bellBtn = page.getByRole('button', { name: /Notifications \(\d+ unread\)/i });
    await expect(bellBtn).toBeVisible();
    await expect(page.getByTestId('notification-unread-badge')).toBeVisible();

    await bellBtn.click();
    const bellPanel = page.getByRole('dialog', { name: 'Recent notifications' });
    await expect(bellPanel).toBeVisible();
    await expect(
      bellPanel.getByText(/Upcoming deadline \(2h window\): QA Notification Reminder Deliverable/i),
    ).toBeVisible();
    await expect(bellPanel.getByText(/Submission ready for review/i).first()).toBeVisible();
    await page.screenshot({ path: shotPath('09-notification-bell.png'), fullPage: true });

    await bellPanel.getByRole('link', { name: /View all notifications/i }).click();
    await expect(page).toHaveURL(/\/notifications$/);
    await expect(page.getByRole('heading', { name: 'Notification Center' })).toBeVisible();
    await expect(
      page.getByText(/Upcoming deadline \(2h window\): QA Notification Reminder Deliverable/i),
    ).toBeVisible();
    await page.screenshot({ path: shotPath('10-notification-center.png'), fullPage: true });

    // Filter by Notification Type = TASK_DUE_SOON
    await page.getByLabel('Notification Type').selectOption('TASK_DUE_SOON');
    await expect(page.getByText(/Submission ready for review/i)).toHaveCount(0);
    await expect(
      page.getByText(/Upcoming deadline \(2h window\): QA Notification Reminder Deliverable/i),
    ).toBeVisible();

    // Workspace filter isolation check: WS B shows zero WS A notifications
    await page.getByLabel('Notification Type').selectOption('');
    await page.getByLabel('Workspace', { exact: true }).selectOption(state.ws_b.id);
    await expect(page.getByRole('heading', { name: 'No matching notifications' })).toBeVisible();
    await page.getByRole('button', { name: 'Reset Filters' }).click();

    // Unread tab -> mark single notification read -> verify moves to Read tab
    await page
      .getByRole('group', { name: 'Notification read status' })
      .getByRole('button', { name: 'Unread', exact: true })
      .click();
    const reminderCard = page.locator('article', { hasText: 'QA Notification Reminder Deliverable' }).first();
    await expect(reminderCard).toBeVisible();
    await reminderCard.getByRole('button', { name: 'Mark as read' }).click();
    await expect(page.locator('article', { hasText: 'QA Notification Reminder Deliverable' })).toHaveCount(0);

    await page
      .getByRole('group', { name: 'Notification read status' })
      .getByRole('button', { name: 'Read', exact: true })
      .click();
    await expect(page.locator('article', { hasText: 'QA Notification Reminder Deliverable' }).first()).toBeVisible();

    // Mark remaining unread notifications as read -> badge disappears cleanly
    await page
      .getByRole('group', { name: 'Notification read status' })
      .getByRole('button', { name: 'Unread', exact: true })
      .click();
    await page.getByRole('button', { name: 'Mark all as read' }).click();
    await expect(page.getByRole('heading', { name: 'No unread notifications' })).toBeVisible();
    await expect(page.getByTestId('notification-unread-badge')).toHaveCount(0);

    // Open Task link navigates back cleanly to /tasks/:taskId
    await page
      .getByRole('group', { name: 'Notification read status' })
      .getByRole('button', { name: 'All', exact: true })
      .click();
    const firstCard = page.locator('article', { hasText: 'QA Notification Reminder Deliverable' }).first();
    await firstCard.getByRole('button', { name: /Open Task/i }).click();
    await expect(page).toHaveURL(new RegExp(`/tasks/${reminderTaskId}$`));
  });
});
