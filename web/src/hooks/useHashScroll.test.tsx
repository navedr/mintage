import { act, render } from "@testing-library/react";
import { useState } from "react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { SETTLE_MS, useHashScroll } from "./useHashScroll";

let scrolled: string[] = [];

function Page({ late = false }: { late?: boolean }) {
  useHashScroll();
  const [show, setShow] = useState(!late);
  (window as unknown as { reveal: () => void }).reveal = () => setShow(true);
  return <div>{show && <section id="worth-a-look">Worth a look</section>}</div>;
}

function at(url: string, late = false) {
  return render(<MemoryRouter initialEntries={[url]}><Page late={late} /></MemoryRouter>);
}

beforeEach(() => {
  scrolled = [];
  vi.useFakeTimers();
  Element.prototype.scrollIntoView = function (this: Element) { scrolled.push(this.id); };
});
afterEach(() => vi.useRealTimers());

describe("useHashScroll", () => {
  it("scrolls to the element named by the hash", () => {
    at("/dashboard#worth-a-look");
    expect(scrolled).toContain("worth-a-look");
  });

  it("does nothing without a hash", () => {
    at("/dashboard");
    expect(scrolled).toEqual([]);
  });

  it("waits for an element that appears after data loads", async () => {
    at("/dashboard#worth-a-look", true);
    expect(scrolled).toEqual([]);
    await act(async () => { (window as unknown as { reveal: () => void }).reveal(); });
    expect(scrolled).toContain("worth-a-look");
  });

  it("stops following once the user touches the screen", async () => {
    at("/dashboard#worth-a-look", true);
    act(() => { window.dispatchEvent(new Event("touchstart")); });
    await act(async () => { (window as unknown as { reveal: () => void }).reveal(); });
    expect(scrolled).toEqual([]);
  });

  it("stops following after the layout has settled", async () => {
    at("/dashboard#worth-a-look", true);
    act(() => { vi.advanceTimersByTime(SETTLE_MS + 1); });
    await act(async () => { (window as unknown as { reveal: () => void }).reveal(); });
    expect(scrolled).toEqual([]);
  });
});
