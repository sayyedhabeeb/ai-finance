import { jest, describe, expect, it } from "@jest/globals";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import ExpensesPage from "./page";

jest.mock("@tanstack/react-query", () => ({
  useQuery: jest.fn(() => ({ data: [], isLoading: false })),
  useMutation: jest.fn(() => ({ mutate: jest.fn(), isPending: false })),
  useQueryClient: jest.fn(() => ({ invalidateQueries: jest.fn() })),
}));

jest.mock("@/lib/api", () => ({
  apiClient: {
    getExpenses: jest.fn<() => Promise<unknown[]>>().mockResolvedValue([]),
    getExpenseSummary: jest.fn<() => Promise<Record<string, unknown>>>().mockResolvedValue({}),
    getUploadedBills: jest.fn<() => Promise<unknown[]>>().mockResolvedValue([]),
    uploadBill: jest.fn(),
    addManualExpense: jest.fn(),
  },
  getCurrentUserId: jest.fn(() => "demo-user"),
}));

describe("Expenses page", () => {
  it("renders how the details view is opened from the list", () => {
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });

    render(
      <QueryClientProvider client={queryClient}>
        <ExpensesPage />
      </QueryClientProvider>
    );

    expect(screen.getByText(/Expense Intelligence/i)).toBeTruthy();
    expect(screen.getByRole("button", { name: /view detailed analytics/i })).toBeTruthy();
  });
});
