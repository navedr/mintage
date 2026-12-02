import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, Navigate, Route, Routes } from "react-router";
import { Toaster } from "@/components/ui/sonner";
import { Layout } from "@/components/Layout";
import { AccountsPage } from "@/pages/AccountsPage";
import { EmailPage } from "@/pages/EmailPage";
import { BanksPage } from "@/pages/BanksPage";
import { CategoryPage } from "@/pages/CategoryPage";
import { HistoryPage } from "@/pages/HistoryPage";
import { InvestmentsPage } from "@/pages/InvestmentsPage";
import { LoginPage } from "@/pages/LoginPage";
import { MerchantPage } from "@/pages/MerchantPage";
import { OverviewPage } from "@/pages/OverviewPage";
import { RecurringPage } from "@/pages/RecurringPage";
import { SettingsPage } from "@/pages/SettingsPage";
import { SpendingPage } from "@/pages/SpendingPage";
import { TransactionsPage } from "@/pages/TransactionsPage";

const queryClient = new QueryClient({
  defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: true } },
});

export function AppRoutes() {
  return (
    <Routes>
      {/* Outside Layout: the sign-in page makes no signed-in API calls. */}
      <Route path="login" element={<LoginPage />} />
      <Route element={<Layout />}>
        <Route index element={<Navigate replace to="/dashboard" />} />
        <Route path="dashboard" element={<OverviewPage />} />
        <Route path="spending" element={<SpendingPage />} />
        <Route path="spending/:category" element={<CategoryPage />} />
        <Route path="recurring" element={<RecurringPage />} />
        <Route path="investments" element={<InvestmentsPage />} />
        <Route path="merchants/:key" element={<MerchantPage />} />
        <Route path="transactions" element={<TransactionsPage />} />
        <Route path="settings">
          <Route index element={<Navigate replace to="/settings/banks" />} />
          <Route path="banks" element={<BanksPage />} />
          <Route path="accounts" element={<AccountsPage />} />
          <Route path="email" element={<EmailPage />} />
          <Route path="history" element={<HistoryPage />} />
          <Route path="rules" element={<SettingsPage />} />
        </Route>
        {/* Old bookmarks */}
        <Route path="accounts" element={<Navigate replace to="/settings/accounts" />} />
        <Route path="history" element={<Navigate replace to="/settings/history" />} />
      </Route>
    </Routes>
  );
}

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter basename="/admin">
        <AppRoutes />
      </BrowserRouter>
      <Toaster />
    </QueryClientProvider>
  );
}
