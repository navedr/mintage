import { Link } from "react-router";
import { AlertList, useAlerts, useDismissAlert } from "@/components/AlertList";
import { LoadState } from "@/components/Layout";
import { Empty, Panel, linkCls } from "./shared";

const SHOWN = 5;

export function WorthALookPanel() {
  const q = useAlerts();
  const dismiss = useDismissAlert();

  const title = "Worth a look";
  if (!q.data) {
    return (
      <Panel id="worth-a-look" title={title}>
        <LoadState error={q.error} what="unusual activity" />
      </Panel>
    );
  }
  const items = q.data.items;
  if (items.length === 0) {
    return (
      <Panel id="worth-a-look" title={title}>
        <Empty>Nothing unusual in the last 30 days.</Empty>
      </Panel>
    );
  }
  const seeAll = <Link to="/transactions?alerts=1" className={`text-sm ${linkCls}`}>See all</Link>;
  return (
    <Panel id="worth-a-look" title={title} caption={seeAll}>
      <AlertList items={items.slice(0, SHOWN)} onDismiss={(key) => dismiss.mutate(key)} />
    </Panel>
  );
}
