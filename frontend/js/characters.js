/*
  ANIMATRIX — Character Database page controller
  Phase 6, step 6.2. Handles popular character browsing, debounced search,
  sorting, pagination, URL state sync, bfcache restoration, and large detail
  modals with anime appearances and voice actors. Pure safe DOM APIs; zero innerHTML.
*/
(function (global) {
  "use strict";

  var DEFAULT_PER_PAGE = 12;
  var SEARCH_DEBOUNCE_MS = 320;
  var VALID_SORTS = ["popular-desc", "relevance", "id-asc", "id-desc"];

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

  function attachImageFallback(imgEl, placeholderClass, fallbackText) {
    if (!imgEl) {
      return;
    }
    imgEl.addEventListener("error", function () {
      imgEl.replaceWith(createEl("div", placeholderClass, fallbackText));
    });
  }

  function formatCount(value) {
    var num = typeof value === "number" && Number.isFinite(value) ? value : 0;
    try {
      return num.toLocaleString();
    } catch (err) {
      return String(num);
    }
  }

  function formatBirthday(dob) {
    if (!dob || typeof dob !== "object") {
      return "";
    }
    var year = typeof dob.year === "number" && dob.year > 0 ? dob.year : null;
    var month = typeof dob.month === "number" && dob.month >= 1 && dob.month <= 12 ? dob.month : null;
    var day = typeof dob.day === "number" && dob.day >= 1 && dob.day <= 31 ? dob.day : null;
    if (!month && !day && !year) {
      return "";
    }
    var months = [
      "Jan", "Feb", "Mar", "Apr", "May", "Jun",
      "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"
    ];
    var parts = [];
    if (month) {
      parts.push(months[month - 1]);
    }
    if (day) {
      parts.push(String(day));
    }
    if (year) {
      parts.push(String(year));
    }
    return parts.join(" ");
  }

  function formatApiError(err, fallback) {
    if (!err) {
      return fallback || "Unable to complete request.";
    }
    var base = err.message || fallback || "Unable to complete request.";
    if (err.status === 429 && typeof err.retryAfter === "number" && err.retryAfter > 0) {
      if (base.indexOf(String(err.retryAfter)) === -1) {
        return base + " Retry in " + err.retryAfter + "s.";
      }
    }
    return base;
  }

  function initCharactersPage() {
    if (initialized || destroyed) {
      return;
    }

    var api = global.AnimatrixAPI;
    var ui = global.AnimatrixUI;
    if (!api || !ui) {
      return;
    }

    initialized = true;

    var els = {
      searchForm: document.getElementById("characters-search-form"),
      searchInput: document.getElementById("characters-search-input"),
      clearBtn: document.getElementById("characters-clear-btn"),
      countEl: document.getElementById("characters-count"),
      sortSelect: document.getElementById("characters-sort-select"),
      resetBtn: document.getElementById("characters-reset-btn"),
      grid: document.getElementById("characters-grid"),
      pagination: document.getElementById("characters-pagination"),
      currentPageEl: document.getElementById("characters-current-page"),
      totalPagesEl: document.getElementById("characters-total-pages"),
      prevBtn: document.getElementById("characters-prev-btn"),
      nextBtn: document.getElementById("characters-next-btn")
    };

    var relevanceOption = els.sortSelect
      ? els.sortSelect.querySelector('option[value="relevance"]')
      : null;

    var state = {
      query: "",
      sort: "popular-desc",
      userExplicitSort: false,
      page: 1,
      activeCharacterId: null,
      listStatus: "idle", // "idle" | "loading" | "loaded" | "error" | "aborted"
      listSeq: 0,
      listController: null,
      detailStatus: "idle", // "idle" | "loading" | "loaded" | "error" | "aborted"
      detailSeq: 0,
      detailController: null,
      items: [],
      pageInfo: null,
      isPageLeaving: false
    };

    var MODAL_HISTORY_OWNER =
      "animatrix-characters-" + Date.now() + "-" + Math.random().toString(36).slice(2);
    var modalEntryCounter = 0;

    var modalSession = {
      ref: null,
      suppressUrlCleanup: false,
      pushedHistory: false,
      currentEntrySeq: null,
      activeHistoryState: null,
      pendingBack: null
    };

    var searchTimer = null;
    var cleanupTasks = [];

    function registerListener(el, type, handler) {
      if (!el || typeof el.addEventListener !== "function") {
        return;
      }
      el.addEventListener(type, handler);
      cleanupTasks.push(function () {
        el.removeEventListener(type, handler);
      });
    }

    function clearSearchTimer() {
      if (searchTimer !== null) {
        clearTimeout(searchTimer);
        searchTimer = null;
      }
    }

    function getCurrentRelativeUrl() {
      return (
        global.location.pathname +
        (global.location.search || "") +
        (global.location.hash || "")
      );
    }

    function hasOwnedModalHistoryEntry() {
      if (modalSession.pushedHistory) {
        return true;
      }
      return Boolean(
        global.history &&
          global.history.state &&
          global.history.state.animatrixModalOwner === MODAL_HISTORY_OWNER
      );
    }

    function findCardTrigger(characterId) {
      var cleanId = parsePositiveInt(characterId);
      if (!els.grid || !cleanId) {
        return null;
      }
      return els.grid.querySelector(
        '.poster-card[data-character-id="' + String(cleanId) + '"] .poster-card__link'
      );
    }

    function focusCardTrigger(characterId) {
      var trigger = findCardTrigger(characterId);
      if (trigger && typeof trigger.focus === "function") {
        trigger.focus({ preventScroll: true });
        return true;
      }
      return false;
    }

    function restoreCardFocusIfLost(characterId) {
      if (
        !destroyed &&
        !state.isPageLeaving &&
        characterId &&
        (!document.activeElement || document.activeElement === document.body)
      ) {
        focusCardTrigger(characterId);
      }
    }

    function readUrlState() {
      var params = new URLSearchParams(global.location.search || "");
      var rawQuery = (params.get("q") || "").trim();
      var query = rawQuery.slice(0, 80);

      var rawSort = (params.get("sort") || "").trim();
      var hasExplicitSort = VALID_SORTS.indexOf(rawSort) !== -1;
      var sort = hasExplicitSort
        ? rawSort
        : query
          ? "relevance"
          : "popular-desc";
      if (!query && sort === "relevance") {
        sort = "popular-desc";
        hasExplicitSort = false;
      }

      var page = parsePositiveInt(params.get("page")) || 1;
      var characterId = parsePositiveInt(params.get("character"));

      return {
        query: query,
        sort: sort,
        userExplicitSort: hasExplicitSort,
        page: page,
        characterId: characterId
      };
    }

    function syncUrlState(replace, historyStateData) {
      if (!global.history) {
        return;
      }
      var params = new URLSearchParams();
      var cleanQuery = state.query.trim();
      var defaultSort = cleanQuery ? "relevance" : "popular-desc";

      if (cleanQuery) {
        params.set("q", cleanQuery);
      }
      if (state.sort !== defaultSort || state.userExplicitSort) {
        params.set("sort", state.sort);
      }
      if (state.page > 1) {
        params.set("page", String(state.page));
      }
      if (state.activeCharacterId) {
        params.set("character", String(state.activeCharacterId));
      }

      var serialized = params.toString();
      var nextUrl =
        global.location.pathname +
        (serialized ? "?" + serialized : "") +
        (global.location.hash || "");
      var currentUrl =
        global.location.pathname +
        (global.location.search || "") +
        (global.location.hash || "");
      if (nextUrl === currentUrl) {
        return;
      }
      if (replace && typeof global.history.replaceState === "function") {
        var replaceStateData = historyStateData !== undefined ? historyStateData : null;
        if (
          replaceStateData === null &&
          state.activeCharacterId &&
          global.history.state &&
          global.history.state.animatrixModalOwner === MODAL_HISTORY_OWNER
        ) {
          replaceStateData = global.history.state;
        }
        global.history.replaceState(replaceStateData, "", nextUrl);
      } else if (!replace && typeof global.history.pushState === "function") {
        global.history.pushState(
          historyStateData !== undefined ? historyStateData : null,
          "",
          nextUrl
        );
      }
    }

    function syncControlsUi(options) {
      var opts = options || {};
      var hasQuery = Boolean(state.query.trim());
      var hasVisibleInput = Boolean(
        opts.preserveInput && els.searchInput
          ? els.searchInput.value.trim()
          : hasQuery
      );
      if (els.searchInput && !opts.preserveInput && els.searchInput.value !== state.query) {
        els.searchInput.value = state.query;
      }
      if (els.clearBtn) {
        els.clearBtn.hidden = !hasVisibleInput;
      }
      if (relevanceOption) {
        relevanceOption.disabled = !hasQuery;
      }
      if (!hasQuery && state.sort === "relevance") {
        state.sort = "popular-desc";
        state.userExplicitSort = false;
      }
      if (els.sortSelect && els.sortSelect.value !== state.sort) {
        els.sortSelect.value = state.sort;
      }
      if (els.resetBtn) {
        var isNonDefault =
          hasQuery || state.sort !== "popular-desc" || state.page > 1;
        els.resetBtn.hidden = !isNonDefault;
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

    function abortDetailRequest(markAbortedIfLoading) {
      if (markAbortedIfLoading && state.detailStatus === "loading") {
        state.detailStatus = "aborted";
      }
      state.detailSeq += 1;
      if (state.detailController) {
        state.detailController.abort();
        state.detailController = null;
      }
    }

    function updateStatusLine(visibleCount, pageInfo, isLoading) {
      if (!els.countEl) {
        return;
      }
      if (isLoading) {
        els.countEl.textContent = state.query.trim()
          ? 'Searching characters for "' + state.query.trim() + '"...'
          : "Loading popular characters from AniList...";
        return;
      }
      var info = pageInfo && typeof pageInfo === "object" ? pageInfo : {};
      var total = typeof info.total === "number" && info.total >= 0 ? info.total : visibleCount;
      var noun = total === 1 ? "character" : "characters";
      var baseText =
        total > visibleCount
          ? "Showing " + visibleCount + " of " + formatCount(total) + " " + noun
          : formatCount(total) + " " + noun;

      if (state.query.trim()) {
        baseText += ' · Search: "' + state.query.trim() + '"';
      }
      els.countEl.textContent = baseText;
    }

    function renderPagination(pageInfo, visibleCount) {
      if (!els.pagination) {
        return;
      }
      var info = pageInfo && typeof pageInfo === "object" ? pageInfo : {};
      var currentPage =
        typeof info.currentPage === "number" && info.currentPage >= 1
          ? info.currentPage
          : state.page;
      var lastPage =
        typeof info.lastPage === "number" && info.lastPage >= 1
          ? info.lastPage
          : 1;
      var hasPrev = currentPage > 1;
      var hasNext = Boolean(info.hasNextPage) && currentPage < lastPage;

      if ((lastPage <= 1 && !hasPrev && !hasNext) || visibleCount === 0) {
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
        els.totalPagesEl.textContent = String(lastPage);
      }
      if (els.prevBtn) {
        els.prevBtn.disabled = !hasPrev;
      }
      if (els.nextBtn) {
        els.nextBtn.disabled = !hasNext;
      }
    }

    function createCharacterCard(character) {
      var name =
        typeof character.name === "string" && character.name.trim()
          ? character.name.trim()
          : "Unknown Character";
      var imageUrl = isSafeHttpUrl(character.imageUrl) ? character.imageUrl.trim() : "";

      var card = createEl("article", "poster-card");
      if (character.id !== undefined && character.id !== null) {
        card.dataset.characterId = String(character.id);
      }

      var media = createEl("div", "poster-card__media");
      if (imageUrl) {
        var img = document.createElement("img");
        img.className = "poster-card__img";
        img.src = imageUrl;
        img.alt = name + " portrait";
        img.loading = "lazy";
        img.decoding = "async";
        img.addEventListener("error", function () {
          img.replaceWith(createEl("div", "poster-card__placeholder", name));
        });
        media.appendChild(img);
      } else {
        media.appendChild(createEl("div", "poster-card__placeholder", name));
      }
      media.appendChild(createEl("div", "poster-card__scrim"));

      var favCount =
        typeof character.favourites === "number" && Number.isFinite(character.favourites)
          ? character.favourites
          : 0;
      var badges = createEl("div", "poster-card__badges");
      var favBadge = createEl("span", "character-card__favs", "♥ " + formatCount(favCount));
      favBadge.setAttribute("aria-label", formatCount(favCount) + " favorites");
      badges.appendChild(favBadge);
      media.appendChild(badges);

      card.appendChild(media);

      var body = createEl("div", "poster-card__body");
      var heading = createEl("h3", "poster-card__title");
      var selectBtn = createEl("button", "poster-card__link", name);
      selectBtn.type = "button";
      selectBtn.setAttribute("aria-label", "View character profile for " + name);
      selectBtn.addEventListener("click", function () {
        openCharacterModal(character.id, {
          seedName: name,
          pushHistory: true
        });
      });
      heading.appendChild(selectBtn);
      body.appendChild(heading);

      var firstAlt =
        Array.isArray(character.alternatives) &&
        typeof character.alternatives[0] === "string" &&
        character.alternatives[0].trim()
          ? character.alternatives[0].trim()
          : "";
      var subtitleText =
        (typeof character.nameNative === "string" && character.nameNative.trim()) ||
        firstAlt;
      if (subtitleText) {
        body.appendChild(createEl("p", "poster-card__meta", subtitleText));
      }

      var topAnime = Array.isArray(character.topAnime) ? character.topAnime.slice(0, 3) : [];
      if (topAnime.length) {
        var list = createEl("div", "character-card__appearances");
        for (var i = 0; i < topAnime.length; i += 1) {
          var appItem = topAnime[i];
          if (!appItem || typeof appItem !== "object") {
            continue;
          }
          var row = createEl("div", "character-card__appearance");
          var appTitle =
            typeof appItem.title === "string" && appItem.title.trim()
              ? appItem.title.trim()
              : "Anime";
          row.appendChild(createEl("span", "character-card__anime", appTitle));
          if (typeof appItem.role === "string" && appItem.role.trim()) {
            row.appendChild(createEl("span", "character-card__role", appItem.role.trim()));
          }
          list.appendChild(row);
        }
        if (list.childNodes.length) {
          body.appendChild(list);
        }
      }

      card.appendChild(body);
      return card;
    }

    function renderGrid(items, pageInfo) {
      if (!els.grid) {
        return;
      }
      els.grid.removeAttribute("aria-busy");
      els.grid.textContent = "";

      if (!items.length) {
        renderPagination(pageInfo, 0);
        var hasQuery = Boolean(state.query.trim());
        els.grid.appendChild(
          ui.createEmptyState({
            title: hasQuery ? "No matching characters found" : "No characters returned",
            message: hasQuery
              ? 'No characters matched "' + state.query.trim() + '". Try another name or clear your search.'
              : "AniList did not return any characters for this page.",
            actionLabel: hasQuery ? "Clear Search" : "Back to Page 1",
            onAction: resetAllFilters
          })
        );
        return;
      }

      var grid = createEl("div", "poster-grid");
      var fragment = document.createDocumentFragment();
      for (var i = 0; i < items.length; i += 1) {
        var item = items[i];
        if (item && typeof item === "object" && !Array.isArray(item)) {
          fragment.appendChild(createCharacterCard(item));
        }
      }
      grid.appendChild(fragment);
      els.grid.appendChild(grid);
      renderPagination(pageInfo, items.length);
    }

    function loadCharacters(options) {
      if (destroyed || state.isPageLeaving || !els.grid) {
        return;
      }

      syncControlsUi(options);
      abortListRequest(false);
      var reqSeq = state.listSeq;
      var controller = typeof AbortController === "function" ? new AbortController() : null;
      state.listController = controller;
      state.listStatus = "loading";

      updateStatusLine(0, null, true);
      if (els.pagination) {
        els.pagination.hidden = true;
      }
      ui.renderSkeletonGrid(els.grid, DEFAULT_PER_PAGE, "Loading anime characters...");

      var cleanQuery = state.query.trim();
      var isSearching = Boolean(cleanQuery) || state.sort !== "popular-desc";
      var promise = isSearching
        ? api.searchCharacters({
            q: cleanQuery,
            sort: state.sort,
            page: state.page,
            perPage: DEFAULT_PER_PAGE,
            signal: controller ? controller.signal : null
          })
        : api.getPopularCharacters({
            page: state.page,
            perPage: DEFAULT_PER_PAGE,
            signal: controller ? controller.signal : null
          });

      promise
        .then(function (payload) {
          if (destroyed || state.isPageLeaving || reqSeq !== state.listSeq) {
            return;
          }
          state.listController = null;
          state.listStatus = "loaded";

          var data = payload && payload.data && typeof payload.data === "object" ? payload.data : {};
          var items = Array.isArray(data.items) ? data.items : [];
          var pageInfo =
            payload && payload.meta && payload.meta.pageInfo && typeof payload.meta.pageInfo === "object"
              ? payload.meta.pageInfo
              : null;

          state.items = items;
          state.pageInfo = pageInfo;
          updateStatusLine(items.length, pageInfo, false);
          renderGrid(items, pageInfo);
        })
        .catch(function (err) {
          if (err && err.isAborted) {
            return;
          }
          if (destroyed || state.isPageLeaving || reqSeq !== state.listSeq) {
            return;
          }
          state.listController = null;
          state.listStatus = "error";

          if (els.countEl) {
            els.countEl.textContent = "Characters unavailable";
          }
          if (els.pagination) {
            els.pagination.hidden = true;
          }

          ui.renderState(
            els.grid,
            ui.createErrorState({
              title: err && err.status === 429 ? "Rate limit reached" : "Unable to load characters",
              message: formatApiError(err, "Could not fetch character data from AniList right now."),
              retryLabel: "Try Again",
              onRetry: function () {
                loadCharacters();
              }
            })
          );
        });
    }

    function setModalTitle(titleText) {
      if (!modalSession.ref || !modalSession.ref.dialog) {
        return;
      }
      var titleEl = modalSession.ref.dialog.querySelector(".modal__title");
      if (titleEl) {
        titleEl.textContent = titleText;
      }
    }

    function renderCharacterDetailBody(container, character) {
      container.textContent = "";

      var root = createEl("div", "character-modal");
      var hero = createEl("div", "character-modal__hero");

      var portraitWrap = createEl("div", "character-modal__portrait");
      var imageUrl = isSafeHttpUrl(character.imageUrl) ? character.imageUrl.trim() : "";
      var charName =
        typeof character.name === "string" && character.name.trim()
          ? character.name.trim()
          : "Unknown Character";

      if (imageUrl) {
        var img = document.createElement("img");
        img.className = "character-modal__img";
        img.src = imageUrl;
        img.alt = charName + " portrait";
        img.decoding = "async";
        img.addEventListener("error", function () {
          img.replaceWith(createEl("div", "character-modal__placeholder", charName));
        });
        portraitWrap.appendChild(img);
      } else {
        portraitWrap.appendChild(createEl("div", "character-modal__placeholder", charName));
      }
      hero.appendChild(portraitWrap);

      var summary = createEl("div", "character-modal__summary");
      if (typeof character.nameNative === "string" && character.nameNative.trim()) {
        summary.appendChild(createEl("p", "character-modal__native", character.nameNative.trim()));
      }

      var facts = createEl("div", "character-modal__facts");
      var favCount =
        typeof character.favourites === "number" && Number.isFinite(character.favourites)
          ? character.favourites
          : 0;
      facts.appendChild(
        ui.createGenreBadge("♥ " + formatCount(favCount) + " Favorites", { variant: "sakura" })
      );
      if (typeof character.gender === "string" && character.gender.trim()) {
        facts.appendChild(ui.createGenreBadge("Gender: " + character.gender.trim(), { variant: "cyan" }));
      }
      if (typeof character.age === "string" && character.age.trim()) {
        facts.appendChild(ui.createGenreBadge("Age: " + character.age.trim(), { variant: "violet" }));
      }
      var bday = formatBirthday(character.dateOfBirth);
      if (bday) {
        facts.appendChild(ui.createGenreBadge("Birthday: " + bday));
      }
      summary.appendChild(facts);

      if (Array.isArray(character.alternatives) && character.alternatives.length) {
        var altsWrap = createEl("div", "character-modal__alts");
        for (var a = 0; a < character.alternatives.length; a += 1) {
          if (typeof character.alternatives[a] === "string" && character.alternatives[a].trim()) {
            altsWrap.appendChild(ui.createGenreBadge(character.alternatives[a].trim()));
          }
        }
        if (altsWrap.childNodes.length) {
          summary.appendChild(altsWrap);
        }
      }

      var bioText =
        typeof character.description === "string" && character.description.trim()
          ? character.description.trim()
          : "No biography available.";
      summary.appendChild(createEl("p", "character-modal__bio", bioText));

      if (isSafeHttpUrl(character.siteUrl)) {
        var linkRow = createEl("div", "spotlight-banner__actions");
        var anilistLink = createEl("a", "btn btn--primary btn--sm", "View on AniList");
        anilistLink.href = character.siteUrl.trim();
        anilistLink.target = "_blank";
        anilistLink.rel = "noopener noreferrer";
        linkRow.appendChild(anilistLink);
        summary.appendChild(linkRow);
      }

      hero.appendChild(summary);
      root.appendChild(hero);

      var appSection = createEl("section");
      appSection.appendChild(createEl("h3", "character-modal__section-title", "Anime Appearances & Voice Cast"));

      var appearances = Array.isArray(character.appearances) ? character.appearances : [];
      if (!appearances.length) {
        appSection.appendChild(
          createEl("p", "character-modal__empty", "No public anime appearances listed.")
        );
        root.appendChild(appSection);
        container.appendChild(root);
        return;
      }

      var appList = createEl("div", "character-modal__appearances");
      for (var i = 0; i < appearances.length; i += 1) {
        var item = appearances[i];
        if (!item || typeof item !== "object") {
          continue;
        }
        var anime = item.anime && typeof item.anime === "object" ? item.anime : {};
        var animeTitle =
          typeof anime.title === "string" && anime.title.trim()
            ? anime.title.trim()
            : "Untitled Anime";

        var card = createEl("article", "character-modal__appearance");
        var animeRow = createEl("div", "character-modal__anime-row");

        var posterBox = createEl("div", "character-modal__anime-poster");
        var posterUrl = isSafeHttpUrl(anime.posterUrl) ? anime.posterUrl.trim() : "";
        if (posterUrl) {
          var animeImg = document.createElement("img");
          animeImg.src = posterUrl;
          animeImg.alt = animeTitle + " poster";
          animeImg.loading = "lazy";
          animeImg.decoding = "async";
          attachImageFallback(animeImg, "character-modal__anime-placeholder", animeTitle);
          posterBox.appendChild(animeImg);
        } else {
          posterBox.appendChild(createEl("div", "character-modal__anime-placeholder", animeTitle));
        }
        animeRow.appendChild(posterBox);

        var animeInfo = createEl("div", "character-modal__anime-info");
        if (isSafeHttpUrl(anime.siteUrl)) {
          var titleLink = createEl("a", "character-modal__anime-title", animeTitle);
          titleLink.href = anime.siteUrl.trim();
          titleLink.target = "_blank";
          titleLink.rel = "noopener noreferrer";
          animeInfo.appendChild(titleLink);
        } else {
          animeInfo.appendChild(createEl("span", "character-modal__anime-title", animeTitle));
        }

        var metaRow = createEl("div", "character-modal__anime-meta");
        if (typeof item.role === "string" && item.role.trim()) {
          metaRow.appendChild(ui.createGenreBadge(item.role.trim(), { variant: "cyan" }));
        }
        var metaParts = [];
        if (typeof anime.format === "string" && anime.format.trim()) {
          metaParts.push(anime.format.trim());
        }
        if (
          (typeof anime.year === "number" && Number.isFinite(anime.year) && anime.year > 0) ||
          (typeof anime.year === "string" && anime.year.trim())
        ) {
          metaParts.push(String(anime.year).trim());
        }
        if (typeof anime.episodes === "number" && Number.isFinite(anime.episodes) && anime.episodes > 0) {
          metaParts.push(anime.episodes + (anime.episodes === 1 ? " Ep" : " Eps"));
        }
        if (typeof anime.score === "number" && Number.isFinite(anime.score)) {
          metaParts.push("Score " + anime.score.toFixed(1));
        }
        if (metaParts.length) {
          metaRow.appendChild(createEl("span", null, metaParts.join(" · ")));
        }
        animeInfo.appendChild(metaRow);
        animeRow.appendChild(animeInfo);
        card.appendChild(animeRow);

        var actors = Array.isArray(item.voiceActors) ? item.voiceActors : [];
        if (actors.length) {
          var vaList = createEl("div", "character-modal__va-list");
          for (var j = 0; j < actors.length; j += 1) {
            var va = actors[j];
            if (!va || typeof va !== "object") {
              continue;
            }
            var vaName =
              typeof va.name === "string" && va.name.trim() ? va.name.trim() : "Unknown Voice Actor";

            var vaCard = createEl("div", "character-modal__va");
            var avatarBox = createEl("div", "character-modal__va-avatar");
            var vaImgUrl = isSafeHttpUrl(va.imageUrl) ? va.imageUrl.trim() : "";
            if (vaImgUrl) {
              var vaImg = document.createElement("img");
              vaImg.src = vaImgUrl;
              vaImg.alt = vaName + " portrait";
              vaImg.loading = "lazy";
              vaImg.decoding = "async";
              attachImageFallback(
                vaImg,
                "character-modal__va-placeholder",
                vaName.charAt(0).toUpperCase()
              );
              avatarBox.appendChild(vaImg);
            } else {
              avatarBox.appendChild(
                createEl("div", "character-modal__va-placeholder", vaName.charAt(0).toUpperCase())
              );
            }
            vaCard.appendChild(avatarBox);

            var vaMeta = createEl("div", "character-modal__va-meta");
            if (isSafeHttpUrl(va.siteUrl)) {
              var vaLink = createEl("a", "character-modal__va-name", vaName);
              vaLink.href = va.siteUrl.trim();
              vaLink.target = "_blank";
              vaLink.rel = "noopener noreferrer";
              vaMeta.appendChild(vaLink);
            } else {
              vaMeta.appendChild(createEl("span", "character-modal__va-name", vaName));
            }

            var vaSubParts = [];
            if (typeof va.language === "string" && va.language.trim()) {
              vaSubParts.push(va.language.trim());
            }
            if (typeof va.nameNative === "string" && va.nameNative.trim()) {
              vaSubParts.push(va.nameNative.trim());
            }
            if (typeof va.roleNotes === "string" && va.roleNotes.trim()) {
              vaSubParts.push(va.roleNotes.trim());
            }
            if (vaSubParts.length) {
              vaMeta.appendChild(createEl("span", "character-modal__va-sub", vaSubParts.join(" · ")));
            }
            vaCard.appendChild(vaMeta);
            vaList.appendChild(vaCard);
          }
          if (vaList.childNodes.length) {
            card.appendChild(vaList);
          }
        } else {
          card.appendChild(
            createEl("p", "character-modal__empty", "Voice actor credits unavailable.")
          );
        }

        appList.appendChild(card);
      }

      appSection.appendChild(appList);
      root.appendChild(appSection);
      container.appendChild(root);
    }

    function fetchCharacterDetail(characterId) {
      if (destroyed || state.isPageLeaving || !modalSession.ref) {
        return;
      }

      abortDetailRequest(false);
      var reqSeq = state.detailSeq;
      var controller = typeof AbortController === "function" ? new AbortController() : null;
      state.detailController = controller;
      state.detailStatus = "loading";

      modalSession.ref.body.textContent = "";
      modalSession.ref.body.appendChild(
        ui.createLoadingState({
          title: "Loading character profile",
          message: "Fetching biography, anime appearances, and voice cast..."
        })
      );

      api
        .getCharacterById(characterId, { signal: controller ? controller.signal : null })
        .then(function (payload) {
          if (destroyed || state.isPageLeaving || reqSeq !== state.detailSeq || !modalSession.ref) {
            return;
          }
          state.detailController = null;
          state.detailStatus = "loaded";

          var character =
            payload && payload.data && payload.data.character && typeof payload.data.character === "object"
              ? payload.data.character
              : null;
          if (!character) {
            modalSession.ref.body.textContent = "";
            modalSession.ref.body.appendChild(
              ui.createEmptyState({
                title: "Character details unavailable",
                message: "AniList did not return details for this character."
              })
            );
            return;
          }

          var titleName =
            typeof character.name === "string" && character.name.trim()
              ? character.name.trim()
              : "Character Profile";
          setModalTitle(titleName);
          renderCharacterDetailBody(modalSession.ref.body, character);
        })
        .catch(function (err) {
          if (err && err.isAborted) {
            return;
          }
          if (destroyed || state.isPageLeaving || reqSeq !== state.detailSeq || !modalSession.ref) {
            return;
          }
          state.detailController = null;
          state.detailStatus = "error";

          var isNotFound = Boolean(err && (err.status === 404 || err.code === "NOT_FOUND"));
          var isValidation = Boolean(err && (err.status === 400 || err.code === "VALIDATION_ERROR"));
          modalSession.ref.body.textContent = "";
          modalSession.ref.body.appendChild(
            ui.createErrorState({
              title: isNotFound
                ? "Character not found"
                : isValidation
                  ? "Invalid character ID"
                  : err && err.status === 429
                    ? "Rate limit reached"
                    : "Unable to load character",
              message: formatApiError(err, "Could not fetch character profile from AniList."),
              retryLabel: isNotFound || isValidation ? null : "Try Again",
              onRetry: isNotFound || isValidation
                ? null
                : function () {
                    fetchCharacterDetail(characterId);
                  }
            })
          );
        });
    }

    function closeCharacterModal(options) {
      var opts = options || {};
      var closingId = state.activeCharacterId;
      abortDetailRequest(false);
      state.detailStatus = "idle";
      state.activeCharacterId = null;
      modalSession.pushedHistory = false;
      modalSession.currentEntrySeq = null;
      modalSession.activeHistoryState = null;
      if (modalSession.ref) {
        modalSession.suppressUrlCleanup = opts.updateUrl === false;
        modalSession.ref = null;
        if (typeof ui.modal.isOpen === "function" && ui.modal.isOpen()) {
          ui.modal.close(opts.restoreFocus !== false);
        }
        modalSession.suppressUrlCleanup = false;
      }
      if (opts.restoreFocus !== false) {
        restoreCardFocusIfLost(closingId);
      }
      if (opts.updateUrl !== false) {
        syncUrlState(true, null);
      }
    }

    function openCharacterModal(characterId, options) {
      var opts = options || {};
      if (destroyed || state.isPageLeaving) {
        return;
      }
      var cleanId = parsePositiveInt(characterId);
      if (!cleanId) {
        return;
      }

      clearSearchTimer();

      var hadOpenModal = Boolean(modalSession.ref);
      if (modalSession.ref) {
        modalSession.suppressUrlCleanup = true;
        modalSession.ref = null;
        modalSession.pushedHistory = false;
        modalSession.currentEntrySeq = null;
        modalSession.activeHistoryState = null;
        if (typeof ui.modal.isOpen === "function" && ui.modal.isOpen()) {
          ui.modal.close(false);
        }
        modalSession.suppressUrlCleanup = false;
      }

      if (opts.fromHistory || hadOpenModal) {
        focusCardTrigger(cleanId);
      }

      var historyState =
        global.history && global.history.state && typeof global.history.state === "object"
          ? global.history.state
          : null;
      var resolvedSeedName =
        opts.seedName ||
        (historyState &&
          historyState.characterId === cleanId &&
          typeof historyState.seedName === "string" &&
          historyState.seedName.trim()) ||
        "Character Profile";

      var nextEntrySeq = null;
      var nextHistoryState = null;
      var pendingBack = modalSession.pendingBack;
      var shouldReplacePendingEntry = false;

      if (opts.pushHistory) {
        nextEntrySeq = ++modalEntryCounter;
        var returnUrl = getCurrentRelativeUrl();
        var returnEntrySeq =
          historyState && typeof historyState.modalEntrySeq === "number"
            ? historyState.modalEntrySeq
            : null;

        if (pendingBack) {
          shouldReplacePendingEntry = Boolean(
            historyState &&
              historyState.animatrixModalOwner === MODAL_HISTORY_OWNER &&
              historyState.modalEntrySeq === pendingBack.closingEntrySeq
          );
          if (shouldReplacePendingEntry) {
            returnUrl = pendingBack.returnUrl;
            returnEntrySeq = pendingBack.returnEntrySeq;
          }
          pendingBack.supersededBySeq = nextEntrySeq;
          pendingBack.usedReplace = shouldReplacePendingEntry;
        }

        nextHistoryState = {
          animatrixModalOwner: MODAL_HISTORY_OWNER,
          modalEntrySeq: nextEntrySeq,
          characterId: cleanId,
          seedName: resolvedSeedName,
          returnUrl: returnUrl,
          returnEntrySeq: returnEntrySeq
        };
      } else if (
        historyState &&
        historyState.animatrixModalOwner === MODAL_HISTORY_OWNER &&
        historyState.characterId === cleanId
      ) {
        nextEntrySeq =
          typeof historyState.modalEntrySeq === "number" ? historyState.modalEntrySeq : null;
        nextHistoryState = historyState;
      }

      state.activeCharacterId = cleanId;
      modalSession.pushedHistory = Boolean(opts.pushHistory);
      modalSession.currentEntrySeq = nextEntrySeq;
      modalSession.activeHistoryState = nextHistoryState;

      if (opts.pushHistory) {
        syncUrlState(shouldReplacePendingEntry, nextHistoryState);
      }

      modalSession.ref = ui.modal.open({
        title: resolvedSeedName,
        content: ui.createLoadingState({
          title: "Loading character profile",
          message: "Fetching biography, anime appearances, and voice cast..."
        }),
        size: "lg",
        actions: [
          {
            label: "Close",
            variant: "secondary"
          }
        ],
        onClose: function () {
          var skipUrl = modalSession.suppressUrlCleanup;
          var shouldGoBack = hasOwnedModalHistoryEntry();
          var closingId = state.activeCharacterId;
          var closingSeq = modalSession.currentEntrySeq;
          var closingState = modalSession.activeHistoryState;
          var activePendingBack = modalSession.pendingBack;
          var backAlreadyQueuedForThisEntry = Boolean(
            activePendingBack &&
              closingSeq !== null &&
              activePendingBack.supersededBySeq === closingSeq &&
              activePendingBack.usedReplace
          );

          modalSession.suppressUrlCleanup = false;
          modalSession.pushedHistory = false;
          modalSession.currentEntrySeq = null;
          modalSession.activeHistoryState = null;
          abortDetailRequest(false);
          state.detailStatus = "idle";
          modalSession.ref = null;
          state.activeCharacterId = null;

          if (!skipUrl) {
            restoreCardFocusIfLost(closingId);
          }

          if (!skipUrl && !destroyed && !state.isPageLeaving) {
            if (backAlreadyQueuedForThisEntry) {
              activePendingBack.closingEntrySeq = closingSeq;
              activePendingBack.closingCharacterId = closingId;
              activePendingBack.supersededBySeq = null;
              activePendingBack.usedReplace = false;
            } else if (shouldGoBack && global.history && typeof global.history.back === "function") {
              modalSession.pendingBack = {
                closingEntrySeq: closingSeq,
                closingCharacterId: closingId,
                returnUrl:
                  closingState && typeof closingState.returnUrl === "string"
                    ? closingState.returnUrl
                    : null,
                returnEntrySeq:
                  closingState && typeof closingState.returnEntrySeq === "number"
                    ? closingState.returnEntrySeq
                    : null,
                supersededBySeq: null,
                usedReplace: false
              };
              global.history.back();
            } else {
              syncUrlState(true, null);
            }
          }
        }
      });

      fetchCharacterDetail(cleanId);
    }

    function applyQueryChange(nextQuery, options) {
      var opts = options || {};
      var cleaned = String(nextQuery || "").trim().slice(0, 80);
      var prevTrimmed = state.query.trim();

      state.query = cleaned;
      if (cleaned && !prevTrimmed && !state.userExplicitSort) {
        state.sort = "relevance";
      } else if (!cleaned && prevTrimmed) {
        if (!state.userExplicitSort || state.sort === "relevance") {
          state.sort = "popular-desc";
          state.userExplicitSort = false;
        }
      }

      state.page = 1;
      syncControlsUi({ preserveInput: Boolean(opts.preserveInput) });
      syncUrlState(Boolean(opts.replaceUrl));
      loadCharacters({ preserveInput: Boolean(opts.preserveInput) });
    }

    function applySortChange(nextSort) {
      if (VALID_SORTS.indexOf(nextSort) === -1 || nextSort === state.sort) {
        return;
      }
      if (!state.query.trim() && nextSort === "relevance") {
        return;
      }
      state.sort = nextSort;
      state.userExplicitSort = true;
      state.page = 1;
      syncControlsUi();
      syncUrlState(false);
      loadCharacters();
    }

    function applyPageChange(nextPage) {
      if (!Number.isInteger(nextPage) || nextPage < 1 || nextPage === state.page) {
        return;
      }
      state.page = nextPage;
      syncControlsUi();
      syncUrlState(false);
      loadCharacters();
      if (els.grid && typeof els.grid.scrollIntoView === "function") {
        var reducedMotionQuery =
          typeof global.matchMedia === "function"
            ? global.matchMedia("(prefers-reduced-motion: reduce)")
            : null;
        var prefersReducedMotion = Boolean(reducedMotionQuery && reducedMotionQuery.matches);
        els.grid.scrollIntoView({
          behavior: prefersReducedMotion ? "auto" : "smooth",
          block: "start"
        });
      }
    }

    function resetAllFilters() {
      clearSearchTimer();
      var hadChanges =
        Boolean(state.query.trim()) || state.sort !== "popular-desc" || state.page !== 1;
      state.query = "";
      state.sort = "popular-desc";
      state.userExplicitSort = false;
      state.page = 1;
      syncControlsUi();
      syncUrlState(!hadChanges);
      loadCharacters();
    }

    function bindEvents() {
      if (els.searchForm) {
        registerListener(els.searchForm, "submit", function (event) {
          event.preventDefault();
          clearSearchTimer();
          var val = els.searchInput ? els.searchInput.value.trim() : "";
          if (state.query.trim() === val && state.listStatus === "loaded") {
            return;
          }
          applyQueryChange(val, { replaceUrl: false });
        });
      }

      if (els.searchInput) {
        registerListener(els.searchInput, "input", function () {
          clearSearchTimer();
          var rawVal = els.searchInput.value;
          var trimmed = rawVal.trim().slice(0, 80);
          if (els.clearBtn) {
            els.clearBtn.hidden = !trimmed;
          }
          searchTimer = setTimeout(function () {
            searchTimer = null;
            if (destroyed || state.isPageLeaving) {
              return;
            }
            var currentTrimmed = els.searchInput ? els.searchInput.value.trim().slice(0, 80) : trimmed;
            if (currentTrimmed === state.query.trim() && state.listStatus !== "idle") {
              return;
            }
            applyQueryChange(currentTrimmed, { replaceUrl: true, preserveInput: true });
          }, SEARCH_DEBOUNCE_MS);
        });
      }

      if (els.clearBtn) {
        registerListener(els.clearBtn, "click", function () {
          clearSearchTimer();
          applyQueryChange("", { replaceUrl: false });
          if (els.searchInput) {
            els.searchInput.focus();
          }
        });
      }

      if (els.sortSelect) {
        registerListener(els.sortSelect, "change", function () {
          applySortChange(els.sortSelect.value);
        });
      }

      if (els.resetBtn) {
        registerListener(els.resetBtn, "click", resetAllFilters);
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
          var lastPage =
            state.pageInfo && typeof state.pageInfo.lastPage === "number"
              ? state.pageInfo.lastPage
              : 1;
          if (state.page < lastPage) {
            applyPageChange(state.page + 1);
          }
        });
      }

      registerListener(global, "popstate", function (event) {
        if (destroyed) {
          return;
        }
        clearSearchTimer();
        var next = readUrlState();
        var pendingBack = modalSession.pendingBack;
        var listChanged =
          next.query !== state.query.trim() ||
          next.sort !== state.sort ||
          next.page !== state.page;

        if (
          pendingBack &&
          pendingBack.supersededBySeq !== null &&
          pendingBack.supersededBySeq === modalSession.currentEntrySeq
        ) {
          var currentUrl = getCurrentRelativeUrl();
          var eventState =
            event && event.state && typeof event.state === "object" ? event.state : null;
          var eventSeq =
            eventState && typeof eventState.modalEntrySeq === "number"
              ? eventState.modalEntrySeq
              : null;
          var matchesExpectedReturn =
            (pendingBack.returnUrl !== null &&
              currentUrl === pendingBack.returnUrl &&
              eventSeq === pendingBack.returnEntrySeq) ||
            (eventSeq !== null &&
              pendingBack.closingEntrySeq !== null &&
              eventSeq === pendingBack.closingEntrySeq);

          modalSession.pendingBack = null;

          if (next.characterId === state.activeCharacterId && !listChanged) {
            return;
          }

          if (matchesExpectedReturn && modalSession.ref && state.activeCharacterId) {
            syncUrlState(
              eventSeq !== null && eventSeq === pendingBack.closingEntrySeq,
              modalSession.activeHistoryState
            );
            return;
          }
        } else {
          modalSession.pendingBack = null;
        }

        state.query = next.query;
        state.sort = next.sort;
        state.userExplicitSort = next.userExplicitSort;
        state.page = next.page;
        syncControlsUi({ preserveInput: !listChanged });

        if (listChanged) {
          loadCharacters();
        }

        if (next.characterId && next.characterId !== state.activeCharacterId) {
          openCharacterModal(next.characterId, { pushHistory: false, fromHistory: true });
        } else if (!next.characterId && modalSession.ref) {
          closeCharacterModal({ updateUrl: false, restoreFocus: true });
        }
      });

      registerListener(global, "pagehide", function (event) {
        state.isPageLeaving = true;
        clearSearchTimer();
        if (event && event.persisted) {
          abortListRequest(true);
          abortDetailRequest(true);
          return;
        }
        destroyController();
      });

      registerListener(global, "pageshow", function (event) {
        state.isPageLeaving = false;
        if (destroyed || !event || !event.persisted) {
          return;
        }
        if (state.listStatus === "aborted" || state.listStatus === "idle") {
          loadCharacters();
        }
        if (state.activeCharacterId && modalSession.ref && state.detailStatus === "aborted") {
          fetchCharacterDetail(state.activeCharacterId);
        }
      });
    }

    function destroyController() {
      if (destroyed) {
        return;
      }
      destroyed = true;
      clearSearchTimer();
      abortListRequest(false);
      closeCharacterModal({ updateUrl: false, restoreFocus: false });
      for (var i = 0; i < cleanupTasks.length; i += 1) {
        if (typeof cleanupTasks[i] === "function") {
          cleanupTasks[i]();
        }
      }
      cleanupTasks = [];
    }

    var initial = readUrlState();
    state.query = initial.query;
    state.sort = initial.sort;
    state.userExplicitSort = initial.userExplicitSort;
    state.page = initial.page;
    state.activeCharacterId = initial.characterId;

    bindEvents();
    syncControlsUi();
    syncUrlState(true);
    loadCharacters();

    if (initial.characterId) {
      openCharacterModal(initial.characterId, { pushHistory: false });
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initCharactersPage, { once: true });
  } else {
    initCharactersPage();
  }
})(window);
