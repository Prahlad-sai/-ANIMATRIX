/*
  ANIMATRIX — reusable UI helpers
  Phase 1, step 3. Poster cards, badges, skeletons, toasts, modals, tabs, and state panels.
  Exposes window.AnimatrixUI. No external dependencies or network calls.
*/
(function (global) {
  "use strict";

  var SVG_NS = "http://www.w3.org/2000/svg";
  var MODAL_FOCUSABLE =
    "a[href], button:not([disabled]), input:not([disabled]), textarea:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex='-1'])";

  var toastRegion = null;
  var toastCounter = 0;
  var activeToasts = [];
  var MAX_TOASTS = 4;

  var modalState = {
    backdrop: null,
    dialog: null,
    lastFocus: null,
    onClose: null,
    closeOnBackdrop: true,
    closeOnEscape: true,
    keyHandler: null,
    inertTarget: null
  };

  var idCounter = 0;

  function nextId(prefix) {
    idCounter += 1;
    return prefix + "-" + idCounter;
  }

  function createEl(tag, className, text) {
    var node = document.createElement(tag);
    if (className) {
      node.className = className;
    }
    if (text !== undefined && text !== null) {
      node.textContent = String(text);
    }
    return node;
  }

  function createSvg(viewBox, paths, className) {
    var svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("viewBox", viewBox);
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "1.75");
    svg.setAttribute("stroke-linecap", "round");
    svg.setAttribute("stroke-linejoin", "round");
    if (className) {
      svg.setAttribute("class", className);
    }
    for (var i = 0; i < paths.length; i += 1) {
      var spec = paths[i];
      var shape = document.createElementNS(SVG_NS, spec.tag || "path");
      var keys = Object.keys(spec);
      for (var j = 0; j < keys.length; j += 1) {
        var key = keys[j];
        if (key !== "tag") {
          shape.setAttribute(key, spec[key]);
        }
      }
      svg.appendChild(shape);
    }
    return svg;
  }

  function sanitizeUrl(url) {
    if (typeof url !== "string") {
      return "";
    }
    var trimmed = url.trim();
    if (!trimmed) {
      return "";
    }
    if (/^(https?:|\/|\.{1,2}\/)/i.test(trimmed)) {
      return trimmed;
    }
    if (/^data:image\/(png|jpeg|jpg|webp|gif);base64,/i.test(trimmed)) {
      return trimmed;
    }
    if (/^[a-z0-9][a-z0-9._\/-]*(\?[^#]*)?(#.*)?$/i.test(trimmed) && trimmed.split(/[?#]/)[0].indexOf(":") === -1) {
      return trimmed;
    }
    return "";
  }

  function getFocusable(root) {
    return Array.prototype.filter.call(root.querySelectorAll(MODAL_FOCUSABLE), function (el) {
      return el.getAttribute("aria-hidden") !== "true" && !el.hasAttribute("inert");
    });
  }

  /* ========================================================================
     Badges
     ======================================================================== */

  function resolveRatingVariant(score, explicitVariant) {
    if (explicitVariant) {
      return explicitVariant;
    }
    var num = Number(score);
    if (Number.isNaN(num)) {
      return "";
    }
    var normalized = num <= 10 ? num * 10 : num;
    if (normalized >= 80) {
      return "high";
    }
    if (normalized >= 60) {
      return "mid";
    }
    return "low";
  }

  function createRatingBadge(score, options) {
    var opts = options || {};
    var displayText = score === undefined || score === null || score === "" ? "N/A" : String(score);
    var variant = resolveRatingVariant(score, opts.variant);
    var className = "rating-badge" + (variant ? " rating-badge--" + variant : "");

    var badge = createEl("span", className);
    if (opts.label) {
      badge.setAttribute("aria-label", opts.label);
    }

    var star = createSvg(
      "0 0 24 24",
      [
        {
          d: "M12 3.5 14.7 9l6.1.9-4.4 4.3 1 6.1L12 17.4l-5.4 2.9 1-6.1L3.2 9.9 9.3 9z",
          fill: "currentColor",
          stroke: "none"
        }
      ],
      "rating-badge__icon"
    );
    badge.appendChild(star);
    badge.appendChild(createEl("span", null, displayText));
    return badge;
  }

  function createGenreBadge(label, options) {
    var opts = options || {};
    var tag = "span";
    if (opts.href) {
      tag = "a";
    } else if (typeof opts.onClick === "function" || opts.interactive) {
      tag = "button";
    }

    var className = "genre-badge";
    if (opts.variant) {
      className += " genre-badge--" + opts.variant;
    }
    if (opts.active) {
      className += " is-active";
    }

    var badge = createEl(tag, className, label);
    if (tag === "a") {
      var safeHref = sanitizeUrl(opts.href) || "#";
      badge.setAttribute("href", safeHref);
    } else if (tag === "button") {
      badge.type = "button";
      if (typeof opts.active === "boolean") {
        badge.setAttribute("aria-pressed", String(opts.active));
      }
      if (typeof opts.onClick === "function") {
        badge.addEventListener("click", function (event) {
          opts.onClick(event, label, badge);
        });
      }
    }
    return badge;
  }

  /* ========================================================================
     Poster Cards & Grid
     ======================================================================== */

  function createPosterCard(anime, options) {
    var item = anime || {};
    var opts = options || {};
    var titleText = item.title || "Untitled Anime";
    var maxGenres = typeof opts.maxGenres === "number" ? opts.maxGenres : 2;

    var card = createEl("article", "poster-card");
    if (item.id !== undefined && item.id !== null) {
      card.dataset.animeId = String(item.id);
    }

    var media = createEl("div", "poster-card__media");
    var safeImage = sanitizeUrl(item.posterUrl || item.image || "");

    if (safeImage) {
      var img = document.createElement("img");
      img.className = "poster-card__img";
      img.src = safeImage;
      img.alt = item.posterAlt || titleText + " poster";
      img.loading = "lazy";
      img.decoding = "async";
      img.addEventListener("error", function () {
        img.replaceWith(createEl("div", "poster-card__placeholder", titleText));
      });
      media.appendChild(img);
    } else {
      media.appendChild(createEl("div", "poster-card__placeholder", titleText));
    }

    media.appendChild(createEl("div", "poster-card__scrim"));

    if ((item.score !== undefined && item.score !== null) || item.badge) {
      var badges = createEl("div", "poster-card__badges");
      if (item.score !== undefined && item.score !== null) {
        badges.appendChild(
          createRatingBadge(item.score, {
            variant: item.ratingVariant,
            label: "Score " + item.score
          })
        );
      } else {
        badges.appendChild(createEl("span"));
      }
      if (item.badge) {
        badges.appendChild(createEl("span", "poster-card__tag", item.badge));
      }
      media.appendChild(badges);
    }

    if (opts.actionLabel && typeof opts.onAction === "function") {
      var actionBtn = createEl("button", "poster-card__action", opts.actionLabel);
      actionBtn.type = "button";
      actionBtn.addEventListener("click", function (event) {
        event.stopPropagation();
        opts.onAction(item, actionBtn);
      });
      media.appendChild(actionBtn);
    }

    card.appendChild(media);

    var body = createEl("div", "poster-card__body");
    var heading = createEl("h3", "poster-card__title");
    var safeHref = sanitizeUrl(item.href || "");

    if (safeHref) {
      var link = createEl("a", "poster-card__link", titleText);
      link.href = safeHref;
      heading.appendChild(link);
    } else if (typeof opts.onSelect === "function") {
      var selectBtn = createEl("button", "poster-card__link", titleText);
      selectBtn.type = "button";
      selectBtn.addEventListener("click", function () {
        opts.onSelect(item, card);
      });
      heading.appendChild(selectBtn);
    } else {
      heading.textContent = titleText;
    }

    body.appendChild(heading);

    if (item.meta) {
      body.appendChild(createEl("p", "poster-card__meta", item.meta));
    }

    if (Array.isArray(item.genres) && item.genres.length && maxGenres > 0) {
      var genreRow = createEl("div", "genre-list");
      var limit = Math.min(item.genres.length, maxGenres);
      for (var i = 0; i < limit; i += 1) {
        genreRow.appendChild(createGenreBadge(item.genres[i]));
      }
      body.appendChild(genreRow);
    }

    card.appendChild(body);
    return card;
  }

  function renderPosterGrid(container, items, options) {
    if (!container) {
      return null;
    }
    var opts = options || {};
    container.removeAttribute("aria-busy");
    container.textContent = "";

    if (!Array.isArray(items) || !items.length) {
      var empty = createEmptyState(
        opts.emptyState || {
          title: "No anime found",
          message: "Try adjusting your search or filters."
        }
      );
      container.appendChild(empty);
      return empty;
    }

    var grid = createEl("div", "poster-grid");
    var fragment = document.createDocumentFragment();
    for (var i = 0; i < items.length; i += 1) {
      fragment.appendChild(createPosterCard(items[i], opts));
    }
    grid.appendChild(fragment);
    container.appendChild(grid);
    return grid;
  }

  /* ========================================================================
     Skeleton Loaders
     ======================================================================== */

  function createSkeletonCard() {
    var card = createEl("div", "skeleton-card");
    card.setAttribute("aria-hidden", "true");

    card.appendChild(createEl("div", "skeleton skeleton-poster"));

    var body = createEl("div", "skeleton-body");
    body.appendChild(createEl("div", "skeleton skeleton-line skeleton-line--title"));
    body.appendChild(createEl("div", "skeleton skeleton-line skeleton-line--short"));

    var badges = createEl("div", "skeleton-badges");
    badges.appendChild(createEl("div", "skeleton skeleton-pill"));
    badges.appendChild(createEl("div", "skeleton skeleton-pill"));
    body.appendChild(badges);

    card.appendChild(body);
    return card;
  }

  function renderSkeletonGrid(container, count, label) {
    if (!container) {
      return function () {};
    }
    var total = typeof count === "number" && count > 0 ? count : 8;
    container.textContent = "";
    container.setAttribute("aria-busy", "true");

    var srLabel = createEl("p", "visually-hidden", label || "Loading anime...");
    srLabel.setAttribute("role", "status");
    container.appendChild(srLabel);

    var grid = createEl("div", "poster-grid");
    var fragment = document.createDocumentFragment();
    for (var i = 0; i < total; i += 1) {
      fragment.appendChild(createSkeletonCard());
    }
    grid.appendChild(fragment);
    container.appendChild(grid);

    return function clearSkeletons() {
      container.removeAttribute("aria-busy");
      if (grid.parentNode === container) {
        container.removeChild(grid);
      }
      if (srLabel.parentNode === container) {
        container.removeChild(srLabel);
      }
    };
  }

  /* ========================================================================
     Toast Notifications
     ======================================================================== */

  function ensureToastRegion() {
    if (toastRegion && document.body.contains(toastRegion)) {
      return toastRegion;
    }
    toastRegion = createEl("div", "toast-region");
    toastRegion.setAttribute("aria-live", "polite");
    toastRegion.setAttribute("aria-relevant", "additions");
    document.body.appendChild(toastRegion);
    return toastRegion;
  }

  function toastIconFor(variant) {
    if (variant === "success") {
      return createSvg(
        "0 0 24 24",
        [
          { tag: "circle", cx: "12", cy: "12", r: "9" },
          { d: "m8.5 12.5 2.4 2.4 4.8-5" }
        ],
        "toast__icon"
      );
    }
    if (variant === "warning") {
      return createSvg(
        "0 0 24 24",
        [
          { d: "M12 4 3.5 19h17z" },
          { d: "M12 9.5v4.5" },
          { tag: "circle", cx: "12", cy: "16.5", r: "0.75", fill: "currentColor", stroke: "none" }
        ],
        "toast__icon"
      );
    }
    if (variant === "error") {
      return createSvg(
        "0 0 24 24",
        [
          { tag: "circle", cx: "12", cy: "12", r: "9" },
          { d: "m9.5 9.5 5 5" },
          { d: "m14.5 9.5-5 5" }
        ],
        "toast__icon"
      );
    }
    return createSvg(
      "0 0 24 24",
      [
        { tag: "circle", cx: "12", cy: "12", r: "9" },
        { d: "M12 11v5" },
        { tag: "circle", cx: "12", cy: "8", r: "0.75", fill: "currentColor", stroke: "none" }
      ],
      "toast__icon"
    );
  }

  function dismissToast(id) {
    for (var i = 0; i < activeToasts.length; i += 1) {
      if (activeToasts[i].id === id) {
        var entry = activeToasts[i];
        activeToasts.splice(i, 1);
        if (entry.timer) {
          clearTimeout(entry.timer);
        }
        entry.el.classList.remove("is-visible");
        entry.el.classList.add("is-leaving");
        setTimeout(function () {
          if (entry.el.parentNode) {
            entry.el.parentNode.removeChild(entry.el);
          }
        }, 220);
        return true;
      }
    }
    return false;
  }

  function showToast(options) {
    var opts = typeof options === "string" ? { message: options } : options || {};
    var variant = opts.variant || "info";
    var duration = typeof opts.duration === "number" ? opts.duration : 4500;
    var dismissible = opts.dismissible !== false;

    var region = ensureToastRegion();
    while (activeToasts.length >= MAX_TOASTS) {
      dismissToast(activeToasts[0].id);
    }

    toastCounter += 1;
    var id = "toast-" + toastCounter;

    var el = createEl("div", "toast toast--" + variant);
    el.setAttribute("role", variant === "error" ? "alert" : "status");
    el.dataset.toastId = id;

    el.appendChild(toastIconFor(variant));

    var content = createEl("div", "toast__content");
    if (opts.title) {
      content.appendChild(createEl("p", "toast__title", opts.title));
    }
    if (opts.message) {
      content.appendChild(createEl("p", "toast__message", opts.message));
    }
    el.appendChild(content);

    if (dismissible) {
      var closeBtn = createEl("button", "icon-btn toast__close");
      closeBtn.type = "button";
      closeBtn.setAttribute("aria-label", "Dismiss notification");
      closeBtn.appendChild(
        createSvg("0 0 24 24", [{ d: "m6 6 12 12" }, { d: "m18 6-12 12" }])
      );
      closeBtn.addEventListener("click", function () {
        dismissToast(id);
      });
      el.appendChild(closeBtn);
    }

    var record = { id: id, el: el, timer: null, remaining: duration, startedAt: 0 };

    function startTimer() {
      if (duration <= 0) {
        return;
      }
      record.startedAt = Date.now();
      record.timer = setTimeout(function () {
        dismissToast(id);
      }, record.remaining);
    }

    function pauseTimer() {
      if (record.timer) {
        clearTimeout(record.timer);
        record.timer = null;
        record.remaining = Math.max(0, record.remaining - (Date.now() - record.startedAt));
      }
    }

    if (duration > 0) {
      el.addEventListener("mouseenter", pauseTimer);
      el.addEventListener("mouseleave", startTimer);
      el.addEventListener("focusin", pauseTimer);
      el.addEventListener("focusout", startTimer);
      startTimer();
    }

    activeToasts.push(record);
    region.appendChild(el);

    if (typeof requestAnimationFrame === "function") {
      requestAnimationFrame(function () {
        el.classList.add("is-visible");
      });
    } else {
      el.classList.add("is-visible");
    }

    return id;
  }

  function clearToasts() {
    while (activeToasts.length) {
      dismissToast(activeToasts[0].id);
    }
  }

  var toast = {
    show: showToast,
    info: function (message, title) {
      return showToast({ variant: "info", message: message, title: title });
    },
    success: function (message, title) {
      return showToast({ variant: "success", message: message, title: title });
    },
    warning: function (message, title) {
      return showToast({ variant: "warning", message: message, title: title });
    },
    error: function (message, title) {
      return showToast({ variant: "error", message: message, title: title });
    },
    dismiss: dismissToast,
    clear: clearToasts
  };

  /* ========================================================================
     Modal / Dialog
     ======================================================================== */

  function cleanupModalNodes() {
    if (modalState.keyHandler) {
      document.removeEventListener("keydown", modalState.keyHandler);
      modalState.keyHandler = null;
    }
    if (modalState.inertTarget) {
      modalState.inertTarget.removeAttribute("inert");
      modalState.inertTarget = null;
    }
    document.body.classList.remove("modal-open");
    if (modalState.backdrop && modalState.backdrop.parentNode) {
      modalState.backdrop.parentNode.removeChild(modalState.backdrop);
    }
    modalState.backdrop = null;
    modalState.dialog = null;
  }

  function closeModal(restoreFocus) {
    if (!modalState.backdrop) {
      return;
    }
    var onClose = modalState.onClose;
    var lastFocus = modalState.lastFocus;
    modalState.onClose = null;
    modalState.lastFocus = null;

    cleanupModalNodes();

    if (restoreFocus !== false && lastFocus && typeof lastFocus.focus === "function") {
      lastFocus.focus();
    }
    if (typeof onClose === "function") {
      onClose();
    }
  }

  function openModal(options) {
    var opts = options || {};
    if (modalState.backdrop) {
      closeModal(false);
    }

    modalState.lastFocus = document.activeElement;
    modalState.onClose = typeof opts.onClose === "function" ? opts.onClose : null;
    modalState.closeOnBackdrop = opts.closeOnBackdrop !== false;
    modalState.closeOnEscape = opts.closeOnEscape !== false;

    var backdrop = createEl("div", "modal-backdrop");
    var sizeClass = opts.size === "sm" || opts.size === "lg" ? " modal--" + opts.size : "";
    var dialog = createEl("div", "modal" + sizeClass);
    var titleId = nextId("modal-title");

    dialog.setAttribute("role", "dialog");
    dialog.setAttribute("aria-modal", "true");
    dialog.setAttribute("aria-labelledby", titleId);
    dialog.setAttribute("tabindex", "-1");

    var header = createEl("div", "modal__header");
    var title = createEl("h2", "modal__title", opts.title || "Dialog");
    title.id = titleId;
    header.appendChild(title);

    var closeBtn = createEl("button", "icon-btn modal__close");
    closeBtn.type = "button";
    closeBtn.setAttribute("aria-label", opts.closeLabel || "Close dialog");
    closeBtn.appendChild(
      createSvg("0 0 24 24", [{ d: "m6 6 12 12" }, { d: "m18 6-12 12" }])
    );
    closeBtn.addEventListener("click", function () {
      closeModal(true);
    });
    header.appendChild(closeBtn);
    dialog.appendChild(header);

    var body = createEl("div", "modal__body");
    if (opts.content instanceof Node) {
      body.appendChild(opts.content);
    } else if (opts.content !== undefined && opts.content !== null) {
      body.appendChild(createEl("p", null, opts.content));
    }
    dialog.appendChild(body);

    if (Array.isArray(opts.actions) && opts.actions.length) {
      var footer = createEl("div", "modal__footer");
      for (var i = 0; i < opts.actions.length; i += 1) {
        (function (action) {
          var variant = action.variant || "secondary";
          var btn = createEl("button", "btn btn--" + variant, action.label || "OK");
          btn.type = "button";
          if (typeof action.roleName === "string" && action.roleName.trim()) {
            btn.setAttribute("data-modal-role", action.roleName.trim());
          }
          btn.addEventListener("click", function () {
            if (typeof action.onClick === "function") {
              action.onClick({ close: closeModal, dialog: dialog });
            } else {
              closeModal(true);
            }
          });
          footer.appendChild(btn);
        })(opts.actions[i]);
      }
      dialog.appendChild(footer);
    }

    backdrop.addEventListener("click", function (event) {
      if (modalState.closeOnBackdrop && event.target === backdrop) {
        closeModal(true);
      }
    });

    modalState.keyHandler = function (event) {
      if (!modalState.dialog) {
        return;
      }
      if (event.key === "Escape" && modalState.closeOnEscape) {
        event.preventDefault();
        closeModal(true);
        return;
      }
      if (event.key !== "Tab") {
        return;
      }

      var items = getFocusable(modalState.dialog);
      if (!items.length) {
        event.preventDefault();
        modalState.dialog.focus();
        return;
      }
      var first = items[0];
      var last = items[items.length - 1];
      var active = document.activeElement;

      if (event.shiftKey && (active === first || !modalState.dialog.contains(active))) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && (active === last || !modalState.dialog.contains(active))) {
        event.preventDefault();
        first.focus();
      }
    };

    backdrop.appendChild(dialog);
    document.body.appendChild(backdrop);

    var appShell = document.querySelector(".app-shell");
    if (appShell && !appShell.contains(backdrop)) {
      appShell.setAttribute("inert", "");
      modalState.inertTarget = appShell;
    }

    document.body.classList.add("modal-open");
    document.addEventListener("keydown", modalState.keyHandler);

    modalState.backdrop = backdrop;
    modalState.dialog = dialog;

    if (typeof requestAnimationFrame === "function") {
      requestAnimationFrame(function () {
        backdrop.classList.add("is-open");
      });
    } else {
      backdrop.classList.add("is-open");
    }

    var focusables = getFocusable(dialog);
    if (focusables.length) {
      focusables[0].focus();
    } else {
      dialog.focus();
    }

    if (typeof opts.onOpen === "function") {
      opts.onOpen(dialog);
    }

    return {
      close: function () {
        closeModal(true);
      },
      dialog: dialog,
      body: body
    };
  }

  var modal = {
    open: openModal,
    close: closeModal,
    isOpen: function () {
      return Boolean(modalState.backdrop);
    }
  };

  /* ========================================================================
     Tabs
     ======================================================================== */

  function initTabs(root, options) {
    if (!root) {
      return null;
    }
    var opts = options || {};
    var tabList = root.querySelector("[role='tablist'], [data-tab-list]");
    var tabs = Array.prototype.slice.call(root.querySelectorAll("[role='tab'], [data-tab]"));
    var panels = Array.prototype.slice.call(root.querySelectorAll("[role='tabpanel'], [data-tab-panel]"));

    if (!tabs.length) {
      return null;
    }

    if (tabList && !tabList.getAttribute("role")) {
      tabList.setAttribute("role", "tablist");
    }

    function getKey(tab, index) {
      return tab.dataset.tab || tab.getAttribute("aria-controls") || String(index);
    }

    function activate(targetKey, shouldFocus) {
      var matchedIndex = -1;
      for (var i = 0; i < tabs.length; i += 1) {
        var key = getKey(tabs[i], i);
        var isTarget = key === targetKey;
        if (isTarget) {
          matchedIndex = i;
        }
        tabs[i].setAttribute("role", "tab");
        tabs[i].setAttribute("aria-selected", isTarget ? "true" : "false");
        tabs[i].setAttribute("tabindex", isTarget ? "0" : "-1");
        tabs[i].classList.toggle("is-active", isTarget);
      }

      for (var j = 0; j < panels.length; j += 1) {
        var panel = panels[j];
        var panelKey = panel.dataset.tabPanel || panel.id || String(j);
        var showPanel = panelKey === targetKey;
        panel.setAttribute("role", "tabpanel");
        if (showPanel) {
          panel.removeAttribute("hidden");
        } else {
          panel.setAttribute("hidden", "");
        }
      }

      if (shouldFocus && matchedIndex >= 0) {
        tabs[matchedIndex].focus();
      }
      if (typeof opts.onChange === "function" && matchedIndex >= 0) {
        opts.onChange(targetKey, tabs[matchedIndex]);
      }
    }

    for (var i = 0; i < tabs.length; i += 1) {
      (function (tab, index) {
        tab.addEventListener("click", function () {
          activate(getKey(tab, index), false);
        });

        tab.addEventListener("keydown", function (event) {
          var nextIndex = index;
          if (event.key === "ArrowRight") {
            nextIndex = (index + 1) % tabs.length;
          } else if (event.key === "ArrowLeft") {
            nextIndex = (index - 1 + tabs.length) % tabs.length;
          } else if (event.key === "Home") {
            nextIndex = 0;
          } else if (event.key === "End") {
            nextIndex = tabs.length - 1;
          } else {
            return;
          }

          event.preventDefault();
          activate(getKey(tabs[nextIndex], nextIndex), true);
        });
      })(tabs[i], i);
    }

    var initial = opts.activeId;
    if (!initial) {
      for (var k = 0; k < tabs.length; k += 1) {
        if (tabs[k].classList.contains("is-active") || tabs[k].getAttribute("aria-selected") === "true") {
          initial = getKey(tabs[k], k);
          break;
        }
      }
    }
    activate(initial || getKey(tabs[0], 0), false);

    return {
      activate: function (key) {
        activate(key, false);
      }
    };
  }

  function createTabs(options) {
    var opts = options || {};
    var items = Array.isArray(opts.tabs) ? opts.tabs : [];
    var wrapper = createEl("div", "tabs");
    var tabList = createEl("div", "tab-list");
    tabList.setAttribute("role", "tablist");
    if (opts.label) {
      tabList.setAttribute("aria-label", opts.label);
    }

    wrapper.appendChild(tabList);

    for (var i = 0; i < items.length; i += 1) {
      var item = items[i];
      var key = item.id || nextId("tab");
      var tabId = "tab-btn-" + key;
      var panelId = "tab-panel-" + key;

      var btn = createEl("button", "tab", item.label || key);
      btn.type = "button";
      btn.id = tabId;
      btn.dataset.tab = key;
      btn.setAttribute("aria-controls", panelId);
      tabList.appendChild(btn);

      var panel = createEl("div", "tab-panel");
      panel.id = panelId;
      panel.dataset.tabPanel = key;
      panel.setAttribute("aria-labelledby", tabId);
      if (item.content instanceof Node) {
        panel.appendChild(item.content);
      } else if (item.content !== undefined && item.content !== null) {
        panel.appendChild(createEl("p", null, item.content));
      }
      wrapper.appendChild(panel);
    }

    var controller = initTabs(wrapper, {
      activeId: opts.activeId,
      onChange: opts.onChange
    });

    return {
      element: wrapper,
      activate: controller ? controller.activate : function () {}
    };
  }

  /* ========================================================================
     Empty, Error & Loading State Panels
     ======================================================================== */

  function createStatePanel(kind, options) {
    var opts = options || {};
    var panel = createEl("section", "state-panel state-panel--" + kind);

    if (kind === "loading") {
      panel.setAttribute("role", "status");
      panel.setAttribute("aria-live", "polite");
      panel.appendChild(createEl("div", "spinner"));
    } else {
      if (kind === "error") {
        panel.setAttribute("role", "alert");
      }
      var iconWrap = createEl("div", "state-panel__icon");
      if (kind === "error") {
        iconWrap.appendChild(
          createSvg("0 0 24 24", [
            { d: "M12 4 3.5 19h17z" },
            { d: "M12 9.5v4.5" },
            { tag: "circle", cx: "12", cy: "16.5", r: "0.75", fill: "currentColor", stroke: "none" }
          ])
        );
      } else {
        iconWrap.appendChild(
          createSvg("0 0 24 24", [
            { tag: "circle", cx: "11", cy: "11", r: "7" },
            { d: "m20 20-3.5-3.5" }
          ])
        );
      }
      panel.appendChild(iconWrap);
    }

    if (opts.title) {
      panel.appendChild(createEl("h2", "state-panel__title", opts.title));
    }
    if (opts.message) {
      panel.appendChild(createEl("p", "state-panel__message", opts.message));
    }

    var actionLabel = opts.actionLabel || opts.retryLabel;
    var actionHandler = opts.onAction || opts.onRetry;
    if (actionLabel && typeof actionHandler === "function") {
      var actions = createEl("div", "state-panel__actions");
      var btnVariant = kind === "error" ? "sakura" : "primary";
      var btn = createEl("button", "btn btn--" + btnVariant, actionLabel);
      btn.type = "button";
      btn.addEventListener("click", actionHandler);
      actions.appendChild(btn);
      panel.appendChild(actions);
    }

    return panel;
  }

  function createEmptyState(options) {
    var opts = options || {};
    return createStatePanel("empty", {
      title: opts.title || "Nothing here yet",
      message: opts.message || "Items will appear here once available.",
      actionLabel: opts.actionLabel,
      onAction: opts.onAction
    });
  }

  function createErrorState(options) {
    var opts = options || {};
    return createStatePanel("error", {
      title: opts.title || "Something went wrong",
      message: opts.message || "We could not complete that request. Please try again.",
      retryLabel: opts.retryLabel || (typeof opts.onRetry === "function" ? "Try again" : ""),
      onRetry: opts.onRetry
    });
  }

  function createLoadingState(options) {
    var opts = options || {};
    return createStatePanel("loading", {
      title: opts.title || "Loading",
      message: opts.message || "Fetching anime data..."
    });
  }

  function renderState(container, stateEl, isLoading) {
    if (!container || !stateEl) {
      return null;
    }
    container.textContent = "";
    if (isLoading) {
      container.setAttribute("aria-busy", "true");
    } else {
      container.removeAttribute("aria-busy");
    }
    container.appendChild(stateEl);
    return stateEl;
  }

  global.AnimatrixUI = {
    createRatingBadge: createRatingBadge,
    createGenreBadge: createGenreBadge,
    createPosterCard: createPosterCard,
    renderPosterGrid: renderPosterGrid,
    createSkeletonCard: createSkeletonCard,
    renderSkeletonGrid: renderSkeletonGrid,
    toast: toast,
    modal: modal,
    initTabs: initTabs,
    createTabs: createTabs,
    createEmptyState: createEmptyState,
    createErrorState: createErrorState,
    createLoadingState: createLoadingState,
    renderState: renderState
  };
})(window);
