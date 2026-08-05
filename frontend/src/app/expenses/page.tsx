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
  Sparkles,
  X,
  Eye,
  IndianRupee,
  ExternalLink,
  Trash2,
  Check,
  Pencil,
} from "lucide-react";
import { apiClient, getCurrentUserId } from "@/lib/api";
import type { Expense } from "@/lib/types";

// ─── Types ──────────────────────────────────────────────────────────
type ExpenseSummary = {
  total_monthly?: number;
  upcoming_count?: number;
  recurring_total?: number;
  by_category?: Record<string, number>;
};

type UploadedBill = {
  file_id: string;
  filename: string;
  document_type?: string;
  file_format?: string;
  file_size_bytes?: number;
  upload_timestamp?: string;
  ocr_status?: string;
  /** "upload" = came through the OCR upload flow (always paid).
   *  "manual" = added by the user manually (can be pending/paid/overdue). */
  source?: "upload" | "manual";
  extracted_data?: {
    merchant?: string;
    amount?: number | string;
    category?: string;
    due_date?: string;
    frequency?: string;
    recurring_flag?: boolean;
    expense_id?: string;
    status?: string;
    items?: any[];
    [key: string]: any;
  };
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

// ─── Helpers ────────────────────────────────────────────────────────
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

const formatFileSize = (bytes?: number) => {
  if (!bytes) return "—";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
};

const formatDate = (dateStr?: string | null) => {
  if (!dateStr) return "—";
  try {
    return new Date(dateStr).toLocaleDateString("en-IN", {
      day: "numeric",
      month: "short",
      year: "numeric",
    });
  } catch {
    return dateStr;
  }
};

const formatCurrency = (amount?: number | string) => {
  const n = Number(amount);
  if (!amount || isNaN(n)) return "—";
  return `₹${n.toLocaleString("en-IN", { minimumFractionDigits: 2 })}`;
};

const ocrStatusTextColor = (status?: string) => {
  switch (status?.toLowerCase()) {
    case "completed":
    case "success":
    case "saved":
      return "text-accent-green";
    case "processing":
    case "pending":
      return "text-accent-yellow";
    case "failed":
    case "error":
      return "text-red-400";
    default:
      return "text-gray-400";
  }
};

// ─── Bill Detail Modal ──────────────────────────────────────────────
function BillDetailModal({
  bill,
  onClose,
  onUpdateStatus,
  onUpdateExpense,
  onDelete,
  isUpdatingStatus,
  isUpdatingExpense,
  isDeleting,
}: {
  bill: UploadedBill;
  onClose: () => void;
  onUpdateStatus: (id: string, newStatus: string) => void;
  onUpdateExpense: (id: string, payload: Record<string, any>) => void;
  onDelete: (id: string) => void;
  isUpdatingStatus: boolean;
  isUpdatingExpense: boolean;
  isDeleting: boolean;
}) {
  const extracted = bill.extracted_data || {};
  const currentStatus = (extracted.status || bill.ocr_status || "pending").toLowerCase();
  const expenseId = extracted.expense_id || bill.file_id;

  const [isEditing, setIsEditing] = React.useState(false);
  const [editMerchant, setEditMerchant] = React.useState("");
  const [editAmount, setEditAmount] = React.useState("");
  const [editCategory, setEditCategory] = React.useState("");
  const [editError, setEditError] = React.useState<string | null>(null);

  React.useEffect(() => {
    setEditMerchant(extracted.merchant || bill.filename || "");
    setEditAmount(extracted.amount !== undefined && extracted.amount !== null ? String(extracted.amount) : "0");
    setEditCategory(extracted.category || "Other");
    setEditError(null);
  }, [bill]);
  const metaEntries = Object.entries(extracted).filter(
    ([key]) =>
      ![
        "expense_id",
        "items",
        "line_items",
        "status",
        "ocr_text",
        "raw_ocr_text",
        "amount_details",
        "merchant",
        "amount",
        "category",
        "due_date",
        "frequency",
        "recurring_flag",
      ].includes(key) && typeof extracted[key] !== "object"
  );

  const rawOcrText =
    extracted.ocr_text ||
    extracted.raw_ocr_text ||
    extracted.raw_text ||
    (extracted.raw_data && extracted.raw_data.ocr_text);

  const lineItems =
    extracted.line_items && Array.isArray(extracted.line_items) && extracted.line_items.length > 0
      ? extracted.line_items
      : extracted.items && Array.isArray(extracted.items) && extracted.items.length > 0
      ? extracted.items
      : [];

  const fileFormat = (bill.file_format || bill.filename?.split(".").pop() || "").toLowerCase();
  const isImage = ["png", "jpg", "jpeg", "webp"].includes(fileFormat);

  const [previewUrl, setPreviewUrl] = React.useState<string | null>(null);
  const [isLoadingPreview, setIsLoadingPreview] = React.useState<boolean>(false);

  React.useEffect(() => {
    let isMounted = true;
    let objectUrl: string | null = null;

    if (isImage && (bill.file_id || expenseId)) {
      setIsLoadingPreview(true);
      apiClient
        .fetchDocumentFileBlob(bill.file_id || expenseId)
        .then(({ blob }) => {
          if (isMounted) {
            objectUrl = URL.createObjectURL(blob);
            setPreviewUrl(objectUrl);
            setIsLoadingPreview(false);
          }
        })
        .catch(() => {
          if (isMounted) {
            setIsLoadingPreview(false);
            setPreviewUrl(null);
          }
        });
    }

    return () => {
      isMounted = false;
      if (objectUrl) {
        URL.revokeObjectURL(objectUrl);
      }
    };
  }, [bill.file_id, expenseId, isImage]);

  const handleOpenOriginalFile = async () => {
    // Synchronously open tab on user click event to prevent popup blocker blocking
    const newTab = window.open("about:blank", "_blank");
    try {
      const { blob } = await apiClient.fetchDocumentFileBlob(bill.file_id || expenseId);
      const objectUrl = URL.createObjectURL(blob);
      if (newTab) {
        newTab.location.href = objectUrl;
        setTimeout(() => URL.revokeObjectURL(objectUrl), 10000);
      }
    } catch (err: any) {
      if (newTab) newTab.close();
      alert(err?.message || "Could not load original file.");
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black bg-opacity-70 p-4 animate-fade-in">
      <div className="w-full max-w-2xl max-h-[90vh] overflow-y-auto rounded-2xl border border-surface-50 bg-surface-200 shadow-2xl">
        {/* Modal Header */}
        <div className="sticky top-0 z-10 flex items-start justify-between gap-4 border-b border-surface-50 bg-surface-200 px-6 py-4">
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2 mb-1">
              <div className="rounded-lg bg-accent-blue bg-opacity-10 p-2">
                <FileText className="h-5 w-5 text-accent-blue" />
              </div>
              <div className="min-w-0">
                <h2 className="text-lg font-bold text-white truncate">
                  {extracted.merchant || bill.filename || "Bill Details"}
                </h2>
                <p className="text-xs text-gray-500 truncate">{bill.filename}</p>
              </div>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <button
              onClick={() => {
                if (!isEditing) {
                  setEditMerchant(extracted.merchant || bill.filename || "");
                  setEditAmount(extracted.amount !== undefined && extracted.amount !== null ? String(extracted.amount) : "0");
                  setEditCategory(extracted.category || "Other");
                  setEditError(null);
                }
                setIsEditing(!isEditing);
              }}
              className={`rounded-lg p-2 transition-colors ${
                isEditing ? "bg-accent-blue text-white" : "text-gray-400 hover:bg-surface-100 hover:text-white"
              }`}
              title={isEditing ? "Cancel editing" : "Edit bill details"}
            >
              <Pencil className="h-4 w-4" />
            </button>
            <button
              onClick={() => onDelete(expenseId)}
              disabled={isDeleting}
              className="rounded-lg p-2 text-gray-400 hover:bg-red-500/10 hover:text-red-400 transition-colors disabled:opacity-50"
              title="Delete bill"
            >
              <Trash2 className="h-4 w-4" />
            </button>
            <button
              onClick={onClose}
              className="rounded-lg p-2 text-gray-400 hover:bg-surface-100 hover:text-white transition-colors"
              aria-label="Close"
            >
              <X className="h-5 w-5" />
            </button>
          </div>
        </div>

        {editError && (
          <div className="bg-red-500/10 border-b border-red-500/20 px-6 py-2.5 text-xs text-red-300 flex items-center justify-between">
            <span>{editError}</span>
            <button onClick={() => setEditError(null)} className="hover:opacity-70">
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        )}

        {/* Amount Hero & Status Bar */}
        <div className="px-6 py-5 border-b border-surface-50 bg-gradient-to-r from-accent-blue/5 to-accent-purple/5 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
          <div>
            <p className="text-xs font-semibold uppercase tracking-widest text-gray-500 mb-1">Total Amount</p>
            {isEditing ? (
              <div className="flex items-center gap-1 mt-1">
                <span className="text-2xl font-bold text-accent-blue">₹</span>
                <input
                  type="number"
                  min="0"
                  step="0.01"
                  value={editAmount}
                  onChange={(e) => setEditAmount(e.target.value)}
                  className="w-44 rounded-lg border border-surface-50 bg-surface-100 px-3 py-1 text-xl font-bold text-white outline-none focus:border-accent-blue"
                  placeholder="0.00"
                />
              </div>
            ) : (
              <p className="text-3xl font-bold text-white flex items-center gap-1">
                <IndianRupee className="h-6 w-6 text-accent-blue" />
                {extracted.amount
                  ? Number(extracted.amount).toLocaleString("en-IN", { minimumFractionDigits: 2 })
                  : "0.00"}
              </p>
            )}
          </div>
          {bill.source === "upload" ? (
            <span className="inline-flex items-center gap-1.5 rounded-lg bg-accent-green/10 border border-accent-green/30 px-3 py-1.5 text-xs font-bold uppercase tracking-wider text-accent-green">
              <CheckCircle2 className="h-3.5 w-3.5" />
              Paid
            </span>
          ) : (
            <div className="flex items-center gap-2">
              {currentStatus === "paid" ? (
                <span className="inline-flex items-center gap-1.5 rounded-lg bg-accent-green/10 border border-accent-green/30 px-3 py-1.5 text-xs font-bold uppercase tracking-wider text-accent-green">
                  <CheckCircle2 className="h-3.5 w-3.5" />
                  Paid
                </span>
              ) : currentStatus === "overdue" ? (
                <span className="inline-flex items-center gap-1.5 rounded-lg bg-red-500/10 border border-red-500/30 px-3 py-1.5 text-xs font-bold uppercase tracking-wider text-red-400">
                  <AlertCircle className="h-3.5 w-3.5" />
                  Overdue
                </span>
              ) : (
                <span className="inline-flex items-center gap-1.5 rounded-lg bg-accent-yellow/10 border border-accent-yellow/30 px-3 py-1.5 text-xs font-bold uppercase tracking-wider text-accent-yellow">
                  <Clock className="h-3.5 w-3.5" />
                  Pending
                </span>
              )}
              {currentStatus !== "paid" && (
                <button
                  onClick={() => onUpdateStatus(expenseId, "paid")}
                  disabled={isUpdatingStatus}
                  className="flex items-center gap-1 rounded-lg bg-accent-green/20 border border-accent-green/30 px-3 py-1.5 text-xs font-semibold text-accent-green hover:bg-accent-green/30 transition-all disabled:opacity-50"
                >
                  <Check className="h-3.5 w-3.5" />
                  Mark Paid
                </button>
              )}
            </div>
          )}
        </div>

        {/* Inline Image Preview (for PNG/JPG/JPEG) */}
        {isImage && (
          <div className="px-6 py-5 border-b border-surface-50 bg-surface-100/50">
            <h3 className="text-xs font-bold uppercase tracking-widest text-gray-400 mb-3 flex items-center gap-2">
              <Eye className="h-3.5 w-3.5 text-accent-blue" />
              Document Preview
            </h3>
            {isLoadingPreview ? (
              <div className="flex flex-col items-center justify-center h-48 rounded-xl border border-surface-50 bg-surface-100 p-4">
                <div className="h-6 w-6 animate-spin rounded-full border-2 border-accent-blue border-t-transparent mb-2" />
                <span className="text-xs text-gray-400">Loading document preview...</span>
              </div>
            ) : previewUrl ? (
              <div className="relative overflow-hidden rounded-xl border border-surface-50 bg-surface-100 flex items-center justify-center p-2 max-h-80">
                <img
                  src={previewUrl}
                  alt={bill.filename || "Bill Document"}
                  className="max-h-72 w-auto object-contain rounded-lg shadow-md"
                />
              </div>
            ) : (
              <p className="text-xs text-gray-500 italic">Preview unavailable. Use "View Original File" to open.</p>
            )}
          </div>
        )}

        {/* Extracted Data Grid */}
        <div className="px-6 py-5 border-b border-surface-50">
          <div className="flex items-center justify-between mb-4">
            <h3 className="text-xs font-bold uppercase tracking-widest text-gray-400 flex items-center gap-2">
              <Sparkles className="h-3.5 w-3.5 text-accent-blue" />
              Extracted Information
            </h3>
            {isEditing && (
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => setIsEditing(false)}
                  disabled={isUpdatingExpense}
                  className="rounded-lg border border-surface-50 px-3 py-1 text-xs font-semibold text-gray-300 hover:bg-surface-100 transition-all"
                >
                  Cancel
                </button>
                <button
                  type="button"
                  onClick={() => {
                    const parsedAmount = Number(editAmount);
                    if (isNaN(parsedAmount) || parsedAmount <= 0) {
                      setEditError("Amount must be a positive number.");
                      return;
                    }
                    if (!editMerchant.trim()) {
                      setEditError("Merchant name cannot be empty.");
                      return;
                    }
                    if (!editCategory.trim()) {
                      setEditError("Category cannot be empty.");
                      return;
                    }
                    setEditError(null);
                    onUpdateExpense(expenseId, {
                      merchant: editMerchant.trim(),
                      amount: parsedAmount,
                      category: editCategory.trim(),
                    });
                    setIsEditing(false);
                  }}
                  disabled={isUpdatingExpense}
                  className="flex items-center gap-1 rounded-lg bg-accent-blue px-3 py-1 text-xs font-semibold text-white hover:bg-blue-600 transition-all disabled:opacity-50"
                >
                  <Check className="h-3.5 w-3.5" />
                  {isUpdatingExpense ? "Saving..." : "Save Changes"}
                </button>
              </div>
            )}
          </div>
          <div className="grid grid-cols-2 gap-4">
            <div className="rounded-xl bg-surface-100 p-3">
              <p className="text-[10px] font-bold uppercase tracking-wider text-gray-500 mb-1">Merchant</p>
              {isEditing ? (
                <input
                  type="text"
                  value={editMerchant}
                  onChange={(e) => setEditMerchant(e.target.value)}
                  className="w-full rounded-lg border border-surface-50 bg-surface-200 px-2.5 py-1 text-sm text-white outline-none focus:border-accent-blue"
                  placeholder="Merchant name"
                />
              ) : (
                <p className="text-sm font-medium text-white">{extracted.merchant || "Unknown Merchant"}</p>
              )}
            </div>
            <div className="rounded-xl bg-surface-100 p-3">
              <p className="text-[10px] font-bold uppercase tracking-wider text-gray-500 mb-1">Category</p>
              {isEditing ? (
                <input
                  type="text"
                  value={editCategory}
                  onChange={(e) => setEditCategory(e.target.value)}
                  className="w-full rounded-lg border border-surface-50 bg-surface-200 px-2.5 py-1 text-sm text-white outline-none focus:border-accent-blue"
                  placeholder="Category"
                />
              ) : (
                <p className="text-sm font-medium text-white capitalize">{extracted.category || "Uncategorized"}</p>
              )}
            </div>
            <div className="rounded-xl bg-surface-100 p-3">
              <p className="text-[10px] font-bold uppercase tracking-wider text-gray-500 mb-1">Due Date</p>
              <p className="text-sm font-medium text-white">
                {extracted.due_date
                  ? formatDate(String(extracted.due_date))
                  : bill.source === "upload"
                  ? "Not detected"
                  : "Not set"}
              </p>
            </div>
            {extracted.frequency && (
              <div className="rounded-xl bg-surface-100 p-3">
                <p className="text-[10px] font-bold uppercase tracking-wider text-gray-500 mb-1">Frequency</p>
                <p className="text-sm font-medium text-white capitalize">{extracted.frequency}</p>
              </div>
            )}
            {extracted.recurring_flag !== undefined && (
              <div className="rounded-xl bg-surface-100 p-3">
                <p className="text-[10px] font-bold uppercase tracking-wider text-gray-500 mb-1">Recurring</p>
                <p className="text-sm font-medium text-white">{extracted.recurring_flag ? "Yes" : "No"}</p>
              </div>
            )}
            {/* Additional extracted fields */}
            {metaEntries.map(([key, value]) => (
              <div key={key} className="rounded-xl bg-surface-100 p-3">
                <p className="text-[10px] font-bold uppercase tracking-wider text-gray-500 mb-1">
                  {key.replace(/_/g, " ")}
                </p>
                <p className="text-sm font-medium text-white truncate">{String(value)}</p>
              </div>
            ))}
          </div>

          {/* Line Items list if present */}
          {lineItems.length > 0 && (
            <div className="mt-5">
              <h4 className="text-[10px] font-bold uppercase tracking-wider text-gray-500 mb-3">Line Items</h4>
              <div className="rounded-xl border border-surface-50 overflow-hidden">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="bg-surface-100 text-[10px] font-bold uppercase tracking-wider text-gray-500">
                      <th className="px-3 py-2 text-left">Item</th>
                      <th className="px-3 py-2 text-right">Qty</th>
                      <th className="px-3 py-2 text-right">Amount</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-surface-50">
                    {lineItems.map((item: any, idx: number) => (
                      <tr key={idx} className="text-gray-300">
                        <td className="px-3 py-2">
                          {item.label || item.name || item.description || `Item ${idx + 1}`}
                        </td>
                        <td className="px-3 py-2 text-right">{item.quantity || item.qty || "—"}</td>
                        <td className="px-3 py-2 text-right font-medium text-white">
                          {item.amount || item.price ? formatCurrency(item.amount || item.price) : "—"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {/* Raw OCR Text snippet if available */}
          {rawOcrText && (
            <div className="mt-5">
              <h4 className="text-[10px] font-bold uppercase tracking-wider text-gray-500 mb-2">Raw OCR Text Snippet</h4>
              <div className="rounded-xl border border-surface-50 bg-surface-100 p-3 max-h-36 overflow-y-auto">
                <p className="text-xs font-mono text-gray-400 whitespace-pre-wrap leading-relaxed">{String(rawOcrText)}</p>
              </div>
            </div>
          )}
        </div>

        {/* File Metadata & Original File Button */}
        <div className="px-6 py-5 space-y-4">
          <div className="flex items-center justify-between">
            <h3 className="text-xs font-bold uppercase tracking-widest text-gray-400 flex items-center gap-2">
              <CheckCircle2 className="h-3.5 w-3.5 text-accent-green" />
              File Information
            </h3>
            <button
              onClick={handleOpenOriginalFile}
              className="flex items-center gap-1.5 rounded-lg border border-accent-blue/30 bg-accent-blue/10 px-3 py-1.5 text-xs font-semibold text-accent-blue hover:bg-accent-blue/20 transition-all"
            >
              <ExternalLink className="h-3.5 w-3.5" />
              View Original File
            </button>
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
            <div>
              <p className="text-[10px] font-bold uppercase tracking-wider text-gray-500 mb-0.5">Type</p>
              <p className="text-xs text-gray-300 uppercase">{bill.file_format || bill.document_type || "—"}</p>
            </div>
            <div>
              <p className="text-[10px] font-bold uppercase tracking-wider text-gray-500 mb-0.5">Size</p>
              <p className="text-xs text-gray-300">{formatFileSize(bill.file_size_bytes)}</p>
            </div>
            <div>
              <p className="text-[10px] font-bold uppercase tracking-wider text-gray-500 mb-0.5">Uploaded</p>
              <p className="text-xs text-gray-300">{formatDate(bill.upload_timestamp)}</p>
            </div>
            <div>
              <p className="text-[10px] font-bold uppercase tracking-wider text-gray-500 mb-0.5">OCR Status</p>
              <span className={`inline-flex items-center gap-1 text-xs font-bold uppercase tracking-wider ${ocrStatusTextColor(bill.ocr_status)}`}>
                <CheckCircle2 className="h-3.5 w-3.5" />
                {bill.ocr_status || "Completed"}
              </span>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}

// ─── Main Page ──────────────────────────────────────────────────────
export default function ExpensesPage() {
  const queryClient = useQueryClient();
  const [isUploading, setIsUploading] = useState(false);
  const [notice, setNotice] = useState<PageNotice>(null);
  const [extractionPreview, setExtractionPreview] = useState<any>(null);
  const [isManualModalOpen, setIsManualModalOpen] = useState(false);
  const [isSavingManual, setIsSavingManual] = useState(false);
  const [manualExpense, setManualExpense] = useState<ManualExpenseForm>(() => createManualExpenseForm());
  const [selectedBill, setSelectedBill] = useState<UploadedBill | null>(null);

  // ─── Data Queries ───────────────────────────────────────────────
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

  // ─── Mutations ──────────────────────────────────────────────────
  const invalidateAllExpenseQueries = () => {
    queryClient.invalidateQueries({ queryKey: ["expenses"] });
    queryClient.invalidateQueries({ queryKey: ["expense-summary"] });
    queryClient.invalidateQueries({ queryKey: ["uploaded-bills"] });
  };

  const uploadMutation = useMutation({
    mutationFn: (file: File) => apiClient.uploadBill(file),
    onSuccess: (result) => {
      invalidateAllExpenseQueries();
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

  const updateExpenseMutation = useMutation({
    mutationFn: ({ id, ...payload }: { id: string; [key: string]: any }) =>
      apiClient.updateExpense(id, payload),
    onSuccess: (res, variables) => {
      invalidateAllExpenseQueries();
      setNotice({ tone: "success", message: "Expense updated successfully." });
      if (selectedBill) {
        setSelectedBill((prev) => {
          if (!prev) return null;
          return {
            ...prev,
            filename: variables.merchant ? `${variables.merchant} Expense` : prev.filename,
            ocr_status: variables.status || prev.ocr_status,
            extracted_data: {
              ...(prev.extracted_data || {}),
              ...(variables.merchant !== undefined ? { merchant: variables.merchant } : {}),
              ...(variables.amount !== undefined ? { amount: variables.amount } : {}),
              ...(variables.category !== undefined ? { category: variables.category } : {}),
              ...(variables.status !== undefined ? { status: variables.status } : {}),
            },
          };
        });
      }
    },
    onError: (err: any) => {
      setNotice({
        tone: "error",
        message: getExpenseErrorMessage(err, "Failed to update expense."),
      });
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) => apiClient.deleteExpense(id),
    onSuccess: () => {
      invalidateAllExpenseQueries();
      setSelectedBill(null);
      setNotice({ tone: "success", message: "Expense deleted successfully." });
    },
    onError: (err: any) => {
      setNotice({
        tone: "error",
        message: getExpenseErrorMessage(err, "Failed to delete expense."),
      });
    },
  });

  // ─── Handlers ───────────────────────────────────────────────────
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
      invalidateAllExpenseQueries();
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

  const handleDeleteWithConfirm = (id: string) => {
    if (window.confirm("Are you sure you want to delete this expense/bill?")) {
      deleteMutation.mutate(id);
    }
  };

  // ─── Derived State ──────────────────────────────────────────────
  const totalMonthly = summary?.total_monthly || 0;
  const pendingCount = expenses?.filter(e => e.status === "pending").length || 0;
  const billCount = uploadedBills?.length || 0;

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
            onClick={openManualModal}
            className="flex items-center gap-1.5 rounded-lg bg-surface-100 border border-surface-50 px-4 py-2 text-sm font-medium text-white hover:bg-surface-50 transition-all"
          >
            <Plus className="h-4 w-4" />
            Add Manual
          </button>
        </div>
      </div>

      {/* Notice Banner */}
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
          <button onClick={() => setNotice(null)} className="ml-auto shrink-0 hover:opacity-70">
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {/* Manual Expense Modal */}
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

      {/* Extraction Preview */}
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
          <p className="text-sm text-gray-400 font-medium">Uploaded Bills</p>
          <p className="mt-1 text-2xl font-bold text-accent-green">{billCount}</p>
          <p className="text-xs text-gray-500 mt-1">Bills uploaded and processed</p>
        </div>
        <div className="rounded-xl border border-surface-50 bg-surface-100 p-5 shadow-lg shadow-black/20">
          <p className="text-sm text-gray-400 font-medium">Upcoming Count</p>
          <p className="mt-1 text-2xl font-bold text-accent-green">{summary?.upcoming_count || 0}</p>
          <p className="text-xs text-gray-500 mt-1">Bills due in next 30 days</p>
        </div>
      </div>

      {/* Main Content Grid */}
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
                <div
                  key={expense.id}
                  onClick={() => {
                    const realFileId = expense.raw_data?.file_id;
                    const isUploaded = Boolean(realFileId || expense.raw_data?.file_format);
                    setSelectedBill({
                      file_id: realFileId || expense.id,
                      filename: expense.raw_data?.filename || `${expense.merchant} Expense`,
                      source: isUploaded ? "upload" : "manual",
                      file_format: expense.raw_data?.file_format,
                      file_size_bytes: expense.raw_data?.file_size_bytes
                        ? Number(expense.raw_data.file_size_bytes)
                        : undefined,
                      upload_timestamp: expense.created_at,
                      extracted_data: {
                        merchant: expense.merchant,
                        amount: expense.amount,
                        category: expense.category,
                        due_date: expense.due_date,
                        frequency: expense.frequency,
                        status: expense.status,
                        expense_id: expense.id,
                        ocr_text: expense.raw_data?.ocr_text,
                      },
                      ocr_status: "completed",
                    });
                  }}
                  className="group flex items-center justify-between rounded-xl border border-surface-50 bg-surface-100 p-4 hover:border-surface-200 hover:bg-surface-50 transition-all cursor-pointer"
                >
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
                  <div className="flex items-center gap-4">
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
                    <button
                      onClick={(e) => {
                        e.stopPropagation();
                        const newStatus = expense.status === "paid" ? "pending" : "paid";
                        updateExpenseMutation.mutate({ id: expense.id, status: newStatus });
                      }}
                      disabled={updateExpenseMutation.isPending}
                      className="rounded-lg border border-surface-50 p-2 text-xs text-gray-400 hover:border-accent-green hover:text-accent-green transition-colors"
                      title={expense.status === "paid" ? "Mark as Pending" : "Mark as Paid"}
                    >
                      <Check className="h-4 w-4" />
                    </button>
                    <button
                      onClick={(e) => {
                        e.stopPropagation();
                        handleDeleteWithConfirm(expense.id);
                      }}
                      disabled={deleteMutation.isPending}
                      className="rounded-lg border border-surface-50 p-2 text-xs text-gray-400 hover:border-red-500/50 hover:text-red-400 transition-colors"
                      title="Delete Expense"
                    >
                      <Trash2 className="h-4 w-4" />
                    </button>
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
                    <div
                      key={bill.file_id}
                      onClick={() => setSelectedBill({ ...bill, source: "upload" })}
                      className="rounded-lg border border-surface-50 bg-surface-200 p-3 hover:border-accent-blue/40 transition-all cursor-pointer group"
                    >
                      <div className="flex items-start justify-between gap-3">
                        <div className="min-w-0">
                          <p className="truncate text-sm font-medium text-white group-hover:text-accent-blue transition-colors">
                            {bill.filename}
                          </p>
                          <p className="mt-0.5 truncate text-xs text-gray-500">
                            {extracted.merchant || "Merchant pending"}{extracted.amount ? ` - Rs.${Number(extracted.amount).toLocaleString("en-IN")}` : ""}
                          </p>
                        </div>
                        <span className={`shrink-0 rounded px-2 py-0.5 text-[10px] font-bold uppercase ${ocrStatusTextColor(bill.ocr_status)}`}>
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

      {/* Bill Detail Modal */}
      {selectedBill && (
        <BillDetailModal
          bill={selectedBill}
          onClose={() => setSelectedBill(null)}
          onUpdateStatus={(id, st) => updateExpenseMutation.mutate({ id, status: st })}
          onUpdateExpense={(id, payload) => updateExpenseMutation.mutate({ id, ...payload })}
          onDelete={handleDeleteWithConfirm}
          isUpdatingStatus={updateExpenseMutation.isPending}
          isUpdatingExpense={updateExpenseMutation.isPending}
          isDeleting={deleteMutation.isPending}
        />
      )}
    </div>
  );
}
