import { test, expect } from '@playwright/test';

test.describe('Critical User Workflows', () => {
  test('Home page loads and shows hub', async ({ page }) => {
    await page.goto('/', { timeout: 30000 });
    await expect(page).toHaveTitle(/CORTEX/);
    await expect(page.locator('text=Chat')).toBeVisible({ timeout: 10000 });
    await expect(page.locator('text=Search')).toBeVisible();
    await expect(page.locator('text=Models')).toBeVisible();
  });

  test('Chat page - empty state visible', async ({ page }) => {
    await page.goto('/chat', { timeout: 30000 });
    await expect(page.locator('text=Ask Cortex anything')).toBeVisible({ timeout: 10000 });
    await expect(page.locator('text=Summarize')).toBeVisible();
    await expect(page.locator('text=Search code')).toBeVisible();
  });

  test('Settings page - tabs navigation', async ({ page }) => {
    await page.goto('/settings', { timeout: 30000 });
    await expect(page.locator('text=Settings')).toBeVisible({ timeout: 10000 });
    await expect(page.locator('button:has-text("GitHub")')).toBeVisible();
    await expect(page.locator('button:has-text("Profile")')).toBeVisible();
    await expect(page.locator('button:has-text("Models")')).toBeVisible();
    await expect(page.locator('button:has-text("Vault")')).toBeVisible();
  });

  test('Models page loads', async ({ page }) => {
    await page.goto('/models', { timeout: 30000 });
    await expect(page.locator('text=Models')).toBeVisible({ timeout: 10000 });
    await expect(page.locator('button:has-text("Browse")')).toBeVisible();
    await expect(page.locator('button:has-text("Compare")')).toBeVisible();
  });

  test('Code page - LSP/Skills/MCP tabs', async ({ page }) => {
    await page.goto('/code', { timeout: 30000 });
    await expect(page.locator('text=GitHub')).toBeVisible({ timeout: 10000 });
    await expect(page.locator('text=LSP')).toBeVisible();
    await expect(page.locator('text=Skills')).toBeVisible();
    await expect(page.locator('text=MCP')).toBeVisible();
    await expect(page.locator('text=v1.12')).toBeVisible();
  });

  test('Developer page loads', async ({ page }) => {
    await page.goto('/developer', { timeout: 30000 });
    await expect(page.locator('text=Developer')).toBeVisible({ timeout: 10000 });
    await expect(page.locator('button:has-text("Model Catalog")')).toBeVisible();
    await expect(page.locator('button:has-text("GitHub")')).toBeVisible();
  });

  test('Intelligence page loads', async ({ page }) => {
    await page.goto('/intelligence', { timeout: 30000 });
    await expect(page.locator('text=Intelligence')).toBeVisible({ timeout: 10000 });
    await expect(page.locator('text=Vector search')).toBeVisible();
  });

  test('Profile page loads', async ({ page }) => {
    await page.goto('/profile', { timeout: 30000 });
    await expect(page.locator('text=Profile')).toBeVisible({ timeout: 10000 });
  });
});

test.describe('Mobile Responsiveness', () => {
  test('Hub page on mobile viewport', async ({ page }) => {
    await page.setViewportSize({ width: 375, height: 667 });
    await page.goto('/', { timeout: 30000 });
    await expect(page.locator('text=Chat')).toBeVisible({ timeout: 10000 });
    const chatButton = page.locator('button:has-text("Chat")').first();
    await expect(chatButton).toBeVisible();
  });

  test('Chat page on mobile viewport', async ({ page }) => {
    await page.setViewportSize({ width: 375, height: 667 });
    await page.goto('/chat', { timeout: 30000 });
    await expect(page.locator('text=Ask Cortex anything')).toBeVisible({ timeout: 10000 });
    await expect(page.locator('textarea, input[type="text"]').first()).toBeVisible();
  });

  test('Settings page on mobile viewport', async ({ page }) => {
    await page.setViewportSize({ width: 375, height: 667 });
    await page.goto('/settings', { timeout: 30000 });
    await expect(page.locator('text=Settings')).toBeVisible({ timeout: 10000 });
    await expect(page.locator('button:has-text("GitHub")')).toBeVisible();
  });

  test('Profile page on mobile viewport', async ({ page }) => {
    await page.setViewportSize({ width: 375, height: 667 });
    await page.goto('/profile', { timeout: 30000 });
    await expect(page.locator('text=Profile')).toBeVisible({ timeout: 10000 });
    await expect(page.locator('input[placeholder="Ada Lovelace"]')).toBeVisible();
  });

  test('Code page tabs on mobile', async ({ page }) => {
    await page.setViewportSize({ width: 375, height: 667 });
    await page.goto('/code', { timeout: 30000 });
    await expect(page.locator('text=GitHub')).toBeVisible({ timeout: 10000 });
    await expect(page.locator('text=LSP')).toBeVisible();
  });
});

test.describe('Accessibility', () => {
  test('Keyboard navigation on hub page', async ({ page }) => {
    await page.goto('/', { timeout: 30000 });
    await page.keyboard.press('Tab');
    await page.keyboard.press('Tab');
    const focused = page.locator(':focus');
    await expect(focused).toBeVisible();
  });

  test('ARIA labels on navigation', async ({ page }) => {
    await page.goto('/', { timeout: 30000 });
    const menuButton = page.locator('button[aria-label="Open conversations"]').first();
    await expect(menuButton).toBeVisible();
  });

  test('Focus management on Settings page', async ({ page }) => {
    await page.goto('/settings', { timeout: 30000 });
    await page.keyboard.press('Tab');
    const focused = page.locator(':focus');
    await expect(focused).toBeVisible();
  });

  test('Form labels on Settings page', async ({ page }) => {
    await page.goto('/settings', { timeout: 30000 });
    await page.click('button:has-text("Profile")');
    const usernameInput = page.locator('input[id="username"], input[aria-label="Username"]').first();
    await expect(usernameInput).toBeVisible();
  });

  test('Chat page empty state has ARIA labels', async ({ page }) => {
    await page.goto('/chat', { timeout: 30000 });
    const summarizeBtn = page.locator('button[aria-label="Suggested prompt: Summarize"]');
    await expect(summarizeBtn).toBeVisible();
  });
});

test.describe('Design System Components', () => {
  test('TabBar component renders correctly', async ({ page }) => {
    await page.goto('/settings', { timeout: 30000 });
    const tabBar = page.locator('[role="tablist"]').first();
    await expect(tabBar).toBeVisible();
    const activeTab = page.locator('[role="tab"][aria-selected="true"]').first();
    await expect(activeTab).toBeVisible();
  });

  test('EmptyState component on Settings Models tab', async ({ page }) => {
    await page.goto('/settings', { timeout: 30000 });
    await page.click('button:has-text("Models")', { timeout: 10000 });
  });

  test('LoadingState appears during data fetch', async ({ page }) => {
    await page.goto('/settings', { timeout: 30000 });
    await expect(page.locator('.animate-pulse')).toBeVisible({ timeout: 5000 });
  });

  test('EmptyState on Chat page', async ({ page }) => {
    await page.goto('/chat', { timeout: 30000 });
    const emptyState = page.locator('text=Ask Cortex anything');
    await expect(emptyState).toBeVisible({ timeout: 10000 });
  });
});
