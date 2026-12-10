// Applies the saved theme before first paint (no flash). "auto" follows the system setting.
(function () {
  var t = localStorage.getItem("qgen.theme");
  if (t === "dark" || t === "light") document.documentElement.dataset.theme = t;
})();
