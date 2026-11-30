// Applies the saved light/dark choice before first paint (no flash). Served from /admin/assets/
// with an immutable cache header, so change the "-v1" in the file name whenever this changes.
// Keep the key and logic in sync with src/lib/theme.ts.
try {
  var c = localStorage.getItem("mintage-theme");
  if (c === "dark" || (c !== "light" && matchMedia("(prefers-color-scheme: dark)").matches)) {
    document.documentElement.classList.add("dark");
  }
} catch (e) {}
