// Central API client for the AI Financial Brain frontend.
//
// IMPORTANT: This file was missing from the project, which meant the
// frontend could not compile at all (every page imports from here).
// That is the root cause behind "uploaded bill info isn't retrieved in
// chat" — the chat UI, the upload UI, and the user-id plumbing that ties
// them together did not exist as shippable code.
//
// Design notes:
// - getCurrentUserId() returns a STABLE id persisted in localStorage so
//   that a bill uploaded from /expenses and a question asked later in
//   /chat are scoped to the exact same user_id row in Postgres/Weaviate.
// - Every mutating/listing call explicitly sends user_id as a query
//   param or form field to match the backend's per-user isolation.

const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE_URL?.replace(/\/$/, "") ||
  "http://localhost:8000";

const WS_BASE = API_BASE.replace(/^http/, "ws");

const USER_ID_STORAGE_KEY = "afb_user_id";

/**
 * Returns a stable per-browser user id. Generated once and persisted in
 * localStorage so the same "user" is used across uploads, chat, portfolio,
 * goals, etc. Falls back to a fixed demo id during SSR/build.
 */
export function getCurrentUserId(): string {
  if (typeof window === "undefined") {
    return "demo_user";
  }
  try {
    let id = window.localStorage.getItem(USER_ID_STORAGE_KEY);
    if (!id) {
      id = `user_${crypto.randomUUID().replace(/-/g, "").slice(0, 16)}`;
      window.localStorage.setItem(USER_ID_STORAGE_KEY, id);
    }
    return id;
  } catch {
    // localStorage unavailable (privacy mode, etc.)
    return "demo_user";
  }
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
  const url = `${API_BASE}${path}`;
  let response: Response;
  try {
    response = await fetch(url, {
      ...options,
      headers: {
        ...(options.body && !(options.body instanceof FormData)
          ? { "Content-Type": "application/json" }
          : {}),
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
    return request("/api/v1/query", {
      method: "POST",
      body: JSON.stringify({
        query: queryText,
        user_id: userId,
        session_id: sessionId,
      }),
    });
  },

  // ------------------------------------------------------------------
  // Financial document upload (bills, receipts, statements)
  // ------------------------------------------------------------------
  async uploadBill(file: File) {
    const form = new FormData();
    form.append("file", file);
    form.append("user_id", getCurrentUserId());
    return request("/api/v1/expenses/upload", {
      method: "POST",
      body: form,
    });
  },

  async uploadWeeklyReport(reportText: string) {
    return request("/api/v1/portfolio/upload-report", {
      method: "POST",
      body: JSON.stringify({
        user_id: getCurrentUserId(),
        report_text: reportText,
      }),
    });
  },

  async getUploadedBills() {
    return request(
      `/api/v1/expenses/uploaded-bills${qs({ user_id: getCurrentUserId() })}`
    );
  },

  // ------------------------------------------------------------------
  // Expenses
  // ------------------------------------------------------------------
  async getExpenses() {
    return request(`/api/v1/expenses/${qs({ user_id: getCurrentUserId() })}`);
  },

  async getExpenseSummary() {
    return request(
      `/api/v1/expenses/summary${qs({ user_id: getCurrentUserId() })}`
    );
  },

  async addManualExpense(payload: Record<string, any>) {
    return request("/api/v1/expenses/", {
      method: "POST",
      body: JSON.stringify({ user_id: getCurrentUserId(), ...payload }),
    });
  },

  // ------------------------------------------------------------------
  // Portfolio
  // ------------------------------------------------------------------
  async getHoldings() {
    return request(
      `/api/v1/portfolio/holdings${qs({ user_id: getCurrentUserId() })}`
    );
  },

  async addHolding(payload: Record<string, any>) {
    return request("/api/v1/portfolio/holding", {
      method: "POST",
      body: JSON.stringify({ user_id: getCurrentUserId(), ...payload }),
    });
  },

  async updateHolding(symbol: string, payload: Record<string, any>) {
    return request(
      `/api/v1/portfolio/holding/${encodeURIComponent(symbol)}${qs({
        user_id: getCurrentUserId(),
      })}`,
      {
        method: "PUT",
        body: JSON.stringify(payload),
      }
    );
  },

  async deleteHolding(symbol: string) {
    return request(
      `/api/v1/portfolio/holding/${encodeURIComponent(symbol)}${qs({
        user_id: getCurrentUserId(),
      })}`,
      { method: "DELETE" }
    );
  },

  async getPortfolioSummary() {
    return request(
      `/api/v1/portfolio/summary${qs({ user_id: getCurrentUserId() })}`
    );
  },

  async getPortfolioAnalytics() {
    return request(
      `/api/v1/portfolio/analytics${qs({ user_id: getCurrentUserId() })}`
    );
  },

  async getAllocation() {
    return request(
      `/api/v1/portfolio/allocation${qs({ user_id: getCurrentUserId() })}`
    );
  },

  async getSnapshots() {
    return request(
      `/api/v1/portfolio/snapshots${qs({ user_id: getCurrentUserId() })}`
    );
  },

  async getRiskMetrics() {
    return request(
      `/api/v1/portfolio/risk${qs({ user_id: getCurrentUserId() })}`
    );
  },

  async getRecentActivity() {
    try {
      return await request(
        `/api/v1/expenses/history${qs({
          user_id: getCurrentUserId(),
          days_back: 30,
        })}`
      );
    } catch {
      return [];
    }
  },

  // ------------------------------------------------------------------
  // Goals
  // ------------------------------------------------------------------
  async getGoals() {
    return request(`/api/v1/goals${qs({ user_id: getCurrentUserId() })}`);
  },

  async createGoal(payload: Record<string, any>) {
    return request("/api/v1/goals", {
      method: "POST",
      body: JSON.stringify({ user_id: getCurrentUserId(), ...payload }),
    });
  },

  async updateGoal(id: string, payload: Record<string, any>) {
    return request(`/api/v1/goals/${id}${qs({ user_id: getCurrentUserId() })}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    });
  },

  async deleteGoal(id: string) {
    return request(`/api/v1/goals/${id}${qs({ user_id: getCurrentUserId() })}`, {
      method: "DELETE",
    });
  },

  // ------------------------------------------------------------------
  // Financial document search (used for "show me my last pharmacy bill"
  // style debugging/inspection outside of chat)
  // ------------------------------------------------------------------
  async searchDocuments(query: string, limit = 5) {
    return request(
      `/api/v1/documents/search${qs({
        user_id: getCurrentUserId(),
        q: query,
        limit,
      })}`
    );
  },
  // ------------------------------------------------------------------
  // Streaming chat over WebSocket. Resolves with the final text once
  // the backend sends a "done" chunk, calling onStatus for the
  // intermediate classification/activation/agent_result events so the
  // UI can show "Thinking..." style progress. Rejects on any
  // connection error so the caller can fall back to apiClient.query().
  // ------------------------------------------------------------------
  streamQuery(
    queryText: string,
    userId: string,
    sessionId: string,
    onStatus?: (text: string) => void,
    timeoutMs = 45_000
  ): Promise<string> {
    return new Promise((resolve, reject) => {
      let settled = false;
      let finalText = "";
      const url = `${WS_BASE}/ws/stream/${encodeURIComponent(
        sessionId
      )}?user_id=${encodeURIComponent(userId)}`;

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
