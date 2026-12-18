import { Link } from "react-router";
import { TransactionList } from "@/components/TransactionList";
import { lastDays } from "@/lib/period";
import { Empty, Panel, linkCls } from "./shared";

const DAYS = 7;
const SHOWN = 10;

/** The newest transactions of the last week, whatever period the rest of the page shows. */
export function RecentPanel() {
  const range = lastDays(DAYS); // cheap; recomputed so the week follows midnight
  // Transactions' default period (3 months) starts on or before this week, newest first.
  const seeAll = <Link to="/transactions" className={`text-sm ${linkCls}`}>See all</Link>;
  return (
    <Panel id="recent" title="Last 7 days" caption={seeAll}>
      <TransactionList filter={range} showAccount limit={SHOWN}
                       empty={<Empty>No transactions in the last 7 days.</Empty>} />
    </Panel>
  );
}
