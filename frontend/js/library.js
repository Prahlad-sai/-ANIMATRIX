/*
  ANIMATRIX — Personal Anime Library page controller
  Phase 5, step 5.6c-2. Manages authenticated watchlist retrieval, full-library
  statistics, status filtering, sorting, pagination, URL state sync, edit modal
  integration via AnimatrixLibraryUI, delete confirmation, and bfcache lifecycle.
  Uses window.AnimatrixAPI, window.AnimatrixAuth, window.AnimatrixUI, and
  window.AnimatrixLibraryUI. Pure safe DOM APIs; zero innerHTML or Web Storage.
*/
(function (global) {
  "use strict";

  var DEFAULT_LIMIT = 24;
  var VALID_STATUSES = [
    "all",
    "watching",
    "completed",
    "plan_to_watch",
    "on_hold",
    "dropped"
  ];
  var VALID_SORTS = ["updated", "score", "progress", "title"];

  var initialized = false;
  var destroyed = false;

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

  function parsePositiveInt(raw) {
    if (raw === null || raw === undefined) {
      return null;
    }
    var trimmed = String(raw).trim();
    if (!/^\d+$/.test(trimmed)) {
      return null;
    }
    var num = Number(trimmed);
    return Number.isInteger(num) && num >= 1 ? num : null;
  }

  function isSafeHttpUrl(url) {
    return typeof url === "string" && /^https?:\/\//i.test(url.trim());
  }

  function formatUpdatedLabel(rawTimestamp) {
    if (typeof rawTimestamp !== "string" || !rawTimestamp.trim()) {
      return "";
    }
    var trimmed = rawTimestamp.trim();
    var isoString = trimmed;
    if (/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/.test(trimmed)) {
      isoString = trimmed.replace(" ", "T") + "Z";
    } else if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$/.test(trimmed)) {
      isoString = trimmed + "Z";
    }
    var date = new Date(isoString);
    if (Number.isNaN(date.getTime())) {
      return "";
    }
    try {
      return "Updated " + date.toLocaleDateString(undefined, {
        month: "short",
        day: "numeric",
        year: "numeric"
      });
    } catch (err) {
      return "";
    }
  }

  function initLibraryPage() {
    if (initialized || destroyed) {
      return;
    }

    var api = global.AnimatrixAPI;
    var auth = global.AnimatrixAuth;
    var ui = global.AnimatrixUI;
    var libraryUi = global.AnimatrixLibraryUI;

    if (!api || !auth || !ui || !libraryUi) {
      return;
    }

    initialized = true;

    var els = {
      stateLoading: document.getElementById("library-state-loading"),
      stateGuest: document.getElementById("library-state-guest"),
      stateUnavailable: document.getElementById("library-state-unavailable"),
      unavailableMessage: document.getElementById("library-unavailable-message"),
      stateError: document.getElementById("library-state-error"),
      errorMessage: document.getElementById("library-error-message"),
      retryBtn: document.getElementById("library-retry-btn"),
      dashboard: document.getElementById("library-dashboard"),
      statTotal: document.getElementById("library-stat-total"),
      statEpisodes: document.getElementById("library-stat-episodes"),
      statScore: document.getElementById("library-stat-score"),
      statWatching: document.getElementById("library-stat-watching"),
      statusFiltersRoot: document.getElementById("library-status-filters"),
      sortSelect: document.getElementById("library-sort-select"),
      countEl: document.getElementById("library-count"),
      stateEmpty: document.getElementById("library-state-empty"),
      stateEmptyFiltered: document.getElementById("library-state-empty-filtered"),
      resetFilterBtn: document.getElementById("library-reset-filter-btn"),
      grid: document.getElementById("library-grid"),
      pagination: document.getElementById("library-pagination"),
      currentPageEl: document.getElementById("library-current-page"),
      totalPagesEl: document.getElementById("library-total-pages"),
      prevBtn: document.getElementById("library-prev-btn"),
      nextBtn: document.getElementById("library-next-btn")
    };

    var filterButtons = els.statusFiltersRoot
      ? Array.prototype.slice.call(els.statusFiltersRoot.querySelectorAll("[data-library-status]"))
      : [];
    var statusCountEls = els.statusFiltersRoot
      ? Array.prototype.slice.call(els.statusFiltersRoot.querySelectorAll("[data-library-status-count]"))
      : [];

    var initialAuthStatus =
      typeof auth.isAuthenticated === "function" && auth.isAuthenticated()
        ? "authenticated"
        : "loading";
    var initialUser =
      initialAuthStatus === "authenticated" && typeof auth.getUser === "function"
        ? auth.getUser()
        : null;

    var state = {
      status: "all",
      sort: "updated",
      page: 1,
      authStatus: initialAuthStatus,
      authReason: "",
      viewerId: initialUser && initialUser.id ? initialUser.id : null,
      lastAuthenticatedViewerId: initialUser && initialUser.id ? initialUser.id : null,
      authSnapshotReceived: false,
      listStatus: "idle", // "idle" | "loading" | "loaded" | "error" | "aborted"
      listSeq: 0,
      listController: null,
      items: [],
      stats: null,
      pagination: null,
      isPageLeaving: false,
      isDeleting: false
    };

    var modalSession = {
      ref: null,
      libraryHandle: null,
      deleteSeq: 0,
      deleteController: null
    };

    var cleanupTasks = [];

    function registerListener(el, type, handler, capture) {
      if (!el || typeof el.addEventListener !== "function") {
        return;
      }
      el.addEventListener(type, handler, Boolean(capture));
      cleanupTasks.push(function () {
        el.removeEventListener(type, handler, Boolean(capture));
      });
    }

    function readUrlState() {
      var params = new URLSearchParams(global.location.search || "");
      var rawStatus = (params.get("status") || "all").trim();
      var status = VALID_STATUSES.indexOf(rawStatus) !== -1 ? rawStatus : "all";

      var rawSort = (params.get("sort") || "updated").trim();
      var sort = VALID_SORTS.indexOf(rawSort) !== -1 ? rawSort : "updated";

      var page = parsePositiveInt(params.get("page")) || 1;
      return {
        status: status,
        sort: sort,
        page: page
      };
    }

    function syncUrlState(replace) {
      if (!global.history) {
        return;
      }
      var params = new URLSearchParams();
      if (state.status !== "all") {
        params.set("status", state.status);
      }
      if (state.sort !== "updated") {
        params.set("sort", state.sort);
      }
      if (state.page > 1) {
        params.set("page", String(state.page));
      }
      var serialized = params.toString();
      var nextUrl = global.location.pathname + (serialized ? "?" + serialized : "") + (global.location.hash || "");
      var currentUrl = global.location.pathname + (global.location.search || "") + (global.location.hash || "");
      if (nextUrl === currentUrl) {
        return;
      }
      if (replace && typeof global.history.replaceState === "function") {
        global.history.replaceState(null, "", nextUrl);
      } else if (!replace && typeof global.history.pushState === "function") {
        global.history.pushState(null, "", nextUrl);
      }
    }

    function abortListRequest(markAbortedIfLoading) {
      if (markAbortedIfLoading && state.listStatus === "loading") {
        state.listStatus = "aborted";
      }
      state.listSeq += 1;
      if (state.listController) {
        state.listController.abort();
        state.listController = null;
      }
    }

    function abortDeleteRequest() {
      modalSession.deleteSeq += 1;
      state.isDeleting = false;
      if (modalSession.deleteController) {
        modalSession.deleteController.abort();
        modalSession.deleteController = null;
      }
    }

    function destroyEditModalHandle() {
      if (modalSession.libraryHandle && typeof modalSession.libraryHandle.destroy === "function") {
        modalSession.libraryHandle.destroy();
      }
      modalSession.libraryHandle = null;
    }

    function closeActiveModalSafe(restoreFocus) {
      destroyEditModalHandle();
      abortDeleteRequest();
      var ownedModal = modalSession.ref;
      modalSession.ref = null;
      if (ownedModal && ui && ui.modal && typeof ui.modal.isOpen === "function" && ui.modal.isOpen()) {
        ui.modal.close(restoreFocus);
      }
    }

    function hideAllTopStates() {
      if (els.stateLoading) {
        els.stateLoading.hidden = true;
      }
      if (els.stateGuest) {
        els.stateGuest.hidden = true;
      }
      if (els.stateUnavailable) {
        els.stateUnavailable.hidden = true;
      }
      if (els.stateError) {
        els.stateError.hidden = true;
      }
      if (els.dashboard) {
        els.dashboard.hidden = true;
      }
    }

    function showAccessState(kind, message) {
      hideAllTopStates();
      if (kind === "loading" && els.stateLoading) {
        els.stateLoading.hidden = false;
      } else if (kind === "guest" && els.stateGuest) {
        els.stateGuest.hidden = false;
      } else if (kind === "unavailable" && els.stateUnavailable) {
        if (els.unavailableMessage) {
          els.unavailableMessage.textContent =
            message || "Account sessions could not be verified right now.";
        }
        els.stateUnavailable.hidden = false;
      } else if (kind === "error" && els.stateError) {
        if (els.errorMessage) {
          els.errorMessage.textContent =
            message || "Could not retrieve your anime collection right now.";
        }
        els.stateError.hidden = false;
      } else if (kind === "dashboard" && els.dashboard) {
        els.dashboard.hidden = false;
      }
    }

    function syncFilterAndSortUi() {
      for (var i = 0; i < filterButtons.length; i += 1) {
        var btn = filterButtons[i];
        var val = btn.getAttribute("data-library-status") || "all";
        var active = val === state.status;
        btn.classList.toggle("is-active", active);
        btn.setAttribute("aria-pressed", active ? "true" : "false");
      }
      if (els.sortSelect && els.sortSelect.value !== state.sort) {
        els.sortSelect.value = state.sort;
      }
    }

    function renderStats(stats) {
      var safeStats = stats && typeof stats === "object" ? stats : {};
      var byStatus = safeStats.byStatus && typeof safeStats.byStatus === "object" ? safeStats.byStatus : {};

      var totalEntries =
        typeof safeStats.totalEntries === "number" && Number.isFinite(safeStats.totalEntries)
          ? safeStats.totalEntries
          : 0;
      var totalEpisodes =
        typeof safeStats.totalEpisodesWatched === "number" && Number.isFinite(safeStats.totalEpisodesWatched)
          ? safeStats.totalEpisodesWatched
          : 0;
      var ratedCount =
        typeof safeStats.ratedCount === "number" && Number.isFinite(safeStats.ratedCount)
          ? safeStats.ratedCount
          : 0;
      var rawMean =
        ratedCount > 0 && typeof safeStats.meanScore === "number" && Number.isFinite(safeStats.meanScore)
          ? safeStats.meanScore
          : null;
      var watchingCount =
        typeof byStatus.watching === "number" && Number.isFinite(byStatus.watching)
          ? byStatus.watching
          : 0;

      if (els.statTotal) {
        els.statTotal.textContent = String(totalEntries);
      }
      if (els.statEpisodes) {
        els.statEpisodes.textContent = String(totalEpisodes);
      }
      if (els.statScore) {
        els.statScore.textContent = rawMean !== null ? rawMean.toFixed(1) : "Unrated";
      }
      if (els.statWatching) {
        els.statWatching.textContent = String(watchingCount);
      }

      for (var i = 0; i < statusCountEls.length; i += 1) {
        var countEl = statusCountEls[i];
        var key = countEl.getAttribute("data-library-status-count");
        if (key === "all") {
          countEl.textContent = String(totalEntries);
        } else if (key && typeof byStatus[key] === "number" && Number.isFinite(byStatus[key])) {
          countEl.textContent = String(byStatus[key]);
        } else {
          countEl.textContent = "0";
        }
      }
    }

    function renderPagination(pagination, visibleCount) {
      var meta = pagination && typeof pagination === "object" ? pagination : {};
      var total = typeof meta.total === "number" && meta.total >= 0 ? meta.total : visibleCount;
      var currentPage = typeof meta.page === "number" && meta.page >= 1 ? meta.page : state.page;
      var totalPages = typeof meta.totalPages === "number" && meta.totalPages >= 1 ? meta.totalPages : 1;
      var hasPrev = Boolean(meta.hasPreviousPage) && currentPage > 1;
      var hasNext = Boolean(meta.hasNextPage) && currentPage < totalPages;

      if (els.countEl) {
        var statusSuffix =
          state.status === "all"
            ? ""
            : " · " + libraryUi.getStatusMeta(state.status).label;
        var summaryText =
          total === 1 ? "1 anime" : total + " anime";
        els.countEl.textContent =
          (total > visibleCount
            ? "Showing " + visibleCount + " of " + summaryText
            : summaryText) + statusSuffix;
      }

      if (!els.pagination) {
        return;
      }

      if (totalPages <= 1 && !hasPrev && !hasNext) {
        els.pagination.hidden = true;
        if (els.prevBtn) {
          els.prevBtn.disabled = true;
        }
        if (els.nextBtn) {
          els.nextBtn.disabled = true;
        }
        return;
      }

      els.pagination.hidden = false;
      if (els.currentPageEl) {
        els.currentPageEl.textContent = String(currentPage);
      }
      if (els.totalPagesEl) {
        els.totalPagesEl.textContent = String(totalPages);
      }
      if (els.prevBtn) {
        els.prevBtn.disabled = !hasPrev;
      }
      if (els.nextBtn) {
        els.nextBtn.disabled = !hasNext;
      }
    }

    function createLibraryCard(entry) {
      var anime = entry && entry.anime && typeof entry.anime === "object" ? entry.anime : {};
      var title =
        typeof anime.title === "string" && anime.title.trim()
          ? anime.title.trim()
          : "Untitled Anime";
      var posterUrl = isSafeHttpUrl(anime.posterUrl) ? anime.posterUrl.trim() : "";
      var episodesTotal =
        typeof anime.episodes === "number" && Number.isInteger(anime.episodes) && anime.episodes > 0
          ? anime.episodes
          : null;

      var card = createEl("article", "library-card");
      card.dataset.anilistId = String(entry.anilistId);

      var top = createEl("div", "library-card__top");
      var media = createEl("div", "library-card__media");

      if (posterUrl) {
        var img = document.createElement("img");
        img.className = "library-card__img";
        img.src = posterUrl;
        img.alt = title + " poster";
        img.loading = "lazy";
        img.decoding = "async";
        img.addEventListener("error", function () {
          img.replaceWith(createEl("div", "library-card__placeholder", title));
        });
        media.appendChild(img);
      } else {
        media.appendChild(createEl("div", "library-card__placeholder", title));
      }
      top.appendChild(media);

      var info = createEl("div", "library-card__info");
      var badges = createEl("div", "library-card__badges");
      badges.appendChild(libraryUi.createStatusBadge(entry.status));

      if (typeof entry.score === "number" && Number.isInteger(entry.score) && entry.score >= 1 && entry.score <= 10) {
        badges.appendChild(
          ui.createRatingBadge(entry.score, {
            label: "Your score " + entry.score + " out of 10"
          })
        );
      }
      info.appendChild(badges);

      var heading = createEl("h3", "library-card__title", title);
      info.appendChild(heading);

      info.appendChild(libraryUi.createProgressDisplay(entry.progress, episodesTotal));
      top.appendChild(info);
      card.appendChild(top);

      if (typeof entry.notes === "string" && entry.notes.trim()) {
        card.appendChild(createEl("p", "library-card__notes", entry.notes.trim()));
      }

      var footer = createEl("div", "library-card__footer");
      var updatedLabel = formatUpdatedLabel(entry.updatedAt);
      footer.appendChild(createEl("span", "library-card__updated", updatedLabel || "Saved"));

      var actions = createEl("div", "library-panel__actions");
      var editBtn = createEl("button", "btn btn--secondary btn--sm", "Edit");
      editBtn.type = "button";
      editBtn.setAttribute("aria-label", "Edit " + title + " in your library");
      editBtn.addEventListener("click", function () {
        openEditEntryModal(entry);
      });

      var removeBtn = createEl("button", "btn btn--ghost btn--sm", "Remove");
      removeBtn.type = "button";
      removeBtn.setAttribute("aria-label", "Remove " + title + " from your library");
      removeBtn.addEventListener("click", function () {
        openRemoveConfirmModal(entry);
      });

      actions.appendChild(editBtn);
      actions.appendChild(removeBtn);
      footer.appendChild(actions);
      card.appendChild(footer);

      return card;
    }

    function renderCollection() {
      var items = Array.isArray(state.items) ? state.items : [];
      var stats = state.stats && typeof state.stats === "object" ? state.stats : {};
      var totalEntries = typeof stats.totalEntries === "number" ? stats.totalEntries : items.length;

      showAccessState("dashboard");
      syncFilterAndSortUi();
      renderStats(stats);

      if (els.grid) {
        els.grid.textContent = "";
      }
      if (els.stateEmpty) {
        els.stateEmpty.hidden = true;
      }
      if (els.stateEmptyFiltered) {
        els.stateEmptyFiltered.hidden = true;
      }

      if (!items.length) {
        if (totalEntries === 0 || state.status === "all") {
          if (els.stateEmpty) {
            els.stateEmpty.hidden = false;
          }
        } else if (els.stateEmptyFiltered) {
          els.stateEmptyFiltered.hidden = false;
        }
        renderPagination(state.pagination, 0);
        return;
      }

      if (els.grid) {
        var fragment = document.createDocumentFragment();
        for (var i = 0; i < items.length; i += 1) {
          var item = items[i];
          if (item && typeof item === "object" && !Array.isArray(item)) {
            fragment.appendChild(createLibraryCard(item));
          }
        }
        els.grid.appendChild(fragment);
      }

      renderPagination(state.pagination, items.length);
    }

    function openEditEntryModal(entry) {
      if (destroyed || state.isPageLeaving || !entry || !entry.anime || !entry.anime.id) {
        return;
      }
      closeActiveModalSafe(false);

      var host = document.createElement("div");
      modalSession.ref = ui.modal.open({
        title: entry.anime.title || "Edit Library Entry",
        content: host,
        size: "sm",
        actions: [
          {
            label: "Close",
            variant: "secondary"
          }
        ],
        onClose: function () {
          destroyEditModalHandle();
          modalSession.ref = null;
        }
      });

      modalSession.libraryHandle = libraryUi.mount(host, entry.anime, {
        authStatus: state.authStatus,
        authReason: state.authReason,
        onChange: function (change) {
          if (destroyed || state.isPageLeaving) {
            return;
          }
          if (change && change.action === "deleted" && modalSession.ref) {
            var closeTarget = modalSession.ref;
            modalSession.ref = null;
            closeTarget.close();
          }
          loadLibrary({ keepDashboardVisible: true });
        },
        onAuthRequired: function (authReq) {
          closeActiveModalSafe(false);
          if (typeof auth.requireAuth === "function") {
            auth.requireAuth({
              tab: authReq && authReq.tab === "register" ? "register" : "login"
            });
          }
        }
      });
    }

    function openRemoveConfirmModal(entry) {
      if (destroyed || state.isPageLeaving || state.isDeleting || !entry || !entry.anilistId) {
        return;
      }
      closeActiveModalSafe(false);

      var animeTitle =
        entry.anime && typeof entry.anime.title === "string" && entry.anime.title.trim()
          ? entry.anime.title.trim()
          : "this anime";

      var body = createEl("div", "library-form");
      var alertEl = createEl("div", "auth-alert");
      alertEl.hidden = true;
      alertEl.setAttribute("role", "alert");
      body.appendChild(alertEl);

      body.appendChild(
        createEl(
          "p",
          "library-confirm__text",
          'Remove "' + animeTitle + '" from your personal library? Your saved status, score, episode progress, and notes for this title will be deleted.'
        )
      );

      var actionsRow = createEl("div", "library-panel__actions");
      var cancelBtn = createEl("button", "btn btn--secondary btn--sm", "Cancel");
      cancelBtn.type = "button";
      var confirmBtn = createEl("button", "btn btn--sakura btn--sm", "Remove");
      confirmBtn.type = "button";
      actionsRow.appendChild(cancelBtn);
      actionsRow.appendChild(confirmBtn);
      body.appendChild(actionsRow);

      var modalRef = ui.modal.open({
        title: "Remove from Library",
        content: body,
        size: "sm",
        onClose: function () {
          abortDeleteRequest();
          modalSession.ref = null;
        }
      });
      modalSession.ref = modalRef;

      cancelBtn.addEventListener("click", function () {
        if (!state.isDeleting && modalSession.ref) {
          modalSession.ref.close();
        }
      });

      confirmBtn.addEventListener("click", function () {
        if (destroyed || state.isPageLeaving || state.isDeleting) {
          return;
        }

        alertEl.textContent = "";
        alertEl.hidden = true;
        state.isDeleting = true;
        modalSession.deleteSeq += 1;
        var seq = modalSession.deleteSeq;
        var controller = typeof AbortController === "function" ? new AbortController() : null;
        modalSession.deleteController = controller;

        confirmBtn.disabled = true;
        confirmBtn.textContent = "Removing...";
        cancelBtn.disabled = true;

        api
          .deleteLibraryEntry(entry.anilistId, { signal: controller ? controller.signal : null })
          .then(function () {
            if (destroyed || seq !== modalSession.deleteSeq) {
              return;
            }
            modalSession.deleteController = null;
            state.isDeleting = false;
            if (ui && ui.toast) {
              ui.toast.info("Removed " + animeTitle + " from your library.", "Removed");
            }
            if (modalSession.ref) {
              var closeTarget = modalSession.ref;
              modalSession.ref = null;
              closeTarget.close();
            }
            loadLibrary({ keepDashboardVisible: true });
          })
          .catch(function (err) {
            if (err && err.isAborted) {
              return;
            }
            if (destroyed || seq !== modalSession.deleteSeq) {
              return;
            }
            modalSession.deleteController = null;
            state.isDeleting = false;
            confirmBtn.disabled = false;
            confirmBtn.textContent = "Remove";
            cancelBtn.disabled = false;

            if (err && err.status === 401) {
              if (typeof auth.refreshSession === "function") {
                state.isDeleting = true;
                confirmBtn.disabled = true;
                cancelBtn.disabled = true;
                auth
                  .refreshSession({ force: true })
                  .then(function (refreshedUser) {
                    if (destroyed || state.isPageLeaving || seq !== modalSession.deleteSeq) {
                      return;
                    }
                    state.isDeleting = false;
                    confirmBtn.disabled = false;
                    cancelBtn.disabled = false;

                    if (state.authStatus === "unavailable") {
                      closeActiveModalSafe(false);
                      showAccessState("unavailable", state.authReason);
                      return;
                    }

                    if (refreshedUser && typeof auth.isAuthenticated === "function" && auth.isAuthenticated()) {
                      var refreshedId = refreshedUser.id || null;
                      state.authStatus = "authenticated";
                      state.viewerId = refreshedId;
                      if (refreshedId) {
                        state.lastAuthenticatedViewerId = refreshedId;
                      }
                      alertEl.textContent =
                        (err && err.message) || "Your session could not be verified. Please try again.";
                      alertEl.hidden = false;
                      return;
                    }

                    closeActiveModalSafe(false);
                    state.items = [];
                    state.stats = null;
                    state.pagination = null;
                    state.authStatus = "guest";
                    state.viewerId = null;
                    showAccessState("guest");
                  })
                  .catch(function () {
                    if (destroyed || state.isPageLeaving || seq !== modalSession.deleteSeq) {
                      return;
                    }
                    state.isDeleting = false;
                    confirmBtn.disabled = false;
                    cancelBtn.disabled = false;
                    alertEl.textContent = "Could not verify your session. Please try again.";
                    alertEl.hidden = false;
                  });
                return;
              }
              closeActiveModalSafe(false);
              state.items = [];
              state.stats = null;
              state.pagination = null;
              state.authStatus = "guest";
              state.viewerId = null;
              showAccessState("guest");
              return;
            }

            if (err && err.status === 503 && err.code === "AUTH_NOT_CONFIGURED") {
              closeActiveModalSafe(false);
              state.authStatus = "unavailable";
              state.authReason = err.message || "";
              showAccessState("unavailable", state.authReason);
              return;
            }

            if (err && err.status === 404 && err.code === "LIBRARY_ENTRY_NOT_FOUND") {
              if (modalSession.ref) {
                var closeTarget = modalSession.ref;
                modalSession.ref = null;
                closeTarget.close();
              }
              loadLibrary({ keepDashboardVisible: true });
              return;
            }

            alertEl.textContent =
              (err && err.message) || "Could not remove this anime from your library.";
            alertEl.hidden = false;
          });
      });
    }

    function loadLibrary(options) {
      var opts = options || {};
      if (destroyed || state.isPageLeaving) {
        return;
      }

      if (state.authStatus === "unavailable") {
        abortListRequest(false);
        showAccessState("unavailable", state.authReason);
        return;
      }

      if (state.authStatus === "loading") {
        showAccessState("loading");
        return;
      }

      if (state.authStatus !== "authenticated") {
        abortListRequest(false);
        state.items = [];
        state.stats = null;
        state.pagination = null;
        showAccessState("guest");
        return;
      }

      abortListRequest(false);
      var reqSeq = state.listSeq;
      var controller = typeof AbortController === "function" ? new AbortController() : null;
      state.listController = controller;
      state.listStatus = "loading";

      if (!opts.keepDashboardVisible || !state.stats) {
        showAccessState("loading");
      }

      api
        .getLibrary({
          status: state.status === "all" ? "" : state.status,
          sort: state.sort,
          page: state.page,
          limit: DEFAULT_LIMIT,
          signal: controller ? controller.signal : null
        })
        .then(function (res) {
          if (destroyed || state.isPageLeaving || reqSeq !== state.listSeq) {
            return;
          }
          state.listController = null;
          state.listStatus = "loaded";

          var data = res && res.data && typeof res.data === "object" ? res.data : {};
          var items = Array.isArray(data.items) ? data.items : [];
          var stats = data.stats && typeof data.stats === "object" ? data.stats : null;
          var pagination = data.pagination && typeof data.pagination === "object" ? data.pagination : null;

          var total = pagination && typeof pagination.total === "number" ? pagination.total : items.length;
          var totalPages =
            pagination && typeof pagination.totalPages === "number" && pagination.totalPages >= 1
              ? pagination.totalPages
              : 1;

          // Clamp out-of-range page (e.g. after deleting the last entry on page > 1)
          if (items.length === 0 && total > 0 && state.page > totalPages) {
            state.page = totalPages;
            syncUrlState(true);
            loadLibrary({ keepDashboardVisible: opts.keepDashboardVisible });
            return;
          }
          if (items.length === 0 && total === 0 && state.page > 1) {
            state.page = 1;
            syncUrlState(true);
          }

          state.items = items;
          state.stats = stats;
          state.pagination = pagination;
          renderCollection();
        })
        .catch(function (err) {
          if (err && err.isAborted) {
            return;
          }
          if (destroyed || state.isPageLeaving || reqSeq !== state.listSeq) {
            return;
          }
          state.listController = null;

          if (err && err.status === 401) {
            if (!opts.afterAuthRefresh && typeof auth.refreshSession === "function") {
              auth
                .refreshSession({ force: true })
                .then(function (refreshedUser) {
                  if (destroyed || state.isPageLeaving || reqSeq !== state.listSeq) {
                    return;
                  }
                  if (state.authStatus === "unavailable") {
                    state.listStatus = "idle";
                    showAccessState("unavailable", state.authReason);
                    return;
                  }
                  if (refreshedUser && typeof auth.isAuthenticated === "function" && auth.isAuthenticated()) {
                    var refreshedId = refreshedUser.id || null;
                    var switchedAccount =
                      state.lastAuthenticatedViewerId !== null &&
                      refreshedId !== null &&
                      refreshedId !== state.lastAuthenticatedViewerId;
                    state.authStatus = "authenticated";
                    state.viewerId = refreshedId;
                    if (refreshedId) {
                      state.lastAuthenticatedViewerId = refreshedId;
                    }
                    if (switchedAccount) {
                      state.page = 1;
                      syncUrlState(true);
                    }
                    loadLibrary({
                      keepDashboardVisible: opts.keepDashboardVisible,
                      afterAuthRefresh: true
                    });
                    return;
                  }
                  state.listStatus = "idle";
                  state.items = [];
                  state.stats = null;
                  state.pagination = null;
                  state.authStatus = "guest";
                  state.viewerId = null;
                  showAccessState("guest");
                })
                .catch(function () {
                  if (destroyed || state.isPageLeaving || reqSeq !== state.listSeq) {
                    return;
                  }
                  state.listStatus = "error";
                  showAccessState(
                    "error",
                    (err && err.message) || "Unable to verify your session right now."
                  );
                });
              return;
            }
            if (typeof auth.isAuthenticated === "function" && !auth.isAuthenticated()) {
              state.listStatus = "idle";
              state.items = [];
              state.stats = null;
              state.pagination = null;
              state.authStatus = "guest";
              state.viewerId = null;
              showAccessState("guest");
              return;
            }
            state.listStatus = "error";
            showAccessState(
              "error",
              (err && err.message) || "Unable to verify your session right now."
            );
            return;
          }

          if (err && err.status === 503 && err.code === "AUTH_NOT_CONFIGURED") {
            state.listStatus = "idle";
            state.authStatus = "unavailable";
            state.authReason = err.message || "";
            showAccessState("unavailable", state.authReason);
            return;
          }

          state.listStatus = "error";
          showAccessState(
            "error",
            (err && err.message) || "Unable to load your personal anime library right now."
          );
        });
    }

    function applyStatusFilter(nextStatus, pushHistory) {
      if (VALID_STATUSES.indexOf(nextStatus) === -1 || nextStatus === state.status) {
        return;
      }
      state.status = nextStatus;
      state.page = 1;
      syncFilterAndSortUi();
      syncUrlState(!pushHistory);
      loadLibrary({ keepDashboardVisible: true });
    }

    function applySortOption(nextSort) {
      if (VALID_SORTS.indexOf(nextSort) === -1 || nextSort === state.sort) {
        return;
      }
      state.sort = nextSort;
      state.page = 1;
      syncFilterAndSortUi();
      syncUrlState(false);
      loadLibrary({ keepDashboardVisible: true });
    }

    function applyPageChange(nextPage) {
      if (!Number.isInteger(nextPage) || nextPage < 1 || nextPage === state.page) {
        return;
      }
      state.page = nextPage;
      syncUrlState(false);
      loadLibrary({ keepDashboardVisible: true });
      if (els.dashboard && typeof els.dashboard.scrollIntoView === "function") {
        els.dashboard.scrollIntoView({ behavior: "smooth", block: "start" });
      }
    }

    function bindEvents() {
      for (var i = 0; i < filterButtons.length; i += 1) {
        (function (btn) {
          registerListener(btn, "click", function () {
            var nextStatus = btn.getAttribute("data-library-status") || "all";
            applyStatusFilter(nextStatus, true);
          });
        })(filterButtons[i]);
      }

      if (els.sortSelect) {
        registerListener(els.sortSelect, "change", function () {
          applySortOption(els.sortSelect.value);
        });
      }

      if (els.resetFilterBtn) {
        registerListener(els.resetFilterBtn, "click", function () {
          applyStatusFilter("all", true);
        });
      }

      if (els.prevBtn) {
        registerListener(els.prevBtn, "click", function () {
          if (state.page > 1) {
            applyPageChange(state.page - 1);
          }
        });
      }

      if (els.nextBtn) {
        registerListener(els.nextBtn, "click", function () {
          var totalPages =
            state.pagination && typeof state.pagination.totalPages === "number"
              ? state.pagination.totalPages
              : 1;
          if (state.page < totalPages) {
            applyPageChange(state.page + 1);
          }
        });
      }

      if (els.retryBtn) {
        registerListener(els.retryBtn, "click", function () {
          loadLibrary();
        });
      }

      registerListener(global, "popstate", function () {
        if (destroyed) {
          return;
        }
        var next = readUrlState();
        var changed =
          next.status !== state.status ||
          next.sort !== state.sort ||
          next.page !== state.page;
        state.status = next.status;
        state.sort = next.sort;
        state.page = next.page;
        syncFilterAndSortUi();
        if (changed && state.authStatus === "authenticated") {
          loadLibrary({ keepDashboardVisible: true });
        }
      });

      if (typeof auth.onChange === "function") {
        var unsubscribeAuth = auth.onChange(function (snapshot) {
          if (destroyed) {
            return;
          }
          state.authSnapshotReceived = true;
          var nextStatus = snapshot && snapshot.status ? snapshot.status : "guest";
          var nextReason = (snapshot && snapshot.unavailableReason) || "";
          var nextUser = snapshot && snapshot.user ? snapshot.user : null;
          var nextViewerId =
            snapshot && snapshot.isAuthenticated && nextUser && nextUser.id ? nextUser.id : null;

          var prevStatus = state.authStatus;
          var switchedAccount =
            state.lastAuthenticatedViewerId !== null &&
            nextViewerId !== null &&
            nextViewerId !== state.lastAuthenticatedViewerId;
          var viewerChanged = nextViewerId !== state.viewerId;

          state.authStatus = nextStatus;
          state.authReason = nextReason;
          state.viewerId = nextViewerId;
          if (nextStatus === "authenticated" && nextViewerId) {
            state.lastAuthenticatedViewerId = nextViewerId;
          }

          if (nextStatus === "loading") {
            showAccessState("loading");
            return;
          }

          if (nextStatus === "unavailable") {
            abortListRequest(false);
            closeActiveModalSafe(false);
            state.listStatus = "idle";
            state.items = [];
            state.stats = null;
            state.pagination = null;
            showAccessState("unavailable", nextReason);
            return;
          }

          if (nextStatus !== "authenticated") {
            abortListRequest(false);
            closeActiveModalSafe(false);
            state.listStatus = "idle";
            state.items = [];
            state.stats = null;
            state.pagination = null;
            showAccessState("guest");
            return;
          }

          if (switchedAccount) {
            closeActiveModalSafe(false);
            state.listStatus = "idle";
            state.items = [];
            state.stats = null;
            state.pagination = null;
            state.page = 1;
            syncUrlState(true);
          }

          if (viewerChanged || prevStatus !== "authenticated" || state.listStatus === "idle") {
            loadLibrary();
          }
        });
        cleanupTasks.push(unsubscribeAuth);
      }

      function reconcileOnPageShow() {
        if (destroyed || state.isPageLeaving) {
          return;
        }

        if (typeof auth.isAuthenticated === "function" && auth.isAuthenticated()) {
          var currentUser = typeof auth.getUser === "function" ? auth.getUser() : null;
          var nextViewerId = currentUser && currentUser.id ? currentUser.id : null;
          var switchedAccount =
            state.lastAuthenticatedViewerId !== null &&
            nextViewerId !== null &&
            nextViewerId !== state.lastAuthenticatedViewerId;

          state.authStatus = "authenticated";
          state.authReason = "";
          state.viewerId = nextViewerId;
          if (nextViewerId) {
            state.lastAuthenticatedViewerId = nextViewerId;
          }
          if (switchedAccount) {
            closeActiveModalSafe(false);
            state.listStatus = "idle";
            state.items = [];
            state.stats = null;
            state.pagination = null;
            state.page = 1;
            syncUrlState(true);
          }

          if (state.listStatus === "idle" || state.listStatus === "aborted") {
            loadLibrary({ keepDashboardVisible: Boolean(state.stats) });
          }
          return;
        }

        if (
          state.authStatus === "unavailable" ||
          document.querySelector("[data-auth-slot] .auth-status-pill")
        ) {
          abortListRequest(false);
          state.listStatus = "idle";
          state.authStatus = "unavailable";
          if (!state.authReason) {
            var pill = document.querySelector("[data-auth-slot] .auth-status-pill");
            if (pill && pill.getAttribute("title")) {
              state.authReason = pill.getAttribute("title");
            }
          }
          showAccessState("unavailable", state.authReason);
          return;
        }

        if (state.authStatus === "loading") {
          showAccessState("loading");
          return;
        }

        abortListRequest(false);
        state.listStatus = "idle";
        state.items = [];
        state.stats = null;
        state.pagination = null;
        state.authStatus = "guest";
        state.viewerId = null;
        showAccessState("guest");
      }

      registerListener(global, "pagehide", function (event) {
        state.isPageLeaving = true;
        if (event && event.persisted) {
          abortListRequest(true);
          closeActiveModalSafe(false);
          return;
        }
        destroyController();
      });

      registerListener(global, "pageshow", function (event) {
        state.isPageLeaving = false;
        if (destroyed || !event || !event.persisted) {
          return;
        }
        reconcileOnPageShow();
      });
    }

    function destroyController() {
      if (destroyed) {
        return;
      }
      destroyed = true;
      abortListRequest(false);
      closeActiveModalSafe(false);
      for (var i = 0; i < cleanupTasks.length; i += 1) {
        if (typeof cleanupTasks[i] === "function") {
          cleanupTasks[i]();
        }
      }
      cleanupTasks = [];
    }

    var initial = readUrlState();
    state.status = initial.status;
    state.sort = initial.sort;
    state.page = initial.page;

    bindEvents();
    syncFilterAndSortUi();
    syncUrlState(true);

    if (state.authStatus === "authenticated") {
      loadLibrary();
      return;
    }

    showAccessState("loading");
    if (typeof auth.init === "function") {
      auth.init().then(function (user) {
        if (destroyed || state.isPageLeaving) {
          return;
        }
        if (
          state.authStatus === "authenticated" &&
          (state.listStatus === "loading" || state.listStatus === "loaded" || state.listStatus === "error")
        ) {
          return;
        }
        if (user && typeof auth.isAuthenticated === "function" && auth.isAuthenticated()) {
          var nextViewerId = user.id || null;
          var switchedAccount =
            state.lastAuthenticatedViewerId !== null &&
            nextViewerId !== null &&
            nextViewerId !== state.lastAuthenticatedViewerId;
          state.authStatus = "authenticated";
          state.viewerId = nextViewerId;
          if (nextViewerId) {
            state.lastAuthenticatedViewerId = nextViewerId;
          }
          if (switchedAccount) {
            state.page = 1;
            syncUrlState(true);
          }
          loadLibrary();
          return;
        }
        if (
          state.authStatus === "unavailable" ||
          document.querySelector("[data-auth-slot] .auth-status-pill")
        ) {
          state.authStatus = "unavailable";
          var pill = document.querySelector("[data-auth-slot] .auth-status-pill");
          if (pill && pill.getAttribute("title")) {
            state.authReason = pill.getAttribute("title");
          }
          showAccessState("unavailable", state.authReason);
          return;
        }
        state.authStatus = "guest";
        showAccessState("guest");
      }).catch(function () {
        if (destroyed || state.isPageLeaving) {
          return;
        }
        state.authStatus = "guest";
        showAccessState("guest");
      });
    } else {
      state.authStatus = "guest";
      showAccessState("guest");
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initLibraryPage, { once: true });
  } else {
    initLibraryPage();
  }
})(window);
