import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { lazy } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router";
import { Toaster } from "@/components/ui/sonner";
import { Layout } from "@/components/Layout";
import { OwnerRoutes } from "@/components/OwnerOnly";
import { LoginPage } from "@/pages/LoginPage";

// One chunk per page, so a visit downloads only the page it shows.
const OverviewPage = lazy(() => import("@/pages/OverviewPage").then((m) => ({ default: m.OverviewPage })));
const SpendingPage = lazy(() => import("@/pages/SpendingPage").then((m) => ({ default: m.SpendingPage })));
const CategoryPage = lazy(() => import("@/pages/CategoryPage").then((m) => ({ default: m.CategoryPage })));
const RecurringPage = lazy(() => import("@/pages/RecurringPage").then((m) => ({ default: m.RecurringPage })));
const InvestmentsPage = lazy(() => import("@/pages/InvestmentsPage").then((m) => ({ default: m.InvestmentsPage })));
const MerchantPage = lazy(() => import("@/pages/MerchantPage").then((m) => ({ default: m.MerchantPage })));
const TransactionsPage = lazy(() => import("@/pages/TransactionsPage").then((m) => ({ default: m.TransactionsPage })));
const BanksPage = lazy(() => import("@/pages/BanksPage").then((m) => ({ default: m.BanksPage })));
const AccountsPage = lazy(() => import("@/pages/AccountsPage").then((m) => ({ default: m.AccountsPage })));
const EmailPage = lazy(() => import("@/pages/EmailPage").then((m) => ({ default: m.EmailPage })));
const NotificationsPage = lazy(() => import("@/pages/NotificationsPage").then((m) => ({ default: m.NotificationsPage })));
const HistoryPage = lazy(() => import("@/pages/HistoryPage").then((m) => ({ default: m.HistoryPage })));
const SettingsPage = lazy(() => import("@/pages/SettingsPage").then((m) => ({ default: m.SettingsPage })));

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
        <Route path="settings" element={<OwnerRoutes />}>
          <Route index element={<Navigate replace to="/settings/banks" />} />
          <Route path="banks" element={<BanksPage />} />
          <Route path="accounts" element={<AccountsPage />} />
          <Route path="email" element={<EmailPage />} />
          <Route path="notifications" element={<NotificationsPage />} />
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
