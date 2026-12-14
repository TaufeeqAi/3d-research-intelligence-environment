// Applies the saved theme before the first paint, so a dark page never flashes white.
// A separate file rather than an inline script, so the desktop shell's script-src 'self' allows it.
(function () {
  try {
    var saved = window.localStorage.getItem("ri.theme");
    var dark =
      saved === "dark" ||
      (saved !== "light" && window.matchMedia("(prefers-color-scheme: dark)").matches);
    if (dark) document.documentElement.classList.add("dark");
  } catch {
    // Storage unavailable: the app applies the system setting once it starts.
  }
})();
