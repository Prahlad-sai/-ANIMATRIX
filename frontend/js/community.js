/*
  ANIMATRIX — Community Hub controller
  Phase 5, step 5.4c. Manages URL-synced tabs, filters, AniList anime picker,
  discussions/reviews feeds, pagination, comments modal lifecycle, My Activity,
  auth state synchronization, and topbar search integration.
  Uses window.AnimatrixAPI, window.AnimatrixAuth, window.AnimatrixUI, and
  window.AnimatrixCommunityUI. Safe DOM APIs only; zero innerHTML.
*/
(function (global) {
  "use strict";

  var DEFAULT_PER_PAGE = 12;
  var ANIME_SEARCH_PER_PAGE = 8;
  var ANIME_SEARCH_DEBOUNCE_MS = 250;
  var ACTIVITY_LIMIT = 10;
  var VALID_TABS = ["posts", "reviews", "activity"];
  var VALID_SORTS = ["newest", "popular"];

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

  function filterObjectItems(list) {
    if (!Array.isArray(list)) {
      return [];
    }
    var result = [];
    for (var i = 0; i < list.length; i += 1) {
      var item = list[i];
      if (item && typeof item === "object" && !Array.isArray(item)) {
        result.push(item);
      }
    }
    return result;
  }

  function formatAnimeOptionMeta(anime) {
    var parts = [];
    if (anime.format) {
      parts.push(anime.format);
    }
    if (anime.year) {
      parts.push(String(anime.year));
    }
    if (typeof anime.score === "number") {
      parts.push("Score " + anime.score);
    }
    return parts.join(" · ");
  }

  function getAuthUserId(auth) {
    if (!auth || typeof auth.isAuthenticated !== "function" || !auth.isAuthenticated()) {
      return null;
    }
    var user = typeof auth.getUser === "function" ? auth.getUser() : null;
    return user && user.id ? user.id : null;
  }

  function buildAuthStatusFallback(auth) {
    if (!auth || typeof auth.isAuthenticated !== "function") {
      return "guest";
    }
    return auth.isAuthenticated() ? "authenticated" : "guest";
  }

  function initCommunityHub() {
    if (initialized || destroyed) {
      return;
    }

    var api = global.AnimatrixAPI;
    var auth = global.AnimatrixAuth;
    var ui = global.AnimatrixUI;
    var communityUi = global.AnimatrixCommunityUI;

    if (!api || !auth || !ui || !communityUi) {
      return;
    }

    var els = {
      searchForm: document.querySelector("[data-search]"),
      searchInput: document.getElementById("anime-search"),
      shellMessage: document.querySelector("[data-shell-message]"),
      newPostBtn: document.getElementById("community-new-post-btn"),
      writeReviewBtn: document.getElementById("community-write-review-btn"),
      tabsRoot: document.getElementById("community-tabs"),
      tabPosts: document.getElementById("community-tab-posts"),
      tabReviews: document.getElementById("community-tab-reviews"),
      tabActivity: document.getElementById("community-tab-activity"),
      panelFeed: document.getElementById("community-panel-feed"),
      panelActivity: document.getElementById("community-panel-activity"),
      toolbar: document.getElementById("community-toolbar"),
      categoryRow: document.getElementById("community-category-row"),
      categoryChips: document.getElementById("community-category-chips"),
      animePicker: document.getElementById("community-anime-picker"),
      animeInput: document.getElementById("community-anime-filter-input"),
      animeDropdown: document.getElementById("community-anime-picker-dropdown"),
      sortSelect: document.getElementById("community-sort-select"),
      resetFiltersBtn: document.getElementById("community-reset-filters-btn"),
      activeAnimeChip: document.getElementById("community-active-anime-chip"),
      activeAnimeLabel: document.getElementById("community-active-anime-label"),
      clearAnimeBtn: document.getElementById("community-clear-anime-btn"),
      feedStatus: document.getElementById("community-feed-status"),
      feed: document.getElementById("community-feed"),
      pagination: document.getElementById("community-pagination"),
      activityState: document.getElementById("community-activity-state"),
      activityContent: document.getElementById("community-activity-content"),
      statPosts: document.getElementById("activity-stat-posts"),
      statReviews: document.getElementById("activity-stat-reviews"),
      statComments: document.getElementById("activity-stat-comments"),
      statReactions: document.getElementById("activity-stat-reactions"),
      activityPosts: document.getElementById("community-activity-posts"),
      activityReviews: document.getElementById("community-activity-reviews"),
      activityComments: document.getElementById("community-activity-comments"),
      commentsModalHost: document.getElementById("community-comments-modal-host"),
      commentsModalBody: document.getElementById("community-comments-modal-body"),
      commentsContext: document.getElementById("community-comments-context"),
      commentsThread: document.getElementById("community-comments-thread")
    };

    if (!els.tabsRoot || !els.feed || !els.panelFeed || !els.panelActivity) {
      return;
    }

    initialized = true;

    var validCategories = {};
    var categorySpecs = Array.isArray(communityUi.POST_CATEGORIES) ? communityUi.POST_CATEGORIES : [];
    for (var c = 0; c < categorySpecs.length; c += 1) {
      validCategories[categorySpecs[c].value] = true;
    }

    var state = {
      tab: "posts",
      category: "",
      sort: "newest",
      anilistId: null,
      animeTitle: "",
      page: 1,
      authStatus: "loading",
      authReason: "",
      viewerId: getAuthUserId(auth),
      activityStale: true,
      activityLoadedUserId: null,
      renderedCards: {}
    };

    var asyncChannels = {
      feedSeq: 0,
      feedController: null,
      activitySeq: 0,
      activityController: null,
      animeSearchSeq: 0,
      animeSearchController: null,
      animeLookupSeq: 0,
      animeLookupController: null
    };

    var pickerState = {
      timerId: null,
      isOpen: false,
      options: [],
      activeIndex: -1
    };

    var modalSession = {
      ref: null,
      threadHandle: null,
      targetType: null,
      item: null,
      observer: null,
      reopenTimerId: null
    };

    var cleanupTasks = [];

    function registerListener(target, type, handler, options) {
      if (!target || typeof target.addEventListener !== "function") {
        return;
      }
      target.addEventListener(type, handler, options);
      cleanupTasks.push(function () {
        target.removeEventListener(type, handler, options);
      });
    }

    function abortChannel(controllerKey, seqKey) {
      if (seqKey) {
        asyncChannels[seqKey] += 1;
      }
      if (asyncChannels[controllerKey]) {
        asyncChannels[controllerKey].abort();
        asyncChannels[controllerKey] = null;
      }
    }

    function newController() {
      return typeof AbortController === "function" ? new AbortController() : null;
    }

    /* ======================================================================
       URL State Synchronization
       ====================================================================== */

    function readUrlState() {
      var params = new URLSearchParams(global.location.search || "");
      var rawTab = (params.get("tab") || "posts").trim().toLowerCase();
      var tab = VALID_TABS.indexOf(rawTab) !== -1 ? rawTab : "posts";

      var rawCategory = (params.get("category") || "").trim().toLowerCase();
      var category = tab === "posts" && validCategories[rawCategory] ? rawCategory : "";

      var rawSort = (params.get("sort") || "newest").trim().toLowerCase();
      var sort = VALID_SORTS.indexOf(rawSort) !== -1 ? rawSort : "newest";

      var rawAnime = params.get("anilistId");
      if (rawAnime === null) {
        rawAnime = params.get("animeId");
      }
      var anilistId = parsePositiveInt(rawAnime);
      var page = parsePositiveInt(params.get("page")) || 1;

      return {
        tab: tab,
        category: category,
        sort: sort,
        anilistId: anilistId,
        page: page
      };
    }

    function buildUrlSearch() {
      var params = new URLSearchParams();
      if (state.tab !== "posts") {
        params.set("tab", state.tab);
      }
      if (state.tab === "posts" && state.category) {
        params.set("category", state.category);
      }
      if (state.tab !== "activity" && state.sort !== "newest") {
        params.set("sort", state.sort);
      }
      if (state.tab !== "activity" && state.anilistId) {
        params.set("anilistId", String(state.anilistId));
      }
      if (state.tab !== "activity" && state.page > 1) {
        params.set("page", String(state.page));
      }
      var serialized = params.toString();
      return global.location.pathname + (serialized ? "?" + serialized : "") + (global.location.hash || "");
    }

    function syncUrlState(replace) {
      if (!global.history) {
        return;
      }
      var nextUrl = buildUrlSearch();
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

    /* ======================================================================
       Tabs & Filter Controls
       ====================================================================== */

    var tabButtons = [
      { key: "posts", el: els.tabPosts },
      { key: "reviews", el: els.tabReviews },
      { key: "activity", el: els.tabActivity }
    ];

    function syncTabsUi(shouldFocus) {
      for (var i = 0; i < tabButtons.length; i += 1) {
        var entry = tabButtons[i];
        if (!entry.el) {
          continue;
        }
        var active = entry.key === state.tab;
        entry.el.setAttribute("aria-selected", active ? "true" : "false");
        entry.el.setAttribute("tabindex", active ? "0" : "-1");
        entry.el.classList.toggle("is-active", active);
        if (shouldFocus && active) {
          entry.el.focus();
        }
      }

      if (state.tab === "activity") {
        els.panelFeed.hidden = true;
        els.panelActivity.hidden = false;
      } else {
        els.panelFeed.hidden = false;
        els.panelActivity.hidden = true;
        els.panelFeed.setAttribute(
          "aria-labelledby",
          state.tab === "reviews" ? "community-tab-reviews" : "community-tab-posts"
        );
      }

      if (els.categoryRow) {
        els.categoryRow.hidden = state.tab !== "posts";
      }
      if (els.toolbar) {
        els.toolbar.hidden = state.tab === "activity";
      }
    }

    function renderCategoryChips() {
      if (!els.categoryChips) {
        return;
      }
      els.categoryChips.textContent = "";

      var allChip = ui.createGenreBadge("All Topics", {
        active: !state.category,
        onClick: function () {
          if (!state.category) {
            return;
          }
          state.category = "";
          state.page = 1;
          renderCategoryChips();
          syncToolbarState();
          syncUrlState(false);
          loadFeed();
        }
      });
      els.categoryChips.appendChild(allChip);

      for (var i = 0; i < categorySpecs.length; i += 1) {
        (function (cat) {
          var chip = ui.createGenreBadge(cat.label, {
            active: state.category === cat.value,
            onClick: function () {
              if (state.category === cat.value) {
                return;
              }
              state.category = cat.value;
              state.page = 1;
              renderCategoryChips();
              syncToolbarState();
              syncUrlState(false);
              loadFeed();
            }
          });
          els.categoryChips.appendChild(chip);
        })(categorySpecs[i]);
      }
    }

    function syncToolbarState() {
      if (els.sortSelect) {
        els.sortSelect.value = state.sort;
      }

      if (els.activeAnimeChip && els.activeAnimeLabel) {
        if (state.anilistId) {
          var label = state.animeTitle
            ? "Filtered by: " + state.animeTitle
            : "Filtered by: Anime #" + state.anilistId;
          els.activeAnimeLabel.textContent = label;
          els.activeAnimeChip.hidden = false;
        } else {
          els.activeAnimeLabel.textContent = "";
          els.activeAnimeChip.hidden = true;
        }
      }

      if (els.resetFiltersBtn) {
        var hasFilters =
          (state.tab === "posts" && Boolean(state.category)) ||
          state.sort !== "newest" ||
          Boolean(state.anilistId);
        els.resetFiltersBtn.hidden = !hasFilters;
      }
    }

    function switchTab(nextTab, shouldFocus, replaceHistory) {
      if (VALID_TABS.indexOf(nextTab) === -1 || nextTab === state.tab) {
        syncTabsUi(shouldFocus);
        return;
      }
      state.tab = nextTab;
      if (nextTab !== "posts") {
        state.category = "";
      }
      state.page = 1;
      closeAnimeDropdown();
      syncTabsUi(shouldFocus);
      renderCategoryChips();
      syncToolbarState();
      syncUrlState(Boolean(replaceHistory));

      if (nextTab === "activity") {
        abortChannel("feedController", "feedSeq");
        loadActivity();
      } else {
        abortChannel("activityController", "activitySeq");
        loadFeed();
      }
    }

    /* ======================================================================
       Anime Filter Picker & Deep-Link Resolution
       ====================================================================== */

    function closeAnimeDropdown() {
      pickerState.isOpen = false;
      pickerState.activeIndex = -1;
      pickerState.options = [];
      if (els.animeDropdown) {
        els.animeDropdown.hidden = true;
        els.animeDropdown.textContent = "";
      }
      if (els.animeInput) {
        els.animeInput.setAttribute("aria-expanded", "false");
        els.animeInput.removeAttribute("aria-activedescendant");
      }
    }

    function showAnimeDropdownStatus(message) {
      if (!els.animeDropdown || !els.animeInput) {
        return;
      }
      pickerState.isOpen = true;
      pickerState.options = [];
      pickerState.activeIndex = -1;
      els.animeDropdown.textContent = "";
      els.animeDropdown.appendChild(createEl("p", "anime-picker__status", message));
      els.animeDropdown.hidden = false;
      els.animeInput.setAttribute("aria-expanded", "true");
      els.animeInput.removeAttribute("aria-activedescendant");
    }

    function setActiveDropdownIndex(nextIndex) {
      if (!pickerState.options.length) {
        pickerState.activeIndex = -1;
        if (els.animeInput) {
          els.animeInput.removeAttribute("aria-activedescendant");
        }
        return;
      }
      var wrapped = nextIndex;
      if (wrapped < 0) {
        wrapped = pickerState.options.length - 1;
      } else if (wrapped >= pickerState.options.length) {
        wrapped = 0;
      }
      pickerState.activeIndex = wrapped;

      for (var i = 0; i < pickerState.options.length; i += 1) {
        var optBtn = pickerState.options[i];
        var selected = i === wrapped;
        optBtn.setAttribute("aria-selected", selected ? "true" : "false");
        if (selected && els.animeInput) {
          els.animeInput.setAttribute("aria-activedescendant", optBtn.id);
        }
      }
      pickerState.options[wrapped].focus();
    }

    function applyAnimeFilter(anilistId, animeTitle, options) {
      var opts = options || {};
      var parsedId = parsePositiveInt(anilistId);
      if (!parsedId) {
        return;
      }
      abortChannel("animeLookupController", "animeLookupSeq");
      state.anilistId = parsedId;
      state.animeTitle = typeof animeTitle === "string" && animeTitle.trim() ? animeTitle.trim() : "";
      state.page = 1;

      if (els.animeInput) {
        els.animeInput.value = "";
      }
      closeAnimeDropdown();

      if (state.tab === "activity") {
        state.tab = "posts";
        syncTabsUi(false);
        renderCategoryChips();
      }
      syncToolbarState();
      syncUrlState(Boolean(opts.replaceUrl));
      loadFeed();
    }

    function clearAnimeFilter(replaceUrl) {
      if (!state.anilistId && !state.animeTitle) {
        return;
      }
      abortChannel("animeLookupController", "animeLookupSeq");
      state.anilistId = null;
      state.animeTitle = "";
      state.page = 1;
      syncToolbarState();
      syncUrlState(Boolean(replaceUrl));
      if (state.tab !== "activity") {
        loadFeed();
      }
    }

    function buildAnimeOptionElement(anime, index) {
      var titleText = anime.title || "Anime #" + anime.id;
      var optionBtn = createEl("button", "anime-picker__option");
      optionBtn.type = "button";
      optionBtn.id = "community-anime-opt-" + index;
      optionBtn.setAttribute("role", "option");
      optionBtn.setAttribute("aria-selected", "false");

      var safePoster = communityUi.isSafeHttpUrl(anime.posterUrl) ? anime.posterUrl.trim() : "";
      if (safePoster) {
        var thumb = document.createElement("img");
        thumb.className = "anime-picker__thumb";
        thumb.src = safePoster;
        thumb.alt = titleText + " poster";
        thumb.loading = "lazy";
        thumb.decoding = "async";
        thumb.addEventListener("error", function () {
          thumb.replaceWith(
            createEl("span", "anime-picker__placeholder", titleText.charAt(0).toUpperCase())
          );
        });
        optionBtn.appendChild(thumb);
      } else {
        optionBtn.appendChild(
          createEl("span", "anime-picker__placeholder", titleText.charAt(0).toUpperCase())
        );
      }

      var textWrap = createEl("span", "anime-picker__option-text");
      textWrap.appendChild(createEl("span", "anime-picker__option-title", titleText));
      var metaText = formatAnimeOptionMeta(anime);
      if (metaText) {
        textWrap.appendChild(createEl("span", "anime-picker__option-meta", metaText));
      }
      optionBtn.appendChild(textWrap);

      optionBtn.addEventListener("click", function () {
        applyAnimeFilter(anime.id, titleText);
      });

      optionBtn.addEventListener("keydown", function (event) {
        if (event.key === "ArrowDown") {
          event.preventDefault();
          setActiveDropdownIndex(index + 1);
        } else if (event.key === "ArrowUp") {
          event.preventDefault();
          if (index === 0 && els.animeInput) {
            pickerState.activeIndex = -1;
            els.animeInput.removeAttribute("aria-activedescendant");
            els.animeInput.focus();
          } else {
            setActiveDropdownIndex(index - 1);
          }
        } else if (event.key === "Escape") {
          event.preventDefault();
          closeAnimeDropdown();
          if (els.animeInput) {
            els.animeInput.focus();
          }
        }
      });

      return optionBtn;
    }

    function runAnimeSearch(rawQuery) {
      var query = typeof rawQuery === "string" ? rawQuery.trim() : "";
      if (pickerState.timerId !== null) {
        clearTimeout(pickerState.timerId);
        pickerState.timerId = null;
      }
      abortChannel("animeSearchController", "animeSearchSeq");

      if (!query) {
        closeAnimeDropdown();
        return;
      }

      var seq = asyncChannels.animeSearchSeq;
      var controller = newController();
      asyncChannels.animeSearchController = controller;
      showAnimeDropdownStatus("Searching AniList...");

      api
        .searchAnime({
          q: query,
          page: 1,
          perPage: ANIME_SEARCH_PER_PAGE,
          signal: controller ? controller.signal : null
        })
        .then(function (res) {
          if (destroyed || seq !== asyncChannels.animeSearchSeq) {
            return;
          }
          asyncChannels.animeSearchController = null;
          var items = res && res.data ? filterObjectItems(res.data.items) : [];
          if (!items.length) {
            showAnimeDropdownStatus("No matching anime found.");
            return;
          }

          if (!els.animeDropdown || !els.animeInput) {
            return;
          }
          pickerState.isOpen = true;
          pickerState.activeIndex = -1;
          pickerState.options = [];
          els.animeDropdown.textContent = "";

          var renderedCount = 0;
          for (var i = 0; i < items.length; i += 1) {
            var item = items[i];
            if (!item || !item.id) {
              continue;
            }
            var optEl = buildAnimeOptionElement(item, renderedCount);
            pickerState.options.push(optEl);
            els.animeDropdown.appendChild(optEl);
            renderedCount += 1;
          }

          if (!renderedCount) {
            showAnimeDropdownStatus("No matching anime found.");
            return;
          }

          els.animeDropdown.hidden = false;
          els.animeInput.setAttribute("aria-expanded", "true");
          els.animeInput.removeAttribute("aria-activedescendant");
        })
        .catch(function (err) {
          if (destroyed || (err && err.isAborted) || seq !== asyncChannels.animeSearchSeq) {
            return;
          }
          asyncChannels.animeSearchController = null;
          showAnimeDropdownStatus((err && err.message) || "Unable to search anime right now.");
        });
    }

    function resolveDeepLinkedAnime(anilistId) {
      abortChannel("animeLookupController", "animeLookupSeq");
      if (!anilistId) {
        return;
      }
      var seq = asyncChannels.animeLookupSeq;
      var controller = newController();
      asyncChannels.animeLookupController = controller;

      api
        .getAnimeById(anilistId, { signal: controller ? controller.signal : null })
        .then(function (res) {
          if (destroyed || seq !== asyncChannels.animeLookupSeq || state.anilistId !== anilistId) {
            return;
          }
          asyncChannels.animeLookupController = null;
          var anime = res && res.data ? res.data.anime : null;
          if (anime && anime.title) {
            state.animeTitle = anime.title;
            syncToolbarState();
          }
        })
        .catch(function (err) {
          if (destroyed || (err && err.isAborted) || seq !== asyncChannels.animeLookupSeq) {
            return;
          }
          asyncChannels.animeLookupController = null;
          // Retain the anilistId filter and keep fallback label "Anime #<id>".
        });
    }

    /* ======================================================================
       Feed & Card Actions
       ====================================================================== */

    function updateCardCommentCount(targetType, targetId, totalComments) {
      var key = targetType + ":" + targetId;
      var entry = state.renderedCards[key];
      if (!entry || !entry.card || !entry.card.isConnected) {
        return;
      }
      entry.item.commentCount = totalComments;
      var commentsBtn = entry.card.querySelector(".community-card__actions > button.btn");
      if (commentsBtn) {
        commentsBtn.textContent = totalComments === 1 ? "1 Comment" : totalComments + " Comments";
      }
    }

    function updateFeedStatusText(pagination, visibleCount, isError) {
      if (!els.feedStatus) {
        return;
      }
      if (isError) {
        els.feedStatus.textContent = "Unable to load community feed.";
        return;
      }
      var noun = state.tab === "reviews" ? "reviews" : "discussions";
      var total = pagination && typeof pagination.total === "number" ? pagination.total : visibleCount;
      var parts = [];
      if (total === 0) {
        parts.push("No " + noun + " match these filters");
      } else {
        parts.push("Showing " + visibleCount + " of " + total + " " + noun);
      }
      if (state.tab === "posts" && state.category) {
        var catLabel = (communityUi.CATEGORY_LABELS && communityUi.CATEGORY_LABELS[state.category]) || state.category;
        parts.push("Topic: " + catLabel);
      }
      if (state.anilistId) {
        parts.push(state.animeTitle || "Anime #" + state.anilistId);
      }
      parts.push(state.sort === "popular" ? "Sorted by Most Popular" : "Sorted by Newest");
      els.feedStatus.textContent = parts.join(" · ");
    }

    function handlePostUpdated() {
      state.activityStale = true;
      if (state.tab === "activity") {
        loadActivity();
      } else {
        loadFeed();
      }
    }

    function handleReviewUpdated() {
      state.activityStale = true;
      if (state.tab === "activity") {
        loadActivity();
      } else {
        loadFeed();
      }
    }

    function handlePostDeleted() {
      state.activityStale = true;
      if (state.tab === "activity") {
        loadActivity();
        return;
      }
      if (els.feed && els.feed.querySelectorAll("[data-post-id]").length <= 1 && state.page > 1) {
        state.page -= 1;
        syncUrlState(true);
      }
      loadFeed();
    }

    function handleReviewDeleted() {
      state.activityStale = true;
      if (state.tab === "activity") {
        loadActivity();
        return;
      }
      if (els.feed && els.feed.querySelectorAll("[data-review-id]").length <= 1 && state.page > 1) {
        state.page -= 1;
        syncUrlState(true);
      }
      loadFeed();
    }

    function buildPostCardOptions(viewer) {
      return {
        viewer: viewer,
        onSelectAnime: function (anime) {
          applyAnimeFilter(anime.id, anime.title);
        },
        onReactionToggled: function () {
          state.activityStale = true;
        },
        onOpenComments: function (post) {
          openCommentsModal("post", post);
        },
        onEdit: function (post) {
          communityUi.openPostComposer({
            mode: "edit",
            post: post,
            onSuccess: handlePostUpdated
          });
        },
        onUpdated: handlePostUpdated,
        onDelete: function (post) {
          communityUi.confirmDeleteModal({
            title: "Delete Post",
            message: 'Delete "' + (post.title || "this post") + '" and all of its comments?',
            confirmLabel: "Delete Post",
            onConfirm: function () {
              return api.deletePost(post.id).then(function () {
                ui.toast.info("Post deleted.", "Removed");
                handlePostDeleted(post);
              });
            }
          });
        },
        onDeleted: handlePostDeleted
      };
    }

    function buildReviewCardOptions(viewer) {
      return {
        viewer: viewer,
        onSelectAnime: function (anime) {
          applyAnimeFilter(anime.id, anime.title);
        },
        onReactionToggled: function () {
          state.activityStale = true;
        },
        onOpenComments: function (review) {
          openCommentsModal("review", review);
        },
        onEdit: function (review) {
          communityUi.openReviewComposer({
            mode: "edit",
            review: review,
            onSuccess: handleReviewUpdated
          });
        },
        onUpdated: handleReviewUpdated,
        onDelete: function (review) {
          communityUi.confirmDeleteModal({
            title: "Delete Review",
            message: 'Delete your review "' + (review.title || "this review") + '"?',
            confirmLabel: "Delete Review",
            onConfirm: function () {
              return api.deleteReview(review.id).then(function () {
                ui.toast.info("Review deleted.", "Removed");
                handleReviewDeleted(review);
              });
            }
          });
        },
        onDeleted: handleReviewDeleted
      };
    }

    function loadFeed() {
      if (state.tab === "activity") {
        return;
      }

      abortChannel("feedController", "feedSeq");
      var seq = asyncChannels.feedSeq;
      var controller = newController();
      asyncChannels.feedController = controller;

      state.renderedCards = {};
      if (els.pagination) {
        els.pagination.textContent = "";
      }
      if (els.feedStatus) {
        els.feedStatus.textContent =
          state.tab === "reviews" ? "Loading anime reviews..." : "Loading community discussions...";
      }
      communityUi.renderSkeletonList(els.feed, 3, state.tab === "reviews" ? "review" : "post");

      var isReviews = state.tab === "reviews";
      var reqPromise = isReviews
        ? api.listReviews({
            anilistId: state.anilistId || undefined,
            sort: state.sort,
            page: state.page,
            perPage: DEFAULT_PER_PAGE,
            signal: controller ? controller.signal : null
          })
        : api.listPosts({
            anilistId: state.anilistId || undefined,
            category: state.category || undefined,
            sort: state.sort,
            page: state.page,
            perPage: DEFAULT_PER_PAGE,
            signal: controller ? controller.signal : null
          });

      reqPromise
        .then(function (res) {
          if (destroyed || seq !== asyncChannels.feedSeq || state.tab === "activity") {
            return;
          }
          asyncChannels.feedController = null;

          var items = res && res.data ? filterObjectItems(res.data.items) : [];
          var pagination = res && res.meta ? res.meta.pagination : null;
          var viewer = auth.getUser();

          els.feed.removeAttribute("aria-busy");
          els.feed.textContent = "";
          if (els.pagination) {
            els.pagination.textContent = "";
          }

          updateFeedStatusText(pagination, items.length, false);

          if (!items.length) {
            communityUi.renderEmptyState(els.feed, {
              title: isReviews ? "No reviews found" : "No discussions yet",
              message:
                state.anilistId || state.category
                  ? "No entries match your active filters. Try resetting filters or starting a new topic."
                  : isReviews
                    ? "Be the first member to publish an anime review."
                    : "Start the conversation by creating the first community post.",
              actionLabel: isReviews ? "Write Review" : "New Post",
              onAction: function () {
                if (isReviews) {
                  handleCreateReviewClick();
                } else {
                  handleCreatePostClick();
                }
              }
            });
            return;
          }

          var list = createEl("div", "community-list");
          var cardOpts = isReviews ? buildReviewCardOptions(viewer) : buildPostCardOptions(viewer);

          for (var i = 0; i < items.length; i += 1) {
            var item = items[i];
            var card = isReviews
              ? communityUi.createReviewCard(item, cardOpts)
              : communityUi.createPostCard(item, cardOpts);
            var key = (isReviews ? "review:" : "post:") + item.id;
            state.renderedCards[key] = { item: item, card: card };
            list.appendChild(card);
          }

          els.feed.appendChild(list);

          if (els.pagination && pagination) {
            var pager = communityUi.createPagination(pagination, function (nextPage) {
              state.page = nextPage;
              syncUrlState(false);
              loadFeed();
              if (typeof els.tabsRoot.scrollIntoView === "function") {
                els.tabsRoot.scrollIntoView({ behavior: "smooth", block: "start" });
              }
            });
            if (pager) {
              els.pagination.appendChild(pager);
            }
          }
        })
        .catch(function (err) {
          if (destroyed || (err && err.isAborted) || seq !== asyncChannels.feedSeq) {
            return;
          }
          asyncChannels.feedController = null;
          updateFeedStatusText(null, 0, true);
          if (els.pagination) {
            els.pagination.textContent = "";
          }
          communityUi.renderErrorState(els.feed, {
            title: isReviews ? "Could not load reviews" : "Could not load discussions",
            message: (err && err.message) || "Please verify the backend server is running and try again.",
            retryLabel: "Try again",
            onRetry: loadFeed
          });
        });
    }

    /* ======================================================================
       Comments Modal & Guest Safeguards
       ====================================================================== */

    function enforceGuestCommentReadOnly() {
      if (!els.commentsThread || auth.isAuthenticated()) {
        return;
      }
      var restricted = els.commentsThread.querySelectorAll(
        ".comment-composer textarea, .comment-composer button[type='submit'], .comment-inline-form textarea, .comment-inline-form button[type='submit'], .reaction-btn, .comment-card__footer button"
      );
      for (var i = 0; i < restricted.length; i += 1) {
        restricted[i].disabled = true;
        restricted[i].setAttribute("aria-disabled", "true");
        if (!restricted[i].title) {
          restricted[i].title = "Sign in to participate";
        }
      }
    }

    function disconnectCommentsObserver() {
      if (modalSession.observer) {
        modalSession.observer.disconnect();
        modalSession.observer = null;
      }
    }

    function renderCommentsModalContext(targetType, item) {
      if (!els.commentsContext) {
        return;
      }
      els.commentsContext.textContent = "";

      if (item.anime) {
        var chip = communityUi.createAnimeSnapshotChip(item.anime);
        if (chip) {
          els.commentsContext.appendChild(chip);
        }
      }

      var headerLine = createEl("div", "community-card__badges");
      if (targetType === "review" && typeof item.rating === "number") {
        headerLine.appendChild(
          ui.createRatingBadge(String(item.rating) + "/10", {
            variant: item.rating >= 8 ? "high" : item.rating >= 6 ? "mid" : "low"
          })
        );
      } else if (item.category) {
        var label = (communityUi.CATEGORY_LABELS && communityUi.CATEGORY_LABELS[item.category]) || item.category;
        headerLine.appendChild(ui.createGenreBadge(label, { variant: "violet" }));
      }
      if (item.author) {
        var byText = "By " + (item.author.displayName || item.author.username) + " (@" + item.author.username + ")";
        headerLine.appendChild(createEl("span", "community-card__handle", byText));
      }
      els.commentsContext.appendChild(headerLine);
      els.commentsContext.appendChild(createEl("h3", "community-card__title", item.title || ""));

      if (!auth.isAuthenticated()) {
        var guestBox = createEl("div", "auth-alert auth-alert--warning");
        guestBox.setAttribute("role", "status");
        guestBox.appendChild(
          createEl(
            "p",
            null,
            "You are browsing comments as a guest. Sign in to post comments, reply, or react."
          )
        );
        var signInBtn = createEl("button", "btn btn--primary btn--sm", "Sign In to Participate");
        signInBtn.type = "button";
        signInBtn.addEventListener("click", function () {
          var savedType = targetType;
          var savedItem = item;
          auth.requireAuth({ tab: "login" }).then(function (user) {
            if (destroyed || !user || !auth.isAuthenticated()) {
              return;
            }
            if (modalSession.reopenTimerId !== null) {
              clearTimeout(modalSession.reopenTimerId);
            }
            modalSession.reopenTimerId = setTimeout(function () {
              modalSession.reopenTimerId = null;
              if (!destroyed && !ui.modal.isOpen()) {
                openCommentsModal(savedType, savedItem);
              }
            }, 0);
          });
        });
        guestBox.appendChild(signInBtn);
        els.commentsContext.appendChild(guestBox);
      }
    }

    function openCommentsModal(targetType, item) {
      if (!item || !item.id || !els.commentsModalBody || !els.commentsThread || !els.commentsModalHost) {
        return;
      }

      if (modalSession.threadHandle && typeof modalSession.threadHandle.destroy === "function") {
        modalSession.threadHandle.destroy();
        modalSession.threadHandle = null;
      }
      disconnectCommentsObserver();

      modalSession.targetType = targetType;
      modalSession.item = item;
      renderCommentsModalContext(targetType, item);
      els.commentsThread.textContent = "";

      var modalTitle =
        targetType === "review" ? "Review Discussion" : "Post Discussion";

      modalSession.ref = ui.modal.open({
        title: modalTitle,
        content: els.commentsModalBody,
        size: "lg",
        onClose: function () {
          disconnectCommentsObserver();
          if (modalSession.threadHandle && typeof modalSession.threadHandle.destroy === "function") {
            modalSession.threadHandle.destroy();
          }
          modalSession.threadHandle = null;
          modalSession.ref = null;
          modalSession.targetType = null;
          modalSession.item = null;

          if (els.commentsContext) {
            els.commentsContext.textContent = "";
          }
          if (els.commentsThread) {
            els.commentsThread.textContent = "";
          }
          if (els.commentsModalHost && els.commentsModalBody) {
            els.commentsModalHost.appendChild(els.commentsModalBody);
          }
        }
      });

      if (!document.body.contains(els.commentsThread)) {
        return;
      }

      if (typeof MutationObserver === "function") {
        modalSession.observer = new MutationObserver(function () {
          enforceGuestCommentReadOnly();
        });
        modalSession.observer.observe(els.commentsThread, {
          childList: true,
          subtree: true
        });
      }

      modalSession.threadHandle = communityUi.mountCommentThread(els.commentsThread, {
        targetType: targetType,
        targetId: item.id,
        totalComments: typeof item.commentCount === "number" ? item.commentCount : 0,
        onChanged: function (change) {
          state.activityStale = true;
          if (change && typeof change.totalComments === "number") {
            item.commentCount = change.totalComments;
            updateCardCommentCount(change.targetType, change.targetId, change.totalComments);
          }
          if (state.tab === "activity") {
            loadActivity();
          }
        }
      });
      enforceGuestCommentReadOnly();
    }

    function guardGuestThreadClick(event) {
      if (auth.isAuthenticated()) {
        return;
      }
      var restrictedTarget = event.target.closest(
        ".reaction-btn, .comment-composer button[type='submit'], .comment-inline-form button[type='submit'], .comment-card__footer button"
      );
      if (restrictedTarget) {
        event.preventDefault();
        event.stopImmediatePropagation();
      }
    }

    function guardGuestThreadSubmit(event) {
      if (auth.isAuthenticated()) {
        return;
      }
      if (event.target && event.target.closest(".comment-composer, .comment-inline-form")) {
        event.preventDefault();
        event.stopImmediatePropagation();
      }
    }

    /* ======================================================================
       My Activity Tab
       ====================================================================== */

    function renderActivityComments(comments) {
      if (!els.activityComments) {
        return;
      }
      els.activityComments.textContent = "";

      if (!Array.isArray(comments) || !comments.length) {
        communityUi.renderEmptyState(els.activityComments, {
          title: "No comments yet",
          message: "Your discussion comments and replies will appear here."
        });
        return;
      }

      for (var i = 0; i < comments.length; i += 1) {
        var comment = comments[i];
        if (!comment || typeof comment !== "object" || Array.isArray(comment)) {
          continue;
        }
        var card = createEl("article", "comment-card");
        card.dataset.commentId = String(comment.id);

        var header = createEl("header", "comment-card__header");
        var metaLeft = createEl("div", "community-card__badges");
        var targetLabel =
          (comment.targetType === "review" ? "Review #" : "Post #") + String(comment.targetId || "");
        metaLeft.appendChild(ui.createGenreBadge(targetLabel, { variant: "violet" }));
        if (comment.parentId) {
          metaLeft.appendChild(ui.createGenreBadge("Reply"));
        }
        header.appendChild(metaLeft);

        var timeInfo = communityUi.formatTimestamp(comment.createdAt);
        var timeEl = createEl("time", "community-card__handle", timeInfo.label);
        if (comment.createdAt) {
          timeEl.setAttribute("datetime", comment.createdAt);
        }
        if (timeInfo.exact) {
          timeEl.title = timeInfo.exact;
        }
        header.appendChild(timeEl);
        card.appendChild(header);

        card.appendChild(createEl("p", "comment-card__body", comment.body || ""));

        var counts = comment.reactionCounts && typeof comment.reactionCounts === "object"
          ? comment.reactionCounts
          : {};
        if (typeof counts.total === "number" && counts.total > 0) {
          var footer = createEl("footer", "comment-card__footer");
          footer.appendChild(
            createEl(
              "span",
              "community-card__handle",
              counts.total === 1 ? "1 reaction" : counts.total + " reactions"
            )
          );
          card.appendChild(footer);
        }

        els.activityComments.appendChild(card);
      }

      if (!els.activityComments.children.length) {
        communityUi.renderEmptyState(els.activityComments, {
          title: "No comments yet",
          message: "Your discussion comments and replies will appear here."
        });
      }
    }

    function clearActivityLists() {
      if (els.statPosts) {
        els.statPosts.textContent = "0";
      }
      if (els.statReviews) {
        els.statReviews.textContent = "0";
      }
      if (els.statComments) {
        els.statComments.textContent = "0";
      }
      if (els.statReactions) {
        els.statReactions.textContent = "0";
      }
      if (els.activityPosts) {
        els.activityPosts.textContent = "";
      }
      if (els.activityReviews) {
        els.activityReviews.textContent = "";
      }
      if (els.activityComments) {
        els.activityComments.textContent = "";
      }
    }

    function loadActivity() {
      if (state.tab !== "activity" || !els.activityState || !els.activityContent) {
        return;
      }

      abortChannel("activityController", "activitySeq");

      var currentUser = auth.getUser();
      var effectiveStatus = state.authStatus;
      if (effectiveStatus === "loading" && currentUser && auth.isAuthenticated()) {
        effectiveStatus = "authenticated";
      }

      if (effectiveStatus === "loading") {
        els.activityContent.hidden = true;
        ui.renderState(
          els.activityState,
          ui.createLoadingState({
            title: "Checking your account",
            message: "Restoring your ANIMATRIX session..."
          }),
          true
        );
        return;
      }

      if (effectiveStatus === "unavailable") {
        els.activityContent.hidden = true;
        clearActivityLists();
        communityUi.renderErrorState(els.activityState, {
          title: "Authentication unavailable",
          message: state.authReason || "Could not verify your session right now.",
          retryLabel: "Retry",
          onRetry: function () {
            if (typeof auth.refreshSession === "function") {
              auth.refreshSession({ force: true, notifyOnUnavailable: true });
            }
          }
        });
        return;
      }

      if (!auth.isAuthenticated() || !currentUser || !currentUser.username) {
        els.activityContent.hidden = true;
        clearActivityLists();
        state.activityLoadedUserId = null;
        communityUi.renderEmptyState(els.activityState, {
          title: "Sign in to view your activity",
          message: "See your recent discussions, anime reviews, comments, and reaction counts here.",
          actionLabel: "Sign In",
          onAction: function () {
            auth.requireAuth({ tab: "login" });
          }
        });
        return;
      }

      var seq = asyncChannels.activitySeq;
      var controller = newController();
      asyncChannels.activityController = controller;

      els.activityContent.hidden = true;
      communityUi.renderSkeletonList(els.activityState, 2, "post");

      api
        .getProfileActivity(currentUser.username, {
          limit: ACTIVITY_LIMIT,
          signal: controller ? controller.signal : null
        })
        .then(function (res) {
          if (destroyed || seq !== asyncChannels.activitySeq || state.tab !== "activity") {
            return;
          }
          asyncChannels.activityController = null;
          els.activityState.removeAttribute("aria-busy");
          els.activityState.textContent = "";

          var data = res && res.data ? res.data : {};
          var stats = data.stats && typeof data.stats === "object" ? data.stats : {};
          if (els.statPosts) {
            els.statPosts.textContent = String(typeof stats.postsCount === "number" ? stats.postsCount : 0);
          }
          if (els.statReviews) {
            els.statReviews.textContent = String(typeof stats.reviewsCount === "number" ? stats.reviewsCount : 0);
          }
          if (els.statComments) {
            els.statComments.textContent = String(typeof stats.commentsCount === "number" ? stats.commentsCount : 0);
          }
          if (els.statReactions) {
            els.statReactions.textContent = String(
              typeof stats.reactionsGivenCount === "number" ? stats.reactionsGivenCount : 0
            );
          }

          var viewer = auth.getUser();
          var recentPosts = filterObjectItems(data.recentPosts);
          var recentReviews = filterObjectItems(data.recentReviews);
          var recentComments = filterObjectItems(data.recentComments);

          if (els.activityPosts) {
            els.activityPosts.textContent = "";
            if (!recentPosts.length) {
              communityUi.renderEmptyState(els.activityPosts, {
                title: "No discussions yet",
                message: "Posts you create will appear here.",
                actionLabel: "New Post",
                onAction: handleCreatePostClick
              });
            } else {
              var postOpts = buildPostCardOptions(viewer);
              for (var i = 0; i < recentPosts.length; i += 1) {
                els.activityPosts.appendChild(communityUi.createPostCard(recentPosts[i], postOpts));
              }
            }
          }

          if (els.activityReviews) {
            els.activityReviews.textContent = "";
            if (!recentReviews.length) {
              communityUi.renderEmptyState(els.activityReviews, {
                title: "No reviews yet",
                message: "Anime reviews you publish will appear here.",
                actionLabel: "Write Review",
                onAction: handleCreateReviewClick
              });
            } else {
              var reviewOpts = buildReviewCardOptions(viewer);
              for (var j = 0; j < recentReviews.length; j += 1) {
                els.activityReviews.appendChild(communityUi.createReviewCard(recentReviews[j], reviewOpts));
              }
            }
          }

          renderActivityComments(recentComments);
          state.activityStale = false;
          state.activityLoadedUserId = currentUser.id;
          els.activityContent.hidden = false;
        })
        .catch(function (err) {
          if (destroyed || (err && err.isAborted) || seq !== asyncChannels.activitySeq) {
            return;
          }
          asyncChannels.activityController = null;
          els.activityContent.hidden = true;
          communityUi.renderErrorState(els.activityState, {
            title: "Could not load your activity",
            message: (err && err.message) || "Please try again shortly.",
            retryLabel: "Try again",
            onRetry: loadActivity
          });
        });
    }

    /* ======================================================================
       Composers & Toolbar Handlers
       ====================================================================== */

    function handleCreatePostClick() {
      communityUi.openPostComposer({
        mode: "create",
        category: state.category || "discussion",
        anilistId: state.anilistId || undefined,
        animeTitle: state.animeTitle || undefined,
        onSuccess: function (savedPost) {
          state.activityStale = true;
          if (state.tab !== "posts") {
            state.tab = "posts";
          }
          if (savedPost && savedPost.category && state.category && savedPost.category !== state.category) {
            state.category = savedPost.category;
          }
          state.page = 1;
          syncTabsUi(false);
          renderCategoryChips();
          syncToolbarState();
          syncUrlState(false);
          loadFeed();
        }
      });
    }

    function handleCreateReviewClick() {
      communityUi.openReviewComposer({
        mode: "create",
        anilistId: state.anilistId || undefined,
        animeTitle: state.animeTitle || undefined,
        onSuccess: function () {
          state.activityStale = true;
          state.tab = "reviews";
          state.category = "";
          state.page = 1;
          syncTabsUi(false);
          renderCategoryChips();
          syncToolbarState();
          syncUrlState(false);
          loadFeed();
        }
      });
    }

    function bindEvents() {
      if (els.newPostBtn) {
        registerListener(els.newPostBtn, "click", handleCreatePostClick);
      }
      if (els.writeReviewBtn) {
        registerListener(els.writeReviewBtn, "click", handleCreateReviewClick);
      }

      for (var i = 0; i < tabButtons.length; i += 1) {
        (function (entry, index) {
          if (!entry.el) {
            return;
          }
          registerListener(entry.el, "click", function () {
            switchTab(entry.key, false, false);
          });
          registerListener(entry.el, "keydown", function (event) {
            var nextIndex = index;
            if (event.key === "ArrowRight") {
              nextIndex = (index + 1) % tabButtons.length;
            } else if (event.key === "ArrowLeft") {
              nextIndex = (index - 1 + tabButtons.length) % tabButtons.length;
            } else if (event.key === "Home") {
              nextIndex = 0;
            } else if (event.key === "End") {
              nextIndex = tabButtons.length - 1;
            } else {
              return;
            }
            event.preventDefault();
            switchTab(tabButtons[nextIndex].key, true, false);
          });
        })(tabButtons[i], i);
      }

      if (els.sortSelect) {
        registerListener(els.sortSelect, "change", function () {
          var nextSort = VALID_SORTS.indexOf(els.sortSelect.value) !== -1 ? els.sortSelect.value : "newest";
          if (nextSort === state.sort) {
            return;
          }
          state.sort = nextSort;
          state.page = 1;
          syncToolbarState();
          syncUrlState(false);
          loadFeed();
        });
      }

      if (els.clearAnimeBtn) {
        registerListener(els.clearAnimeBtn, "click", function () {
          clearAnimeFilter(false);
        });
      }

      if (els.resetFiltersBtn) {
        registerListener(els.resetFiltersBtn, "click", function () {
          abortChannel("animeLookupController", "animeLookupSeq");
          state.category = "";
          state.sort = "newest";
          state.anilistId = null;
          state.animeTitle = "";
          state.page = 1;
          if (els.animeInput) {
            els.animeInput.value = "";
          }
          closeAnimeDropdown();
          renderCategoryChips();
          syncToolbarState();
          syncUrlState(false);
          if (state.tab !== "activity") {
            loadFeed();
          }
        });
      }

      if (els.animeInput) {
        registerListener(els.animeInput, "input", function () {
          var value = els.animeInput.value;
          if (pickerState.timerId !== null) {
            clearTimeout(pickerState.timerId);
          }
          if (!value.trim()) {
            abortChannel("animeSearchController", "animeSearchSeq");
            closeAnimeDropdown();
            return;
          }
          pickerState.timerId = setTimeout(function () {
            pickerState.timerId = null;
            runAnimeSearch(value);
          }, ANIME_SEARCH_DEBOUNCE_MS);
        });

        registerListener(els.animeInput, "keydown", function (event) {
          if (event.key === "ArrowDown" && pickerState.isOpen && pickerState.options.length) {
            event.preventDefault();
            setActiveDropdownIndex(0);
          } else if (event.key === "ArrowUp" && pickerState.isOpen && pickerState.options.length) {
            event.preventDefault();
            setActiveDropdownIndex(pickerState.options.length - 1);
          } else if (event.key === "Escape") {
            if (pickerState.isOpen) {
              event.preventDefault();
              closeAnimeDropdown();
            } else if (els.animeInput.value) {
              event.preventDefault();
              els.animeInput.value = "";
              abortChannel("animeSearchController", "animeSearchSeq");
            }
          } else if (event.key === "Enter" && els.animeInput.value.trim()) {
            event.preventDefault();
            runAnimeSearch(els.animeInput.value);
          }
        });
      }

      registerListener(document, "click", function (event) {
        if (pickerState.isOpen && els.animePicker && !els.animePicker.contains(event.target)) {
          closeAnimeDropdown();
        }
      });

      if (els.commentsThread) {
        registerListener(els.commentsThread, "click", guardGuestThreadClick, true);
        registerListener(els.commentsThread, "submit", guardGuestThreadSubmit, true);
      }

      // Capture-phase handler overrides shell.js placeholder notice on community.html.
      if (els.searchForm) {
        registerListener(
          els.searchForm,
          "submit",
          function (event) {
            event.preventDefault();
            event.stopImmediatePropagation();
            var query = els.searchInput ? els.searchInput.value.trim() : "";
            if (!query) {
              if (els.shellMessage) {
                els.shellMessage.textContent = "Enter an anime title to filter community posts.";
              }
              if (els.searchInput) {
                els.searchInput.focus();
              }
              return;
            }
            if (els.shellMessage) {
              els.shellMessage.textContent = "";
            }
            if (state.tab === "activity") {
              switchTab("posts", false, false);
            }
            if (els.animeInput) {
              els.animeInput.value = query;
              els.animeInput.focus();
            }
            runAnimeSearch(query);
          },
          true
        );
      }

      registerListener(global, "popstate", function () {
        var next = readUrlState();
        var animeChanged = next.anilistId !== state.anilistId;
        state.tab = next.tab;
        state.category = next.category;
        state.sort = next.sort;
        state.anilistId = next.anilistId;
        state.page = next.page;
        if (animeChanged) {
          state.animeTitle = "";
        }
        closeAnimeDropdown();
        syncTabsUi(false);
        renderCategoryChips();
        syncToolbarState();
        if (animeChanged && state.anilistId) {
          resolveDeepLinkedAnime(state.anilistId);
        } else if (!state.anilistId) {
          abortChannel("animeLookupController", "animeLookupSeq");
        }
        if (state.tab === "activity") {
          abortChannel("feedController", "feedSeq");
          loadActivity();
        } else {
          abortChannel("activityController", "activitySeq");
          loadFeed();
        }
      });

      var unsubscribeAuth = auth.onChange(function (snapshot) {
        if (destroyed) {
          return;
        }
        var nextStatus = snapshot && snapshot.status ? snapshot.status : buildAuthStatusFallback(auth);
        var nextUser = snapshot && snapshot.user ? snapshot.user : null;
        var nextViewerId = snapshot && snapshot.isAuthenticated && nextUser && nextUser.id ? nextUser.id : null;
        var viewerChanged = nextViewerId !== state.viewerId;

        state.authStatus = nextStatus;
        state.authReason = (snapshot && snapshot.unavailableReason) || "";
        state.viewerId = nextViewerId;

        if (viewerChanged) {
          state.activityStale = true;
          state.activityLoadedUserId = null;
        }

        if (state.tab === "activity") {
          if (viewerChanged || nextStatus !== "loading" || state.activityStale) {
            loadActivity();
          }
        } else if (viewerChanged) {
          loadFeed();
        }

        if (modalSession.ref && modalSession.item && ui.modal.isOpen()) {
          renderCommentsModalContext(modalSession.targetType, modalSession.item);
          enforceGuestCommentReadOnly();
        }
      });
      cleanupTasks.push(unsubscribeAuth);

      registerListener(global, "pagehide", function (event) {
        if (event && event.persisted) {
          suspendForBfcache();
          return;
        }
        destroyController();
      });

      registerListener(global, "pageshow", function (event) {
        if (destroyed || !event || !event.persisted) {
          return;
        }
        if (state.anilistId && !state.animeTitle) {
          resolveDeepLinkedAnime(state.anilistId);
        }
        if (state.tab === "activity") {
          loadActivity();
        } else {
          loadFeed();
        }
      });
    }

    function abortAllRequestsAndTimers() {
      abortChannel("feedController", "feedSeq");
      abortChannel("activityController", "activitySeq");
      abortChannel("animeSearchController", "animeSearchSeq");
      abortChannel("animeLookupController", "animeLookupSeq");

      if (pickerState.timerId !== null) {
        clearTimeout(pickerState.timerId);
        pickerState.timerId = null;
      }
      if (modalSession.reopenTimerId !== null) {
        clearTimeout(modalSession.reopenTimerId);
        modalSession.reopenTimerId = null;
      }
    }

    function suspendForBfcache() {
      abortAllRequestsAndTimers();
      closeAnimeDropdown();
      if (ui && ui.modal && typeof ui.modal.isOpen === "function" && ui.modal.isOpen()) {
        ui.modal.close(false);
      }
    }

    function destroyController() {
      if (destroyed) {
        return;
      }
      destroyed = true;
      abortAllRequestsAndTimers();
      disconnectCommentsObserver();
      if (modalSession.threadHandle && typeof modalSession.threadHandle.destroy === "function") {
        modalSession.threadHandle.destroy();
        modalSession.threadHandle = null;
      }
      for (var i = 0; i < cleanupTasks.length; i += 1) {
        if (typeof cleanupTasks[i] === "function") {
          cleanupTasks[i]();
        }
      }
      cleanupTasks = [];
    }

    var initial = readUrlState();
    state.tab = initial.tab;
    state.category = initial.category;
    state.sort = initial.sort;
    state.anilistId = initial.anilistId;
    state.page = initial.page;

    bindEvents();
    syncTabsUi(false);
    renderCategoryChips();
    syncToolbarState();
    syncUrlState(true);

    if (typeof auth.init === "function") {
      auth.init().then(function (user) {
        if (destroyed) {
          return;
        }
        if (state.authStatus === "loading") {
          state.authStatus = user && auth.isAuthenticated() ? "authenticated" : "guest";
          if (state.tab === "activity") {
            loadActivity();
          }
        }
      });
    } else {
      state.authStatus = buildAuthStatusFallback(auth);
    }

    if (state.anilistId) {
      resolveDeepLinkedAnime(state.anilistId);
    }

    if (state.tab === "activity") {
      loadActivity();
    } else {
      loadFeed();
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initCommunityHub, { once: true });
  } else {
    initCommunityHub();
  }
})(window);
