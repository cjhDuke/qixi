(() => {
  const sessionMeta = document.querySelector('meta[name="qixi-session"]');
  const sessionToken = sessionMeta ? sessionMeta.getAttribute("content") : "";

  let currentState = null;
  let isBusy = false;
  let pollTimer = null;

  const headers = {
    "Content-Type": "application/json",
    ...(sessionToken ? { "X-Qixi-Session": sessionToken } : {}),
  };

  async function fetchState() {
    try {
      const res = await fetch("/api/state", { headers });
      if (!res.ok) return;
      const data = await res.json();
      if (data && data.phase) {
        updateState(data);
      }
    } catch (err) {
      console.error("Failed to fetch state:", err);
    }
  }

  async function postAction(payload, skipBusyLock = false) {
    if (isBusy && !skipBusyLock) return;
    if (!skipBusyLock) isBusy = true;
    try {
      const res = await fetch("/api/action", {
        method: "POST",
        headers,
        body: JSON.stringify(payload),
      });
      if (!res.ok) {
        isBusy = false;
        return;
      }
      const data = await res.json();
      if (data && data.phase) {
        updateState(data);
      }
    } catch (err) {
      console.error("Action failed:", err);
    } finally {
      if (!skipBusyLock) isBusy = false;
    }
  }

  const actions = {
    selectCandidate: (index) => {
      if (currentState && currentState.candidates && currentState.candidates[index]) {
        currentState.selectedIndex = index;
        if (window.renderQixiFirstRun) {
          window.renderQixiFirstRun(currentState, actions);
        }
        postAction({ action: "select_candidate", index }, true);
      }
    },
    useSelected: () => {
      if (currentState) {
        const index = currentState.selectedIndex ?? 0;
        postAction({ action: "use_candidate", index });
      }
    },
    configureSsh: () => {
      if (currentState) {
        const index = currentState.selectedIndex ?? 0;
        postAction({ action: "configure_ssh", index });
      }
    },
    selectFile: () => postAction({ action: "select_file" }),
    rescan: () => postAction({ action: "rescan" }),
    switchDevice: () => {
      if (currentState) {
        const index = currentState.selectedIndex ?? 0;
        postAction({ action: "switch_device", index });
      }
    },
    planPrimary: () => postAction({ action: "plan_primary" }),
    detect: (forceCpu) => postAction({ action: "detect", forceCpu }),
    cancelInstall: () => postAction({ action: "cancel_install" }),
    exit: () => postAction({ action: "exit" }),
    messageAction: (id) => postAction({ action: id }),
  };

  function updateState(newState) {
    currentState = newState;
    if (currentState.candidates && currentState.candidates.length > 0) {
      if (currentState.selectedIndex >= currentState.candidates.length) {
        currentState.selectedIndex = 0;
      }
    }
    if (window.renderQixiFirstRun) {
      window.renderQixiFirstRun(currentState, actions);
    }
    adjustPolling(currentState.phase);
  }

  function adjustPolling(phase) {
    if (pollTimer) {
      clearTimeout(pollTimer);
      pollTimer = null;
    }
    const isRunning = phase === "detecting" || phase === "installing" || phase === "launching";
    if (!isRunning) return; // Candidates, plan, message static stages stop polling
    pollTimer = setTimeout(async () => {
      await fetchState();
    }, 150);
  }

  window.addEventListener("keydown", (e) => {
    if (!currentState || currentState.phase !== "candidates") return;
    if (e.target.matches("button, input, select, textarea")) return;
    const candidates = currentState.candidates || [];
    if (candidates.length === 0) return;
    let index = currentState.selectedIndex ?? 0;

    if (e.key === "ArrowDown") {
      e.preventDefault();
      index = (index + 1) % candidates.length;
      actions.selectCandidate(index);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      index = (index - 1 + candidates.length) % candidates.length;
      actions.selectCandidate(index);
    } else if (e.key === "Enter") {
      e.preventDefault();
      actions.useSelected();
    }
  });

  fetchState();
})();
