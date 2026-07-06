"use client";

import React, { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Calendar, Check, Edit3, Plus, Target, Trash2, X } from "lucide-react";
import { apiClient } from "@/lib/api";
import type { Goal as ApiGoal } from "@/lib/types";

type GoalFormState = {
  title: string;
  description: string;
  goal_type: string;
  target_amount: string;
  current_amount: string;
  monthly_contribution: string;
  target_date: string;
  priority: string;
};

const emptyForm: GoalFormState = {
  title: "",
  description: "",
  goal_type: "custom",
  target_amount: "",
  current_amount: "0",
  monthly_contribution: "0",
  target_date: "",
  priority: "5",
};

const goalTypes = [
  { value: "emergency_fund", label: "Emergency Fund" },
  { value: "retirement", label: "Retirement" },
  { value: "wealth_building", label: "SIP / Investment" },
  { value: "debt_reduction", label: "Debt Reduction" },
  { value: "custom", label: "Savings Target" },
];

type GoalWithDeadline = ApiGoal & { deadline?: string | null };

function mapGoal(goal: ApiGoal) {
  const target = Number(goal.target_amount || 0);
  const current = Number(goal.current_amount || 0);
  const progress = target > 0 ? Math.min((current / target) * 100, 100) : 0;
  const targetDate = goal.target_date || (goal as GoalWithDeadline).deadline || "";
  const daysRemaining = targetDate
    ? Math.max(0, Math.ceil((new Date(targetDate).getTime() - Date.now()) / 86400000))
    : null;

  return {
    ...goal,
    title: goal.title || goal.goal_type?.replace(/_/g, " ") || "Financial Goal",
    description: goal.description || "",
    target,
    current,
    monthly: Number(goal.monthly_contribution || 0),
    progress,
    targetDate,
    daysRemaining,
    priority: Number(goal.priority || 5),
  };
}

