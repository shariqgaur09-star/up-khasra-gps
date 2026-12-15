/** Error envelope returned by the backend for every failed request. */
export interface ApiErrorBody {
  error: {
    code: string;
    message: string;
    details: unknown;
    request_id: string | null;
  };
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId: string | null;
  readonly details: unknown;

  constructor(status: number, code: string, message: string, requestId: string | null, details: unknown = null) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.requestId = requestId;
    this.details = details;
  }
}

function isApiErrorBody(value: unknown): value is ApiErrorBody {
  if (typeof value !== 'object' || value === null || !('error' in value)) return false;
  const err = value.error;
  return typeof err === 'object' && err !== null && 'code' in err && 'message' in err;
}

export const API_BASE = '/api/v1';

// ---- session token (admin) ------------------------------------------------------------
// Kept in sessionStorage: survives reloads, cleared when the tab closes. Access tokens are
// short-lived (30 min) and roles are re-checked by the server on every request.
const TOKEN_KEY = 'khasra.admin.token';
type Listener = () => void;
const listeners = new Set<Listener>();

export function getToken(): string | null {
  return sessionStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string | null): void {
  if (token) sessionStorage.setItem(TOKEN_KEY, token);
  else sessionStorage.removeItem(TOKEN_KEY);
  listeners.forEach((l) => {
    l();
  });
}

export function onTokenChange(listener: Listener): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

// ---- requests -----------------------------------------------------------------------
export interface RequestOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';
  json?: unknown;
  form?: FormData | URLSearchParams;
  signal?: AbortSignal;
  /** HTTP statuses whose JSON body is a valid typed response (e.g. 503 for health). */
  acceptStatuses?: readonly number[];
  /** Return the raw Response (e.g. for images). */
  raw?: boolean;
}

export async function apiRequest<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json' };
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  let body: BodyInit | undefined;
  if (options.json !== undefined) {
    headers['Content-Type'] = 'application/json';
    body = JSON.stringify(options.json);
  } else if (options.form) {
    body = options.form;
  }

  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      method: options.method ?? 'GET',
      headers,
      ...(body !== undefined ? { body } : {}),
      ...(options.signal ? { signal: options.signal } : {}),
    });
  } catch (cause) {
    if (cause instanceof DOMException && cause.name === 'AbortError') throw cause;
    throw new ApiError(0, 'network_error', 'Unable to reach the server', null);
  }

  if (response.status === 401 && token) setToken(null);
  if (options.raw && response.ok) return response as T;
  if (response.status === 204) return undefined as T;

  const data: unknown = await response.json().catch(() => null);
  if (response.ok || options.acceptStatuses?.includes(response.status)) {
    return data as T;
  }
  if (isApiErrorBody(data)) {
    throw new ApiError(response.status, data.error.code, data.error.message, data.error.request_id, data.error.details);
  }
  throw new ApiError(response.status, 'http_error', `Request failed (${String(response.status)})`, null);
}

export interface GetOptions {
  signal?: AbortSignal;
  acceptStatuses?: readonly number[];
}

export function apiGet<T>(path: string, options: GetOptions = {}): Promise<T> {
  return apiRequest<T>(path, options);
}

export function errorMessage(err: unknown): string {
  if (err instanceof ApiError) {
    return err.code === 'network_error' ? 'No connection to the server.' : err.message;
  }
  return 'Something went wrong.';
}
