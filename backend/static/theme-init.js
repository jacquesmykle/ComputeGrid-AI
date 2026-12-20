(function () {
  try {
    var saved = localStorage.getItem("cg-tone");
    if (saved === "dark" || saved === "light") {
      document.documentElement.dataset.tone = saved;
    }
  } catch (e) {
    // ignore storage errors
  }
})();
