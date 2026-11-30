import { useSearchParams } from "react-router";
import { DEFAULT_PERIOD, isPeriodKey, periodRange, type PeriodKey } from "@/lib/period";

/** The page's `?period=` URL state (default period left out of the URL) and its date range. */
export function usePeriodParam() {
  const [params, setParams] = useSearchParams();
  const raw = params.get("period");
  const period: PeriodKey = isPeriodKey(raw) ? raw : DEFAULT_PERIOD;
  const { start, end } = periodRange(period); // cheap; recomputed so `end` follows midnight

  function setPeriod(k: PeriodKey) {
    setParams((prev) => {
      const sp = new URLSearchParams(prev);
      if (k === DEFAULT_PERIOD) sp.delete("period"); else sp.set("period", k);
      return sp;
    }, { replace: true });
  }

  return { period, start, end, setPeriod };
}
