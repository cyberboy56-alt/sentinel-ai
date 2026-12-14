(() => {
  import("./pages-local.js").catch((error) => {
    console.error("Unable to load browser-local SentinelAI analysis:", error);
    const status = document.getElementById("kpiMonitoringText");
    if (status) {
      status.textContent = "LOCAL AI UNAVAILABLE";
      status.className = "text-base font-bold font-mono text-red-400";
    }
    const feedback = document.getElementById("sourceFeedbackMsg");
    if (feedback) {
      feedback.textContent = `Could not load local AI: ${error.message}`;
      feedback.className = "text-[11px] font-mono text-red-400";
    }
  });
})();
