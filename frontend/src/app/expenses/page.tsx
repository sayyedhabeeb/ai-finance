"use client";

import React, { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { 
  Receipt, 
  Upload, 
  Plus, 
  Calendar, 
  Tag, 
  CheckCircle2, 
  Clock, 
  AlertCircle,
  FileText,
  Sparkles
} from "lucide-react";
import { apiClient, getCurrentUserId } from "@/lib/api";
import type { Expense } from "@/lib/types";

type ExpenseSummary = {
  total_monthly?: number;
  upcoming_count?: number;
  recurring_total?: number;
  by_category?: Record<string, number>;
};

type UploadedBill = {
  file_id: string;
  filename: string;
  extracted_data?: {
    merchant?: string;
    amount?: number | string;
  };
  ocr_status?: string;
};

type PageNotice = {
  tone: "success" | "warning" | "error";
  message: string;
} | null;

type ManualExpenseForm = {
  merchant: string;
  amount: string;
  category: string;
  frequency: string;
  dueDate: string;
  status: string;
  recurring: boolean;
};

const getTodayInputValue = () => new Date().toISOString().split("T")[0];

const createManualExpenseForm = (): ManualExpenseForm => ({
  merchant: "",
  amount: "",
  category: "",
  frequency: "one-time",
  dueDate: getTodayInputValue(),
  status: "pending",
  recurring: false,
});

const getExpenseErrorMessage = (error: any, fallback: string) => {
  const detail = error?.body?.detail;
  const message = error?.body?.message || error?.body?.error || error?.message;

  if (
    error instanceof TypeError ||
    String(message || "").toLowerCase().includes("fetch")
  ) {
    return "Backend API is not reachable. Start the backend on localhost:8000, then try again.";
  }

  if (typeof detail === "string") return detail;
  if (Array.isArray(detail) && detail.length > 0) {
    return detail
      .map((item) => item?.msg || item?.message)
      .filter(Boolean)
      .join(" ");
  }

  return message || fallback;
};

export default function ExpensesPage() {
  const queryClient = useQueryClient();
  const [isUploading, setIsUploading] = useState(false);
  const [notice, setNotice] = useState<PageNotice>(null);
  const [extractionPreview, setExtractionPreview] = useState<any>(null);
  const [isManualModalOpen, setIsManualModalOpen] = useState(false);
  const [isSavingManual, setIsSavingManual] = useState(false);
  const [manualExpense, setManualExpense] = useState<ManualExpenseForm>(() => createManualExpenseForm());

  const { data: expenses = [], isLoading: isLoadingExpenses } = useQuery<Expense[]>({
    queryKey: ["expenses"],
    queryFn: () => apiClient.getExpenses(),
  });

  const { data: summary, isLoading: isLoadingSummary } = useQuery<ExpenseSummary>({
    queryKey: ["expense-summary"],
    queryFn: () => apiClient.getExpenseSummary(),
  });

  const { data: uploadedBills = [], isLoading: isLoadingBills } = useQuery<UploadedBill[]>({
    queryKey: ["uploaded-bills"],
    queryFn: () => apiClient.getUploadedBills(),
  });

  const uploadMutation = useMutation({
    mutationFn: (file: File) => apiClient.uploadBill(file),
    onSuccess: (result) => {
      queryClient.invalidateQueries({ queryKey: ["expenses"] });
      queryClient.invalidateQueries({ queryKey: ["expense-summary"] });
      queryClient.invalidateQueries({ queryKey: ["uploaded-bills"] });
      if (result?.status === "duplicate") {
        setNotice({ tone: "warning", message: "Already uploaded bill. This file was not uploaded again." });
      } else {
        const merchant = result?.extracted?.merchant || "Bill";
        setExtractionPreview(result?.extracted || null);
        setNotice({ tone: "success", message: `${merchant} uploaded and saved to expenses.` });
      }
      setIsUploading(false);
    },
    onError: (error: any) => {
      setIsUploading(false);
      setNotice({
        tone: "error",
        message: getExpenseErrorMessage(error, "Upload failed. Please try again."),
      });
    }
  });

  const handleFileUpload = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (file) {
      setNotice(null);
      setExtractionPreview(null);
      setIsUploading(true);
      uploadMutation.mutate(file);
    }
    e.target.value = "";
  };

  const openManualModal = () => {
    setNotice(null);
    setManualExpense(createManualExpenseForm());
    setIsManualModalOpen(true);
  };

  const closeManualModal = () => {
    if (!isSavingManual) {
      setIsManualModalOpen(false);
    }
  };

  const handleManualExpenseSubmit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();

    const merchant = manualExpense.merchant.trim();
    const category = manualExpense.category.trim();
    const parsedAmount = Number(manualExpense.amount);

    if (!merchant) {
      setNotice({ tone: "error", message: "Enter a merchant or bill name." });
      return;
    }

    if (!Number.isFinite(parsedAmount) || parsedAmount <= 0) {
      setNotice({ tone: "error", message: "Enter a valid amount for the manual expense." });
      return;
    }

    if (!category) {
      setNotice({ tone: "error", message: "Enter a category for the manual expense." });
      return;
    }

    setIsSavingManual(true);
    try {
      await apiClient.addManualExpense({
        user_id: getCurrentUserId(),
        merchant,
        amount: parsedAmount,
        category,
        due_date: manualExpense.dueDate || getTodayInputValue(),
        status: manualExpense.status,
        frequency: manualExpense.frequency,
        recurring_flag: manualExpense.recurring || manualExpense.frequency !== "one-time",
      });
      queryClient.invalidateQueries({ queryKey: ["expenses"] });
      queryClient.invalidateQueries({ queryKey: ["expense-summary"] });
      setNotice({ tone: "success", message: `${merchant} added to expenses.` });
      setIsManualModalOpen(false);
    } catch (err: any) {
      setNotice({
        tone: "error",
        message: getExpenseErrorMessage(err, "Failed to add expense. Please try again."),
      });
    } finally {
      setIsSavingManual(false);
    }
  };

  const totalMonthly = summary?.total_monthly || 0;
  const pendingCount = expenses?.filter(e => e.status === "pending").length || 0;
  const billCount = uploadedBills?.length || 0;

  // Dynamic Category Mix
  const categoryMix = summary?.by_category ? Object.entries(summary.by_category).map(([label, amount]) => {
    const percentage = totalMonthly > 0 ? (amount / totalMonthly) * 100 : 0;
    let color = "bg-accent-blue";
    if (label.toLowerCase().includes("food") || label.toLowerCase().includes("life")) color = "bg-accent-purple";
    if (label.toLowerCase().includes("sav") || label.toLowerCase().includes("invest")) color = "bg-accent-green";
    return { label, value: Math.round(percentage), amount, color };
  }).sort((a, b) => b.value - a.value).slice(0, 5) : [];

  const isLoading = isLoadingExpenses || isLoadingSummary;

  return (
    <div className="p-6 lg:p-8 space-y-8 animate-fade-in">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white">Expense Intelligence</h1>
          <p className="mt-1 text-sm text-gray-400">
            Track bills, upload receipts, and manage recurring expenses
          </p>
        </div>
        <div className="flex items-center gap-3">
          <label className="flex items-center gap-1.5 rounded-lg border border-accent-blue bg-accent-blue bg-opacity-10 px-4 py-2 text-sm font-medium text-accent-blue hover:bg-opacity-20 transition-all cursor-pointer">
            <Upload className="h-4 w-4" />
            {isUploading ? "Processing..." : "Upload Bill"}
            <input type="file" className="hidden" onChange={handleFileUpload} disabled={isUploading} accept="image/*,application/pdf" />
          </label>
          <button 
            onClick={async () => {
              openManualModal();
              return;
              const merchant = prompt("Enter merchant name:") || "";
              const amount = prompt("Enter amount (₹):");
              const category = prompt("Category (e.g. Food, Utilities, Health):") || "";
              const frequency = prompt("Frequency (one-time / monthly / yearly):") || "one-time";
              if (amount === null) return;
              if (merchant && amount && category) {
                const parsedAmount = parseFloat(amount || "");
                if (Number.isNaN(parsedAmount) || parsedAmount <= 0) {
                  setNotice({ tone: "error", message: "Enter a valid amount for the manual expense." });
                  return;
                }
                try {
                  await apiClient.addManualExpense({
                    user_id: getCurrentUserId(),
                    merchant,
                    amount: parsedAmount,
                    category,
                    due_date: new Date().toISOString().split('T')[0],
                    status: "pending",
                    frequency,
                  });
                  queryClient.invalidateQueries({ queryKey: ["expenses"] });
                  queryClient.invalidateQueries({ queryKey: ["expense-summary"] });
                  setNotice({ tone: "success", message: `${merchant} added to expenses.` });
                } catch (err: any) {
                  const message = err?.body?.detail || "Failed to add expense. Please try again.";
                  setNotice({ tone: "error", message });
                }
              }
            }}
            className="flex items-center gap-1.5 rounded-lg bg-surface-100 border border-surface-50 px-4 py-2 text-sm font-medium text-white hover:bg-surface-50 transition-all"
          >
            <Plus className="h-4 w-4" />
            Add Manual
          </button>
        </div>
      </div>

      {notice && (
        <div className={`flex items-start gap-2 rounded-lg border px-4 py-3 text-sm ${
          notice.tone === "success"
            ? "border-accent-green bg-accent-green bg-opacity-10 text-accent-green"
            : notice.tone === "warning"
              ? "border-accent-yellow bg-accent-yellow bg-opacity-10 text-accent-yellow"
              : "border-red-500 bg-red-500 bg-opacity-10 text-red-300"
        }`}>
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
          <span>{notice.message}</span>
        </div>
      )}

      {isManualModalOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black bg-opacity-70 p-4">
          <form
            onSubmit={handleManualExpenseSubmit}
            className="w-full max-w-lg rounded-lg border border-surface-50 bg-surface-100 p-5 shadow-xl"
          >
            <div className="mb-5 flex items-start justify-between gap-4">
              <div>
                <h2 className="text-lg font-semibold text-white">Add Manual Expense</h2>
                <p className="mt-1 text-sm text-gray-400">Record a bill, payment, subscription, or one-time expense.</p>
              </div>
              <button
                type="button"
                onClick={closeManualModal}
                className="rounded-md px-2 py-1 text-xl leading-none text-gray-400 hover:bg-surface-200 hover:text-white"
                aria-label="Close manual expense form"
              >
                x
              </button>
            </div>

            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <label className="sm:col-span-2">
                <span className="mb-1 block text-xs font-semibold uppercase tracking-wider text-gray-400">Merchant or bill name</span>
                <input
                  value={manualExpense.merchant}
                  onChange={(event) => setManualExpense({ ...manualExpense, merchant: event.target.value })}
                  className="w-full rounded-lg border border-surface-50 bg-surface-200 px-3 py-2 text-sm text-white outline-none focus:border-accent-blue"
                  placeholder="Electricity bill, rent, Netflix"
                  disabled={isSavingManual}
                />
              </label>

              <label>
                <span className="mb-1 block text-xs font-semibold uppercase tracking-wider text-gray-400">Amount</span>
                <input
                  type="number"
                  min="0"
                  step="0.01"
                  value={manualExpense.amount}
                  onChange={(event) => setManualExpense({ ...manualExpense, amount: event.target.value })}
                  className="w-full rounded-lg border border-surface-50 bg-surface-200 px-3 py-2 text-sm text-white outline-none focus:border-accent-blue"
                  placeholder="0.00"
                  disabled={isSavingManual}
                />
              </label>

              <label>
                <span className="mb-1 block text-xs font-semibold uppercase tracking-wider text-gray-400">Category</span>
                <input
                  value={manualExpense.category}
                  onChange={(event) => setManualExpense({ ...manualExpense, category: event.target.value })}
                  className="w-full rounded-lg border border-surface-50 bg-surface-200 px-3 py-2 text-sm text-white outline-none focus:border-accent-blue"
                  placeholder="Utilities, Food, Health"
                  disabled={isSavingManual}
                />
              </label>

              <label>
                <span className="mb-1 block text-xs font-semibold uppercase tracking-wider text-gray-400">Due date</span>
                <input
                  type="date"
                  value={manualExpense.dueDate}
                  onChange={(event) => setManualExpense({ ...manualExpense, dueDate: event.target.value })}
                  className="w-full rounded-lg border border-surface-50 bg-surface-200 px-3 py-2 text-sm text-white outline-none focus:border-accent-blue"
                  disabled={isSavingManual}
                />
              </label>

              <label>
                <span className="mb-1 block text-xs font-semibold uppercase tracking-wider text-gray-400">Frequency</span>
                <select
                  value={manualExpense.frequency}
                  onChange={(event) => setManualExpense({ ...manualExpense, frequency: event.target.value })}
                  className="w-full rounded-lg border border-surface-50 bg-surface-200 px-3 py-2 text-sm text-white outline-none focus:border-accent-blue"
                  disabled={isSavingManual}
                >
                  <option value="one-time">One-time</option>
                  <option value="daily">Daily</option>
                  <option value="weekly">Weekly</option>
                  <option value="monthly">Monthly</option>
                  <option value="yearly">Yearly</option>
                </select>
              </label>

              <label>
                <span className="mb-1 block text-xs font-semibold uppercase tracking-wider text-gray-400">Status</span>
                <select
                  value={manualExpense.status}
                  onChange={(event) => setManualExpense({ ...manualExpense, status: event.target.value })}
                  className="w-full rounded-lg border border-surface-50 bg-surface-200 px-3 py-2 text-sm text-white outline-none focus:border-accent-blue"
                  disabled={isSavingManual}
                >
                  <option value="pending">Pending</option>
                  <option value="paid">Paid</option>
                  <option value="overdue">Overdue</option>
                </select>
              </label>

              <label className="flex items-center gap-2 pt-6 text-sm text-gray-300">
                <input
                  type="checkbox"
                  checked={manualExpense.recurring}
                  onChange={(event) => setManualExpense({ ...manualExpense, recurring: event.target.checked })}
                  className="h-4 w-4 rounded border-surface-50 bg-surface-200"
                  disabled={isSavingManual}
                />
                Recurring bill
              </label>
            </div>

            <div className="mt-6 flex justify-end gap-3">
              <button
                type="button"
                onClick={closeManualModal}
                className="rounded-lg border border-surface-50 px-4 py-2 text-sm font-medium text-gray-300 hover:bg-surface-200"
                disabled={isSavingManual}
              >
                Cancel
              </button>
              <button
                type="submit"
                className="rounded-lg bg-accent-blue px-4 py-2 text-sm font-medium text-white hover:bg-blue-600 disabled:cursor-not-allowed disabled:opacity-60"
                disabled={isSavingManual}
              >
                {isSavingManual ? "Saving..." : "Save Expense"}
              </button>
            </div>
          </form>
        </div>
      )}

      {extractionPreview && (
        <div className="rounded-xl border border-surface-50 bg-surface-100 p-4">
          <h2 className="mb-3 text-sm font-semibold uppercase tracking-wider text-gray-300">OCR Extraction Preview</h2>
          <div className="grid grid-cols-1 gap-3 text-sm sm:grid-cols-4">
            <div>
              <p className="text-xs text-gray-500">Merchant</p>
              <p className="text-gray-200">{extractionPreview.merchant || "Not detected"}</p>
            </div>
            <div>
              <p className="text-xs text-gray-500">Amount</p>
              <p className="text-gray-200">Rs.{Number(extractionPreview.amount || 0).toLocaleString("en-IN", { minimumFractionDigits: 2 })}</p>
            </div>
            <div>
              <p className="text-xs text-gray-500">Category</p>
              <p className="text-gray-200">{extractionPreview.category || "Uncategorized"}</p>
            </div>
            <div>
              <p className="text-xs text-gray-500">Due Date</p>
              <p className="text-gray-200">{extractionPreview.due_date || "Not detected"}</p>
            </div>
          </div>
        </div>
      )}

      {/* Summary Cards */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
        <div className="rounded-xl border border-surface-50 bg-surface-100 p-5 shadow-lg shadow-black/20">
          <p className="text-sm text-gray-400 font-medium">Monthly Outlook</p>
          <p className="mt-1 text-2xl font-bold text-white">
            ₹{totalMonthly.toLocaleString("en-IN", { minimumFractionDigits: 2 })}
          </p>
          <p className="text-xs text-gray-500 mt-1">Expected total for this month</p>
        </div>
        <div className="rounded-xl border border-surface-50 bg-surface-100 p-5 shadow-lg shadow-black/20">
          <p className="text-sm text-gray-400 font-medium">Pending Actions</p>
          <p className="mt-1 text-2xl font-bold text-accent-yellow">{pendingCount}</p>
          <p className="text-xs text-gray-500 mt-1">Bills needing verification</p>
        </div>
        <div className="rounded-xl border border-surface-50 bg-surface-100 p-5 shadow-lg shadow-black/20">
          <p className="text-sm text-gray-400 font-medium">Upcoming Count</p>
          <p className="mt-1 text-2xl font-bold text-accent-green">{summary?.upcoming_count || 0}</p>
          <p className="text-xs text-gray-500 mt-1">Bills due in next 30 days</p>
        </div>
      </div>

      {/* Main Content */}
      <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
        {/* Expenses List */}
        <div className="xl:col-span-2 space-y-4">
          <h2 className="text-sm font-semibold text-gray-400 uppercase tracking-wider flex items-center gap-2">
            <Calendar className="h-4 w-4" /> Upcoming & Recent
          </h2>
          
          {isLoading ? (
            <div className="flex items-center justify-center h-64 text-gray-500">
              <div className="flex flex-col items-center gap-3">
                <div className="h-8 w-8 animate-spin rounded-full border-2 border-accent-blue border-t-transparent" />
                <span>Analysing your expenses...</span>
              </div>
            </div>
          ) : !expenses || expenses.length === 0 ? (
            <div className="flex flex-col items-center justify-center h-64 rounded-xl border border-dashed border-surface-50 bg-surface-100 p-8 text-center">
              <div className="rounded-full bg-surface-200 p-4 mb-4">
                <Receipt className="h-8 w-8 text-gray-400" />
              </div>
              <h3 className="text-lg font-medium text-white">No expenses tracked yet</h3>
              <p className="text-sm text-gray-400 mt-1 max-w-xs">
                Upload a bill or add an expense manually to start tracking your financial obligations.
              </p>
            </div>
          ) : (
            <div className="space-y-3">
              {expenses.map((expense) => (
                <div key={expense.id} className="group flex items-center justify-between rounded-xl border border-surface-50 bg-surface-100 p-4 hover:border-surface-200 hover:bg-surface-50 transition-all cursor-pointer">
                  <div className="flex items-center gap-4">
                    <div className="rounded-lg bg-surface-200 p-2.5 text-gray-300 group-hover:bg-accent-blue group-hover:text-white transition-colors">
                      <Tag className="h-5 w-5" />
                    </div>
                    <div>
                      <h4 className="font-medium text-white">{expense.merchant}</h4>
                      <div className="flex items-center gap-3 mt-0.5 text-xs text-gray-500">
                        <span className="flex items-center gap-1">
                          <Calendar className="h-3 w-3" />
                          {new Date(expense.due_date || getTodayInputValue()).toLocaleDateString("en-IN", { day: 'numeric', month: 'short' })}
                        </span>
                        <span className="capitalize px-1.5 py-0.5 rounded bg-surface-200 text-gray-400 text-[10px] font-bold">
                          {expense.category}
                        </span>
                      </div>
                    </div>
                  </div>
                  <div className="text-right">
                    <p className="font-bold text-white">₹{Number(expense.amount).toLocaleString("en-IN")}</p>
                    <div className="flex items-center justify-end gap-1 mt-0.5">
                      {expense.status === "paid" ? (
                        <span className="flex items-center gap-1 text-[10px] text-accent-green uppercase font-bold tracking-wider">
                          <CheckCircle2 className="h-3 w-3" /> Paid
                        </span>
                      ) : (
                        <span className="flex items-center gap-1 text-[10px] text-accent-yellow uppercase font-bold tracking-wider">
                          <Clock className="h-3 w-3" /> Pending
                        </span>
                      )}
                    </div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Sidebar / Insights */}
        <div className="space-y-6">
          <div className="rounded-xl border border-surface-50 bg-surface-100 p-5 shadow-xl">
            <h3 className="text-xs font-bold text-gray-400 uppercase tracking-widest mb-4 flex items-center gap-2">
              <Sparkles className="h-3 w-3 text-accent-blue" /> AI CFO Insights
            </h3>
            <div className="space-y-4">
              {totalMonthly > 0 ? (
                <>
                  <div className="flex gap-3 p-3 rounded-lg bg-accent-blue bg-opacity-5 border border-accent-blue border-opacity-10">
                    <AlertCircle className="h-5 w-5 text-accent-blue shrink-0" />
                    <p className="text-xs text-gray-300 leading-relaxed">
                      You have <strong>{summary?.upcoming_count ?? 0} bills</strong> due soon totaling <strong>₹{totalMonthly.toLocaleString()}</strong>.
                    </p>
                  </div>
                  <div className="flex gap-3 p-3 rounded-lg bg-accent-green bg-opacity-5 border border-accent-green border-opacity-10">
                    <CheckCircle2 className="h-5 w-5 text-accent-green shrink-0" />
                    <p className="text-xs text-gray-300 leading-relaxed">
                      Recurring expenses make up <strong>{Math.round(((summary?.recurring_total ?? 0) / totalMonthly) * 100)}%</strong> of your monthly outflow.
                    </p>
                  </div>
                </>
              ) : (
                <p className="text-xs text-gray-500 italic text-center py-4">
                  Upload more bills to generate AI insights.
                </p>
              )}
            </div>
            <button className="w-full mt-6 rounded-lg bg-surface-200 py-2.5 text-xs font-semibold text-white hover:bg-accent-blue transition-all">
              View Detailed Analytics
            </button>
          </div>

          <div className="rounded-xl border border-surface-50 bg-surface-100 p-5 shadow-xl">
            <h3 className="text-xs font-bold text-gray-400 uppercase tracking-widest mb-4 flex items-center gap-2">
              <FileText className="h-3 w-3 text-accent-blue" /> Uploaded Bills
              <span className="ml-auto rounded bg-surface-200 px-2 py-0.5 text-[10px] text-gray-300">{billCount}</span>
            </h3>
            <div className="space-y-3">
              {isLoadingBills ? (
                <p className="text-xs text-gray-500">Loading bill list...</p>
              ) : uploadedBills && uploadedBills.length > 0 ? (
                uploadedBills.slice(0, 6).map((bill) => {
                  const extracted = bill.extracted_data || {};
                  return (
                    <div key={bill.file_id} className="rounded-lg border border-surface-50 bg-surface-200 p-3">
                      <div className="flex items-start justify-between gap-3">
                        <div className="min-w-0">
                          <p className="truncate text-sm font-medium text-white">{bill.filename}</p>
                          <p className="mt-0.5 truncate text-xs text-gray-500">
                            {extracted.merchant || "Merchant pending"}{extracted.amount ? ` - Rs.${Number(extracted.amount).toLocaleString("en-IN")}` : ""}
                          </p>
                        </div>
                        <span className="shrink-0 rounded bg-surface-100 px-2 py-0.5 text-[10px] font-bold uppercase text-gray-400">
                          {bill.ocr_status || "saved"}
                        </span>
                      </div>
                    </div>
                  );
                })
              ) : (
                <p className="text-xs text-gray-500">No uploaded bills yet.</p>
              )}
            </div>
          </div>

          <div className="rounded-xl border border-surface-50 bg-surface-100 p-5 shadow-xl">
            <h3 className="text-xs font-bold text-gray-400 uppercase tracking-widest mb-4 flex items-center gap-2">
              <Tag className="h-3 w-3 text-accent-purple" /> Category Mix
            </h3>
            <div className="space-y-4">
              {categoryMix.length > 0 ? categoryMix.map((item) => (
                <div key={item.label} className="space-y-1.5">
                  <div className="flex justify-between text-[10px] font-bold text-gray-400 uppercase tracking-wider">
                    <span>{item.label}</span>
                    <span className="text-white">{item.value}%</span>
                  </div>
                  <div className="h-2 w-full rounded-full bg-surface-200 overflow-hidden shadow-inner">
                    <div className={`h-full rounded-full ${item.color} transition-all duration-1000`} style={{ width: `${item.value}%` }} />
                  </div>
                </div>
              )) : (
                <div className="text-center py-4">
                  <div className="h-24 w-24 mx-auto mb-2 opacity-20 bg-surface-200 rounded-full flex items-center justify-center">
                    <Tag className="h-8 w-8" />
                  </div>
                  <p className="text-xs text-gray-500">No data available</p>
                </div>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
