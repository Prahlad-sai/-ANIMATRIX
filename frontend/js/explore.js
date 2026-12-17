/*
  ANIMATRIX — Explore / Home dashboard interactions
  Phase 2, step 5. Live Flask + AniList integration using window.AnimatrixAPI and window.AnimatrixUI.
*/
(function (global) {
  "use strict";

  var ui = global.AnimatrixUI;
  var api = global.AnimatrixAPI;
  var auth = global.AnimatrixAuth || null;
  var libraryUi = global.AnimatrixLibraryUI || null;
  if (!ui || !api) {
    return;
  }

  var GENRES = [
    "All",
    "Action",
    "Adventure",
    "Comedy",
    "Drama",
    "Fantasy",
    "Romance",
    "Sci-Fi",
    "Thriller"
  ];

  var ART_THEMES = ["neon", "sakura", "astral", "mecha", "sunset", "emerald"];
  var SEARCH_DEBOUNCE_MS = 320;
  var RECOMMENDED_PER_PAGE = 6;

  var refs = {
    topbarForm: document.querySelector("[data-explore-topbar-search]"),
    topbarInput: document.getElementById("anime-search"),
    heroForm: document.querySelector("[data-explore-search]"),
    heroInput: document.getElementById("explore-search"),
    clearSearchBtn: document.querySelector("[data-clear-search]"),
    genreChips: document.querySelector("[data-genre-chips]"),
    sortSelect: document.querySelector("[data-sort-select]"),
    resetBtn: document.querySelector("[data-reset-filters]"),
    catalogStatus: document.querySelector("[data-catalog-status]"),
    catalogGrid: document.querySelector("[data-catalog-grid]"),
    trendingGrid: document.querySelector("[data-trending-grid]"),
    popularGrid: document.querySelector("[data-popular-grid]"),
    seasonalGrid: document.querySelector("[data-seasonal-grid]"),
    recommendedGrid: document.querySelector("[data-recommended-grid]"),
    recommendedStatus: document.querySelector("[data-recommended-status]"),
    recommendedModeBadge: document.querySelector("[data-recommended-mode]"),
    recommendedGenresBadge: document.querySelector("[data-recommended-genres]"),
    recommendedPagination: document.querySelector("[data-recommended-pagination]"),
    recommendedPageLabel: document.querySelector("[data-recommended-page-label]"),
    recommendedPrevBtn: document.querySelector("[data-recommended-prev]"),
    recommendedNextBtn: document.querySelector("[data-recommended-next]"),
    seasonSelect: document.querySelector("[data-season-select]"),
    yearSelect: document.querySelector("[data-year-select]"),
    seasonalStatus: document.querySelector("[data-seasonal-status]"),
    viewAllTrending: document.querySelector("[data-view-all-trending]"),
    spotlightBtn: document.querySelector("[data-spotlight-preview]"),
    spotlightScore: document.querySelector("[data-spotlight-score]"),
    spotlightMeta: document.querySelector("[data-spotlight-meta]"),
    spotlightTitle: document.querySelector("[data-spotlight-title]"),
    spotlightDesc: document.querySelector("[data-spotlight-desc]")
  };

  var state = {
    query: "",
    genre: "All",
    sort: refs.sortSelect ? refs.sortSelect.value : "popular-desc",
    season: refs.seasonSelect ? refs.seasonSelect.value : "Spring",
    year: refs.yearSelect ? Number(refs.yearSelect.value) : 2026,
    recPage: 1,
    spotlightAnime: null
  };

  var GRID_KEYS = ["recommended", "trending", "popular", "catalog", "seasonal"];

  var controllers = {
    recommended: null,
    catalog: null,
    trending: null,
    popular: null,
    seasonal: null,
    detail: null
  };

  var requestSeq = {
    recommended: 0,
    catalog: 0,
    trending: 0,
    popular: 0,
    seasonal: 0,
    detail: 0
  };

  var gridStatus = {
    recommended: "idle",
    catalog: "idle",
    trending: "idle",
    popular: "idle",
    seasonal: "idle"
  };

  var recSync = {
    settledViewerKey:
      auth && typeof auth.isAuthenticated === "function" && auth.isAuthenticated()
        ? (function () {
            var current = typeof auth.getUser === "function" ? auth.getUser() : null;
            return current && current.id ? "user:" + String(current.id) : null;
          })()
        : null,
    initialServerAuthKind: null,
    mismatchRetryKey: null
  };

  var searchTimer = null;

  var detailState = {
    libraryHandle: null,
    isPageLeaving: false,
    authSeq: 0,
    isAuthPending: false
  };

  function beginRequest(key) {
    if (controllers[key]) {
      controllers[key].abort();
    }
    var controller = typeof AbortController === "function" ? new AbortController() : null;
    controllers[key] = controller;
    requestSeq[key] += 1;
    if (Object.prototype.hasOwnProperty.call(gridStatus, key)) {
      gridStatus[key] = "loading";
    }
    return {
      seq: requestSeq[key],
      controller: controller,
      signal: controller ? controller.signal : null
    };
  }

  function isLatestRequest(key, seq) {
    return requestSeq[key] === seq;
  }

  function settleGridRequest(key, req, nextStatus) {
    if (!isLatestRequest(key, req.seq)) {
      return false;
    }
    if (controllers[key] === req.controller) {
      controllers[key] = null;
    }
    if (Object.prototype.hasOwnProperty.call(gridStatus, key)) {
      gridStatus[key] = nextStatus;
    }
    return true;
  }

  function isAbortedError(err) {
    return Boolean(err && err.isAborted);
  }

  function themeForId(id) {
    var num = Number(id);
    if (!Number.isFinite(num) || num < 0) {
      return ART_THEMES[0];
    }
    return ART_THEMES[Math.abs(Math.floor(num)) % ART_THEMES.length];
  }

  function formatMetaLine(item) {
    var parts = [];
    if (item.season && item.year) {
      parts.push(item.season + " " + item.year);
    } else if (item.year) {
      parts.push(String(item.year));
    }
    if (typeof item.episodes === "number" && item.episodes > 0) {
      parts.push(item.episodes + (item.episodes === 1 ? " Ep" : " Eps"));
    } else {
      parts.push("Episodes TBA");
    }
    return parts.join(" · ");
  }

  function toCardModel(item) {
    var badgeParts = [];
    if (item.status && item.status !== "Unknown") {
      badgeParts.push(item.status);
    }
    if (item.format) {
      badgeParts.push(item.format);
    }

    return {
      id: item.id,
      title: item.title || "Untitled Anime",
      score: typeof item.score === "number" ? item.score.toFixed(1) : null,
      badge: badgeParts.join(" · "),
      meta: formatMetaLine(item),
      genres: Array.isArray(item.genres) ? item.genres : [],
      posterUrl: item.posterUrl || "",
      artTheme: themeForId(item.id),
      raw: item
    };
  }

  function applyArtThemes(container, items) {
    if (!container) {
      return;
    }
    var byId = {};
    for (var i = 0; i < items.length; i += 1) {
      byId[String(items[i].id)] = themeForId(items[i].id);
    }
    var cards = container.querySelectorAll(".poster-card");
    for (var j = 0; j < cards.length; j += 1) {
      var id = cards[j].dataset.animeId;
      if (id && byId[id]) {
        cards[j].setAttribute("data-art-theme", byId[id]);
      }
    }
  }

  function toRecommendationCardModel(item) {
    var avgScore =
      item && typeof item.averageScore === "number" && item.averageScore > 0
        ? (item.averageScore / 10).toFixed(1)
        : null;
    var rawPosterUrl = item && typeof item.posterUrl === "string" ? item.posterUrl.trim() : "";
    var safePoster = /^https?:\/\//i.test(rawPosterUrl) ? rawPosterUrl : "";
    var rawSiteUrl = item && typeof item.siteUrl === "string" ? item.siteUrl.trim() : "";
    var safeSiteUrl = /^https?:\/\//i.test(rawSiteUrl) ? rawSiteUrl : "";

    return {
      id: item.id,
      title: item.title || "Untitled Anime",
      score: avgScore,
      badge: item.format || "Anime",
      meta: formatMetaLine({
        year: item.seasonYear,
        episodes: item.episodes
      }),
      genres: Array.isArray(item.genres) ? item.genres : [],
      posterUrl: safePoster,
      artTheme: themeForId(item.id),
      raw: {
        id: item.id,
        title: item.title || "Untitled Anime",
        posterUrl: safePoster,
        episodes: typeof item.episodes === "number" ? item.episodes : null,
        siteUrl: safeSiteUrl
      }
    };
  }

  function appendRecommendationReasons(cardEl, reasons) {
    if (!cardEl || !Array.isArray(reasons) || !reasons.length) {
      return;
    }
    var cardBody = cardEl.querySelector(".poster-card__body");
    if (!cardBody) {
      return;
    }

    var cleanReasons = [];
    for (var i = 0; i < reasons.length && cleanReasons.length < 2; i += 1) {
      if (typeof reasons[i] === "string" && reasons[i].trim()) {
        cleanReasons.push(reasons[i].trim());
      }
    }
    if (!cleanReasons.length) {
      return;
    }

    var list = document.createElement("ul");
    list.className = "rec-reasons";
    list.setAttribute("aria-label", "Why this is recommended");
    for (var j = 0; j < cleanReasons.length; j += 1) {
      var reasonItem = document.createElement("li");
      reasonItem.className = "rec-reasons__item";
      reasonItem.textContent = cleanReasons[j];
      list.appendChild(reasonItem);
    }
    cardBody.appendChild(list);
  }

  function renderRecommendationCollection(container, items, emptyState) {
    if (!container) {
      return;
    }
    container.removeAttribute("aria-busy");
    container.textContent = "";

    if (!Array.isArray(items) || !items.length) {
      container.appendChild(ui.createEmptyState(emptyState));
      return;
    }

    var grid = document.createElement("div");
    grid.className = "poster-grid";
    var fragment = document.createDocumentFragment();
    for (var i = 0; i < items.length; i += 1) {
      var rawItem = items[i];
      if (!rawItem || typeof rawItem !== "object") {
        continue;
      }
      var model = toRecommendationCardModel(rawItem);
      var cardEl = ui.createPosterCard(model, {
        maxGenres: 2,
        onSelect: openAnimeDetail
      });
      cardEl.setAttribute("data-art-theme", model.artTheme);
      appendRecommendationReasons(cardEl, rawItem.reasons);
      fragment.appendChild(cardEl);
    }
    grid.appendChild(fragment);
    container.appendChild(grid);
  }

  function renderCollection(container, items, emptyState) {
    if (!container) {
      return;
    }
    var models = items.map(toCardModel);
    ui.renderPosterGrid(container, models, {
      maxGenres: 2,
      onSelect: openAnimeDetail,
      emptyState: emptyState
    });
    applyArtThemes(container, items);
  }

  function destroyDetailLibraryHandle() {
    if (detailState.libraryHandle && typeof detailState.libraryHandle.destroy === "function") {
      detailState.libraryHandle.destroy();
    }
    detailState.libraryHandle = null;
  }

  function normalizeDetailAnime(anime, fallbackItem) {
    var src = anime && typeof anime === "object" ? anime : {};
    var base = fallbackItem && typeof fallbackItem === "object" ? fallbackItem : {};
    var rawId = src.id !== undefined && src.id !== null ? src.id : base.id;
    var idNum = Number(rawId);
    var rawEpisodes = src.episodes !== undefined ? src.episodes : base.episodes;
    var episodesTotal =
      typeof rawEpisodes === "number" && Number.isInteger(rawEpisodes) && rawEpisodes > 0
        ? rawEpisodes
        : null;

    return {
      id: Number.isInteger(idNum) && idNum > 0 ? idNum : null,
      title:
        (typeof src.title === "string" && src.title.trim()) ||
        (typeof base.title === "string" && base.title.trim()) ||
        "Untitled Anime",
      posterUrl:
        (typeof src.posterUrl === "string" && src.posterUrl.trim()) ||
        (typeof base.posterUrl === "string" && base.posterUrl.trim()) ||
        "",
      episodes: episodesTotal
    };
  }

  function handleLibraryAuthRequired(cardModel, authReq) {
    if (detailState.isPageLeaving || detailState.isAuthPending || !cardModel) {
      return;
    }
    if (!auth || typeof auth.requireAuth !== "function") {
      return;
    }

    var targetTab = authReq && authReq.tab === "register" ? "register" : "login";
    detailState.isAuthPending = true;
    detailState.authSeq += 1;
    var currentAuthSeq = detailState.authSeq;

    auth
      .requireAuth({ tab: targetTab })
      .then(function (user) {
        if (detailState.isPageLeaving || currentAuthSeq !== detailState.authSeq) {
          return;
        }
        detailState.isAuthPending = false;
        if (
          user &&
          typeof auth.isAuthenticated === "function" &&
          auth.isAuthenticated() &&
          !ui.modal.isOpen()
        ) {
          openAnimeDetail(cardModel);
        }
      })
      .catch(function () {
        if (currentAuthSeq === detailState.authSeq) {
          detailState.isAuthPending = false;
        }
      });
  }

  function renderDetailBody(bodyEl, anime, cardModel) {
    destroyDetailLibraryHandle();
    bodyEl.textContent = "";

    var metaRow = document.createElement("div");
    metaRow.className = "sample-modal-meta";
    metaRow.appendChild(
      ui.createRatingBadge(
        typeof anime.score === "number" ? anime.score.toFixed(1) : "N/A",
        { label: typeof anime.score === "number" ? "Score " + anime.score : "Score unavailable" }
      )
    );

    if (anime.status || anime.format) {
      metaRow.appendChild(
        ui.createGenreBadge([anime.status, anime.format].filter(Boolean).join(" · "), { variant: "cyan" })
      );
    }
    if (anime.season || anime.year) {
      metaRow.appendChild(
        ui.createGenreBadge([anime.season, anime.year].filter(Boolean).join(" "))
      );
    }
    if (typeof anime.episodes === "number" && anime.episodes > 0) {
      metaRow.appendChild(
        ui.createGenreBadge(anime.episodes + (anime.episodes === 1 ? " Episode" : " Episodes"))
      );
    }
    if (typeof anime.duration === "number" && anime.duration > 0) {
      metaRow.appendChild(ui.createGenreBadge(anime.duration + " min/ep"));
    }
    bodyEl.appendChild(metaRow);

    if (Array.isArray(anime.studios) && anime.studios.length) {
      var studioEl = document.createElement("p");
      studioEl.className = "poster-card__meta";
      studioEl.textContent = "Studio: " + anime.studios.join(", ");
      studioEl.style.marginBottom = "12px";
      bodyEl.appendChild(studioEl);
    }

    if (Array.isArray(anime.genres) && anime.genres.length) {
      var genresRow = document.createElement("div");
      genresRow.className = "genre-list sample-modal-meta";
      for (var i = 0; i < anime.genres.length; i += 1) {
        genresRow.appendChild(ui.createGenreBadge(anime.genres[i], { variant: "violet" }));
      }
      bodyEl.appendChild(genresRow);
    }

    var synopsis = document.createElement("p");
    synopsis.className = "sample-modal-synopsis";
    synopsis.textContent = anime.description || "No synopsis available.";
    bodyEl.appendChild(synopsis);

    var links = [];
    if (anime.siteUrl && /^https?:\/\//i.test(anime.siteUrl)) {
      links.push({ label: "View on AniList", href: anime.siteUrl });
    }
    if (anime.trailer && anime.trailer.site === "youtube" && /^[a-zA-Z0-9_-]+$/.test(anime.trailer.id)) {
      links.push({
        label: "Watch Trailer",
        href: "https://www.youtube.com/watch?v=" + encodeURIComponent(anime.trailer.id)
      });
    }

    if (links.length) {
      var actionRow = document.createElement("div");
      actionRow.className = "spotlight-banner__actions";
      for (var j = 0; j < links.length; j += 1) {
        var anchor = document.createElement("a");
        anchor.className = j === 0 ? "btn btn--primary btn--sm" : "btn btn--secondary btn--sm";
        anchor.href = links[j].href;
        anchor.target = "_blank";
        anchor.rel = "noopener noreferrer";
        anchor.textContent = links[j].label;
        actionRow.appendChild(anchor);
      }
      bodyEl.appendChild(actionRow);
    }

    if (libraryUi && typeof libraryUi.mount === "function") {
      var detailAnime = normalizeDetailAnime(anime, cardModel && (cardModel.raw || cardModel));
      if (detailAnime.id) {
        var libraryHost = document.createElement("div");
        libraryHost.setAttribute("data-explore-library-panel", "true");
        bodyEl.appendChild(libraryHost);
        detailState.libraryHandle = libraryUi.mount(libraryHost, detailAnime, {
          onAuthRequired: function (authReq) {
            handleLibraryAuthRequired(cardModel, authReq);
          },
          onChange: handleLibraryChange
        });
      }
    }
  }

  function openAnimeDetail(cardModel) {
    if (detailState.isPageLeaving) {
      return;
    }
    var baseItem = cardModel && (cardModel.raw || cardModel);
    if (!baseItem || !baseItem.id) {
      return;
    }

    detailState.isAuthPending = false;
    detailState.authSeq += 1;
    destroyDetailLibraryHandle();

    var req = beginRequest("detail");
    var modalRef = ui.modal.open({
      title: baseItem.title || "Anime Details",
      content: ui.createLoadingState({
        title: "Loading details",
        message: "Fetching series metadata from AniList..."
      }),
      size: "md",
      actions: [
        {
          label: "Close",
          variant: "secondary"
        }
      ],
      onClose: function () {
        requestSeq.detail += 1;
        if (controllers.detail) {
          controllers.detail.abort();
          controllers.detail = null;
        }
        destroyDetailLibraryHandle();
      }
    });

    api
      .getAnimeById(baseItem.id, { signal: req.signal })
      .then(function (payload) {
        if (detailState.isPageLeaving || !isLatestRequest("detail", req.seq) || !ui.modal.isOpen()) {
          return;
        }
        var anime = payload && payload.data ? payload.data.anime : null;
        if (!anime) {
          throw new api.ApiError("Anime details were unavailable.");
        }
        renderDetailBody(modalRef.body, anime, cardModel);
      })
      .catch(function (err) {
        if (
          detailState.isPageLeaving ||
          isAbortedError(err) ||
          !isLatestRequest("detail", req.seq) ||
          !ui.modal.isOpen()
        ) {
          return;
        }
        destroyDetailLibraryHandle();
        modalRef.body.textContent = "";
        modalRef.body.appendChild(
          ui.createErrorState({
            title: "Unable to load details",
            message: err.message || "Could not load details for this anime.",
            retryLabel: "Try again",
            onRetry: function () {
              openAnimeDetail(cardModel);
            }
          })
        );
        ui.toast.error(err.message || "Could not load anime details.", "AniList Error");
      });
  }

  function updateSpotlight(item) {
    if (!item) {
      return;
    }
    state.spotlightAnime = item;

    if (refs.spotlightScore) {
      var scoreText = typeof item.score === "number" ? item.score.toFixed(1) : "N/A";
      var span = refs.spotlightScore.querySelector("span");
      if (span) {
        span.textContent = scoreText;
      } else {
        refs.spotlightScore.textContent = scoreText;
      }
    }

    if (refs.spotlightMeta) {
      var metaParts = [
        item.season && item.year ? item.season + " " + item.year : item.year || "",
        item.status !== "Unknown" ? item.status : "",
        typeof item.episodes === "number" && item.episodes > 0
          ? item.episodes + (item.episodes === 1 ? " Ep" : " Eps")
          : ""
      ].filter(Boolean);
      refs.spotlightMeta.textContent = metaParts.join(" · ") || "Trending Spotlight";
    }

    if (refs.spotlightTitle) {
      refs.spotlightTitle.textContent = item.title || "Trending Spotlight";
    }

    if (refs.spotlightDesc) {
      var genreText =
        Array.isArray(item.genres) && item.genres.length
          ? "Genres: " + item.genres.slice(0, 3).join(", ") + "."
          : "Click Preview Details for full synopsis and studio information.";
      refs.spotlightDesc.textContent = genreText;
    }

    if (refs.spotlightBtn) {
      refs.spotlightBtn.disabled = false;
    }
  }

  function viewerKeyFromAuthSnapshot(snap) {
    if (!snap || snap.status === "loading") {
      return null;
    }
    if (snap.status === "authenticated" && snap.user && snap.user.id) {
      return "user:" + String(snap.user.id);
    }
    return "guest";
  }

  function handleLibraryChange(change) {
    if (detailState.isPageLeaving || !change || !change.signalsChanged) {
      return;
    }
    state.recPage = 1;
    loadRecommendations();
  }

  function handleAuthChange(snap) {
    if (detailState.isPageLeaving) {
      return;
    }
    var nextKey = viewerKeyFromAuthSnapshot(snap);
    if (nextKey === null) {
      return;
    }

    if (recSync.settledViewerKey === null) {
      recSync.settledViewerKey = nextKey;
      var expectedKind = nextKey === "guest" ? "guest" : "auth";
      if (recSync.initialServerAuthKind !== null && recSync.initialServerAuthKind !== expectedKind) {
        recSync.mismatchRetryKey = nextKey;
        state.recPage = 1;
        loadRecommendations();
      }
      return;
    }

    if (nextKey !== recSync.settledViewerKey) {
      recSync.settledViewerKey = nextKey;
      recSync.mismatchRetryKey = null;
      state.recPage = 1;
      loadRecommendations();
    }
  }

  function updateRecommendedPagination(pagination, isLoading) {
    if (!refs.recommendedPagination) {
      return;
    }
    var meta = pagination && typeof pagination === "object" ? pagination : null;
    var pageNum = meta && typeof meta.page === "number" && meta.page >= 1 ? meta.page : state.recPage;
    var totalPages = meta && typeof meta.totalPages === "number" && meta.totalPages >= 1 ? meta.totalPages : 1;
    var hasPrev = Boolean(meta && meta.hasPrev && pageNum > 1);
    var hasNext = Boolean(meta && meta.hasNext && pageNum < totalPages);

    if (totalPages <= 1 && !hasPrev && !hasNext) {
      refs.recommendedPagination.hidden = true;
      return;
    }

    refs.recommendedPagination.hidden = false;
    if (refs.recommendedPageLabel) {
      refs.recommendedPageLabel.textContent = "Page " + pageNum + " of " + totalPages;
    }
    if (refs.recommendedPrevBtn) {
      refs.recommendedPrevBtn.disabled = Boolean(isLoading) || !hasPrev;
    }
    if (refs.recommendedNextBtn) {
      refs.recommendedNextBtn.disabled = Boolean(isLoading) || !hasNext;
    }
  }

  function updateRecommendedHeader(payload) {
    var data = payload && payload.data ? payload.data : {};
    var meta = payload && payload.meta ? payload.meta : {};
    var profileSummary = data.profileSummary && typeof data.profileSummary === "object" ? data.profileSummary : {};
    var topGenres = Array.isArray(profileSummary.topGenres) ? profileSummary.topGenres : [];
    var mode = typeof meta.mode === "string" ? meta.mode : "guest_fallback";
    var isPersonalized = Boolean(meta.isPersonalized);

    if (refs.recommendedModeBadge) {
      if (isPersonalized && mode === "personalized") {
        refs.recommendedModeBadge.textContent = "Personalized";
      } else if (mode === "cold_start") {
        refs.recommendedModeBadge.textContent = "Discovery Mix";
      } else {
        refs.recommendedModeBadge.textContent = "Guest Picks";
      }
    }

    if (refs.recommendedGenresBadge) {
      var cleanTopGenres = [];
      for (var i = 0; i < topGenres.length; i += 1) {
        if (typeof topGenres[i] === "string" && topGenres[i].trim()) {
          cleanTopGenres.push(topGenres[i].trim());
        }
      }
      if (isPersonalized && cleanTopGenres.length) {
        refs.recommendedGenresBadge.textContent = "Top genres: " + cleanTopGenres.join(" · ");
        refs.recommendedGenresBadge.hidden = false;
      } else {
        refs.recommendedGenresBadge.textContent = "";
        refs.recommendedGenresBadge.hidden = true;
      }
    }

    if (refs.recommendedStatus) {
      if (isPersonalized) {
        refs.recommendedStatus.textContent =
          "Picks ranked from your genre preferences while excluding titles already in your library or reviews.";
      } else if (mode === "cold_start") {
        refs.recommendedStatus.textContent =
          "Rate or add anime to your library to personalize these picks — showing popular & trending highlights for now.";
      } else {
        refs.recommendedStatus.textContent =
          "Popular & trending picks from AniList. Sign in and build your library for personalized recommendations.";
      }
    }
  }

  function describeRecommendationError(err) {
    if (!err) {
      return {
        title: "Could not load recommendations",
        message: "Unable to load recommendations right now.",
        resetPage: false
      };
    }
    if (err.status === 429 || err.code === "RATE_LIMITED") {
      var retryNote =
        typeof err.retryAfter === "number" && err.retryAfter > 0 && String(err.message || "").indexOf(String(err.retryAfter)) === -1
          ? " Try again in " + err.retryAfter + "s."
          : "";
      return {
        title: "Rate limit reached",
        message: (err.message || "Too many recommendation requests right now.") + retryNote,
        resetPage: false
      };
    }
    if (err.status === 400 || err.code === "VALIDATION_ERROR") {
      return {
        title: "Invalid recommendation page",
        message: err.message || "The requested recommendation page was invalid.",
        resetPage: true
      };
    }
    if (err.code === "NETWORK_ERROR" || err.code === "TIMEOUT") {
      return {
        title: "Connection unavailable",
        message: err.message || "Could not reach the ANIMATRIX backend.",
        resetPage: false
      };
    }
    return {
      title: "Could not load recommendations",
      message: err.message || "The recommendation service is temporarily unavailable.",
      resetPage: false
    };
  }

  function renderRecommendedErrorState(options) {
    var opts = options || {};
    if (refs.recommendedModeBadge) {
      refs.recommendedModeBadge.textContent = "For You";
    }
    if (refs.recommendedStatus) {
      refs.recommendedStatus.textContent = "Recommendations unavailable";
    }
    if (refs.recommendedGenresBadge) {
      refs.recommendedGenresBadge.textContent = "";
      refs.recommendedGenresBadge.hidden = true;
    }
    if (refs.recommendedPagination) {
      refs.recommendedPagination.hidden = true;
    }
    if (refs.recommendedPrevBtn) {
      refs.recommendedPrevBtn.disabled = true;
    }
    if (refs.recommendedNextBtn) {
      refs.recommendedNextBtn.disabled = true;
    }
    if (refs.recommendedGrid) {
      ui.renderState(
        refs.recommendedGrid,
        ui.createErrorState({
          title: opts.title || "Could not load recommendations",
          message: opts.message || "Unable to load recommendations right now.",
          retryLabel: opts.retryLabel || "Retry",
          onRetry: opts.onRetry
        })
      );
    }
  }

  function loadRecommendations() {
    if (!refs.recommendedGrid || typeof api.getRecommendations !== "function") {
      return;
    }

    var req = beginRequest("recommended");
    if (refs.recommendedPrevBtn) {
      refs.recommendedPrevBtn.disabled = true;
    }
    if (refs.recommendedNextBtn) {
      refs.recommendedNextBtn.disabled = true;
    }
    if (refs.recommendedStatus) {
      refs.recommendedStatus.textContent = "Loading recommendations...";
    }
    if (refs.recommendedGenresBadge) {
      refs.recommendedGenresBadge.hidden = true;
    }
    ui.renderSkeletonGrid(refs.recommendedGrid, RECOMMENDED_PER_PAGE, "Loading recommended anime...");

    api
      .getRecommendations({
        page: state.recPage,
        perPage: RECOMMENDED_PER_PAGE,
        signal: req.signal
      })
      .then(function (payload) {
        if (!settleGridRequest("recommended", req, "loaded")) {
          return;
        }
        var data = payload && payload.data ? payload.data : {};
        var meta = payload && payload.meta ? payload.meta : {};
        var items = Array.isArray(data.items) ? data.items : [];
        var pagination = meta.pagination && typeof meta.pagination === "object" ? meta.pagination : null;
        var mode = typeof meta.mode === "string" ? meta.mode : "guest_fallback";
        var serverAuthKind = mode === "guest_fallback" ? "guest" : "auth";

        if (recSync.initialServerAuthKind === null) {
          recSync.initialServerAuthKind = serverAuthKind;
        }

        if (recSync.settledViewerKey !== null) {
          var expectedAuthKind = recSync.settledViewerKey === "guest" ? "guest" : "auth";
          if (serverAuthKind !== expectedAuthKind) {
            var retryKey = recSync.settledViewerKey;
            if (recSync.mismatchRetryKey !== retryKey) {
              recSync.mismatchRetryKey = retryKey;
              if (auth && typeof auth.refreshSession === "function") {
                auth.refreshSession({ force: true });
              }
              state.recPage = 1;
              loadRecommendations();
              return;
            }

            gridStatus.recommended = "error";
            renderRecommendedErrorState({
              title: "Session sync required",
              message:
                "Your account session could not be synchronized with the server, so recommendations could not be loaded.",
              retryLabel: "Retry",
              onRetry: function () {
                if (auth && typeof auth.refreshSession === "function") {
                  auth.refreshSession({ force: true });
                }
                state.recPage = 1;
                loadRecommendations();
              }
            });
            return;
          }
          recSync.mismatchRetryKey = null;
        }

        if (pagination && typeof pagination.page === "number" && pagination.page >= 1) {
          state.recPage = pagination.page;
        }

        updateRecommendedHeader(payload);
        updateRecommendedPagination(pagination, false);
        renderRecommendationCollection(refs.recommendedGrid, items, {
          title: mode === "personalized" ? "No new recommendations right now" : "No recommendations available",
          message:
            mode === "personalized"
              ? "You have already tracked or reviewed the top candidates in this pool."
              : "AniList did not return any recommendation candidates right now."
        });
      })
      .catch(function (err) {
        if (isAbortedError(err) || !settleGridRequest("recommended", req, "error")) {
          return;
        }
        var info = describeRecommendationError(err);
        renderRecommendedErrorState({
          title: info.title,
          message: info.message,
          retryLabel: info.resetPage ? "Reset to Page 1" : "Retry",
          onRetry: function () {
            if (info.resetPage) {
              state.recPage = 1;
            }
            loadRecommendations();
          }
        });
      });
  }

  function loadTrending() {
    if (!refs.trendingGrid) {
      return;
    }
    var req = beginRequest("trending");
    ui.renderSkeletonGrid(refs.trendingGrid, 6, "Loading trending anime...");

    api
      .getTrending({ page: 1, perPage: 6, signal: req.signal })
      .then(function (payload) {
        if (!settleGridRequest("trending", req, "loaded")) {
          return;
        }
        var items = payload && payload.data && Array.isArray(payload.data.items) ? payload.data.items : [];
        renderCollection(refs.trendingGrid, items, {
          title: "No trending anime returned",
          message: "AniList did not return any trending entries right now."
        });
        if (items.length) {
          updateSpotlight(items[0]);
        }
      })
      .catch(function (err) {
        if (isAbortedError(err) || !settleGridRequest("trending", req, "error")) {
          return;
        }
        ui.renderState(
          refs.trendingGrid,
          ui.createErrorState({
            title: "Could not load trending anime",
            message: err.message,
            retryLabel: "Retry",
            onRetry: loadTrending
          })
        );
      });
  }

  function loadPopular() {
    if (!refs.popularGrid) {
      return;
    }
    var req = beginRequest("popular");
    ui.renderSkeletonGrid(refs.popularGrid, 6, "Loading popular anime...");

    api
      .getPopular({ page: 1, perPage: 6, signal: req.signal })
      .then(function (payload) {
        if (!settleGridRequest("popular", req, "loaded")) {
          return;
        }
        var items = payload && payload.data && Array.isArray(payload.data.items) ? payload.data.items : [];
        renderCollection(refs.popularGrid, items, {
          title: "No popular anime returned",
          message: "AniList did not return any popular entries right now."
        });
      })
      .catch(function (err) {
        if (isAbortedError(err) || !settleGridRequest("popular", req, "error")) {
          return;
        }
        ui.renderState(
          refs.popularGrid,
          ui.createErrorState({
            title: "Could not load popular anime",
            message: err.message,
            retryLabel: "Retry",
            onRetry: loadPopular
          })
        );
      });
  }

  function updateCatalogStatus(count, total, isLoading) {
    if (!refs.catalogStatus) {
      return;
    }
    if (isLoading) {
      refs.catalogStatus.textContent = "Fetching anime from AniList...";
      return;
    }
    var parts = ["Showing " + count + (total > count ? " of " + total : "") + " results"];
    if (state.genre !== "All") {
      parts.push("Genre: " + state.genre);
    }
    if (state.query.trim()) {
      parts.push('Search: "' + state.query.trim() + '"');
    }
    refs.catalogStatus.textContent = parts.join(" · ");
  }

  function loadCatalog() {
    if (!refs.catalogGrid) {
      return;
    }
    var trimmedQuery = state.query.trim();
    if (refs.clearSearchBtn) {
      refs.clearSearchBtn.hidden = !trimmedQuery;
    }

    var req = beginRequest("catalog");
    updateCatalogStatus(0, 0, true);
    ui.renderSkeletonGrid(refs.catalogGrid, 8, "Searching AniList catalog...");

    var promise;
    if (!trimmedQuery && state.genre !== "All") {
      promise = api.getByGenre(state.genre, {
        sort: state.sort,
        page: 1,
        perPage: 12,
        signal: req.signal
      });
    } else {
      promise = api.searchAnime({
        q: trimmedQuery,
        genre: state.genre,
        sort: state.sort,
        page: 1,
        perPage: 12,
        signal: req.signal
      });
    }

    promise
      .then(function (payload) {
        if (!settleGridRequest("catalog", req, "loaded")) {
          return;
        }
        var items = payload && payload.data && Array.isArray(payload.data.items) ? payload.data.items : [];
        var pageInfo = payload && payload.meta ? payload.meta.pageInfo : null;
        var total = pageInfo && typeof pageInfo.total === "number" ? pageInfo.total : items.length;

        updateCatalogStatus(items.length, total, false);
        renderCollection(refs.catalogGrid, items, {
          title: "No anime match your filters",
          message: "Try adjusting your search query or switching back to All genres.",
          actionLabel: "Reset Filters",
          onAction: resetAllFilters
        });
      })
      .catch(function (err) {
        if (isAbortedError(err) || !settleGridRequest("catalog", req, "error")) {
          return;
        }
        if (refs.catalogStatus) {
          refs.catalogStatus.textContent = "Catalog unavailable";
        }
        ui.renderState(
          refs.catalogGrid,
          ui.createErrorState({
            title: "Unable to load catalog",
            message: err.message,
            retryLabel: "Try again",
            onRetry: loadCatalog
          })
        );
      });
  }

  function loadSeasonal() {
    if (!refs.seasonalGrid) {
      return;
    }
    var req = beginRequest("seasonal");
    if (refs.seasonalStatus) {
      refs.seasonalStatus.textContent = "Loading " + state.season + " " + state.year + " lineup...";
    }
    ui.renderSkeletonGrid(refs.seasonalGrid, 4, "Loading seasonal anime...");

    api
      .getSeasonal({
        season: state.season,
        year: state.year,
        sort: "popular-desc",
        page: 1,
        perPage: 8,
        signal: req.signal
      })
      .then(function (payload) {
        if (!settleGridRequest("seasonal", req, "loaded")) {
          return;
        }
        var items = payload && payload.data && Array.isArray(payload.data.items) ? payload.data.items : [];
        if (refs.seasonalStatus) {
          refs.seasonalStatus.textContent =
            state.season + " " + state.year + " · " + items.length + " " + (items.length === 1 ? "title" : "titles");
        }
        renderCollection(refs.seasonalGrid, items, {
          title: "No seasonal anime found for " + state.season + " " + state.year,
          message: "Try selecting another season or year above."
        });
      })
      .catch(function (err) {
        if (isAbortedError(err) || !settleGridRequest("seasonal", req, "error")) {
          return;
        }
        if (refs.seasonalStatus) {
          refs.seasonalStatus.textContent = state.season + " " + state.year + " · Unavailable";
        }
        ui.renderState(
          refs.seasonalGrid,
          ui.createErrorState({
            title: "Could not load seasonal lineup",
            message: err.message,
            retryLabel: "Retry",
            onRetry: loadSeasonal
          })
        );
      });
  }

  function renderGenreChips() {
    if (!refs.genreChips) {
      return;
    }
    refs.genreChips.textContent = "";
    for (var i = 0; i < GENRES.length; i += 1) {
      (function (genreName) {
        var chip = ui.createGenreBadge(genreName, {
          interactive: true,
          active: state.genre === genreName,
          onClick: function () {
            state.genre = genreName;
            renderGenreChips();
            loadCatalog();
          }
        });
        refs.genreChips.appendChild(chip);
      })(GENRES[i]);
    }
  }

  function resetAllFilters() {
    if (searchTimer !== null) {
      clearTimeout(searchTimer);
      searchTimer = null;
    }
    state.query = "";
    state.genre = "All";
    state.sort = "popular-desc";

    if (refs.heroInput) {
      refs.heroInput.value = "";
    }
    if (refs.topbarInput) {
      refs.topbarInput.value = "";
    }
    if (refs.sortSelect) {
      refs.sortSelect.value = "popular-desc";
    }

    renderGenreChips();
    loadCatalog();
  }

  function syncQuery(value, sourceInput, immediate) {
    state.query = value;
    if (refs.heroInput && sourceInput !== refs.heroInput) {
      refs.heroInput.value = value;
    }
    if (refs.topbarInput && sourceInput !== refs.topbarInput) {
      refs.topbarInput.value = value;
    }
    if (refs.clearSearchBtn) {
      refs.clearSearchBtn.hidden = !value.trim();
    }

    if (searchTimer !== null) {
      clearTimeout(searchTimer);
      searchTimer = null;
    }

    if (immediate) {
      loadCatalog();
    } else {
      searchTimer = setTimeout(function () {
        searchTimer = null;
        loadCatalog();
      }, SEARCH_DEBOUNCE_MS);
    }
  }

  function scrollToCatalog() {
    var catalogSection = document.getElementById("catalog");
    if (catalogSection && typeof catalogSection.scrollIntoView === "function") {
      catalogSection.scrollIntoView({ behavior: "smooth", block: "start" });
    }
  }

  function bindEvents() {
    if (refs.heroInput) {
      refs.heroInput.addEventListener("input", function () {
        syncQuery(refs.heroInput.value, refs.heroInput, false);
      });
    }

    if (refs.topbarInput) {
      refs.topbarInput.addEventListener("input", function () {
        syncQuery(refs.topbarInput.value, refs.topbarInput, false);
      });
    }

    if (refs.heroForm) {
      refs.heroForm.addEventListener("submit", function (event) {
        event.preventDefault();
        syncQuery(refs.heroInput ? refs.heroInput.value : "", refs.heroInput, true);
        scrollToCatalog();
      });
    }

    if (refs.topbarForm) {
      refs.topbarForm.addEventListener("submit", function (event) {
        event.preventDefault();
        syncQuery(refs.topbarInput ? refs.topbarInput.value : "", refs.topbarInput, true);
        scrollToCatalog();
      });
    }

    if (refs.clearSearchBtn) {
      refs.clearSearchBtn.addEventListener("click", function () {
        syncQuery("", null, true);
        if (refs.heroInput) {
          refs.heroInput.focus();
        }
      });
    }

    if (refs.sortSelect) {
      refs.sortSelect.addEventListener("change", function () {
        state.sort = refs.sortSelect.value;
        loadCatalog();
      });
    }

    if (refs.resetBtn) {
      refs.resetBtn.addEventListener("click", resetAllFilters);
    }

    if (refs.seasonSelect) {
      refs.seasonSelect.addEventListener("change", function () {
        state.season = refs.seasonSelect.value;
        loadSeasonal();
      });
    }

    if (refs.yearSelect) {
      refs.yearSelect.addEventListener("change", function () {
        state.year = Number(refs.yearSelect.value);
        loadSeasonal();
      });
    }

    if (refs.viewAllTrending) {
      refs.viewAllTrending.addEventListener("click", function () {
        state.query = "";
        state.genre = "All";
        state.sort = "trending-desc";
        if (refs.heroInput) {
          refs.heroInput.value = "";
        }
        if (refs.topbarInput) {
          refs.topbarInput.value = "";
        }
        if (refs.sortSelect) {
          refs.sortSelect.value = "trending-desc";
        }
        renderGenreChips();
        loadCatalog();
        scrollToCatalog();
      });
    }

    if (refs.spotlightBtn) {
      refs.spotlightBtn.addEventListener("click", function () {
        if (state.spotlightAnime) {
          openAnimeDetail(toCardModel(state.spotlightAnime));
        } else {
          ui.toast.info("Spotlight details will appear once trending data loads.", "Loading");
        }
      });
    }

    if (refs.recommendedPrevBtn) {
      refs.recommendedPrevBtn.addEventListener("click", function () {
        if (state.recPage > 1) {
          state.recPage -= 1;
          loadRecommendations();
        }
      });
    }

    if (refs.recommendedNextBtn) {
      refs.recommendedNextBtn.addEventListener("click", function () {
        state.recPage += 1;
        loadRecommendations();
      });
    }

    if (auth && typeof auth.onChange === "function") {
      auth.onChange(handleAuthChange);
    }

    global.addEventListener("pagehide", function (event) {
      detailState.isPageLeaving = true;
      detailState.isAuthPending = false;
      detailState.authSeq += 1;

      if (searchTimer !== null) {
        clearTimeout(searchTimer);
        searchTimer = null;
        gridStatus.catalog = "aborted";
      }

      for (var i = 0; i < GRID_KEYS.length; i += 1) {
        var gridKey = GRID_KEYS[i];
        if (gridStatus[gridKey] === "loading") {
          gridStatus[gridKey] = "aborted";
        }
        requestSeq[gridKey] += 1;
        if (controllers[gridKey]) {
          controllers[gridKey].abort();
          controllers[gridKey] = null;
        }
      }

      requestSeq.detail += 1;
      if (controllers.detail) {
        controllers.detail.abort();
        controllers.detail = null;
      }

      destroyDetailLibraryHandle();
      if (event && event.persisted && ui && ui.modal && typeof ui.modal.isOpen === "function" && ui.modal.isOpen()) {
        ui.modal.close(false);
      }
    });

    global.addEventListener("pageshow", function (event) {
      detailState.isPageLeaving = false;
      if (!event || !event.persisted) {
        return;
      }
      detailState.isAuthPending = false;
      detailState.authSeq += 1;

      state.recPage = 1;
      loadRecommendations();

      if (gridStatus.trending === "aborted") {
        loadTrending();
      }
      if (gridStatus.popular === "aborted") {
        loadPopular();
      }
      if (gridStatus.catalog === "aborted") {
        loadCatalog();
      }
      if (gridStatus.seasonal === "aborted") {
        loadSeasonal();
      }
    });
  }

  bindEvents();
  renderGenreChips();
  loadRecommendations();
  loadTrending();
  loadPopular();
  loadCatalog();
  loadSeasonal();
})(window);
