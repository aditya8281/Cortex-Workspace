import { test, expect, APIRequestContext } from '@playwright/test';

export async function createTestUser(request: APIRequestContext) {
  const username = `testuser_${Date.now()}`;
  const password = 'testpassword123';
  const email = `${username}@test.com`;

  // Register user
  const registerResponse = await request.post('http://localhost:8000/api/v1/auth/register', {
    data: {
      username,
      email,
      password,
      password_confirm: password,
    },
  });

  if (!registerResponse.ok()) {
    const body = await registerResponse.text();
    throw new Error(`Registration failed: ${body}`);
  }

  const cookies = registerResponse.headers()['set-cookie'] || '';
  return { username, password, cookies };
}

export async function loginTestUser(request: APIRequestContext, username: string, password: string) {
  const loginResponse = await request.post('http://localhost:8000/api/v1/auth/login', {
    data: { username, password },
  });

  if (!loginResponse.ok()) {
    const body = await loginResponse.text();
    throw new Error(`Login failed: ${body}`);
  }

  const cookies = loginResponse.headers()['set-cookie'] || '';
  return cookies;
}

export async function authenticatePage(page: any, cookies: string) {
  // Set cookies in the browser context
  const cookieArray = cookies.split(',').map(c => c.trim());
  for (const cookie of cookieArray) {
    const [nameValue, ...attrs] = cookie.split(';');
    const [name, value] = nameValue.split('=');
    const cookieObj: any = {
      name: name.trim(),
      value: value.trim(),
      domain: 'localhost',
      path: '/',
    };
    
    for (const attr of attrs) {
      const [key, val] = attr.trim().split('=');
      if (key.toLowerCase() === 'httponly') cookieObj.httpOnly = true;
      if (key.toLowerCase() === 'secure') cookieObj.secure = true;
      if (key.toLowerCase() === 'samesite') cookieObj.sameSite = val;
      if (key.toLowerCase() === 'max-age') cookieObj.expires = Date.now() + parseInt(val) * 1000;
    }
    
    await page.context().addCookies([cookieObj]);
  }
}
