/**
 * @fileoverview Thin client for the team-bot HTTP API.
 */

/** Response body of `GET /api/health`. */
export interface Health {
  status: string;
  version: string;
}

/** Public view of a user account. */
export interface User {
  id: number;
  email: string;
  display_name: string;
  is_admin: boolean;
  is_verified: boolean;
  created_at: string;
}

/** Response of login and refresh. The refresh token lives in a cookie. */
export interface TokenResponse {
  access_token: string;
  expires_in: number;
  user: User;
}

/** Response of registration. */
export interface RegisterResponse {
  user: User;
  verification_required: boolean;
}

/** Human-readable messages for the server's error codes. */
const ERROR_MESSAGES: Record<string, string> = {
  invalid_credentials: '邮箱或密码错误',
  email_not_verified: '邮箱尚未验证，请先查收验证邮件',
  email_taken: '该邮箱已注册',
  invalid_token: '验证链接无效或已过期',
  not_authenticated: '登录已失效，请重新登录',
  admin_required: '需要管理员权限',
  user_not_found: '用户不存在',
};

/** Error raised for non-2xx API responses. */
export class ApiError extends Error {
  /**
   * @param status HTTP status code.
   * @param code Machine-readable error code from the `detail` field.
   */
  constructor(
    readonly status: number,
    readonly code: string,
  ) {
    super(ERROR_MESSAGES[code] ?? (status === 422 ? '输入格式不正确' : `请求失败（${status}）`));
    this.name = 'ApiError';
  }
}

/**
 * Sends a JSON request to the API.
 * @param path Path beginning with `/api/`.
 * @param options Method, JSON body and optional bearer token.
 * @return The parsed response body, or `undefined` for empty responses.
 * @throws ApiError when the server responds with a non-2xx status.
 */
export async function request<T>(
  path: string,
  options: {method?: string; body?: unknown; token?: string | null} = {},
): Promise<T> {
  const headers: Record<string, string> = {};
  if (options.body !== undefined) headers['Content-Type'] = 'application/json';
  if (options.token) headers['Authorization'] = `Bearer ${options.token}`;
  const resp = await fetch(path, {
    method: options.method ?? (options.body === undefined ? 'GET' : 'POST'),
    headers,
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
    credentials: 'same-origin',
  });
  const text = await resp.text();
  const data: unknown = text ? JSON.parse(text) : undefined;
  if (!resp.ok) {
    const detail = (data as {detail?: unknown} | undefined)?.detail;
    throw new ApiError(resp.status, typeof detail === 'string' ? detail : '');
  }
  return data as T;
}

/**
 * Fetches server liveness and version.
 * @return The parsed health payload.
 */
export function fetchHealth(): Promise<Health> {
  return request<Health>('/api/health');
}
