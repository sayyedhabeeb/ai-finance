"use client";

import React, { useState, useCallback } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import {
  TrendingUp,
  TrendingDown,
  DollarSign,
  Shield,
  Activity,
  ArrowRight,
  Brain,
  BarChart3,
  Zap,
} from "lucide-react";
import { apiClient } from "@/lib/api";
import { useChatStore } from "@/lib/store";

// ---------------------------------------------------------------------------
// Stat Card
// ---------------------------------------------------------------------------
interface StatCardProps {
  title: string;
  value: string;
  change?: string;
  changeType?: "positive" | "negative" | "neutral";
  icon: React.ReactNode;
  accentColor?: string;
}

function StatCard({
  title,
  value,
  change,
  changeType = "neutral",
  icon,
  accentColor = "border-accent-blue",
}: StatCardProps) {
  const changeColor =
    changeType === "positive"
      ? "text-accent-green"
      : changeType === "negative"
      ? "text-accent-red"
      : "text-gray-400";

  return (
    <div
      className={`rounded-xl border ${accentColor} border-opacity-20 bg-surface-100 p-5 transition-all duration-200 hover:border-opacity-40 hover:shadow-lg`}
    >
      <div className="flex items-start justify-between">
        <div>
          <p className="text-sm font-medium text-gray-400">{title}</p>
          <p className="mt-2 text-2xl font-bold tracking-tight">{value}</p>
          {change && (
            <p className={`mt-1 text-sm font-medium ${changeColor}`}>
              {changeType === "positive" && <TrendingUp className="mr-1 inline h-3 w-3" />}
              {changeType === "negative" && <TrendingDown className="mr-1 inline h-3 w-3" />}
              {change}
            </p>
          )}
        </div>
        <div className="rounded-lg bg-surface-200 p-2.5">{icon}</div>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Recent Activity Item
// ---------------------------------------------------------------------------
interface RecentActivityItem {
  id: string;
  type: "query" | "alert" | "trade" | "insight";
  title: string;
  description: string;
  time: string;
}

interface ApiActivity {
  id?: string | number;
  type?: string;
  title?: string;
  description?: string;
  time?: string;
}

interface PortfolioSnapshot {
  total_value?: number | string;
}

interface DashboardSummary {
  totalValue: number;
  dailyPnL: number;
  dailyPnLPercent: number;
  riskScore: number;
  riskLevel: string;
}

function ActivityItem({ item }: { item: RecentActivityItem }) {
  const iconMap = {
    query: <Brain className="h-4 w-4 text-accent-blue" />,
    alert: <Shield className="h-4 w-4 text-accent-yellow" />,
    trade: <BarChart3 className="h-4 w-4 text-accent-purple" />,
    insight: <Zap className="h-4 w-4 text-accent-green" />,
  };

  return (
    <div className="flex items-start gap-3 rounded-lg p-3 transition-colors hover:bg-surface-50">
      <div className="mt-0.5 rounded-md bg-surface-200 p-1.5">
        {iconMap[item.type]}
      </div>
      <div className="flex-1 min-w-0">
        <p className="text-sm font-medium text-gray-200 truncate">{item.title}</p>
        <p className="text-xs text-gray-500 mt-0.5">{item.description}</p>
      </div>
      <span className="shrink-0 text-xs text-gray-500">{item.time}</span>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Main Dashboard Page
// ---------------------------------------------------------------------------
export default function DashboardPage() {
  const queryClient = useQueryClient();
  const addMessage = useChatStore((s) => s.addMessage);
  const [queryInput, setQueryInput] = useState("");

  // Fetch dashboard data
  const { data: portfolioData } = useQuery({
    queryKey: ["portfolio-summary"],
    queryFn: () => apiClient.getPortfolioSummary(),
  });

  const { data: snapshots = [] } = useQuery<PortfolioSnapshot[]>({
    queryKey: ["portfolio-snapshots"],
    queryFn: () => apiClient.getSnapshots(),
  });

  const { data: recentActivity = [] } = useQuery<ApiActivity[]>({
    queryKey: ["recent-activity"],
    queryFn: () => apiClient.getRecentActivity(),
  });

  const { data: riskMetrics } = useQuery({
    queryKey: ["risk-metrics"],
    queryFn: () => apiClient.getRiskMetrics(),
  });

  const { data: portfolioAnalytics } = useQuery({
    queryKey: ["portfolio-analytics"],
    queryFn: () => apiClient.getPortfolioAnalytics(),
  });

  const { data: expenseSummary } = useQuery({
    queryKey: ["expense-summary"],
    queryFn: () => apiClient.getExpenseSummary(),
  });

  // Quick query submission
  const handleQuickQuery = useCallback(() => {
    if (!queryInput.trim()) return;
    addMessage({
      id: crypto.randomUUID(),
      role: "user",
      content: queryInput,
      timestamp: new Date().toISOString(),
      agents: [],
      confidence: 0,
      metadata: {},
      sources: [],
    });
    setQueryInput("");
    window.location.href = "/chat";
  }, [queryInput, addMessage]);

  const summary: DashboardSummary = {
    totalValue: Number(portfolioData?.total_value || 0),
    dailyPnL: Number(portfolioData?.daily_change || 0),
    dailyPnLPercent: Number(portfolioData?.daily_change_pct || 0),
    riskScore: Number(riskMetrics?.concentration_score ?? riskMetrics?.score ?? 0),
    riskLevel: Number(riskMetrics?.concentration_score ?? riskMetrics?.score ?? 0) < 40
      ? "Low"
      : Number(riskMetrics?.concentration_score ?? riskMetrics?.score ?? 0) < 70
        ? "Moderate"
        : "High",
  };

  const dailyPnLPercent = Number.isFinite(summary.dailyPnLPercent)
    ? summary.dailyPnLPercent
    : 0;

  const activities: RecentActivityItem[] = recentActivity.map((item, index) => ({
    id: String(item.id ?? `activity-${index}`),
    type: ["query", "alert", "trade", "insight"].includes(item.type || "")
      ? (item.type as RecentActivityItem["type"])
      : "query",
    title: item.title || "Activity",
    description: item.description || "No details recorded.",
    time: item.time || "",
  }));
  const upcomingBills = Number(expenseSummary?.upcoming_count || 0);
  const categorySpend = expenseSummary?.by_category ? Object.entries(expenseSummary.by_category) : [];
  const diversificationScore = Number(riskMetrics?.diversification_score ?? Math.max(0, 100 - summary.riskScore));

  const chartData = snapshots && snapshots.length > 0
    ? [...snapshots].reverse().slice(-30)
    : [];

  const maxVal = Math.max(...chartData.map(d => Number(d.total_value)), 1);

  return (
    <div className="p-6 lg:p-8 space-y-8 animate-fade-in">
      {/* Page Header */}
      <div>
        <h1 className="text-2xl font-bold text-white tracking-tight">Financial Command Center</h1>
        <p className="mt-1 text-sm text-gray-400">
          Real-time intelligence and portfolio performance tracking.
        </p>
      </div>

      {/* Stats Grid */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <StatCard
          title="Portfolio Value"
          value={`₹${(summary.totalValue).toLocaleString("en-IN", { minimumFractionDigits: 2 })}`}
          change={`${summary.dailyPnL >= 0 ? "+" : "-"}₹${Math.abs(Number(summary.dailyPnL)).toLocaleString("en-IN", { minimumFractionDigits: 2 })} today`}
          changeType={summary.dailyPnL >= 0 ? "positive" : "negative"}
          icon={<DollarSign className="h-5 w-5 text-accent-blue" />}
          accentColor="border-accent-blue"
        />
        <StatCard
          title="Daily P&L"
          value={`₹${summary.dailyPnL.toLocaleString("en-IN", { minimumFractionDigits: 2 })}`}
          change={`${dailyPnLPercent >= 0 ? "+" : ""}${dailyPnLPercent.toFixed(2)}%`}
          changeType={dailyPnLPercent >= 0 ? "positive" : "negative"}
          icon={
            summary.dailyPnL >= 0 ? (
              <TrendingUp className="h-5 w-5 text-accent-green" />
            ) : (
              <TrendingDown className="h-5 w-5 text-accent-red" />
            )
          }
          accentColor={
            dailyPnLPercent >= 0
              ? "border-accent-green"
              : "border-accent-red"
          }
        />
        <StatCard
          title="Diversification"
          value={`${diversificationScore.toFixed(0)}/100`}
          change={summary.riskLevel}
          changeType="neutral"
          icon={<Shield className="h-5 w-5 text-accent-yellow" />}
          accentColor="border-accent-yellow"
        />
        <StatCard
          title="Upcoming Bills"
          value={upcomingBills.toString()}
          change={`Rs.${Number(expenseSummary?.total_monthly || 0).toLocaleString("en-IN", { minimumFractionDigits: 2 })} monthly outlook`}
          changeType="neutral"
          icon={<Activity className="h-5 w-5 text-accent-purple" />}
          accentColor="border-accent-purple"
        />
        <StatCard
          title="Risk Score"
          value={`${summary.riskScore.toFixed(0)}/100`}
          change={summary.riskLevel}
          changeType="neutral"
          icon={<Shield className="h-5 w-5 text-accent-yellow" />}
          accentColor="border-accent-yellow"
        />
      </div>

      {/* Quick Query + Performance Chart Row */}
      <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
        {/* Quick Query */}
        <div className="rounded-xl border border-surface-50 bg-surface-100 p-5 xl:col-span-1 shadow-lg">
          <h2 className="mb-4 text-xs font-bold text-gray-400 uppercase tracking-widest flex items-center gap-2">
            <Brain className="h-3 w-3 text-accent-blue" /> Quick Intelligence
          </h2>
          <div className="space-y-4">
            <div className="relative">
              <input
                type="text"
                value={queryInput}
                onChange={(e) => setQueryInput(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && handleQuickQuery()}
                placeholder="Ask about your portfolio..."
                className="w-full rounded-lg border border-surface-50 bg-surface-300 px-4 py-3 pr-10 text-sm text-gray-200 placeholder-gray-500 transition-all focus:border-accent-blue focus:ring-1 focus:ring-accent-blue"
              />
              <button
                onClick={handleQuickQuery}
                className="absolute right-2 top-1/2 -translate-y-1/2 rounded-md p-1.5 text-gray-400 transition-colors hover:bg-surface-200 hover:text-accent-blue"
              >
                <ArrowRight className="h-4 w-4" />
              </button>
            </div>
            <div className="flex flex-wrap gap-2">
              {[
                "Analyze my risk",
                "Rebalance suggestions",
                "Market outlook",
              ].map((suggestion) => (
                <button
                  key={suggestion}
                  onClick={() => setQueryInput(suggestion)}
                  className="rounded-full border border-surface-50 bg-surface-200 px-3 py-1 text-[10px] font-bold text-gray-400 uppercase tracking-wider transition-all hover:border-accent-blue hover:text-accent-blue hover:bg-accent-blue/5"
                >
                  {suggestion}
                </button>
              ))}
            </div>
          </div>
        </div>

        {/* Mini Performance Chart */}
        <div className="rounded-xl border border-surface-50 bg-surface-100 p-5 xl:col-span-2 shadow-lg">
          <div className="flex items-center justify-between mb-6">
            <h2 className="text-xs font-bold text-gray-400 uppercase tracking-widest flex items-center gap-2">
              <BarChart3 className="h-3 w-3 text-accent-green" /> Growth Trajectory
            </h2>
            <div className="flex gap-4 text-[10px] font-bold text-gray-500 uppercase tracking-widest">
              <span className="flex items-center gap-1.5">
                <span className="h-1.5 w-1.5 rounded-full bg-accent-blue" />
                Portfolio
              </span>
              <span className="flex items-center gap-1.5">
                <span className="h-1.5 w-1.5 rounded-full bg-gray-600" />
                Benchmark
              </span>
            </div>
          </div>
          <div className="flex items-end justify-between h-32 gap-1.5">
            {chartData.length === 0 ? (
              <div className="w-full h-full flex flex-col items-center justify-center text-center">
                <p className="text-xs text-gray-500">No portfolio snapshots yet.</p>
                <p className="text-[10px] text-gray-600 mt-1">Add holdings to begin tracking growth.</p>
              </div>
            ) : (
              chartData.map((d, i) => {
                const h = (Number(d.total_value) / maxVal) * 100;
                return (
                  <div key={i} className="flex-1 flex flex-col items-center gap-1 group">
                    <div
                      className="w-full rounded-t-sm bg-accent-blue opacity-40 group-hover:opacity-100 transition-all duration-300"
                      style={{ height: `${h}%` }}
                    />
                    <div className="h-1 w-full bg-surface-200 rounded-full" />
                  </div>
                );
              })
            )}
          </div>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
        <div className="rounded-xl border border-surface-50 bg-surface-100 p-5">
          <h2 className="mb-4 text-sm font-semibold uppercase tracking-wider text-gray-300">
            Category Spend
          </h2>
          {categorySpend.length === 0 ? (
            <p className="text-sm text-gray-500">No expense categories recorded yet.</p>
          ) : (
            <div className="space-y-3">
              {categorySpend.slice(0, 6).map(([category, amount]) => {
                const total = Number(expenseSummary?.total_monthly || 0);
                const pct = total > 0 ? (Number(amount) / total) * 100 : 0;
                return (
                  <div key={category}>
                    <div className="mb-1 flex justify-between text-xs text-gray-400">
                      <span>{category}</span>
                      <span>Rs.{Number(amount).toLocaleString("en-IN", { minimumFractionDigits: 2 })}</span>
                    </div>
                    <div className="h-2 overflow-hidden rounded-full bg-surface-200">
                      <div className="h-full rounded-full bg-accent-blue" style={{ width: `${Math.min(pct, 100)}%` }} />
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>

        <div className="rounded-xl border border-surface-50 bg-surface-100 p-5">
          <h2 className="mb-4 text-sm font-semibold uppercase tracking-wider text-gray-300">
            AI Financial Insights
          </h2>
          <div className="space-y-3 text-sm text-gray-300">
            <p>
              Portfolio analytics source: {portfolioAnalytics ? "connected" : "waiting for portfolio analytics data"}.
            </p>
            <p>
              Risk score is {summary.riskScore.toFixed(0)}/100 and diversification is {diversificationScore.toFixed(0)}/100.
            </p>
            <p>
              Monthly expense outlook is Rs.{Number(expenseSummary?.total_monthly || 0).toLocaleString("en-IN", { minimumFractionDigits: 2 })}.
            </p>
          </div>
        </div>
      </div>

      {/* Recent Activity */}
      <div className="rounded-xl border border-surface-50 bg-surface-100 p-5">
        <div className="flex items-center justify-between mb-4">
          <h2 className="text-sm font-semibold text-gray-300 uppercase tracking-wider">
            Recent Activity
          </h2>
          <button className="text-xs text-accent-blue hover:underline">
            View all
          </button>
        </div>
        <div className="space-y-1">
          {activities.length === 0 ? (
            <p className="text-sm text-gray-500">No recent AI activity recorded yet.</p>
          ) : activities.map((item) => (
            <ActivityItem key={item.id} item={item} />
          ))}
        </div>
      </div>
    </div>
  );
}
