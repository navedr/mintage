import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { api, errorText } from "@/lib/api";

export const OVERVIEW_KEY = ["overview"];
export const SETTINGS_KEY = ["settings"];

export function useOverview() {
  return useQuery({ queryKey: OVERVIEW_KEY, queryFn: api.overview, refetchInterval: 15_000 });
}

/** Runs an admin action, toasts errors, and refreshes the overview. */
export function useAdminAction<A extends unknown[]>(fn: (...args: A) => Promise<unknown>,
                                                    success?: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (args: A) => fn(...args),
    onSuccess: () => {
      if (success) toast.success(success);
      void qc.invalidateQueries({ queryKey: OVERVIEW_KEY });
    },
    onError: (err) => toast.error(errorText(err)),
  });
}