function GoalForm({
  initial,
  isSaving,
  onClose,
  onSubmit,
}: {
  initial?: ApiGoal | null;
  isSaving: boolean;
  onClose: () => void;
  onSubmit: (form: GoalFormState) => void;
}) {
  const mapped = initial ? mapGoal(initial) : null;
  const [form, setForm] = useState<GoalFormState>(
    mapped
      ? {
          title: mapped.title,
          description: mapped.description,
          goal_type: mapped.goal_type || "custom",
          target_amount: String(mapped.target),
          current_amount: String(mapped.current),
          monthly_contribution: String(mapped.monthly),
          target_date: mapped.targetDate,
          priority: String(mapped.priority),
        }
      : emptyForm
  );

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black bg-opacity-60 px-4 backdrop-blur-sm">
      <div className="w-full max-w-lg rounded-xl border border-surface-50 bg-surface-100 p-6 shadow-xl">
        <div className="mb-6 flex items-center justify-between">
          <h2 className="text-lg font-semibold text-white">{initial ? "Edit Goal" : "New Financial Goal"}</h2>
          <button onClick={onClose} className="rounded-lg p-1.5 text-gray-400 transition-colors hover:bg-surface-50 hover:text-gray-200">
            <X className="h-5 w-5" />
          </button>
        </div>

        <form
          className="space-y-4"
          onSubmit={(event) => {
            event.preventDefault();
            onSubmit(form);
          }}
        >
          <input
            value={form.title}
            onChange={(event) => setForm({ ...form, title: event.target.value })}
            className="w-full rounded-lg border border-surface-50 bg-surface-300 px-3 py-2 text-sm text-gray-200"
            placeholder="Goal name"
            required
          />
          <input
            value={form.description}
            onChange={(event) => setForm({ ...form, description: event.target.value })}
            className="w-full rounded-lg border border-surface-50 bg-surface-300 px-3 py-2 text-sm text-gray-200"
            placeholder="Description"
          />
          <select
            value={form.goal_type}
            onChange={(event) => setForm({ ...form, goal_type: event.target.value })}
            className="w-full rounded-lg border border-surface-50 bg-surface-300 px-3 py-2 text-sm text-gray-200"
          >
            {goalTypes.map((type) => (
              <option key={type.value} value={type.value}>
                {type.label}
              </option>
            ))}
          </select>
          <div className="grid grid-cols-2 gap-4">
            <input
              type="number"
              min="1"
              value={form.target_amount}
              onChange={(event) => setForm({ ...form, target_amount: event.target.value })}
              className="w-full rounded-lg border border-surface-50 bg-surface-300 px-3 py-2 text-sm text-gray-200"
              placeholder="Target amount"
              required
            />
            <input
              type="number"
              min="0"
              value={form.current_amount}
              onChange={(event) => setForm({ ...form, current_amount: event.target.value })}
              className="w-full rounded-lg border border-surface-50 bg-surface-300 px-3 py-2 text-sm text-gray-200"
              placeholder="Current amount"
            />
          </div>
          <div className="grid grid-cols-2 gap-4">
            <input
              type="number"
              min="0"
              value={form.monthly_contribution}
              onChange={(event) => setForm({ ...form, monthly_contribution: event.target.value })}
              className="w-full rounded-lg border border-surface-50 bg-surface-300 px-3 py-2 text-sm text-gray-200"
              placeholder="Monthly contribution"
            />
            <input
              type="date"
              value={form.target_date}
              onChange={(event) => setForm({ ...form, target_date: event.target.value })}
              className="w-full rounded-lg border border-surface-50 bg-surface-300 px-3 py-2 text-sm text-gray-200"
            />
          </div>
          <input
            type="number"
            min="1"
            max="10"
            value={form.priority}
            onChange={(event) => setForm({ ...form, priority: event.target.value })}
            className="w-full rounded-lg border border-surface-50 bg-surface-300 px-3 py-2 text-sm text-gray-200"
            placeholder="Priority 1-10"
          />
          <div className="flex gap-3 pt-2">
            <button type="button" onClick={onClose} className="flex-1 rounded-lg border border-surface-50 py-2.5 text-sm font-medium text-gray-300 transition-colors hover:bg-surface-50">
              Cancel
            </button>
            <button disabled={isSaving} type="submit" className="flex-1 rounded-lg bg-accent-blue py-2.5 text-sm font-medium text-white transition-colors hover:bg-blue-600 disabled:opacity-50">
              {isSaving ? "Saving..." : "Save Goal"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}

export default function GoalsPage() {
  const queryClient = useQueryClient();
  const [editingGoal, setEditingGoal] = useState<ApiGoal | null>(null);
  const [isFormOpen, setIsFormOpen] = useState(false);

  const { data = [], isLoading, error } = useQuery<ApiGoal[]>({
    queryKey: ["goals"],
    queryFn: () => apiClient.getGoals(),
  });

  const goals = (data || []).map(mapGoal);
  const totalTarget = goals.reduce((sum, goal) => sum + goal.target, 0);
  const totalCurrent = goals.reduce((sum, goal) => sum + goal.current, 0);
  const overallProgress = totalTarget > 0 ? (totalCurrent / totalTarget) * 100 : 0;

  const createMutation = useMutation({
    mutationFn: apiClient.createGoal,
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["goals"] });
      setIsFormOpen(false);
    },
  });

  const updateMutation = useMutation({
    mutationFn: ({ id, payload }: { id: string; payload: Partial<ApiGoal> }) => apiClient.updateGoal(id, payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["goals"] });
      setEditingGoal(null);
      setIsFormOpen(false);
    },
  });

  const deleteMutation = useMutation({
    mutationFn: apiClient.deleteGoal,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["goals"] }),
  });

  const toPayload = (form: GoalFormState): Partial<ApiGoal> => ({
    title: form.title.trim(),
    description: form.description.trim(),
    goal_type: form.goal_type,
    target_amount: Number(form.target_amount),
    current_amount: Number(form.current_amount || 0),
    monthly_contribution: Number(form.monthly_contribution || 0),
    target_date: form.target_date || undefined,
    priority: Number(form.priority || 5),
    status: "on_track",
  });

  const handleSubmit = (form: GoalFormState) => {
    const payload = toPayload(form);
    if (!payload.title || !payload.target_amount || payload.target_amount <= 0) {
      alert("Enter a goal name and valid target amount.");
      return;
    }
    if (editingGoal) {
      updateMutation.mutate({ id: editingGoal.id, payload });
    } else {
      createMutation.mutate(payload);
    }
  };

  return (
    <div className="space-y-8 p-6 animate-fade-in lg:p-8">
      <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl font-bold text-white">Financial Goals</h1>
          <p className="mt-1 text-sm text-gray-400">Track and manage your financial targets</p>
        </div>
        <button
          onClick={() => {
            setEditingGoal(null);
            setIsFormOpen(true);
          }}
          className="flex items-center gap-2 rounded-lg bg-accent-blue px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-blue-600"
        >
          <Plus className="h-4 w-4" />
          Add Goal
        </button>
      </div>

      {isLoading ? (
        <div className="h-64 animate-pulse rounded-xl border border-surface-50 bg-surface-100" />
      ) : error ? (
        <div className="rounded-xl border border-accent-red bg-accent-red bg-opacity-10 p-6 text-sm text-red-300">
          Goals could not be loaded. Please check the backend connection.
        </div>
      ) : goals.length === 0 ? (
        <div className="flex min-h-[45vh] flex-col items-center justify-center rounded-xl border border-dashed border-surface-50 bg-surface-100 p-8 text-center">
          <Target className="mb-4 h-10 w-10 text-gray-500" />
          <h2 className="mb-2 text-xl font-bold text-white">No Goals Yet</h2>
          <p className="max-w-sm text-sm text-gray-400">Create a savings, debt reduction, emergency fund, SIP, or retirement goal to start tracking progress.</p>
        </div>
      ) : (
        <>
          <div className="rounded-xl border border-surface-50 bg-surface-100 p-6">
            <div className="mb-3 flex items-center justify-between">
              <h2 className="text-sm font-semibold uppercase tracking-wider text-gray-300">Overall Progress</h2>
              <span className="text-2xl font-bold text-white">{overallProgress.toFixed(1)}%</span>
            </div>
            <div className="h-3 w-full overflow-hidden rounded-full bg-surface-300">
              <div className="h-full rounded-full bg-accent-blue transition-all duration-1000" style={{ width: `${Math.min(overallProgress, 100)}%` }} />
            </div>
            <div className="mt-3 flex items-center justify-between text-sm">
              <span className="text-gray-400">Rs.{totalCurrent.toLocaleString("en-IN")} saved</span>
              <span className="text-gray-500">Goal: Rs.{totalTarget.toLocaleString("en-IN")}</span>
            </div>
          </div>

          <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
            {goals.map((goal) => (
              <div key={goal.id} className="rounded-xl border border-surface-50 bg-surface-100 p-5 transition-colors hover:bg-surface-50">
                <div className="mb-4 flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <p className="truncate font-semibold text-white">{goal.title}</p>
                    <p className="mt-0.5 line-clamp-2 text-xs text-gray-400">{goal.description || goal.goal_type?.replace(/_/g, " ")}</p>
                  </div>
                  <div className="flex shrink-0 gap-1">
                    <button
                      onClick={() => {
                        setEditingGoal(goal);
                        setIsFormOpen(true);
                      }}
                      className="rounded-md p-1.5 text-gray-500 transition-colors hover:bg-surface-200 hover:text-gray-200"
                    >
                      <Edit3 className="h-3.5 w-3.5" />
                    </button>
                    <button
                      onClick={() => {
                        if (confirm(`Delete ${goal.title}?`)) deleteMutation.mutate(goal.id);
                      }}
                      className="rounded-md p-1.5 text-gray-500 transition-colors hover:bg-surface-200 hover:text-accent-red"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>
                <div className="mb-2 flex items-end justify-between">
                  <span className="text-lg font-bold text-white">Rs.{goal.current.toLocaleString("en-IN")}</span>
                  <span className="text-xs text-gray-400">of Rs.{goal.target.toLocaleString("en-IN")}</span>
                </div>
                <div className="h-2 w-full overflow-hidden rounded-full bg-surface-300">
                  <div className="h-full rounded-full bg-accent-green transition-all duration-700" style={{ width: `${goal.progress}%` }} />
                </div>
                <div className="mt-4 grid grid-cols-2 gap-3 text-xs text-gray-400">
                  <span className="flex items-center gap-1">
                    <Calendar className="h-3.5 w-3.5" />
                    {goal.daysRemaining === null ? "No target date" : goal.daysRemaining > 0 ? `${goal.daysRemaining}d remaining` : "Due"}
                  </span>
                  <span>Rs.{goal.monthly.toLocaleString("en-IN")}/mo</span>
                </div>
              </div>
            ))}
          </div>

          <div className="rounded-xl border border-accent-blue border-opacity-20 bg-accent-blue bg-opacity-5 p-5">
            <div className="mb-3 flex items-center gap-2">
              <Target className="h-4 w-4 text-accent-blue" />
              <h2 className="text-sm font-semibold uppercase tracking-wider text-accent-blue">Goal Signals</h2>
            </div>
            <ul className="space-y-2 text-sm text-gray-300">
              {goals.slice(0, 3).map((goal) => (
                <li key={goal.id} className="flex items-start gap-2">
                  <Check className="mt-0.5 h-4 w-4 shrink-0 text-accent-green" />
                  <span>
                    <strong>{goal.title}</strong> is {goal.progress.toFixed(1)}% complete.
                    {goal.monthly > 0 ? ` Current monthly contribution is Rs.${goal.monthly.toLocaleString("en-IN")}.` : " Add a monthly contribution to estimate completion progress."}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        </>
      )}

      {isFormOpen && (
        <GoalForm
          initial={editingGoal}
          isSaving={createMutation.isPending || updateMutation.isPending}
          onClose={() => {
            setEditingGoal(null);
            setIsFormOpen(false);
          }}
          onSubmit={handleSubmit}
        />
      )}
    </div>
  );
}
