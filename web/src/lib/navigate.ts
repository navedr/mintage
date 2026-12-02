/** Full-page navigation (to Google's sign-in); a module of its own so tests can mock it. */
export function goTo(url: string) {
  window.location.assign(url);
}
