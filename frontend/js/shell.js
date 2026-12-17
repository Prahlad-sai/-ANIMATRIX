/*
  ANIMATRIX — application shell behavior
  Phase 1, step 2. Drawer, focus, and the search placeholder.
  No network calls.
*/
(function () {
  var sidebar = document.querySelector("[data-sidebar]");
  var toggle = document.querySelector("[data-drawer-toggle]");
  var backdrop = document.querySelector("[data-drawer-backdrop]");
  var appColumn = document.querySelector("[data-app-column]");
  var searchForm = document.querySelector("[data-search]");
  var message = document.querySelector("[data-shell-message]");
  var mobileQuery = window.matchMedia("(max-width: 719px)");
  var lastFocus = null;

  if (!sidebar || !toggle || !backdrop || !appColumn) {
    return;
  }

  function isMobile() {
    return mobileQuery.matches;
  }

  function isOpen() {
    return document.body.classList.contains("drawer-open");
  }

  function getFocusable(root) {
    return Array.prototype.filter.call(
      root.querySelectorAll(
        "a[href], button:not([disabled]), input:not([disabled]), textarea:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex='-1'])"
      ),
      function (element) {
        return element.getAttribute("aria-hidden") !== "true";
      }
    );
  }

  function setToggleLabel(text) {
    var label = toggle.querySelector(".menu-toggle-label");
    if (label) {
      label.textContent = text;
    }
  }

  function showMessage(text) {
    if (message) {
      message.textContent = text;
    }
  }

  function syncInert() {
    var open = isOpen();
    if (isMobile() && !open) {
      sidebar.setAttribute("inert", "");
      sidebar.setAttribute("aria-hidden", "true");
    } else {
      sidebar.removeAttribute("inert");
      sidebar.removeAttribute("aria-hidden");
    }

    if (open) {
      appColumn.setAttribute("inert", "");
    } else {
      appColumn.removeAttribute("inert");
    }
  }

  function openDrawer() {
    if (!isMobile() || isOpen()) {
      return;
    }

    lastFocus = document.activeElement;
    document.body.classList.add("drawer-open");
    backdrop.hidden = false;
    toggle.setAttribute("aria-expanded", "true");
    setToggleLabel("Close menu");
    syncInert();

    var focusable = getFocusable(sidebar);
    if (focusable.length) {
      focusable[0].focus();
    }
  }

  function closeDrawer(restoreFocus) {
    var wasOpen = isOpen();
    document.body.classList.remove("drawer-open");
    backdrop.hidden = true;
    toggle.setAttribute("aria-expanded", "false");
    setToggleLabel("Open menu");
    syncInert();

    if (wasOpen && restoreFocus !== false && lastFocus && typeof lastFocus.focus === "function") {
      lastFocus.focus();
    }
  }

  toggle.addEventListener("click", function () {
    if (isOpen()) {
      closeDrawer();
    } else {
      openDrawer();
    }
  });

  backdrop.addEventListener("click", function () {
    closeDrawer();
  });

  sidebar.addEventListener("click", function (event) {
    if (event.target.closest("a, button")) {
      closeDrawer();
    }
  });

  document.addEventListener("click", function (event) {
    var later = event.target.closest("[data-later]");
    if (!later) {
      return;
    }
    showMessage("This section arrives in a later phase.");
  });

  document.addEventListener("keydown", function (event) {
    if (!isOpen()) {
      return;
    }

    if (event.key === "Escape") {
      event.preventDefault();
      closeDrawer();
      return;
    }

    if (event.key !== "Tab") {
      return;
    }

    var items = getFocusable(sidebar);
    if (!items.length) {
      event.preventDefault();
      return;
    }

    var first = items[0];
    var last = items[items.length - 1];
    var active = document.activeElement;

    if (event.shiftKey && (active === first || !sidebar.contains(active))) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && (active === last || !sidebar.contains(active))) {
      event.preventDefault();
      first.focus();
    }
  });

  function onBreakpointChange() {
    if (!isMobile()) {
      closeDrawer(false);
    }
    syncInert();
  }

  if (typeof mobileQuery.addEventListener === "function") {
    mobileQuery.addEventListener("change", onBreakpointChange);
  } else if (typeof mobileQuery.addListener === "function") {
    mobileQuery.addListener(onBreakpointChange);
  }

  if (searchForm) {
    searchForm.addEventListener("submit", function (event) {
      event.preventDefault();
      var input = searchForm.querySelector("input[name='q']");
      var query = input ? input.value.trim() : "";

      if (!query) {
        showMessage("Enter an anime title.");
        if (input) {
          input.focus();
        }
        return;
      }

      showMessage("Search arrives in a later phase.");
    });
  }

  syncInert();
})();
