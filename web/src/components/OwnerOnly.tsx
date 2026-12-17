import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { Link, Navigate, Outlet } from "react-router";
import { LoadState } from "@/components/Layout";
import { SESSION_KEY, useIsOwner } from "@/hooks/useAdmin";
import { api } from "@/lib/api";

/** Wraps the settings routes: a viewer who opens one lands on the Overview. */
export function OwnerRoutes() {
  const { data, error } = useQuery({ queryKey: SESSION_KEY, queryFn: api.session, staleTime: Infinity });
  if (!data) return <LoadState error={error} what="this page" />;
  return data.role === "owner" ? <Outlet /> : <Navigate replace to="/dashboard" />;
}

/** A link into Settings; plain text for a viewer, who can't open it. */
export function SettingsLink({ to, className, children }: {
  to: string; className?: string; children: ReactNode;
}) {
  return useIsOwner() ? <Link to={to} className={className}>{children}</Link> : <>{children}</>;
}
