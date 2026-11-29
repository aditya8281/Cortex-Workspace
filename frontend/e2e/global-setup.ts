import { chromium, FullConfig } from '@playwright/test';

async function globalSetup(config: FullConfig) {
  const apiURL = 'http://localhost:8000';
  
  const browser = await chromium.launch();
  const context = await browser.newContext();
  const page = await context.newPage();

  // Create a test user
  const username = `e2etest_${Date.now()}`;
  const password = 'TestPassword123!';
  const email = `${username}@e2etest.com`;
  const fullName = 'E2E Test User';
  const nickname = 'e2etester';
  const vaultPassword = 'VaultPass123!';

  console.log(`Creating test user: ${username}`);

  // Register the test user
  const registerResponse = await page.request.post(`${apiURL}/api/v1/auth/register`, {
    data: { 
      username, 
      email, 
      password, 
      confirm_password: password,
      full_name: fullName,
      nickname: nickname,
      vault_password: vaultPassword,
    },
  });

  if (!registerResponse.ok()) {
    const body = await registerResponse.text();
    console.log(`Registration response: ${body}`);
  }

  // Login to get cookies
  const loginResponse = await page.request.post(`${apiURL}/api/v1/auth/login`, {
    data: { username, password },
  });

  if (!loginResponse.ok()) {
    const body = await loginResponse.text();
    throw new Error(`Login failed: ${body}`);
  }

  // Save storage state (cookies + localStorage) for both API and frontend
  await context.storageState({ path: './e2e/storage-state.json' });
  
  console.log('Test user authenticated and storage state saved');
  
  await browser.close();
}

export default globalSetup;
