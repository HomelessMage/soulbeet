(() => {
  const update = async () => {
    const nav = document.querySelector("aside > nav");
    if (!nav) return;
    try {
      const response = await fetch("/releases/status", {cache: "no-store"});
      if (!response.ok) return nav.querySelector("[data-releases]")?.remove();
      const {latest} = await response.json();
      const link = nav.querySelector("[data-releases]") || document.createElement("a");
      link.dataset.releases = "1";
      link.href = "/releases/";
      link.target = "_blank";
      link.rel = "noopener";
      link.className = "flex items-center px-3 h-9 text-beet-text-secondary hover:text-beet-text-primary";
      link.textContent = "♫　Релизы" + (latest > Number(localStorage.getItem("releases-seen")) ? " •" : "");
      link.onclick = () => localStorage.setItem("releases-seen", String(latest));
      if (!link.isConnected) nav.append(link);
    } catch { /* Optional monitor offline. */ }
  };
  let mounted;
  setInterval(() => {
    const nav = document.querySelector("aside > nav");
    if (nav !== mounted) { mounted = nav; update(); }
  }, 2000);
  setInterval(update, 300000);
})();
