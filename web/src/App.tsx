import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, Navigate, Route, Routes } from "react-router";
import { Toaster } from "@/components/ui/sonner";
import { Layout } from "@/components/Layout";
import { SettingsLayout } from "@/components/SettingsLayout";
import { AccountsPage } from "@/pages/AccountsPage";
import { BanksPage } from "@/pages/BanksPage";
import { HistoryPage } from "@/pages/HistoryPage";
import { LoginPage } from "@/pages/LoginPage";
import { OverviewPage } from "@/pages/OverviewPage";
import { SettingsPage } from "@/pages/SettingsPage";
import { TransactionsPage } from "@/pages/TransactionsPage";

const queryClient = new QueryClient({
  defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: true } },
});

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter basename="/admin">
        <Routes>
          {/* Outside Layout: the sign-in page makes no signed-in API calls. */}
          <Route path="login" element={<LoginPage />} />
          <Route element={<Layout />}>
            <Route index element={<Navigate replace to="/dashboard" />} />
            <Route path="dashboard" element={<OverviewPage />} />
            <Route path="transactions" element={<TransactionsPage />} />
            <Route path="settings" element={<SettingsLayout />}>
              <Route index element={<Navigate replace to="/settings/banks" />} />
              <Route path="banks" element={<BanksPage />} />
              <Route path="accounts" element={<AccountsPage />} />
              <Route path="history" element={<HistoryPage />} />
              <Route path="rules" element={<SettingsPage />} />
            </Route>
            {/* Old bookmarks */}
            <Route path="accounts" element={<Navigate replace to="/settings/accounts" />} />
            <Route path="history" element={<Navigate replace to="/settings/history" />} />
          </Route>
        </Routes>
      </BrowserRouter>
      <Toaster />
    </QueryClientProvider>
  );
}
