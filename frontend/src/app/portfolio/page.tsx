"use client";

import React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowUpDown, Info, Plus, TrendingDown, TrendingUp, Upload, FileText } from "lucide-react";
import { apiClient } from "@/lib/api";
import { PortfolioChart } from "@/components/PortfolioChart";

interface Holding {
  symbol: string;
  name: string;
  shares: number;
  buyPrice: number;
  currentPrice: number;
  price: number;
  change: number;
  changePercent: number;
  value: number;
  allocation: number;
  sector: string;
}

interface ApiHolding {
  symbol: string;
  name?: string | null;
  quantity?: number | string;
  buy_price?: number | string;
  current_price?: number | string;
  market_value?: number | string | null;
  unrealised_pnl?: number | string | null;
  sector?: string | null;
}

interface RiskMetric {
  label: string;
  value: string;
  description: string;
  status: "good" | "warning" | "danger";
}

function HoldingsTable({
  holdings,
  onEdit,
  onDelete,
}: {
  holdings: Holding[];
  onEdit: (holding: Holding) => void;
  onDelete: (holding: Holding) => void;
}) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead>
          <tr className="border-b border-surface-50 text-left text-xs font-medium uppercase tracking-wider text-gray-500">
            <th className="pb-3 pr-4">Symbol</th>
            <th className="hidden pb-3 pr-4 md:table-cell">Name</th>
            <th className="pb-3 pr-4 text-right">Quantity</th>
            <th className="pb-3 pr-4 text-right">Buy Price</th>
            <th className="pb-3 pr-4 text-right">Current Price</th>
            <th className="pb-3 pr-4 text-right">Unrealized P&L</th>
            <th className="pb-3 pr-4 text-right">Value</th>
            <th className="pb-3 pr-4 text-right">Alloc %</th>
            <th className="pb-3 pr-4 text-right">Actions</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-surface-50">
          {holdings.map((holding) => (
            <tr key={holding.symbol} className="transition-colors hover:bg-surface-50">
              <td className="py-3 pr-4">
                <span className="font-semibold text-white">{holding.symbol}</span>
                <p className="mt-0.5 text-xs text-gray-500">{holding.sector}</p>
              </td>
              <td className="hidden py-3 pr-4 text-gray-400 md:table-cell">{holding.name}</td>
              <td className="py-3 pr-4 text-right text-gray-300">{holding.shares.toLocaleString("en-IN")}</td>
              <td className="py-3 pr-4 text-right text-gray-300">Rs.{holding.buyPrice.toFixed(2)}</td>
              <td className="py-3 pr-4 text-right text-gray-300">Rs.{holding.currentPrice.toFixed(2)}</td>
              <td className={`py-3 pr-4 text-right font-medium ${holding.change >= 0 ? "text-accent-green" : "text-accent-red"}`}>
                <span className="flex items-center justify-end gap-1">
                  {holding.change >= 0 ? <TrendingUp className="h-3 w-3" /> : <TrendingDown className="h-3 w-3" />}
                  {holding.change >= 0 ? "+" : "-"}Rs.{Math.abs(holding.change).toLocaleString("en-IN", { minimumFractionDigits: 2 })}
                  <span className="text-gray-500">({holding.changePercent.toFixed(2)}%)</span>
                </span>
              </td>
              <td className="py-3 pr-4 text-right font-medium text-gray-200">
                Rs.{holding.value.toLocaleString("en-IN", { minimumFractionDigits: 2 })}
              </td>
              <td className="py-3 pr-4 text-right">
                <div className="flex items-center justify-end gap-2">
                  <div className="h-1.5 w-16 overflow-hidden rounded-full bg-surface-200">
                    <div className="h-full rounded-full bg-accent-blue" style={{ width: `${Math.min(holding.allocation, 100)}%` }} />
                  </div>
                  <span className="w-10 text-right text-xs text-gray-400">{holding.allocation.toFixed(1)}%</span>
                </div>
              </td>
              <td className="py-3 pr-4 text-right">
                <div className="flex justify-end gap-2">
                  <button onClick={() => onEdit(holding)} className="rounded-md px-2 py-1 text-xs text-gray-400 transition-colors hover:bg-surface-200 hover:text-gray-200">
                    Edit
                  </button>
                  <button onClick={() => onDelete(holding)} className="rounded-md px-2 py-1 text-xs text-gray-400 transition-colors hover:bg-surface-200 hover:text-accent-red">
                    Delete
                  </button>
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function RiskMetricCard({ metric }: { metric: RiskMetric }) {
  const statusColors = {
    good: "border-accent-green bg-accent-green bg-opacity-5",
    warning: "border-accent-yellow bg-accent-yellow bg-opacity-5",
    danger: "border-accent-red bg-accent-red bg-opacity-5",
  };
  const statusDot = {
    good: "bg-accent-green",
    warning: "bg-accent-yellow",
    danger: "bg-accent-red",
  };

  return (
    <div className={`rounded-lg border-l-2 p-4 ${statusColors[metric.status]}`}>
      <div className="flex items-center gap-2">
        <span className={`h-2 w-2 rounded-full ${statusDot[metric.status]}`} />
        <p className="text-xs font-medium uppercase tracking-wider text-gray-400">{metric.label}</p>
      </div>
      <p className="mt-1 text-lg font-bold text-white">{metric.value}</p>
      <p className="mt-0.5 text-xs text-gray-500">{metric.description}</p>
    </div>
  );
}

export default function PortfolioPage() {
  const queryClient = useQueryClient();
  const [showUploadModal, setShowUploadModal] = React.useState(false);
  const [reportText, setReportText] = React.useState("");
  const [isUploading, setIsUploading] = React.useState(false);

  const handleImportReport = async () => {
    if (!reportText.trim()) return;
    setIsUploading(true);
    try {
      const res = await apiClient.uploadWeeklyReport(reportText);
      alert(
        `Report successfully imported!\n` +
        `- Current assets value: Rs. ${res.assets_value.toLocaleString("en-IN")}\n` +
        `- Business entities registered: ${res.businesses_count}\n` +
        `- New ledger expenses inserted: ${res.expenses_inserted}`
      );
      setShowUploadModal(false);
      setReportText("");
      invalidatePortfolio();
      queryClient.invalidateQueries({ queryKey: ["expenses"] });
      queryClient.invalidateQueries({ queryKey: ["expenses-summary"] });
    } catch (err: any) {
      console.error(err);
      alert(`Failed to import report: ${err.message || err.detail || err}`);
    } finally {
      setIsUploading(false);
    }
  };

  const { data: holdingsData = [], isLoading: holdingsLoading, error: holdingsError } = useQuery<ApiHolding[]>({
    queryKey: ["holdings"],
    queryFn: () => apiClient.getHoldings(),
  });

  const { data: summary, isLoading: summaryLoading } = useQuery({
    queryKey: ["portfolio-summary"],
    queryFn: () => apiClient.getPortfolioSummary(),
  });

  const { data: riskData } = useQuery({
    queryKey: ["risk-metrics"],
    queryFn: () => apiClient.getRiskMetrics(),
  });

  const { data: allocationsData } = useQuery({
    queryKey: ["allocations"],
    queryFn: () => apiClient.getAllocation(),
  });

  const { data: snapshotsData } = useQuery({
    queryKey: ["portfolio-snapshots"],
    queryFn: () => apiClient.getSnapshots(),
  });

  const invalidatePortfolio = () => {
    queryClient.invalidateQueries({ queryKey: ["holdings"] });
    queryClient.invalidateQueries({ queryKey: ["portfolio-summary"] });
    queryClient.invalidateQueries({ queryKey: ["allocations"] });
    queryClient.invalidateQueries({ queryKey: ["portfolio-snapshots"] });
    queryClient.invalidateQueries({ queryKey: ["risk-metrics"] });
  };

  const addHoldingMutation = useMutation({
    mutationFn: apiClient.addHolding,
    onSuccess: invalidatePortfolio,
  });

  const updateHoldingMutation = useMutation({
    mutationFn: ({ symbol, values }: { symbol: string; values: Parameters<typeof apiClient.updateHolding>[1] }) =>
      apiClient.updateHolding(symbol, values),
    onSuccess: invalidatePortfolio,
  });

  const deleteHoldingMutation = useMutation({
    mutationFn: apiClient.deleteHolding,
    onSuccess: invalidatePortfolio,
  });

  const rawHoldings = holdingsData;
  const totalFromHoldings = rawHoldings.reduce((sum, holding) => {
    return sum + Number(holding.market_value || 0);
  }, 0);

  const holdings: Holding[] = rawHoldings.map((holding) => {
    const shares = Number(holding.quantity || 0);
    const buyPrice = Number(holding.buy_price || 0);
    const currentPrice = Number(holding.current_price || 0);
    const hasMarketValue = holding.market_value != null;
    const value = hasMarketValue ? Number(holding.market_value) : 0;
    const cost = shares * buyPrice;
    const change = Number(holding.unrealised_pnl ?? (hasMarketValue ? value - cost : 0));
    const changePercent = cost > 0 ? (change / cost) * 100 : 0;
    const allocation = totalFromHoldings > 0 ? (value / totalFromHoldings) * 100 : 0;

    return {
      symbol: holding.symbol,
      name: holding.name || holding.symbol,
      shares,
      buyPrice,
      currentPrice,
      price: currentPrice,
      change,
      changePercent,
      value,
      allocation,
      sector: holding.sector || "Unassigned",
    };
  });

  const allocations = allocationsData?.sector_exposure
    ? Object.entries(allocationsData.sector_exposure).map(([sector, pct]) => ({
        name: sector,
        value: Number(pct) * 100,
        color: "#3b82f6",
      }))
    : [];

  const riskScore = Number(riskData?.concentration_score ?? riskData?.score ?? 0);
  const diversificationScore = Number(riskData?.diversification_score ?? Math.max(0, 100 - riskScore));
  const riskMetrics: RiskMetric[] = [
    {
      label: "Volatility (Ann)",
      value: riskData?.volatility ? `${(Number(riskData.volatility) * 100).toFixed(2)}%` : "N/A",
      description: "Standard deviation of returns",
      status: Number(riskData?.volatility || 0) > 0.25 ? "danger" : "good",
    },
    {
      label: "Portfolio Beta",
      value: riskData?.beta !== undefined ? Number(riskData.beta).toFixed(2) : "N/A",
      description: "Market sensitivity",
      status: Number(riskData?.beta || 0) > 1.2 ? "warning" : "good",
    },
    {
      label: "Diversification",
      value: `${diversificationScore.toFixed(0)}/100`,
      description: "Portfolio spread",
      status: diversificationScore >= 70 ? "good" : diversificationScore >= 40 ? "warning" : "danger",
    },
  ];

  const totalValue = Number(summary?.total_value ?? totalFromHoldings);
  const totalChange = Number(summary?.daily_change || 0);
  const totalChangePercent = Number(summary?.daily_change_pct || 0);
  const isLoading = holdingsLoading || summaryLoading;

  const handleAddHolding = () => {
    const symbol = prompt("Symbol:");
    const quantity = Number(prompt("Quantity:"));
    const buyPrice = Number(prompt("Buy price:"));
    const currentPriceRaw = prompt("Current price (optional):");
    const sector = prompt("Sector (optional):") || undefined;

    if (!symbol || !Number.isFinite(quantity) || quantity <= 0 || !Number.isFinite(buyPrice) || buyPrice <= 0) {
      alert("Enter a valid symbol, quantity, and buy price.");
      return;
    }

    addHoldingMutation.mutate({
      symbol,
      quantity,
      buy_price: buyPrice,
      current_price: currentPriceRaw ? Number(currentPriceRaw) : undefined,
      sector,
    });
  };

  const handleEditHolding = (holding: Holding) => {
    const quantity = Number(prompt("Quantity:", String(holding.shares)));
    const buyPrice = Number(prompt("Buy price:", String(holding.buyPrice)));
    const currentPrice = Number(prompt("Current price:", String(holding.currentPrice)));
    const sector = prompt("Sector:", holding.sector) || holding.sector;

    if (!Number.isFinite(quantity) || quantity <= 0 || !Number.isFinite(buyPrice) || buyPrice <= 0 || !Number.isFinite(currentPrice) || currentPrice <= 0) {
      alert("Enter valid quantity and prices.");
      return;
    }

    updateHoldingMutation.mutate({
      symbol: holding.symbol,
      values: {
        quantity,
        buy_price: buyPrice,
        current_price: currentPrice,
        sector,
      },
    });
  };

  const handleDeleteHolding = (holding: Holding) => {
    if (confirm(`Delete ${holding.symbol} from your portfolio?`)) {
      deleteHoldingMutation.mutate(holding.symbol);
    }
  };

  if (isLoading) {
    return (
      <div className="p-6 lg:p-8">
        <div className="h-64 animate-pulse rounded-xl border border-surface-50 bg-surface-100" />
      </div>
    );
  }

  if (holdingsError) {
    return (
      <div className="p-6 lg:p-8">
        <div className="rounded-xl border border-accent-red bg-accent-red bg-opacity-10 p-6 text-sm text-red-300">
          Portfolio data could not be loaded. Please check the backend connection.
        </div>
      </div>
    );
  }

  return (
    <div className="space-y-8 p-6 animate-fade-in lg:p-8">
      <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl font-bold text-white">Portfolio</h1>
          <p className="mt-1 text-sm text-gray-400">Track holdings, allocations, and performance</p>
        </div>
        <div className="flex items-center gap-3">
          <button onClick={() => setShowUploadModal(true)} className="flex items-center gap-1.5 rounded-lg bg-accent-blue px-3 py-1.5 text-xs text-white transition-colors hover:bg-blue-600">
            <Upload className="h-3.5 w-3.5" />
            Upload Report
          </button>
          <button onClick={handleAddHolding} className="flex items-center gap-1.5 rounded-lg border border-surface-50 bg-surface-100 px-3 py-1.5 text-xs text-gray-300 transition-colors hover:bg-surface-50">
            <Plus className="h-3.5 w-3.5" />
            Add Holding
          </button>
          <button className="flex items-center gap-1.5 rounded-lg border border-surface-50 bg-surface-100 px-3 py-1.5 text-xs text-gray-300 transition-colors hover:bg-surface-50">
            <ArrowUpDown className="h-3.5 w-3.5" />
            Rebalance
          </button>
        </div>
      </div>

      {holdings.length === 0 ? (
        <div className="flex min-h-[50vh] flex-col items-center justify-center rounded-xl border border-dashed border-surface-50 bg-surface-100 p-8 text-center">
          <ArrowUpDown className="mb-4 h-10 w-10 text-gray-500" />
          <h2 className="mb-2 text-xl font-bold text-white">No Portfolio Holdings Yet</h2>
          <p className="max-w-sm text-sm text-gray-400">Add your first holding to start tracking value, allocation, and risk.</p>
        </div>
      ) : (
        <>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
            <div className="rounded-xl border border-surface-50 bg-surface-100 p-5 shadow-lg">
              <p className="text-sm font-medium text-gray-400">Total Value</p>
              <p className="mt-1 text-2xl font-bold text-white">Rs.{totalValue.toLocaleString("en-IN", { minimumFractionDigits: 2 })}</p>
            </div>
            <div className="rounded-xl border border-surface-50 bg-surface-100 p-5 shadow-lg">
              <p className="text-sm font-medium text-gray-400">Daily P&L</p>
              <p className={`mt-1 text-2xl font-bold ${totalChange >= 0 ? "text-accent-green" : "text-accent-red"}`}>
                {totalChange >= 0 ? "+" : "-"}Rs.{Math.abs(totalChange).toLocaleString("en-IN", { minimumFractionDigits: 2 })}
                <span className="ml-2 text-sm">({totalChangePercent.toFixed(2)}%)</span>
              </p>
            </div>
            <div className="rounded-xl border border-surface-50 bg-surface-100 p-5 shadow-lg">
              <p className="text-sm font-medium text-gray-400">Holdings</p>
              <p className="mt-1 text-2xl font-bold text-white">{holdings.length}</p>
              <p className="mt-0.5 text-xs text-gray-500">Across {new Set(holdings.map((h) => h.sector)).size} sectors</p>
            </div>
          </div>

          <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
            <PortfolioChart type="performance" allocations={allocations} holdings={holdings} snapshots={snapshotsData || []} />
            <PortfolioChart type="allocation" allocations={allocations} holdings={holdings} />
          </div>

          <div className="rounded-xl border border-surface-50 bg-surface-100 p-5">
            <div className="mb-4 flex items-center justify-between">
              <h2 className="text-sm font-semibold uppercase tracking-wider text-gray-300">Holdings</h2>
              <button className="flex items-center gap-1 text-xs text-gray-500 transition-colors hover:text-gray-300">
                <Info className="h-3 w-3" />
                Export CSV
              </button>
            </div>
            <HoldingsTable holdings={holdings} onEdit={handleEditHolding} onDelete={handleDeleteHolding} />
          </div>

          <div className="rounded-xl border border-surface-50 bg-surface-100 p-5">
            <h2 className="mb-4 text-sm font-semibold uppercase tracking-wider text-gray-300">Risk Metrics</h2>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
              {riskMetrics.map((metric) => (
                <RiskMetricCard key={metric.label} metric={metric} />
              ))}
            </div>
          </div>
        </>
      )}

      {showUploadModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black bg-opacity-70 p-4 backdrop-blur-sm">
          <div className="w-full max-w-3xl rounded-xl border border-surface-50 bg-surface-100 p-6 shadow-2xl">
            <div className="mb-4 flex items-center justify-between border-b border-surface-50 pb-3">
              <h2 className="text-lg font-bold text-white flex items-center gap-2">
                <FileText className="h-5 w-5 text-accent-blue" />
                Upload Weekly Financial Report
              </h2>
              <button 
                onClick={() => setShowUploadModal(false)}
                className="text-gray-400 hover:text-white transition-colors"
              >
                ✕
              </button>
            </div>
            
            <p className="text-xs text-gray-400 mb-4 leading-relaxed">
              Paste your weekly financial report containing the Executive Summary, Business Profitability Breakdown, Itemised Expense Ledger, and Current Asset Inventory. 
              The system will parse and import all items automatically.
            </p>

            <div className="mb-4">
              <textarea
                value={reportText}
                onChange={(e) => setReportText(e.target.value)}
                placeholder="Paste your weekly report here..."
                className="h-80 w-full rounded-lg border border-surface-50 bg-surface-200 p-3 text-xs font-mono text-gray-300 placeholder-gray-600 focus:border-accent-blue focus:outline-none focus:ring-1 focus:ring-accent-blue"
              />
            </div>

            <div className="flex flex-wrap items-center justify-end gap-3">
              <div className="flex items-center gap-3">
                <button
                  onClick={() => setShowUploadModal(false)}
                  className="rounded-lg border border-surface-50 bg-transparent px-4 py-1.5 text-xs text-gray-400 transition-colors hover:bg-surface-50 hover:text-white"
                >
                  Cancel
                </button>
                <button
                  disabled={isUploading || !reportText.trim()}
                  onClick={handleImportReport}
                  className={`flex items-center gap-1.5 rounded-lg bg-accent-blue px-4 py-1.5 text-xs text-white transition-colors hover:bg-blue-600 ${(isUploading || !reportText.trim()) ? "opacity-50 cursor-not-allowed" : ""}`}
                >
                  {isUploading ? "Importing..." : "Parse & Import"}
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
