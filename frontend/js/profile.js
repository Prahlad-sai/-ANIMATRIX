/*
  ANIMATRIX — User Profile page controller
  Phase 5, step 5.5c. Loads public profile metadata, community statistics,
  recent activity, and paginated author posts/reviews; supports owner-only
  displayName and bio editing, guest-safe comment threads, and bfcache lifecycle.
  Uses window.AnimatrixAPI, window.AnimatrixAuth, window.AnimatrixUI, and
  window.AnimatrixCommunityUI. Safe DOM APIs only; never exposes private fields.
*/
(function (global) {
  "use strict";

  var USERNAME_RE = /^[a-z0-9_]{3,24}$/;
  var MAX_DISPLAY_NAME_LENGTH = 50;
  var MAX_BIO_LENGTH = 300;
  var ACTIVITY_LIMIT = 10;
  var LIST_PER_PAGE = 12;
  var VALID_TABS = ["overview", "posts", "reviews"];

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
    var out = [];
    for (var i = 0; i < list.length; i += 1) {
      var item = list[i];
      if (item && typeof item === "object" && !Array.isArray(item)) {
        out.push(item);
      }
    }
    return out;
  }

  function hasControlChars(text, allowNewlines) {
    for (var i = 0; i < text.length; i += 1) {
      var code = text.charCodeAt(i);
      if (allowNewlines && code === 10) {
        continue;
      }
      if (code < 32 || code === 127) {
        return true;
      }
    }
    return false;
  }

  function validateDisplayNameInput(raw) {
    if (typeof raw !== "string") {
      return { ok: false, message: "Please enter a display name." };
    }
    if (hasControlChars(raw, false)) {
      return { ok: false, message: "Display name cannot contain control characters." };
    }
    var normalized = raw.trim().replace(/\s+/g, " ");
    if (!normalized || normalized.length > MAX_DISPLAY_NAME_LENGTH) {
      return {
        ok: false,
        message: "Display name must be between 1 and " + MAX_DISPLAY_NAME_LENGTH + " characters."
      };
    }
    return { ok: true, value: normalized };
  }

  function validateBioInput(raw) {
    if (raw === null || raw === undefined) {
      return { ok: true, value: null };
    }
    if (typeof raw !== "string") {
      return { ok: false, message: "Bio must be plain text." };
    }
    var normalized = raw.replace(/\r\n/g, "\n").replace(/\r/g, "\n").trim();
    if (hasControlChars(normalized, true)) {
      return { ok: false, message: "Bio contains invalid control characters." };
    }
    if (!normalized) {
      return { ok: true, value: null };
    }
    if (normalized.length > MAX_BIO_LENGTH) {
      return {
        ok: false,
        message: "Bio must be " + MAX_BIO_LENGTH + " characters or fewer."
      };
    }
    return { ok: true, value: normalized };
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

  function initProfilePage() {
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
      stateBox: document.getElementById("profile-state"),
      content: document.getElementById("profile-content"),
      avatar: document.getElementById("profile-avatar"),
      displayName: document.getElementById("profile-display-name"),
      username: document.getElementById("profile-username"),
      bio: document.getElementById("profile-bio"),
      joined: document.getElementById("profile-joined"),
      editBtn: document.getElementById("profile-edit-btn"),
      statPosts: document.getElementById("profile-stat-posts"),
      statReviews: document.getElementById("profile-stat-reviews"),
      statComments: document.getElementById("profile-stat-comments"),
      statReactions: document.getElementById("profile-stat-reactions"),
      tabsRoot: document.getElementById("profile-tabs"),
      tabOverview: document.getElementById("profile-tab-overview"),
      tabPosts: document.getElementById("profile-tab-posts"),
      tabReviews: document.getElementById("profile-tab-reviews"),
      panelOverview: document.getElementById("profile-panel-overview"),
      panelPosts: document.getElementById("profile-panel-posts"),
      panelReviews: document.getElementById("profile-panel-reviews"),
      viewAllPostsBtn: document.getElementById("profile-view-all-posts-btn"),
      viewAllReviewsBtn: document.getElementById("profile-view-all-reviews-btn"),
      recentPosts: document.getElementById("profile-recent-posts"),
      recentReviews: document.getElementById("profile-recent-reviews"),
      recentComments: document.getElementById("profile-recent-comments"),
      postsList: document.getElementById("profile-posts-list"),
      postsPagination: document.getElementById("profile-posts-pagination"),
      reviewsList: document.getElementById("profile-reviews-list"),
      reviewsPagination: document.getElementById("profile-reviews-pagination"),
      commentsModalHost: document.getElementById("profile-comments-modal-host"),
      commentsModalBody: document.getElementById("profile-comments-modal-body"),
      commentsContext: document.getElementById("profile-comments-context"),
      commentsThread: document.getElementById("profile-comments-thread")
    };

    if (!els.stateBox || !els.content || !els.tabsRoot) {
      return;
    }

    initialized = true;

    var state = {
      rawUsernameParam: null,
      username: "",
      usernameValid: true,
      tab: "overview",
      postsPage: 1,
      reviewsPage: 1,
      authStatus: "loading",
      authReason: "",
      viewerId: getAuthUserId(auth),
      profile: null,
      stats: null,
      postsLoadedFor: "",
      reviewsLoadedFor: "",
      renderedCards: {}
    };

    var asyncChannels = {
      profileSeq: 0,
      profileController: null,
      postsSeq: 0,
      postsController: null,
      reviewsSeq: 0,
      reviewsController: null
    };

    var modalSession = {
      ref: null,
      threadHandle: null,
      targetType: null,
      item: null,
      observer: null,
      reopenTimerId: null
    };

    var editSession = {
      controller: null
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
       URL State & Target Username Resolution
       ====================================================================== */

    function readUrlState() {
      var params = new URLSearchParams(global.location.search || "");
      var rawUser = params.get("username");
      if (rawUser === null) {
        rawUser = params.get("u");
      }

      var rawTab = (params.get("tab") || "overview").trim().toLowerCase();
      var tab = VALID_TABS.indexOf(rawTab) !== -1 ? rawTab : "overview";
      var page = parsePositiveInt(params.get("page")) || 1;

      var normalizedUser = "";
      var valid = true;
      if (rawUser !== null) {
        var trimmed = rawUser.trim().toLowerCase();
        if (USERNAME_RE.test(trimmed)) {
          normalizedUser = trimmed;
        } else {
          valid = false;
        }
      }

      return {
        rawUsernameParam: rawUser,
        username: normalizedUser,
        usernameValid: valid,
        tab: tab,
        page: page
      };
    }

    function syncUrlState(replace) {
      if (!global.history) {
        return;
      }
      var params = new URLSearchParams();
      if (state.username) {
        params.set("username", state.username);
      } else if (state.rawUsernameParam !== null) {
        params.set("username", state.rawUsernameParam);
      }
      if (state.tab !== "overview") {
        params.set("tab", state.tab);
      }
      var activePage = state.tab === "posts" ? state.postsPage : state.tab === "reviews" ? state.reviewsPage : 1;
      if (activePage > 1) {
        params.set("page", String(activePage));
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

    /* ======================================================================
       Tabs & Header Rendering
       ====================================================================== */

    var tabButtons = [
      { key: "overview", el: els.tabOverview, panel: els.panelOverview },
      { key: "posts", el: els.tabPosts, panel: els.panelPosts },
      { key: "reviews", el: els.tabReviews, panel: els.panelReviews }
    ];

    function syncTabsUi(shouldFocus) {
      for (var i = 0; i < tabButtons.length; i += 1) {
        var entry = tabButtons[i];
        var active = entry.key === state.tab;
        if (entry.el) {
          entry.el.setAttribute("aria-selected", active ? "true" : "false");
          entry.el.setAttribute("tabindex", active ? "0" : "-1");
          entry.el.classList.toggle("is-active", active);
          if (shouldFocus && active) {
            entry.el.focus();
          }
        }
        if (entry.panel) {
          entry.panel.hidden = !active;
        }
      }
    }

    function isOwnProfile() {
      var viewer = auth.getUser();
      return Boolean(
        auth.isAuthenticated() &&
          viewer &&
          viewer.id &&
          state.profile &&
          viewer.id === state.profile.id
      );
    }

    function syncEditButtonVisibility() {
      if (els.editBtn) {
        els.editBtn.hidden = !isOwnProfile();
      }
    }

    function renderProfileHeader(profile, stats) {
      var safeDisplayName = profile.displayName || profile.username || "Member";
      var safeHandle = profile.username || "member";
      var initial = safeDisplayName.charAt(0).toUpperCase();

      if (els.avatar) {
        els.avatar.textContent = initial;
      }
      if (els.displayName) {
        els.displayName.textContent = safeDisplayName;
      }
      if (els.username) {
        els.username.textContent = "@" + safeHandle;
      }
      if (els.bio) {
        if (typeof profile.bio === "string" && profile.bio.trim()) {
          els.bio.textContent = profile.bio;
          els.bio.classList.remove("profile-bio--empty");
        } else {
          els.bio.textContent = "No bio added yet.";
          els.bio.classList.add("profile-bio--empty");
        }
      }
      if (els.joined) {
        var joinedInfo = communityUi.formatTimestamp(profile.joinedAt);
        els.joined.textContent = joinedInfo.label;
        if (profile.joinedAt) {
          els.joined.setAttribute("datetime", profile.joinedAt);
        }
        if (joinedInfo.exact) {
          els.joined.title = joinedInfo.exact;
        }
      }

      document.title = safeDisplayName + " (@" + safeHandle + ") · ANIMATRIX";

      var safeStats = stats && typeof stats === "object" ? stats : {};
      var postsTotal = typeof safeStats.postsCount === "number" ? safeStats.postsCount : 0;
      var reviewsTotal = typeof safeStats.reviewsCount === "number" ? safeStats.reviewsCount : 0;
      var commentsTotal = typeof safeStats.commentsCount === "number" ? safeStats.commentsCount : 0;
      var reactionsTotal =
        typeof safeStats.reactionsGivenCount === "number" ? safeStats.reactionsGivenCount : 0;

      if (els.statPosts) {
        els.statPosts.textContent = String(postsTotal);
      }
      if (els.statReviews) {
        els.statReviews.textContent = String(reviewsTotal);
      }
      if (els.statComments) {
        els.statComments.textContent = String(commentsTotal);
      }
      if (els.statReactions) {
        els.statReactions.textContent = String(reactionsTotal);
      }

      if (els.viewAllPostsBtn) {
        els.viewAllPostsBtn.hidden = postsTotal === 0;
      }
      if (els.viewAllReviewsBtn) {
        els.viewAllReviewsBtn.hidden = reviewsTotal === 0;
      }

      syncEditButtonVisibility();
    }

    /* ======================================================================
       Shared Card Callbacks & Comments Modal Lifecycle
       ====================================================================== */

    function updateCardCommentCount(targetType, targetId, totalComments) {
      var list = state.renderedCards[targetType + ":" + targetId];
      if (!Array.isArray(list)) {
        return;
      }
      for (var i = 0; i < list.length; i += 1) {
        var entry = list[i];
        if (!entry || !entry.card || !entry.card.isConnected) {
          continue;
        }
        entry.item.commentCount = totalComments;
        var commentsBtn = entry.card.querySelector(".community-card__actions > button.btn");
        if (commentsBtn) {
          commentsBtn.textContent = totalComments === 1 ? "1 Comment" : totalComments + " Comments";
        }
      }
    }

    function registerRenderedCard(targetType, item, card) {
      var key = targetType + ":" + item.id;
      if (!Array.isArray(state.renderedCards[key])) {
        state.renderedCards[key] = [];
      }
      state.renderedCards[key].push({ item: item, card: card });
    }

    function refreshAllProfileViews() {
      state.postsLoadedFor = "";
      state.reviewsLoadedFor = "";
      loadProfile(false);
    }

    function buildPostCardOptions(viewer) {
      return {
        viewer: viewer,
        onSelectAnime: function (anime) {
          var id = parsePositiveInt(anime && anime.id);
          if (id) {
            global.location.href = "community.html?anilistId=" + encodeURIComponent(String(id));
          }
        },
        onReactionToggled: function () {
          if (isOwnProfile()) {
            loadProfile(true);
          }
        },
        onOpenComments: function (post) {
          openCommentsModal("post", post);
        },
        onEdit: function (post) {
          communityUi.openPostComposer({
            mode: "edit",
            post: post,
            onSuccess: refreshAllProfileViews
          });
        },
        onUpdated: refreshAllProfileViews,
        onDelete: function (post) {
          communityUi.confirmDeleteModal({
            title: "Delete Post",
            message: 'Delete "' + (post.title || "this post") + '" and all of its comments?',
            confirmLabel: "Delete Post",
            onConfirm: function () {
              return api.deletePost(post.id).then(function () {
                ui.toast.info("Post deleted.", "Removed");
                if (state.tab === "posts" && els.postsList && els.postsList.querySelectorAll("[data-post-id]").length <= 1 && state.postsPage > 1) {
                  state.postsPage -= 1;
                  syncUrlState(true);
                }
                refreshAllProfileViews();
              });
            }
          });
        },
        onDeleted: refreshAllProfileViews
      };
    }

    function buildReviewCardOptions(viewer) {
      return {
        viewer: viewer,
        onSelectAnime: function (anime) {
          var id = parsePositiveInt(anime && anime.id);
          if (id) {
            global.location.href = "community.html?anilistId=" + encodeURIComponent(String(id));
          }
        },
        onReactionToggled: function () {
          if (isOwnProfile()) {
            loadProfile(true);
          }
        },
        onOpenComments: function (review) {
          openCommentsModal("review", review);
        },
        onEdit: function (review) {
          communityUi.openReviewComposer({
            mode: "edit",
            review: review,
            onSuccess: refreshAllProfileViews
          });
        },
        onUpdated: refreshAllProfileViews,
        onDelete: function (review) {
          communityUi.confirmDeleteModal({
            title: "Delete Review",
            message: 'Delete your review "' + (review.title || "this review") + '"?',
            confirmLabel: "Delete Review",
            onConfirm: function () {
              return api.deleteReview(review.id).then(function () {
                ui.toast.info("Review deleted.", "Removed");
                if (state.tab === "reviews" && els.reviewsList && els.reviewsList.querySelectorAll("[data-review-id]").length <= 1 && state.reviewsPage > 1) {
                  state.reviewsPage -= 1;
                  syncUrlState(true);
                }
                refreshAllProfileViews();
              });
            }
          });
        },
        onDeleted: refreshAllProfileViews
      };
    }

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

      modalSession.ref = ui.modal.open({
        title: targetType === "review" ? "Review Discussion" : "Post Discussion",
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
          if (change && typeof change.totalComments === "number") {
            item.commentCount = change.totalComments;
            updateCardCommentCount(change.targetType, change.targetId, change.totalComments);
          }
          state.postsLoadedFor = "";
          state.reviewsLoadedFor = "";
          loadProfile(true);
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
       Edit Profile Modal (Owner Only)
       ====================================================================== */

    function openEditProfileModal() {
      if (!isOwnProfile() || !state.profile) {
        return;
      }

      var currentProfile = state.profile;
      var form = createEl("form", "auth-form");
      form.noValidate = true;

      var alertBox = createEl("div", "auth-alert");
      alertBox.hidden = true;
      alertBox.setAttribute("role", "alert");
      form.appendChild(alertBox);

      function showFormError(message, isWarning) {
        alertBox.className = "auth-alert" + (isWarning ? " auth-alert--warning" : "");
        alertBox.textContent = message;
        alertBox.hidden = false;
      }

      function clearFormError() {
        alertBox.textContent = "";
        alertBox.hidden = true;
      }

      // Display name field
      var nameField = createEl("div", "form-field");
      var nameLabel = createEl("label", "form-label", "Display name");
      nameLabel.setAttribute("for", "edit-profile-display-name");
      var nameInput = createEl("input", "form-input");
      nameInput.type = "text";
      nameInput.id = "edit-profile-display-name";
      nameInput.name = "displayName";
      nameInput.maxLength = MAX_DISPLAY_NAME_LENGTH;
      nameInput.required = true;
      nameInput.placeholder = "How others see you";
      nameInput.value = currentProfile.displayName || "";
      var nameHint = createEl("p", "form-hint", "1 to 50 characters.");
      nameHint.id = "edit-profile-display-name-hint";
      var nameErr = createEl("p", "form-error");
      nameErr.id = "edit-profile-display-name-error";
      nameErr.hidden = true;
      nameErr.setAttribute("role", "alert");
      nameInput.setAttribute("aria-describedby", nameHint.id + " " + nameErr.id);

      function setNameError(msg) {
        if (msg) {
          nameInput.setAttribute("aria-invalid", "true");
          nameErr.textContent = msg;
          nameErr.hidden = false;
        } else {
          nameInput.removeAttribute("aria-invalid");
          nameErr.textContent = "";
          nameErr.hidden = true;
        }
      }
      nameInput.addEventListener("input", function () {
        if (nameInput.getAttribute("aria-invalid") === "true") {
          setNameError("");
        }
      });

      nameField.appendChild(nameLabel);
      nameField.appendChild(nameInput);
      nameField.appendChild(nameHint);
      nameField.appendChild(nameErr);

      // Bio field
      var bioField = createEl("div", "form-field");
      var bioLabel = createEl("label", "form-label", "Bio (optional)");
      bioLabel.setAttribute("for", "edit-profile-bio");
      var bioInput = createEl("textarea", "form-textarea");
      bioInput.id = "edit-profile-bio";
      bioInput.name = "bio";
      bioInput.rows = 4;
      bioInput.maxLength = MAX_BIO_LENGTH;
      bioInput.placeholder = "Share your favorite anime genres, classics, or watching goals...";
      bioInput.value = typeof currentProfile.bio === "string" ? currentProfile.bio : "";

      var bioMeta = createEl("div", "comment-composer__footer");
      var bioHint = createEl("p", "form-hint", "Optional. Leave blank to clear.");
      bioHint.id = "edit-profile-bio-hint";
      var bioCount = createEl("span", "form-hint", String(bioInput.value.length) + " / " + MAX_BIO_LENGTH);
      bioMeta.appendChild(bioHint);
      bioMeta.appendChild(bioCount);

      var bioErr = createEl("p", "form-error");
      bioErr.id = "edit-profile-bio-error";
      bioErr.hidden = true;
      bioErr.setAttribute("role", "alert");
      bioInput.setAttribute("aria-describedby", bioHint.id + " " + bioErr.id);

      function setBioError(msg) {
        if (msg) {
          bioInput.setAttribute("aria-invalid", "true");
          bioErr.textContent = msg;
          bioErr.hidden = false;
        } else {
          bioInput.removeAttribute("aria-invalid");
          bioErr.textContent = "";
          bioErr.hidden = true;
        }
      }
      bioInput.addEventListener("input", function () {
        bioCount.textContent = String(bioInput.value.length) + " / " + MAX_BIO_LENGTH;
        if (bioInput.getAttribute("aria-invalid") === "true") {
          setBioError("");
        }
      });

      bioField.appendChild(bioLabel);
      bioField.appendChild(bioInput);
      bioField.appendChild(bioMeta);
      bioField.appendChild(bioErr);

      var actionsRow = createEl("div", "auth-form__actions");
      var cancelBtn = createEl("button", "btn btn--ghost", "Cancel");
      cancelBtn.type = "button";
      var submitBtn = createEl("button", "btn btn--primary", "Save Profile");
      submitBtn.type = "submit";
      actionsRow.appendChild(cancelBtn);
      actionsRow.appendChild(submitBtn);

      form.appendChild(nameField);
      form.appendChild(bioField);
      form.appendChild(actionsRow);

      var isSubmitting = false;
      var settled = false;
      var modalRef = null;

      function setBusy(busy) {
        isSubmitting = busy;
        nameInput.disabled = busy;
        bioInput.disabled = busy;
        cancelBtn.disabled = busy;
        submitBtn.disabled = busy;
        submitBtn.textContent = busy ? "Saving..." : "Save Profile";
      }

      cancelBtn.addEventListener("click", function () {
        if (modalRef) {
          modalRef.close();
        }
      });

      form.addEventListener("submit", function (event) {
        event.preventDefault();
        if (isSubmitting) {
          return;
        }
        clearFormError();
        setNameError("");
        setBioError("");

        var nameCheck = validateDisplayNameInput(nameInput.value);
        var bioCheck = validateBioInput(bioInput.value);

        if (!nameCheck.ok) {
          setNameError(nameCheck.message);
        }
        if (!bioCheck.ok) {
          setBioError(bioCheck.message);
        }
        if (!nameCheck.ok || !bioCheck.ok) {
          (!nameCheck.ok ? nameInput : bioInput).focus();
          return;
        }

        if (editSession.controller) {
          editSession.controller.abort();
        }
        editSession.controller = newController();
        setBusy(true);

        api
          .updateProfile(
            {
              displayName: nameCheck.value,
              bio: bioCheck.value
            },
            { signal: editSession.controller ? editSession.controller.signal : null }
          )
          .then(function (res) {
            if (destroyed || settled) {
              return;
            }
            editSession.controller = null;
            setBusy(false);
            settled = true;

            var updated = res && res.data ? res.data.profile : null;
            if (updated && state.profile) {
              state.profile.displayName = updated.displayName;
              state.profile.bio = updated.bio;
              renderProfileHeader(state.profile, state.stats);
            }

            if (ui && ui.toast) {
              ui.toast.success("Profile updated.", "Profile");
            }
            if (modalRef) {
              modalRef.close();
            }

            if (typeof auth.refreshSession === "function") {
              auth.refreshSession({ force: true });
            }
            refreshAllProfileViews();
          })
          .catch(function (err) {
            editSession.controller = null;
            setBusy(false);
            if (destroyed || (err && err.isAborted) || settled) {
              return;
            }
            showFormError(
              (err && err.message) || "Could not update profile. Please try again.",
              Boolean(err && (err.status === 429 || err.status === 503 || err.status === 403))
            );
          });
      });

      modalRef = ui.modal.open({
        title: "Edit Profile",
        content: form,
        size: "md",
        onOpen: function () {
          nameInput.focus();
        },
        onClose: function () {
          settled = true;
          if (editSession.controller) {
            editSession.controller.abort();
            editSession.controller = null;
          }
        }
      });
    }

    /* ======================================================================
       Profile & Tab Data Loading
       ====================================================================== */

    function renderRecentComments(comments) {
      if (!els.recentComments) {
        return;
      }
      els.recentComments.textContent = "";

      if (!Array.isArray(comments) || !comments.length) {
        communityUi.renderEmptyState(els.recentComments, {
          title: "No comments yet",
          message: "Recent comments and replies will appear here."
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

        var counts =
          comment.reactionCounts && typeof comment.reactionCounts === "object"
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

        els.recentComments.appendChild(card);
      }

      if (!els.recentComments.children.length) {
        communityUi.renderEmptyState(els.recentComments, {
          title: "No comments yet",
          message: "Recent comments and replies will appear here."
        });
      }
    }

    function loadAuthorPosts() {
      if (!state.username || !els.postsList) {
        return;
      }
      abortChannel("postsController", "postsSeq");
      var seq = asyncChannels.postsSeq;
      var controller = newController();
      asyncChannels.postsController = controller;

      if (els.postsPagination) {
        els.postsPagination.textContent = "";
      }
      communityUi.renderSkeletonList(els.postsList, 3, "post");

      api
        .listPosts({
          author: state.username,
          sort: "newest",
          page: state.postsPage,
          perPage: LIST_PER_PAGE,
          signal: controller ? controller.signal : null
        })
        .then(function (res) {
          if (destroyed || seq !== asyncChannels.postsSeq) {
            return;
          }
          asyncChannels.postsController = null;
          state.postsLoadedFor = state.username + ":" + state.postsPage;

          var items = res && res.data ? filterObjectItems(res.data.items) : [];
          var pagination = res && res.meta ? res.meta.pagination : null;
          var viewer = auth.getUser();

          els.postsList.removeAttribute("aria-busy");
          els.postsList.textContent = "";
          if (els.postsPagination) {
            els.postsPagination.textContent = "";
          }

          if (!items.length) {
            communityUi.renderEmptyState(els.postsList, {
              title: "No posts yet",
              message: "@" + state.username + " has not published any community discussions yet."
            });
            return;
          }

          var cardOpts = buildPostCardOptions(viewer);
          for (var i = 0; i < items.length; i += 1) {
            var postCard = communityUi.createPostCard(items[i], cardOpts);
            registerRenderedCard("post", items[i], postCard);
            els.postsList.appendChild(postCard);
          }

          if (els.postsPagination && pagination) {
            var pager = communityUi.createPagination(pagination, function (nextPage) {
              state.postsPage = nextPage;
              syncUrlState(false);
              loadAuthorPosts();
              if (typeof els.tabsRoot.scrollIntoView === "function") {
                els.tabsRoot.scrollIntoView({ behavior: "smooth", block: "start" });
              }
            });
            if (pager) {
              els.postsPagination.appendChild(pager);
            }
          }
        })
        .catch(function (err) {
          if (destroyed || (err && err.isAborted) || seq !== asyncChannels.postsSeq) {
            return;
          }
          asyncChannels.postsController = null;
          if (els.postsPagination) {
            els.postsPagination.textContent = "";
          }
          communityUi.renderErrorState(els.postsList, {
            title: "Could not load posts",
            message: (err && err.message) || "Please try again shortly.",
            retryLabel: "Try again",
            onRetry: loadAuthorPosts
          });
        });
    }

    function loadAuthorReviews() {
      if (!state.username || !els.reviewsList) {
        return;
      }
      abortChannel("reviewsController", "reviewsSeq");
      var seq = asyncChannels.reviewsSeq;
      var controller = newController();
      asyncChannels.reviewsController = controller;

      if (els.reviewsPagination) {
        els.reviewsPagination.textContent = "";
      }
      communityUi.renderSkeletonList(els.reviewsList, 3, "review");

      api
        .listReviews({
          author: state.username,
          sort: "newest",
          page: state.reviewsPage,
          perPage: LIST_PER_PAGE,
          signal: controller ? controller.signal : null
        })
        .then(function (res) {
          if (destroyed || seq !== asyncChannels.reviewsSeq) {
            return;
          }
          asyncChannels.reviewsController = null;
          state.reviewsLoadedFor = state.username + ":" + state.reviewsPage;

          var items = res && res.data ? filterObjectItems(res.data.items) : [];
          var pagination = res && res.meta ? res.meta.pagination : null;
          var viewer = auth.getUser();

          els.reviewsList.removeAttribute("aria-busy");
          els.reviewsList.textContent = "";
          if (els.reviewsPagination) {
            els.reviewsPagination.textContent = "";
          }

          if (!items.length) {
            communityUi.renderEmptyState(els.reviewsList, {
              title: "No reviews yet",
              message: "@" + state.username + " has not published any anime reviews yet."
            });
            return;
          }

          var cardOpts = buildReviewCardOptions(viewer);
          for (var i = 0; i < items.length; i += 1) {
            var reviewCard = communityUi.createReviewCard(items[i], cardOpts);
            registerRenderedCard("review", items[i], reviewCard);
            els.reviewsList.appendChild(reviewCard);
          }

          if (els.reviewsPagination && pagination) {
            var pager = communityUi.createPagination(pagination, function (nextPage) {
              state.reviewsPage = nextPage;
              syncUrlState(false);
              loadAuthorReviews();
              if (typeof els.tabsRoot.scrollIntoView === "function") {
                els.tabsRoot.scrollIntoView({ behavior: "smooth", block: "start" });
              }
            });
            if (pager) {
              els.reviewsPagination.appendChild(pager);
            }
          }
        })
        .catch(function (err) {
          if (destroyed || (err && err.isAborted) || seq !== asyncChannels.reviewsSeq) {
            return;
          }
          asyncChannels.reviewsController = null;
          if (els.reviewsPagination) {
            els.reviewsPagination.textContent = "";
          }
          communityUi.renderErrorState(els.reviewsList, {
            title: "Could not load reviews",
            message: (err && err.message) || "Please try again shortly.",
            retryLabel: "Try again",
            onRetry: loadAuthorReviews
          });
        });
    }

    function switchTab(nextTab, shouldFocus, replaceHistory) {
      if (VALID_TABS.indexOf(nextTab) === -1) {
        return;
      }
      state.tab = nextTab;
      syncTabsUi(shouldFocus);
      syncUrlState(Boolean(replaceHistory));

      if (state.username && state.profile) {
        if (nextTab === "posts" && state.postsLoadedFor !== state.username + ":" + state.postsPage) {
          loadAuthorPosts();
        } else if (nextTab === "reviews" && state.reviewsLoadedFor !== state.username + ":" + state.reviewsPage) {
          loadAuthorReviews();
        }
      }
    }

    function showMissingOrInvalidUsernameState() {
      els.content.hidden = true;
      if (state.rawUsernameParam !== null && !state.usernameValid) {
        communityUi.renderEmptyState(els.stateBox, {
          title: "Invalid username",
          message: "Usernames must be 3 to 24 characters using only letters, numbers, and underscores.",
          actionLabel: "Back to Community",
          onAction: function () {
            global.location.href = "community.html";
          }
        });
        return;
      }

      if (state.authStatus === "loading") {
        ui.renderState(
          els.stateBox,
          ui.createLoadingState({
            title: "Checking your account",
            message: "Looking up your ANIMATRIX profile..."
          }),
          true
        );
        return;
      }

      if (state.authStatus === "unavailable") {
        communityUi.renderErrorState(els.stateBox, {
          title: "No profile selected",
          message: "Open a member profile from Community or pass ?username=<username> in the URL.",
          retryLabel: "Go to Community",
          onRetry: function () {
            global.location.href = "community.html";
          }
        });
        return;
      }

      communityUi.renderEmptyState(els.stateBox, {
        title: "Sign in to view your profile",
        message: "Sign in to open your own profile, or choose any member from the Community Hub.",
        actionLabel: "Sign In",
        onAction: function () {
          auth.requireAuth({ tab: "login" });
        }
      });
    }

    function loadProfile(silentBackground) {
      if (!state.username) {
        var current = auth.getUser();
        if (state.rawUsernameParam === null && auth.isAuthenticated() && current && current.username && USERNAME_RE.test(current.username)) {
          state.username = current.username;
          syncUrlState(true);
        } else {
          showMissingOrInvalidUsernameState();
          return;
        }
      }

      abortChannel("profileController", "profileSeq");
      var seq = asyncChannels.profileSeq;
      var controller = newController();
      asyncChannels.profileController = controller;

      if (!silentBackground) {
        els.content.hidden = true;
        ui.renderState(
          els.stateBox,
          ui.createLoadingState({
            title: "Loading profile",
            message: "Fetching @" + state.username + "'s profile and community activity..."
          }),
          true
        );
      }

      api
        .getProfileActivity(state.username, {
          limit: ACTIVITY_LIMIT,
          signal: controller ? controller.signal : null
        })
        .then(function (res) {
          if (destroyed || seq !== asyncChannels.profileSeq) {
            return;
          }
          asyncChannels.profileController = null;
          els.stateBox.removeAttribute("aria-busy");
          els.stateBox.textContent = "";

          var data = res && res.data ? res.data : {};
          var profile = data.profile && typeof data.profile === "object" ? data.profile : null;
          if (!profile || !profile.username) {
            els.content.hidden = true;
            communityUi.renderEmptyState(els.stateBox, {
              title: "Profile not found",
              message: "We could not find an ANIMATRIX member named @" + state.username + ".",
              actionLabel: "Back to Community",
              onAction: function () {
                global.location.href = "community.html";
              }
            });
            return;
          }

          state.profile = {
            id: profile.id,
            username: profile.username,
            displayName: profile.displayName,
            bio: profile.bio,
            joinedAt: profile.joinedAt
          };
          state.stats = data.stats && typeof data.stats === "object" ? data.stats : {};
          state.renderedCards = {};

          renderProfileHeader(state.profile, state.stats);

          var viewer = auth.getUser();
          var recentPosts = filterObjectItems(data.recentPosts);
          var recentReviews = filterObjectItems(data.recentReviews);
          var recentComments = filterObjectItems(data.recentComments);

          if (els.recentPosts) {
            els.recentPosts.textContent = "";
            if (!recentPosts.length) {
              communityUi.renderEmptyState(els.recentPosts, {
                title: "No discussions yet",
                message: "@" + state.profile.username + " has not created any discussions yet."
              });
            } else {
              var postOpts = buildPostCardOptions(viewer);
              for (var i = 0; i < recentPosts.length; i += 1) {
                var pCard = communityUi.createPostCard(recentPosts[i], postOpts);
                registerRenderedCard("post", recentPosts[i], pCard);
                els.recentPosts.appendChild(pCard);
              }
            }
          }

          if (els.recentReviews) {
            els.recentReviews.textContent = "";
            if (!recentReviews.length) {
              communityUi.renderEmptyState(els.recentReviews, {
                title: "No reviews yet",
                message: "@" + state.profile.username + " has not published any anime reviews yet."
              });
            } else {
              var reviewOpts = buildReviewCardOptions(viewer);
              for (var j = 0; j < recentReviews.length; j += 1) {
                var rCard = communityUi.createReviewCard(recentReviews[j], reviewOpts);
                registerRenderedCard("review", recentReviews[j], rCard);
                els.recentReviews.appendChild(rCard);
              }
            }
          }

          renderRecentComments(recentComments);

          syncTabsUi(false);
          els.content.hidden = false;

          if (state.tab === "posts") {
            loadAuthorPosts();
          } else if (state.tab === "reviews") {
            loadAuthorReviews();
          }
        })
        .catch(function (err) {
          if (destroyed || (err && err.isAborted) || seq !== asyncChannels.profileSeq) {
            return;
          }
          asyncChannels.profileController = null;
          if (!silentBackground) {
            els.content.hidden = true;
            if (err && (err.status === 404 || err.code === "PROFILE_NOT_FOUND")) {
              communityUi.renderEmptyState(els.stateBox, {
                title: "Profile not found",
                message: "No ANIMATRIX user with handle @" + state.username + " was found.",
                actionLabel: "Back to Community",
                onAction: function () {
                  global.location.href = "community.html";
                }
              });
              return;
            }
            communityUi.renderErrorState(els.stateBox, {
              title: "Unable to load profile",
              message: (err && err.message) || "Please try again shortly.",
              retryLabel: "Try again",
              onRetry: function () {
                loadProfile(false);
              }
            });
          }
        });
    }

    /* ======================================================================
       Event Binding & Lifecycle
       ====================================================================== */

    function bindEvents() {
      if (els.editBtn) {
        registerListener(els.editBtn, "click", openEditProfileModal);
      }

      if (els.viewAllPostsBtn) {
        registerListener(els.viewAllPostsBtn, "click", function () {
          switchTab("posts", true, false);
        });
      }

      if (els.viewAllReviewsBtn) {
        registerListener(els.viewAllReviewsBtn, "click", function () {
          switchTab("reviews", true, false);
        });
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

      if (els.commentsThread) {
        registerListener(els.commentsThread, "click", guardGuestThreadClick, true);
        registerListener(els.commentsThread, "submit", guardGuestThreadSubmit, true);
      }

      registerListener(global, "popstate", function () {
        var next = readUrlState();
        var userChanged =
          next.username !== state.username || next.rawUsernameParam !== state.rawUsernameParam;
        state.rawUsernameParam = next.rawUsernameParam;
        state.username = next.username;
        state.usernameValid = next.usernameValid;
        state.tab = next.tab;
        if (next.tab === "posts") {
          state.postsPage = next.page;
        } else if (next.tab === "reviews") {
          state.reviewsPage = next.page;
        }
        syncTabsUi(false);
        if (userChanged) {
          state.profile = null;
          state.stats = null;
          state.postsLoadedFor = "";
          state.reviewsLoadedFor = "";
          loadProfile(false);
        } else if (state.username && state.profile) {
          if (state.tab === "posts" && state.postsLoadedFor !== state.username + ":" + state.postsPage) {
            loadAuthorPosts();
          } else if (state.tab === "reviews" && state.reviewsLoadedFor !== state.username + ":" + state.reviewsPage) {
            loadAuthorReviews();
          }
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

        if (!state.username && state.rawUsernameParam === null) {
          if (nextStatus !== "loading") {
            loadProfile(false);
          }
          return;
        }

        if (viewerChanged && state.username) {
          state.postsLoadedFor = "";
          state.reviewsLoadedFor = "";
          syncEditButtonVisibility();
          loadProfile(Boolean(state.profile));
        } else {
          syncEditButtonVisibility();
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
        state.postsLoadedFor = "";
        state.reviewsLoadedFor = "";
        loadProfile(false);
      });
    }

    function abortAllRequestsAndTimers() {
      abortChannel("profileController", "profileSeq");
      abortChannel("postsController", "postsSeq");
      abortChannel("reviewsController", "reviewsSeq");
      if (editSession.controller) {
        editSession.controller.abort();
        editSession.controller = null;
      }
      if (modalSession.reopenTimerId !== null) {
        clearTimeout(modalSession.reopenTimerId);
        modalSession.reopenTimerId = null;
      }
    }

    function suspendForBfcache() {
      abortAllRequestsAndTimers();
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
    state.rawUsernameParam = initial.rawUsernameParam;
    state.username = initial.username;
    state.usernameValid = initial.usernameValid;
    state.tab = initial.tab;
    if (initial.tab === "posts") {
      state.postsPage = initial.page;
    } else if (initial.tab === "reviews") {
      state.reviewsPage = initial.page;
    }

    bindEvents();
    syncTabsUi(false);

    if (typeof auth.init === "function") {
      auth.init().then(function (user) {
        if (destroyed) {
          return;
        }
        if (state.authStatus === "loading") {
          state.authStatus = user && auth.isAuthenticated() ? "authenticated" : "guest";
          if (!state.username && state.rawUsernameParam === null) {
            loadProfile(false);
          }
        }
      });
    } else {
      state.authStatus = buildAuthStatusFallback(auth);
    }

    loadProfile(false);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initProfilePage, { once: true });
  } else {
    initProfilePage();
  }
})(window);
