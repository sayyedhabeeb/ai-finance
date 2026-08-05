// Central API client for the AI Financial Brain frontend.
//
// AUTH MODEL: signed anonymous session tokens.
// On first use, the app calls POST /api/v1/session (no credentials
// required) and receives a signed JWT + a user_id. Both are cached in
// localStorage. Every subsequent request attaches the token as
// `Authorization: Bearer <token>`. The backend derives user_id from
// this token — it is never trusted from anything the client sends
// directly. This replaces the old model where a client-generated
// user_id was passed as a plain query/form param with no verification.

const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE_URL?.replace(/\/$/, "") ||
  "http://localhost:8000";

const WS_BASE = API_BASE.replace(/^http/, "ws");

const USER_ID_STORAGE_KEY = "afb_user_id";
const TOKEN_STORAGE_KEY = "afb_session_token";

/**
 * Ensures a valid signed session exists, creating one via POST /api/v1/session
 * if none is cached yet. Returns { userId, token }. Safe to call repeatedly —
 * subsequent calls just re-read the cached values without a network request,
 * unless no session has been established yet.
 */
let _sessionPromise: Promise<{ userId: string; token: string }> | null = null;

async function _fetchNewSession(): Promise<{ userId: string; token: string }> {
  const existingToken = typeof window !== "undefined"
    ? window.localStorage.getItem(TOKEN_STORAGE_KEY)
    : null;

  const response = await fetch(`${API_BASE}/api/v1/session`, {
    method: "POST",
    headers: existingToken
      ? { Authorization: `Bearer ${existingToken}` }
      : {},
  });

  if (!response.ok) {
    throw new Error(`Failed to establish session: ${response.status}`);
  }

  const data = await response.json();

  if (typeof window !== "undefined") {
    window.localStorage.setItem(USER_ID_STORAGE_KEY, data.user_id);
    window.localStorage.setItem(TOKEN_STORAGE_KEY, data.token);
  }

  return { userId: data.user_id, token: data.token };
}

export async function ensureSession(): Promise<{ userId: string; token: string }> {
  if (typeof window === "undefined") {
    // SSR/build: no real session possible, return a placeholder.
    return { userId: "demo_user", token: "" };
  }

  const cachedToken = window.localStorage.getItem(TOKEN_STORAGE_KEY);
  const cachedUserId = window.localStorage.getItem(USER_ID_STORAGE_KEY);
  if (cachedToken && cachedUserId) {
    return { userId: cachedUserId, token: cachedToken };
  }

  // Avoid firing multiple concurrent session-creation requests if several
  // components mount at once and all need a session immediately.
  if (!_sessionPromise) {
    _sessionPromise = _fetchNewSession().finally(() => {
      _sessionPromise = null;
    });
  }
  return _sessionPromise;
}

/**
 * Synchronous accessor for the current user id, kept for any code that
 * still reads it directly. Prefer ensureSession() in new code, since this
 * can return an empty session before the first ensureSession() call
 * resolves.
 */
export function getCurrentUserId(): string {
  if (typeof window === "undefined") {
    return "demo_user";
  }
  return window.localStorage.getItem(USER_ID_STORAGE_KEY) || "";
}

class ApiError extends Error {
  status: number;
  body: any;
  constructor(status: number, body: any, message: string) {
    super(message);
    this.status = status;
    this.body = body;
  }
}

async function request<T = any>(
  path: string,
  options: RequestInit = {}
): Promise<T> {
  const { token } = await ensureSession();
  const url = `${API_BASE}${path}`;
  let response: Response;
  try {
    response = await fetch(url, {
      ...options,
      headers: {
        ...(options.body && !(options.body instanceof FormData)
          ? { "Content-Type": "application/json" }
          : {}),
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        ...(options.headers || {}),
      },
    });
  } catch (err) {
    throw new ApiError(0, null, "Failed to reach the backend API");
  }

  const text = await response.text();
  let body: any = null;
  if (text) {
    try {
      body = JSON.parse(text);
    } catch {
      body = text;
    }
  }

  if (!response.ok) {
    const message =
      (body && (body.detail || body.message || body.error)) ||
      `Request failed with status ${response.status}`;
    throw new ApiError(response.status, body, String(message));
  }

  return body as T;
}

