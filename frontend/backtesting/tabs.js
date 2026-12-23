(function () {
  "use strict";

  var prefersReducedMotion =
    window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  function moveIndicator(tab, indicator, immediate) {
    if (!tab || !indicator) return;
    var left = tab.offsetLeft;
    var width = tab.offsetWidth;
    if (immediate || prefersReducedMotion) {
      indicator.style.transition = "none";
    } else {
      indicator.style.transition = "";
    }
    indicator.style.width = width + "px";
    indicator.style.transform = "translateX(" + left + "px)";
    if (immediate && !prefersReducedMotion) {
      // Force layout before re-enabling transition on next interaction
      void indicator.offsetWidth;
      indicator.style.transition = "";
    }
  }

  function animateEquityCurve(chartHost) {
    if (prefersReducedMotion || !chartHost) return;
    var lines = chartHost.querySelectorAll(".equity-line, .drawdown-line");
    lines.forEach(function (poly) {
      if (typeof poly.getTotalLength !== "function") return;
      var len;
      try {
        len = poly.getTotalLength();
      } catch (_err) {
        return;
      }
      if (!len || !isFinite(len)) return;
      poly.style.strokeDasharray = String(len);
      poly.style.strokeDashoffset = String(len);
      poly.style.transition = "none";
      void poly.getBoundingClientRect();
      poly.style.transition = "stroke-dashoffset 780ms cubic-bezier(0.22, 1, 0.36, 1)";
      poly.style.strokeDashoffset = "0";
    });
  }

  function initTabsAndMotion() {
    var tabs = Array.prototype.slice.call(
      document.querySelectorAll('[role="tab"][aria-controls]')
    );
    var indicator = document.getElementById("tab-indicator");
    var activeTab = null;

    function activate(targetTab, focusTab, immediate) {
      activeTab = targetTab;
      tabs.forEach(function (tab) {
        var isSelected = tab === targetTab;
        var panelId = tab.getAttribute("aria-controls");
        var panel = panelId ? document.getElementById(panelId) : null;

        tab.setAttribute("aria-selected", String(isSelected));
        tab.setAttribute("tabindex", isSelected ? "0" : "-1");

        if (panel) {
          if (isSelected) {
            panel.hidden = false;
            panel.classList.remove("is-entering");
            if (!immediate && !prefersReducedMotion) {
              void panel.offsetWidth;
              panel.classList.add("is-entering");
            }
          } else {
            panel.hidden = true;
            panel.classList.remove("is-entering");
          }
        }
      });

      moveIndicator(targetTab, indicator, immediate);
      if (focusTab) {
        targetTab.focus();
      }
    }

    if (tabs.length) {
      tabs.forEach(function (tab, index) {
        tab.addEventListener("click", function () {
          if (tab !== activeTab) activate(tab, false, false);
        });

        tab.addEventListener("keydown", function (event) {
          var nextIndex = null;
          if (event.key === "ArrowRight") nextIndex = (index + 1) % tabs.length;
          else if (event.key === "ArrowLeft") nextIndex = (index - 1 + tabs.length) % tabs.length;
          else if (event.key === "Home") nextIndex = 0;
          else if (event.key === "End") nextIndex = tabs.length - 1;

          if (nextIndex !== null) {
            event.preventDefault();
            activate(tabs[nextIndex], true, false);
          }
        });
      });

      var initial =
        tabs.find(function (tab) {
          return tab.getAttribute("aria-selected") === "true";
        }) || tabs[0];
      activate(initial, false, true);

      window.addEventListener("resize", function () {
        moveIndicator(activeTab, indicator, true);
      });
    }

    // Re-position sliding indicator once local web fonts finish loading
    if (document.fonts && typeof document.fonts.ready === "object") {
      document.fonts.ready.then(function () {
        if (activeTab) moveIndicator(activeTab, indicator, true);
      });
    }

    // Focal motion: animate equity & drawdown curves on initial render and reloads
    var chartHost = document.getElementById("equity-chart");
    if (chartHost) {
      animateEquityCurve(chartHost);
      if (typeof MutationObserver === "function") {
        var observer = new MutationObserver(function () {
          animateEquityCurve(chartHost);
        });
        observer.observe(chartHost, { childList: true });
      }
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initTabsAndMotion);
  } else {
    initTabsAndMotion();
  }
})();
