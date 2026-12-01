// GovBridge Dynamic UI Engine: Theme Switcher, Animated Counters, Copy Toolbars & Live Health Ping

(function () {
  // 1. Persisted Light / Dark Command Theme
  const root = document.documentElement;
  const savedTheme = localStorage.getItem("govbridge_theme") || "dark";
  root.setAttribute("data-theme", savedTheme);

  function updateThemeButton() {
    const btn = document.getElementById("themeToggleBtn");
    if (!btn) return;
    const isDark = root.getAttribute("data-theme") === "dark";
    btn.innerHTML = isDark ? "&#9728; Light" : "&#9790; Dark";
    btn.setAttribute("aria-label", isDark ? "Switch to Light Mode" : "Switch to Dark Mode");
  }

  window.toggleGovBridgeTheme = function () {
    const current = root.getAttribute("data-theme");
    const next = current === "dark" ? "light" : "dark";
    root.setAttribute("data-theme", next);
    localStorage.setItem("govbridge_theme", next);
    updateThemeButton();
  };

  // 2. Smooth KPI Count-Up Animation
  function animateCounters() {
    const counters = document.querySelectorAll("[data-count-to]");
    counters.forEach((el) => {
      const target = parseInt(el.getAttribute("data-count-to"), 10);
      if (isNaN(target)) return;
      const suffix = el.getAttribute("data-count-suffix") || "";
      const duration = 700;
      const start = performance.now();

      function tick(now) {
        const progress = Math.min((now - start) / duration, 1);
        const eased = 1 - Math.pow(1 - progress, 3);
        const value = Math.round(target * eased);
        el.textContent = value + suffix;
        if (progress < 1) {
          requestAnimationFrame(tick);
        }
      }
      requestAnimationFrame(tick);
    });
  }

  // 3. Auto-enhance every .code-block with Copy-to-Clipboard toolbar
  function enhanceCodeBlocks() {
    const blocks = document.querySelectorAll("pre.code-block");
    blocks.forEach((pre) => {
      if (pre.parentElement && pre.parentElement.classList.contains("code-shell")) return;

      const text = pre.textContent.trim();
      let lang = "PAYLOAD";
      if (text.startsWith("<soapenv:") || text.includes("soapenv:Envelope")) {
        lang = "SOAP / XML";
      } else if (text.startsWith("<")) {
        lang = "LEGACY XML";
      } else if (text.startsWith("{") || text.startsWith("[") || text.startsWith("HTTP ")) {
        lang = "CANONICAL JSON";
      }

      const shell = document.createElement("div");
      shell.className = "code-shell";

      const toolbar = document.createElement("div");
      toolbar.className = "code-toolbar";
      toolbar.innerHTML = `<span class="mono">${lang}</span>`;

      const copyBtn = document.createElement("button");
      copyBtn.type = "button";
      copyBtn.className = "copy-btn";
      copyBtn.textContent = "Copy";
      copyBtn.addEventListener("click", async () => {
        try {
          await navigator.clipboard.writeText(pre.textContent);
          copyBtn.textContent = "Copied!";
          setTimeout(() => (copyBtn.textContent = "Copy"), 1500);
        } catch {
          copyBtn.textContent = "Unavailable";
        }
      });

      toolbar.appendChild(copyBtn);
      pre.parentNode.insertBefore(shell, pre);
      shell.appendChild(toolbar);
      shell.appendChild(pre);
    });
  }

  // 4. Staggered reveal index assignment
  function applyStaggerIndices() {
    const revealEls = document.querySelectorAll(".reveal");
    revealEls.forEach((el, idx) => {
      if (!el.style.getPropertyValue("--stagger")) {
        el.style.setProperty("--stagger", String(Math.min(idx, 10)));
      }
    });
  }

  // 5. Auto-dismiss flash alerts gently with close button
  function enhanceFlashes() {
    document.querySelectorAll(".flash").forEach((flash) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.innerHTML = "&times;";
      btn.style.cssText = "background:none;border:none;color:inherit;font-size:1.1rem;cursor:pointer;padding:0 4px;";
      btn.addEventListener("click", () => flash.remove());
      flash.appendChild(btn);
    });
  }

  // 6. Live Federation Health Ping (AJAX) for Command Center
  window.pingFederationHealth = async function () {
    const btn = document.getElementById("pingHealthBtn");
    const statusBox = document.getElementById("livePingBanner");
    if (!btn) return;
    btn.disabled = true;
    btn.textContent = "Pinging Agencies...";
    try {
      const t0 = performance.now();
      const res = await fetch("/api/v1/health/");
      const data = await res.json();
      const rtt = Math.round(performance.now() - t0);

      data.agencies.forEach((ag) => {
        const node = document.querySelector(`[data-agency-node="${ag.code}"]`);
        if (node) {
          const latEl = node.querySelector("[data-latency-bar]");
          if (latEl) {
            const pct = ag.health_status === "OFFLINE" ? 100 : Math.min(Math.round((ag.avg_latency_ms / 250) * 100), 100);
            latEl.style.width = pct + "%";
          }
        }
      });

      if (statusBox) {
        const healthy = data.agencies.filter((a) => a.health_status === "HEALTHY").length;
        statusBox.textContent = `Live Telemetry Synced (${rtt}ms RTT) — ${healthy}/${data.agencies.length} agencies healthy • Corr: ${data.correlation_id}`;
        statusBox.style.display = "block";
      }
    } catch (err) {
      if (statusBox) {
        statusBox.textContent = "Telemetry ping failed: " + err;
        statusBox.style.display = "block";
      }
    } finally {
      btn.disabled = false;
      btn.textContent = "Live Health Ping";
    }
  };

  document.addEventListener("DOMContentLoaded", () => {
    updateThemeButton();
    applyStaggerIndices();
    animateCounters();
    enhanceCodeBlocks();
    enhanceFlashes();
  });
})();