function qs(params: Record<string, string | number | undefined | null>) {
  const search = new URLSearchParams();
  Object.entries(params).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== "") {
      search.set(key, String(value));
    }
  });
  const str = search.toString();
  return str ? `?${str}` : "";
}

export const apiClient = {
  // ------------------------------------------------------------------
  // Chat / orchestrated query
  // ------------------------------------------------------------------
  async query(queryText: string, userId: string, sessionId: string) {
    const { userId: authUserId } = await ensureSession();
    return request("/api/v1/query", {
      method: "POST",
      body: JSON.stringify({
        query: queryText,
        user_id: authUserId,
        session_id: sessionId,
      }),
    });
  },

  // ------------------------------------------------------------------
  // Financial document upload (bills, receipts, statements)
  // ------------------------------------------------------------------
  async uploadBill(file: File) {
    const { userId } = await ensureSession();
    const form = new FormData();
    form.append("file", file);
    form.append("user_id", userId);
    return request("/api/v1/expenses/upload", {
      method: "POST",
      body: form,
    });
  },

  async uploadWeeklyReport(reportText: string) {
    const { userId } = await ensureSession();
    return request("/api/v1/portfolio/upload-report", {
      method: "POST",
      body: JSON.stringify({
        user_id: userId,
        report_text: reportText,
      }),
    });
  },

  async getUploadedBills() {
    return request(`/api/v1/expenses/uploaded-bills`);
  },

  // ------------------------------------------------------------------
  // Expenses
  // ------------------------------------------------------------------
  async getExpenses() {
    return request(`/api/v1/expenses/`);
  },

  async getExpenseSummary() {
    return request(`/api/v1/expenses/summary`);
  },

  async addManualExpense(payload: Record<string, any>) {
    const { userId } = await ensureSession();
    return request("/api/v1/expenses/", {
      method: "POST",
      body: JSON.stringify({ user_id: userId, ...payload }),
    });
  },

  async updateExpense(expenseId: string, payload: Record<string, any>) {
    return request(`/api/v1/expenses/${encodeURIComponent(expenseId)}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    });
  },

  async updateExpenseStatus(expenseId: string, status: string) {
    return this.updateExpense(expenseId, { status });
  },

  async deleteExpense(expenseId: string) {
    return request(`/api/v1/expenses/${encodeURIComponent(expenseId)}`, {
      method: "DELETE",
    });
  },

  async fetchDocumentFileBlob(fileId: string): Promise<{ blob: Blob; filename: string }> {
    const { token } = await ensureSession();
    const response = await fetch(`${API_BASE}/api/v1/documents/${encodeURIComponent(fileId)}/file`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
    if (!response.ok) {
      const text = await response.text();
      let msg = "Failed to download document file";
      try {
        const body = JSON.parse(text);
        msg = body.detail || body.message || msg;
      } catch {}
      throw new ApiError(response.status, null, msg);
    }
    const blob = await response.blob();
    const disposition = response.headers.get("content-disposition") || "";
    const match = disposition.match(/filename="?([^"]+)"?/);
    const filename = match ? match[1] : "document";
    return { blob, filename };
  },

  // ------------------------------------------------------------------
  // Portfolio
  // ------------------------------------------------------------------
  async getHoldings() {
    return request(`/api/v1/portfolio/holdings`);
  },

  async addHolding(payload: Record<string, any>) {
    const { userId } = await ensureSession();
    return request("/api/v1/portfolio/holding", {
      method: "POST",
      body: JSON.stringify({ user_id: userId, ...payload }),
    });
  },

  async updateHolding(symbol: string, payload: Record<string, any>) {
    return request(`/api/v1/portfolio/holding/${encodeURIComponent(symbol)}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    });
  },

  async deleteHolding(symbol: string) {
    return request(`/api/v1/portfolio/holding/${encodeURIComponent(symbol)}`, {
      method: "DELETE",
    });
  },

  async getPortfolioSummary() {
    return request(`/api/v1/portfolio/summary`);
  },

  async getPortfolioAnalytics() {
    return request(`/api/v1/portfolio/analytics`);
  },

  async getAllocation() {
    return request(`/api/v1/portfolio/allocation`);
  },

  async getSnapshots() {
    return request(`/api/v1/portfolio/snapshots`);
  },

  async getRiskMetrics() {
    return request(`/api/v1/portfolio/risk`);
  },

  async getRecentActivity() {
    try {
      // The backend returns a SessionHistoryResponse envelope:
      // { user_id, sessions: [...], total_count, has_more }
      // We extract .sessions so the caller receives a plain array,
      // matching every other list-returning endpoint in this codebase.
      const res = await request<{ sessions?: unknown[] }>(`/api/v1/memory/activity${qs({ limit: 10 })}`);
      return Array.isArray(res?.sessions) ? res.sessions : [];
    } catch {
      return [];
    }
  },

  // ------------------------------------------------------------------
  // Goals
  // ------------------------------------------------------------------
  async getGoals() {
    return request(`/api/v1/goals`);
  },

  async createGoal(payload: Record<string, any>) {
    const { userId } = await ensureSession();
    return request("/api/v1/goals", {
      method: "POST",
      body: JSON.stringify({ user_id: userId, ...payload }),
    });
  },

  async updateGoal(id: string, payload: Record<string, any>) {
    return request(`/api/v1/goals/${id}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    });
  },

  async deleteGoal(id: string) {
    return request(`/api/v1/goals/${id}`, {
      method: "DELETE",
    });
  },

  // ------------------------------------------------------------------
  // Financial document search (used for "show me my last pharmacy bill"
  // style debugging/inspection outside of chat)
  // ------------------------------------------------------------------
  async getDocumentsList(documentType?: string) {
    const params: Record<string, string> = {};
    if (documentType) params.document_type = documentType;
    return request(`/api/v1/documents/list${qs(params)}`);
  },

  async searchDocuments(query: string, limit = 5) {
    return request(`/api/v1/documents/search${qs({ q: query, limit })}`);
  },

  // ------------------------------------------------------------------
  // Streaming chat over WebSocket. Resolves with the final text once
  // the backend sends a "done" chunk, calling onStatus for the
  // intermediate classification/activation/agent_result events so the
  // UI can show "Thinking..." style progress. Rejects on any
  // connection error so the caller can fall back to apiClient.query().
  // ------------------------------------------------------------------
  async streamQuery(
    queryText: string,
    userId: string,
    sessionId: string,
    onStatus?: (text: string) => void,
    timeoutMs = 45_000
  ): Promise<string> {
    const { userId: authUserId, token } = await ensureSession();

    return new Promise((resolve, reject) => {
      let settled = false;
      let finalText = "";
      // The token is passed as a query param because browsers cannot set
      // custom headers on a native WebSocket connection. The backend's
      // _authenticate_ws checks for this token query param.
      const url = `${WS_BASE}/ws/stream/${encodeURIComponent(
        sessionId
      )}?user_id=${encodeURIComponent(authUserId)}&token=${encodeURIComponent(token)}`;

      let ws: WebSocket;
      try {
        ws = new WebSocket(url);
      } catch (err) {
        reject(err);
        return;
      }

      const timer = setTimeout(() => {
        if (!settled) {
          settled = true;
          ws.close();
          reject(new Error("Streaming timed out"));
        }
      }, timeoutMs);

      ws.onopen = () => {
        ws.send(JSON.stringify({ action: "query", query: queryText }));
      };

      ws.onmessage = (event) => {
        try {
          const chunk = JSON.parse(event.data);
          if (chunk.error) {
            settled = true;
            clearTimeout(timer);
            ws.close();
            reject(new Error(chunk.error));
            return;
          }
          if (chunk.done) {
            finalText = chunk.content || finalText;
            settled = true;
            clearTimeout(timer);
            ws.close();
            resolve(finalText);
          } else if (chunk.content) {
            onStatus?.(chunk.content);
          }
        } catch {
          // ignore malformed frames
        }
      };

      ws.onerror = () => {
        if (!settled) {
          settled = true;
          clearTimeout(timer);
          reject(new Error("WebSocket connection failed"));
        }
      };

      ws.onclose = () => {
        if (!settled) {
          settled = true;
          clearTimeout(timer);
          reject(new Error("WebSocket closed before completion"));
        }
      };
    });
  },
};

export { ApiError };