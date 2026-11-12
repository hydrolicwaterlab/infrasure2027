(() => {
  const link = document.querySelector("[data-export-csv]");
  if (!link) return;

  const activeTab = () => {
    const tab = document.querySelector("[data-tabs] .subnav-link.is-active");
    return tab ? tab.dataset.tab : "";
  };

  const buildUrl = () => {
    // Mirror exactly what the table is showing: the applied filters in the URL
    // plus the tab that is currently visible.
    const params = new URLSearchParams(window.location.search);
    const tab = activeTab();
    if (tab) params.set("tab", tab);
    const base = link.dataset.exportUrl || link.getAttribute("href").split("?")[0];
    const qs = params.toString();
    return qs ? `${base}?${qs}` : base;
  };

  link.addEventListener("click", (event) => {
    event.preventDefault();
    window.location.href = buildUrl();
  });
})();
