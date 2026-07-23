// Shared frontend types for the AI Financial Brain UI.
// These mirror the response shapes returned by the FastAPI backend.

export interface ChatSource {
  title: string;
  url: string;
  snippet: string;
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  timestamp: string;
  agents: string[];
  confidence: number;
  metadata: Record<string, any>;
  sources: ChatSource[];
}

export interface User {
  id: string;
  name: string;
  email: string;
}

export interface Goal {
  id: string;
  user_id?: string;
  goal_type: string;
  title?: string;
  description?: string;
  target_amount: number;
  current_amount: number;
  monthly_contribution?: number;
  target_date?: string | null;
  priority?: number | string;
  status?: string;
}

export interface Expense {
  id: string;
  merchant: string;
  amount: number;
  category: string;
  frequency?: string;
  due_date?: string;
  status: string;
  recurring_flag?: boolean;
  created_at?: string;
  updated_at?: string;
  raw_data?: Record<string, any>;
  user_id?: string;
}

export interface Holding {
  symbol: string;
  quantity: number;
  avg_price: number;
  current_price?: number;
  sector?: string;
  asset_class?: string;
}
