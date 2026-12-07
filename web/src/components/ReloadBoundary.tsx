import { Component, type ReactNode } from "react";
import { Button } from "@/components/ui/button";

/**
 * Wraps lazily loaded code. After a deploy the old page's chunks are gone, so a lazy import
 * fails; instead of a blank app this offers a reload, which fetches the new version.
 */
export class ReloadBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <div role="alert" className="flex flex-wrap items-center gap-3">
        <p>Mintage was updated.</p>
        <Button variant="outline" size="sm" onClick={() => window.location.reload()}>Reload</Button>
      </div>
    );
  }
}
