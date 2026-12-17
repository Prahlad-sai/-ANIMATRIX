/*
  ANIMATRIX — shared Community UI components
  Phase 5, step 5.3. Reusable posts, reviews, 1-level comment threads,
  reactions, composers, skeletons, states, and pagination controls.
  Uses window.AnimatrixAPI, window.AnimatrixAuth, and window.AnimatrixUI.
  Pure safe DOM construction with textContent; never uses innerHTML or Web Storage.
*/
(function (global) {
  "use strict";

  var api = global.AnimatrixAPI;
  var auth = global.AnimatrixAuth;
  var ui = global.AnimatrixUI;

  var POST_CATEGORIES = [
    { value: "discussion", label: "Discussion" },
    { value: "question", label: "Question" },
    { value: "recommendation", label: "Recommendation" },
    { value: "theory", label: "Theory" },
    { value: "news", label: "News" },
    { value: "general", label: "General" }
  ];

  var CATEGORY_LABELS = {
    discussion: "Discussion",
    question: "Question",
    recommendation: "Recommendation",
    theory: "Theory",
    news: "News",
    general: "General"
  };

  var REACTION_SPECS = [
    { type: "like", label: "Like", iconPath: "M12 21s-7-4.5-9-9a5.2 5.2 0 0 1 9-4.5A5.2 5.2 0 0 1 21 12c-2 4.5-9 9-9 9z" },
    { type: "helpful", label: "Helpful", iconPath: "M12 3l2.6 5.4 6 .9-4.3 4.2 1 6-5.3-2.8-5.3 2.8 1-6L3.4 9.3l6-.9z" },
    { type: "sakura", label: "Sakura", iconPath: "M12 3.5c1.8 2.2 2.4 4.2 1.2 6.1 2-1 4.1-.7 5.8.9-1.9 1.7-3.9 2.2-5.9 1.3 1.4 1.8 1.5 3.9.1 5.9-1.8-1.4-2.8-3.2-2.6-5.3-1.4 1.7-3.3 2.4-5.6 1.9.6-2.1 2-3.6 4.1-4.3-2.1-.6-3.5-2-4-4.1 2.2-.4 4 .3 5.4 2-.1-1.9.5-3.4 1.5-4.5z" }
  ];

  var MAX_TITLE_LENGTH = 160;
  var MAX_POST_BODY_LENGTH = 5000;
  var MAX_REVIEW_BODY_LENGTH = 10000;
  var MAX_COMMENT_BODY_LENGTH = 2000;
  var MIN_RATING = 1;
  var MAX_RATING = 10;

  var SVG_NS = "http://www.w3.org/2000/svg";
  var localIdCounter = 0;

  function nextLocalId(prefix) {
    localIdCounter += 1;
    return (prefix || "community") + "-" + localIdCounter;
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

  function createSvgIcon(pathData) {
    var svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("width", "14");
    svg.setAttribute("height", "14");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "1.75");
    svg.setAttribute("stroke-linecap", "round");
    svg.setAttribute("stroke-linejoin", "round");
    var path = document.createElementNS(SVG_NS, "path");
    path.setAttribute("d", pathData);
    svg.appendChild(path);
    return svg;
  }

  var PROFILE_USERNAME_RE = /^[a-z0-9_]{3,24}$/;

  function isSafeHttpUrl(url) {
    return typeof url === "string" && /^https?:\/\//i.test(url.trim());
  }

  function buildProfileHref(username) {
    if (typeof username !== "string") {
      return "";
    }
    var trimmed = username.trim().toLowerCase();
    if (!PROFILE_USERNAME_RE.test(trimmed)) {
      return "";
    }
    return "profile.html?username=" + encodeURIComponent(trimmed);
  }

  function hasControlChars(text, allowNewlines) {
    for (var i = 0; i < text.length; i += 1) {
      var code = text.charCodeAt(i);
      if (allowNewlines && (code === 10 || code === 13)) {
        continue;
      }
      if (code < 32 || code === 127) {
        return true;
      }
    }
    return false;
  }

  function parseUtcTimestamp(raw) {
    if (typeof raw !== "string" || !raw.trim()) {
      return null;
    }
    var trimmed = raw.trim();
    var isoString = trimmed;
    if (/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/.test(trimmed)) {
      isoString = trimmed.replace(" ", "T") + "Z";
    } else if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$/.test(trimmed)) {
      isoString = trimmed + "Z";
    }
    var parsed = new Date(isoString);
    if (Number.isNaN(parsed.getTime())) {
      return null;
    }
    return parsed;
  }

  function formatTimestamp(raw) {
    var date = parseUtcTimestamp(raw);
    if (!date) {
      return { label: "Just now", exact: "" };
    }
    var diffMs = Date.now() - date.getTime();
    var diffSec = Math.floor(diffMs / 1000);
    var label = "";

    if (diffSec < 60 && diffSec >= -60) {
      label = "Just now";
    } else if (diffSec >= 60 && diffSec < 3600) {
      label = Math.floor(diffSec / 60) + "m ago";
    } else if (diffSec >= 3600 && diffSec < 86400) {
      label = Math.floor(diffSec / 3600) + "h ago";
    } else if (diffSec >= 86400 && diffSec < 604800) {
      label = Math.floor(diffSec / 86400) + "d ago";
    } else if (typeof Intl !== "undefined" && typeof Intl.DateTimeFormat === "function") {
      label = new Intl.DateTimeFormat(undefined, {
        month: "short",
        day: "numeric",
        year: "numeric"
      }).format(date);
    } else {
      label = date.toISOString().slice(0, 10);
    }

    var exact =
      typeof Intl !== "undefined" && typeof Intl.DateTimeFormat === "function"
        ? new Intl.DateTimeFormat(undefined, {
            dateStyle: "medium",
            timeStyle: "short"
          }).format(date)
        : date.toISOString();

    return { label: label, exact: exact };
  }

  function getActiveViewer() {
    if (auth && typeof auth.getUser === "function") {
      return auth.getUser();
    }
    return null;
  }

  function isOwner(item, viewer) {
    var active = viewer || getActiveViewer();
    return Boolean(active && item && item.author && active.id === item.author.id);
  }

  function createSpoilerBody(bodyText, isSpoiler, bodyClassName) {
    var cleanBody = typeof bodyText === "string" ? bodyText : "";
    if (!isSpoiler) {
      return createEl("p", bodyClassName || "community-card__body", cleanBody);
    }

    var box = createEl("div", "spoiler-box");
    var bar = createEl("div", "spoiler-box__bar");
    bar.appendChild(createEl("span", "spoiler-box__label", "Contains Spoilers"));

    var revealBtn = createEl("button", "btn btn--ghost btn--sm", "Reveal spoiler");
    revealBtn.type = "button";
    revealBtn.setAttribute("aria-expanded", "false");

    var contentEl = createEl("div", "spoiler-box__content");
    contentEl.hidden = true;
    contentEl.appendChild(createEl("p", bodyClassName || "community-card__body", cleanBody));

    revealBtn.addEventListener("click", function () {
      var nextExpanded = contentEl.hidden;
      contentEl.hidden = !nextExpanded;
      revealBtn.setAttribute("aria-expanded", nextExpanded ? "true" : "false");
      revealBtn.textContent = nextExpanded ? "Hide spoiler" : "Reveal spoiler";
    });

    bar.appendChild(revealBtn);
    box.appendChild(bar);
    box.appendChild(contentEl);
    return box;
  }

  function createAnimeSnapshotChip(anime, options) {
    if (!anime || !anime.title) {
      return null;
    }
    var opts = options || {};
    var interactive = typeof opts.onSelectAnime === "function";
    var chip = createEl(interactive ? "button" : "div", "anime-chip");
    if (interactive) {
      chip.type = "button";
      chip.addEventListener("click", function () {
        opts.onSelectAnime(anime);
      });
    }

    var safePoster = isSafeHttpUrl(anime.posterUrl) ? anime.posterUrl.trim() : "";
    if (safePoster) {
      var img = document.createElement("img");
      img.className = "anime-chip__thumb";
      img.src = safePoster;
      img.alt = anime.title + " poster";
      img.loading = "lazy";
      img.decoding = "async";
      img.addEventListener("error", function () {
        img.replaceWith(createEl("span", "anime-chip__placeholder", anime.title.charAt(0).toUpperCase()));
      });
      chip.appendChild(img);
    } else {
      chip.appendChild(createEl("span", "anime-chip__placeholder", anime.title.charAt(0).toUpperCase()));
    }

    var textWrap = createEl("span", "anime-chip__text");
    textWrap.appendChild(createEl("span", "anime-chip__eyebrow", "Linked Anime · AniList #" + (anime.id || "")));
    textWrap.appendChild(createEl("span", "anime-chip__title", anime.title));
    chip.appendChild(textWrap);
    return chip;
  }

  /* ========================================================================
     Reaction Bar
     ======================================================================== */

  function normalizeCounts(raw) {
    var counts = raw && typeof raw === "object" ? raw : {};
    return {
      like: typeof counts.like === "number" ? counts.like : 0,
      helpful: typeof counts.helpful === "number" ? counts.helpful : 0,
      sakura: typeof counts.sakura === "number" ? counts.sakura : 0,
      total: typeof counts.total === "number" ? counts.total : 0
    };
  }

  function createReactionBar(targetType, targetId, initialCounts, initialViewerReactions, options) {
    var opts = options || {};
    var counts = normalizeCounts(initialCounts);
    var activeSet = {};
    if (Array.isArray(initialViewerReactions)) {
      for (var i = 0; i < initialViewerReactions.length; i += 1) {
        activeSet[initialViewerReactions[i]] = true;
      }
    }

    var bar = createEl("div", "reaction-bar");
    bar.setAttribute("role", "group");
    bar.setAttribute("aria-label", "Reactions");

    var inFlight = false;
    var buttonsByType = {};

    function isBarConnected() {
      return typeof bar.isConnected === "boolean" ? bar.isConnected : document.body.contains(bar);
    }

    function syncView() {
      for (var j = 0; j < REACTION_SPECS.length; j += 1) {
        var spec = REACTION_SPECS[j];
        var entry = buttonsByType[spec.type];
        if (!entry) {
          continue;
        }
        var active = Boolean(activeSet[spec.type]);
        entry.button.setAttribute("aria-pressed", active ? "true" : "false");
        entry.button.disabled = inFlight;
        entry.countEl.textContent = String(counts[spec.type] || 0);
      }
    }

    function applyServerPayload(data) {
      if (!data || typeof data !== "object") {
        return;
      }
      counts = normalizeCounts(data.reactionCounts);
      activeSet = {};
      if (Array.isArray(data.viewerReactions)) {
        for (var k = 0; k < data.viewerReactions.length; k += 1) {
          activeSet[data.viewerReactions[k]] = true;
        }
      }
      syncView();
      if (typeof opts.onToggled === "function") {
        opts.onToggled(data);
      }
    }

    function handleToggle(reactionType) {
      if (inFlight || !api || !isBarConnected()) {
        return;
      }

      var authPromise =
        auth && typeof auth.requireAuth === "function"
          ? auth.requireAuth({ tab: "login" })
          : Promise.resolve(getActiveViewer());

      authPromise.then(function (user) {
        if (!user || inFlight || !isBarConnected()) {
          return;
        }

        inFlight = true;
        syncView();

        api
          .toggleReaction({
            targetType: targetType,
            targetId: targetId,
            reactionType: reactionType
          })
          .then(function (res) {
            inFlight = false;
            if (!isBarConnected()) {
              return;
            }
            applyServerPayload(res ? res.data : null);
          })
          .catch(function (err) {
            inFlight = false;
            if (isBarConnected()) {
              syncView();
            }
            if ((err && err.isAborted) || !isBarConnected()) {
              return;
            }
            if (ui && ui.toast) {
              var msg = (err && err.message) || "Could not update reaction.";
              if (err && err.status === 429) {
                ui.toast.warning(msg, "Rate Limit Reached");
              } else {
                ui.toast.error(msg, "Reaction Failed");
              }
            }
          });
      });
    }

    for (var idx = 0; idx < REACTION_SPECS.length; idx += 1) {
      (function (spec) {
        var btn = createEl("button", "reaction-btn reaction-btn--" + spec.type);
        btn.type = "button";
        btn.appendChild(createSvgIcon(spec.iconPath));
        btn.appendChild(createEl("span", null, spec.label));
        var countEl = createEl("span", "reaction-btn__count", String(counts[spec.type] || 0));
        btn.appendChild(countEl);
        btn.addEventListener("click", function () {
          handleToggle(spec.type);
        });
        buttonsByType[spec.type] = { button: btn, countEl: countEl };
        bar.appendChild(btn);
      })(REACTION_SPECS[idx]);
    }

    syncView();
    return bar;
  }

  /* ========================================================================
     Shared Header, Owner Actions & Confirm Delete Modal
     ======================================================================== */

  function confirmDeleteModal(options) {
    var opts = options || {};
    if (!ui || !ui.modal) {
      return Promise.resolve(false);
    }

    return new Promise(function (resolve) {
      var settled = false;
      var deleting = false;
      var bodyWrap = createEl("div", "auth-modal");
      var msgEl = createEl(
        "p",
        "auth-modal__intro",
        opts.message || "This action permanently removes this item and cannot be undone."
      );
      bodyWrap.appendChild(msgEl);

      var modalRef = null;
      var backdropEl = null;

      function onKeyDownCapture(event) {
        if (deleting && event.key === "Escape") {
          event.preventDefault();
          event.stopImmediatePropagation();
        }
      }

      function onBackdropClickCapture(event) {
        if (deleting && backdropEl && event.target === backdropEl) {
          event.preventDefault();
          event.stopImmediatePropagation();
        }
      }

      function detachGuards() {
        document.removeEventListener("keydown", onKeyDownCapture, true);
        if (backdropEl) {
          backdropEl.removeEventListener("click", onBackdropClickCapture, true);
        }
      }

      function setDeletingState(busy) {
        deleting = busy;
        var dialog = modalRef && modalRef.dialog ? modalRef.dialog : null;
        if (!backdropEl && dialog && dialog.parentNode) {
          backdropEl = dialog.parentNode;
        }

        if (busy) {
          document.addEventListener("keydown", onKeyDownCapture, true);
          if (backdropEl) {
            backdropEl.addEventListener("click", onBackdropClickCapture, true);
          }
        } else {
          detachGuards();
        }

        if (dialog) {
          var closeBtn = dialog.querySelector(".modal__close");
          if (closeBtn) {
            closeBtn.disabled = busy;
          }
          var footerBtns = dialog.querySelectorAll(".modal__footer button");
          for (var i = 0; i < footerBtns.length; i += 1) {
            footerBtns[i].disabled = busy;
          }
          if (footerBtns.length > 1) {
            footerBtns[1].textContent = busy ? "Deleting..." : opts.confirmLabel || "Delete";
          }
        }
      }

      function finish(result) {
        if (settled) {
          return;
        }
        settled = true;
        resolve(result);
      }

      modalRef = ui.modal.open({
        title: opts.title || "Confirm Delete",
        content: bodyWrap,
        size: "sm",
        actions: [
          {
            label: "Cancel",
            variant: "ghost",
            onClick: function () {
              if (!deleting && modalRef) {
                modalRef.close();
              }
            }
          },
          {
            label: opts.confirmLabel || "Delete",
            variant: "sakura",
            onClick: function () {
              if (deleting) {
                return;
              }
              if (typeof opts.onConfirm !== "function") {
                if (modalRef) {
                  modalRef.close();
                }
                finish(true);
                return;
              }

              setDeletingState(true);

              Promise.resolve(opts.onConfirm())
                .then(function () {
                  setDeletingState(false);
                  finish(true);
                  if (modalRef && ui.modal.isOpen()) {
                    modalRef.close();
                  }
                })
                .catch(function (err) {
                  setDeletingState(false);
                  if (ui && ui.toast) {
                    ui.toast.error(
                      (err && err.message) || "Delete failed. Please try again.",
                      "Delete Failed"
                    );
                  }
                });
            }
          }
        ],
        onClose: function () {
          detachGuards();
          finish(false);
        }
      });
    });
  }

  function buildAuthorHeader(item, badges, isCompact) {
    var author = item && item.author ? item.author : { username: "member", displayName: "Member" };
    var header = createEl("header", isCompact ? "comment-card__header" : "community-card__header");
    var rawUsername = typeof author.username === "string" ? author.username.trim() : "";
    var normalizedUsername = rawUsername.toLowerCase();
    var displayLabel = author.displayName || rawUsername || "Member";
    var profileHref = buildProfileHref(rawUsername);

    var authorWrap = createEl("div", "community-card__author");
    var avatar = createEl(
      "span",
      "community-card__avatar",
      displayLabel.charAt(0).toUpperCase()
    );
    avatar.setAttribute("aria-hidden", "true");

    var metaCol = createEl("div", "community-card__author-meta");
    var nameLine = createEl("div", "community-card__author-line");
    if (profileHref) {
      var authorLink = createEl("a", "community-card__author-link");
      authorLink.href = profileHref;
      authorLink.setAttribute(
        "aria-label",
        "View profile for " + displayLabel + " (@" + normalizedUsername + ")"
      );
      authorLink.appendChild(createEl("span", "community-card__name", displayLabel));
      authorLink.appendChild(createEl("span", "community-card__handle", "@" + normalizedUsername));
      nameLine.appendChild(authorLink);
    } else {
      nameLine.appendChild(createEl("span", "community-card__name", displayLabel));
      nameLine.appendChild(
        createEl("span", "community-card__handle", "@" + (rawUsername || "member"))
      );
    }

    var timeInfo = formatTimestamp(item.createdAt);
    var timeRow = createEl("div", "community-card__time-row");
    var timeEl = createEl("time", null, timeInfo.label);
    if (item.createdAt) {
      timeEl.setAttribute("datetime", item.createdAt);
    }
    if (timeInfo.exact) {
      timeEl.title = timeInfo.exact;
    }
    timeRow.appendChild(timeEl);

    if (item.updatedAt && item.createdAt && item.updatedAt !== item.createdAt) {
      var editedEl = createEl("span", "community-card__edited", "· edited");
      var editedInfo = formatTimestamp(item.updatedAt);
      if (editedInfo.exact) {
        editedEl.title = "Edited " + editedInfo.exact;
      }
      timeRow.appendChild(editedEl);
    }

    metaCol.appendChild(nameLine);
    metaCol.appendChild(timeRow);
    authorWrap.appendChild(avatar);
    authorWrap.appendChild(metaCol);
    header.appendChild(authorWrap);

    if (Array.isArray(badges) && badges.length) {
      var badgeGroup = createEl("div", "community-card__badges");
      for (var i = 0; i < badges.length; i += 1) {
        badgeGroup.appendChild(badges[i]);
      }
      header.appendChild(badgeGroup);
    }

    return header;
  }

  /* ========================================================================
     Post & Review Cards
     ======================================================================== */

  function createPostCard(post, options) {
    var opts = options || {};
    var viewer = opts.viewer !== undefined ? opts.viewer : getActiveViewer();
    var card = createEl("article", "community-card");
    card.dataset.postId = String(post.id);

    var badges = [];
    var catLabel = CATEGORY_LABELS[post.category] || post.category || "Discussion";
    if (ui && typeof ui.createGenreBadge === "function") {
      badges.push(ui.createGenreBadge(catLabel, { variant: "violet" }));
      if (post.spoiler) {
        badges.push(ui.createGenreBadge("Spoiler", { variant: "sakura" }));
      }
    }

    card.appendChild(buildAuthorHeader(post, badges, false));

    if (post.anime) {
      var chip = createAnimeSnapshotChip(post.anime, { onSelectAnime: opts.onSelectAnime });
      if (chip) {
        card.appendChild(chip);
      }
    }

    card.appendChild(createEl("h3", "community-card__title", post.title || ""));
    card.appendChild(createSpoilerBody(post.body, Boolean(post.spoiler), "community-card__body"));

    var footer = createEl("footer", "community-card__footer");
    var leftActions = createEl("div", "community-card__actions");
    leftActions.appendChild(
      createReactionBar("post", post.id, post.reactionCounts, post.viewerReactions, {
        onToggled: opts.onReactionToggled
      })
    );

    var commentCount = typeof post.commentCount === "number" ? post.commentCount : 0;
    var commentLabel = commentCount === 1 ? "1 Comment" : commentCount + " Comments";
    if (typeof opts.onOpenComments === "function") {
      var commentsBtn = createEl("button", "btn btn--ghost btn--sm", commentLabel);
      commentsBtn.type = "button";
      commentsBtn.addEventListener("click", function () {
        opts.onOpenComments(post);
      });
      leftActions.appendChild(commentsBtn);
    } else {
      leftActions.appendChild(createEl("span", "genre-badge", commentLabel));
    }
    footer.appendChild(leftActions);

    if (isOwner(post, viewer)) {
      var ownerActions = createEl("div", "community-card__owner");
      var editBtn = createEl("button", "btn btn--secondary btn--sm", "Edit");
      editBtn.type = "button";
      editBtn.addEventListener("click", function () {
        if (typeof opts.onEdit === "function") {
          opts.onEdit(post);
        } else {
          openPostComposer({
            mode: "edit",
            post: post,
            onSuccess: opts.onUpdated
          });
        }
      });

      var deleteBtn = createEl("button", "btn btn--ghost btn--sm", "Delete");
      deleteBtn.type = "button";
      deleteBtn.addEventListener("click", function () {
        if (typeof opts.onDelete === "function") {
          opts.onDelete(post);
          return;
        }
        confirmDeleteModal({
          title: "Delete Post",
          message: "Delete \"" + (post.title || "this post") + "\" and all of its comments?",
          confirmLabel: "Delete Post",
          onConfirm: function () {
            return api.deletePost(post.id).then(function () {
              if (ui && ui.toast) {
                ui.toast.info("Post deleted.", "Removed");
              }
              if (typeof opts.onDeleted === "function") {
                opts.onDeleted(post);
              }
            });
          }
        });
      });

      ownerActions.appendChild(editBtn);
      ownerActions.appendChild(deleteBtn);
      footer.appendChild(ownerActions);
    }

    card.appendChild(footer);
    return card;
  }

  function createReviewCard(review, options) {
    var opts = options || {};
    var viewer = opts.viewer !== undefined ? opts.viewer : getActiveViewer();
    var card = createEl("article", "community-card");
    card.dataset.reviewId = String(review.id);

    var badges = [];
    if (ui && typeof ui.createRatingBadge === "function") {
      badges.push(
        ui.createRatingBadge(String(review.rating) + "/10", {
          variant: review.rating >= 8 ? "high" : review.rating >= 6 ? "mid" : "low",
          label: "Rated " + review.rating + " out of 10"
        })
      );
    }
    if (review.spoiler && ui && typeof ui.createGenreBadge === "function") {
      badges.push(ui.createGenreBadge("Spoiler", { variant: "sakura" }));
    }

    card.appendChild(buildAuthorHeader(review, badges, false));

    if (review.anime) {
      var chip = createAnimeSnapshotChip(review.anime, { onSelectAnime: opts.onSelectAnime });
      if (chip) {
        card.appendChild(chip);
      }
    }

    card.appendChild(createEl("h3", "community-card__title", review.title || ""));
    card.appendChild(createSpoilerBody(review.body, Boolean(review.spoiler), "community-card__body"));

    var footer = createEl("footer", "community-card__footer");
    var leftActions = createEl("div", "community-card__actions");
    leftActions.appendChild(
      createReactionBar("review", review.id, review.reactionCounts, review.viewerReactions, {
        onToggled: opts.onReactionToggled
      })
    );

    var commentCount = typeof review.commentCount === "number" ? review.commentCount : 0;
    var commentLabel = commentCount === 1 ? "1 Comment" : commentCount + " Comments";
    if (typeof opts.onOpenComments === "function") {
      var commentsBtn = createEl("button", "btn btn--ghost btn--sm", commentLabel);
      commentsBtn.type = "button";
      commentsBtn.addEventListener("click", function () {
        opts.onOpenComments(review);
      });
      leftActions.appendChild(commentsBtn);
    } else {
      leftActions.appendChild(createEl("span", "genre-badge", commentLabel));
    }
    footer.appendChild(leftActions);

    if (isOwner(review, viewer)) {
      var ownerActions = createEl("div", "community-card__owner");
      var editBtn = createEl("button", "btn btn--secondary btn--sm", "Edit");
      editBtn.type = "button";
      editBtn.addEventListener("click", function () {
        if (typeof opts.onEdit === "function") {
          opts.onEdit(review);
        } else {
          openReviewComposer({
            mode: "edit",
            review: review,
            onSuccess: opts.onUpdated
          });
        }
      });

      var deleteBtn = createEl("button", "btn btn--ghost btn--sm", "Delete");
      deleteBtn.type = "button";
      deleteBtn.addEventListener("click", function () {
        if (typeof opts.onDelete === "function") {
          opts.onDelete(review);
          return;
        }
        confirmDeleteModal({
          title: "Delete Review",
          message: "Delete your review \"" + (review.title || "this review") + "\"?",
          confirmLabel: "Delete Review",
          onConfirm: function () {
            return api.deleteReview(review.id).then(function () {
              if (ui && ui.toast) {
                ui.toast.info("Review deleted.", "Removed");
              }
              if (typeof opts.onDeleted === "function") {
                opts.onDeleted(review);
              }
            });
          }
        });
      });

      ownerActions.appendChild(editBtn);
      ownerActions.appendChild(deleteBtn);
      footer.appendChild(ownerActions);
    }

    card.appendChild(footer);
    return card;
  }

  /* ========================================================================
     Post & Review Composers (Create / Edit Modals)
     ======================================================================== */

  function createFormAlert() {
    var box = createEl("div", "auth-alert");
    box.hidden = true;
    box.setAttribute("role", "alert");
    return {
      element: box,
      show: function (message, isWarning) {
        box.className = "auth-alert" + (isWarning ? " auth-alert--warning" : "");
        box.textContent = message;
        box.hidden = false;
      },
      clear: function () {
        box.textContent = "";
        box.hidden = true;
      }
    };
  }

  function createModalField(options) {
    var field = createEl("div", "form-field");
    var label = createEl("label", "form-label", options.label);
    label.setAttribute("for", options.id);
    field.appendChild(label);

    var control;
    if (options.kind === "textarea") {
      control = createEl("textarea", "form-textarea");
      if (options.rows) {
        control.rows = options.rows;
      }
    } else if (options.kind === "select") {
      control = createEl("select", "form-select");
      var list = Array.isArray(options.options) ? options.options : [];
      for (var i = 0; i < list.length; i += 1) {
        var optEl = document.createElement("option");
        optEl.value = String(list[i].value);
        optEl.textContent = list[i].label;
        control.appendChild(optEl);
      }
    } else {
      control = createEl("input", "form-input");
      control.type = options.type || "text";
      if (options.min !== undefined) {
        control.min = String(options.min);
      }
      if (options.max !== undefined) {
        control.max = String(options.max);
      }
    }

    control.id = options.id;
    control.name = options.name;
    if (options.placeholder) {
      control.placeholder = options.placeholder;
    }
    if (typeof options.maxLength === "number") {
      control.maxLength = options.maxLength;
    }
    if (options.required) {
      control.required = true;
    }
    if (options.disabled) {
      control.disabled = true;
    }
    if (options.value !== undefined && options.value !== null) {
      control.value = String(options.value);
    }

    field.appendChild(control);

    var described = [];
    var counterEl = null;
    if (options.hint || typeof options.maxLength === "number" && options.showCount) {
      var metaRow = createEl("div", "comment-composer__footer");
      if (options.hint) {
        var hint = createEl("p", "form-hint", options.hint);
        hint.id = options.id + "-hint";
        described.push(hint.id);
        metaRow.appendChild(hint);
      } else {
        metaRow.appendChild(createEl("span"));
      }
      if (options.showCount && typeof options.maxLength === "number") {
        counterEl = createEl("span", "form-hint", String(control.value.length) + " / " + options.maxLength);
        metaRow.appendChild(counterEl);
      }
      field.appendChild(metaRow);
    }

    var errorEl = createEl("p", "form-error");
    errorEl.id = options.id + "-error";
    errorEl.hidden = true;
    errorEl.setAttribute("role", "alert");
    described.push(errorEl.id);
    field.appendChild(errorEl);

    if (described.length) {
      control.setAttribute("aria-describedby", described.join(" "));
    }

    function setError(message) {
      if (message) {
        control.setAttribute("aria-invalid", "true");
        errorEl.textContent = message;
        errorEl.hidden = false;
      } else {
        control.removeAttribute("aria-invalid");
        errorEl.textContent = "";
        errorEl.hidden = true;
      }
    }

    control.addEventListener("input", function () {
      if (counterEl && typeof options.maxLength === "number") {
        counterEl.textContent = String(control.value.length) + " / " + options.maxLength;
      }
      if (control.getAttribute("aria-invalid") === "true") {
        setError("");
      }
    });

    return {
      element: field,
      control: control,
      setError: setError
    };
  }

  function validateTitleValue(raw) {
    if (typeof raw !== "string") {
      return { ok: false, message: "Title is required." };
    }
    var trimmed = raw.replace(/\r\n/g, "\n").replace(/\r/g, "\n").trim();
    if (!trimmed || hasControlChars(trimmed, false) || trimmed.length > MAX_TITLE_LENGTH) {
      return {
        ok: false,
        message: "Title must be 1 to " + MAX_TITLE_LENGTH + " single-line characters."
      };
    }
    return { ok: true, value: trimmed };
  }

  function validateBodyValue(raw, maxLen, label) {
    if (typeof raw !== "string") {
      return { ok: false, message: label + " is required." };
    }
    var normalized = raw.replace(/\r\n/g, "\n").replace(/\r/g, "\n").trim();
    if (!normalized || hasControlChars(normalized, true) || normalized.length > maxLen) {
      return {
        ok: false,
        message: label + " must be 1 to " + maxLen + " characters."
      };
    }
    return { ok: true, value: normalized };
  }

  function parseOptionalPositiveInt(raw) {
    var trimmed = typeof raw === "string" ? raw.trim() : String(raw || "").trim();
    if (!trimmed) {
      return { ok: true, value: null };
    }
    if (!/^\d+$/.test(trimmed)) {
      return { ok: false, message: "AniList ID must be a positive whole number." };
    }
    var num = Number(trimmed);
    if (!Number.isInteger(num) || num < 1) {
      return { ok: false, message: "AniList ID must be a positive whole number." };
    }
    return { ok: true, value: num };
  }

  function openPostComposer(options) {
    var opts = options || {};
    var isEdit = opts.mode === "edit" && opts.post;
    var existing = isEdit ? opts.post : null;

    var authCheck =
      auth && typeof auth.requireAuth === "function"
        ? auth.requireAuth({ tab: "login" })
        : Promise.resolve(getActiveViewer());

    return authCheck.then(function (user) {
      if (!user || !ui || !ui.modal || !api) {
        return null;
      }

      return new Promise(function (resolve) {
        var settled = false;
        var isSubmitting = false;
        var controller = null;
        var modalRef = null;

        var form = createEl("form", "auth-form");
        form.noValidate = true;

        var alertBox = createFormAlert();
        form.appendChild(alertBox.element);

        var initialCategory = existing ? existing.category : opts.category || "discussion";
        var categoryField = createModalField({
          id: nextLocalId("post-cat"),
          name: "category",
          kind: "select",
          label: "Category",
          options: POST_CATEGORIES,
          value: initialCategory,
          required: true
        });

        var titleField = createModalField({
          id: nextLocalId("post-title"),
          name: "title",
          label: "Title",
          placeholder: "Give your post a clear headline",
          maxLength: MAX_TITLE_LENGTH,
          showCount: true,
          value: existing ? existing.title : "",
          required: true
        });

        var presetAnimeId = existing ? existing.anilistId : opts.anilistId;
        var animeField = createModalField({
          id: nextLocalId("post-anime"),
          name: "anilistId",
          type: "number",
          min: 1,
          label: "AniList Anime ID (optional)",
          placeholder: "Leave blank for a general discussion",
          hint: opts.animeTitle ? "Linked anime: " + opts.animeTitle : "Verified with AniList when provided.",
          value: presetAnimeId !== undefined && presetAnimeId !== null ? presetAnimeId : "",
          disabled: Boolean(opts.lockAnime && presetAnimeId)
        });

        var bodyField = createModalField({
          id: nextLocalId("post-body"),
          name: "body",
          kind: "textarea",
          rows: 5,
          label: "Post body",
          placeholder: "Share your thoughts, recommendations, or theories...",
          maxLength: MAX_POST_BODY_LENGTH,
          showCount: true,
          value: existing ? existing.body : "",
          required: true
        });

        var spoilerWrap = createEl("label", "form-checkbox-row");
        var spoilerInput = document.createElement("input");
        spoilerInput.type = "checkbox";
        spoilerInput.id = nextLocalId("post-spoiler");
        spoilerInput.checked = Boolean(existing && existing.spoiler);
        spoilerWrap.appendChild(spoilerInput);
        spoilerWrap.appendChild(createEl("span", null, "Mark this post as containing spoilers"));

        var actionsRow = createEl("div", "auth-form__actions");
        var cancelBtn = createEl("button", "btn btn--ghost", "Cancel");
        cancelBtn.type = "button";
        var submitBtn = createEl(
          "button",
          "btn btn--primary",
          isEdit ? "Save Changes" : "Publish Post"
        );
        submitBtn.type = "submit";
        actionsRow.appendChild(cancelBtn);
        actionsRow.appendChild(submitBtn);

        form.appendChild(categoryField.element);
        form.appendChild(titleField.element);
        form.appendChild(animeField.element);
        form.appendChild(bodyField.element);
        form.appendChild(spoilerWrap);
        form.appendChild(actionsRow);

        function setBusy(busy) {
          isSubmitting = busy;
          submitBtn.disabled = busy;
          cancelBtn.disabled = busy;
          submitBtn.textContent = busy
            ? isEdit
              ? "Saving..."
              : "Publishing..."
            : isEdit
              ? "Save Changes"
              : "Publish Post";
          categoryField.control.disabled = busy;
          titleField.control.disabled = busy;
          animeField.control.disabled = busy || Boolean(opts.lockAnime && presetAnimeId);
          bodyField.control.disabled = busy;
          spoilerInput.disabled = busy;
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
          alertBox.clear();
          titleField.setError("");
          bodyField.setError("");
          animeField.setError("");

          var titleCheck = validateTitleValue(titleField.control.value);
          var bodyCheck = validateBodyValue(bodyField.control.value, MAX_POST_BODY_LENGTH, "Post body");
          var animeCheck = parseOptionalPositiveInt(animeField.control.value);

          if (!titleCheck.ok) {
            titleField.setError(titleCheck.message);
          }
          if (!bodyCheck.ok) {
            bodyField.setError(bodyCheck.message);
          }
          if (!animeCheck.ok) {
            animeField.setError(animeCheck.message);
          }
          if (!titleCheck.ok || !bodyCheck.ok || !animeCheck.ok) {
            var badEl = !titleCheck.ok
              ? titleField.control
              : !animeCheck.ok
                ? animeField.control
                : bodyField.control;
            badEl.focus();
            return;
          }

          controller = typeof AbortController === "function" ? new AbortController() : null;
          setBusy(true);

          var requestPromise;
          if (isEdit) {
            var updates = {
              title: titleCheck.value,
              body: bodyCheck.value,
              category: categoryField.control.value,
              spoiler: Boolean(spoilerInput.checked)
            };
            if (!opts.lockAnime) {
              updates.anilistId = animeCheck.value;
            }
            requestPromise = api.updatePost(existing.id, updates, {
              signal: controller ? controller.signal : null
            });
          } else {
            var createPayload = {
              title: titleCheck.value,
              body: bodyCheck.value,
              category: categoryField.control.value,
              spoiler: Boolean(spoilerInput.checked)
            };
            if (animeCheck.value !== null) {
              createPayload.anilistId = animeCheck.value;
            }
            requestPromise = api.createPost(createPayload, {
              signal: controller ? controller.signal : null
            });
          }

          requestPromise
            .then(function (res) {
              if (settled) {
                return;
              }
              controller = null;
              setBusy(false);
              var savedPost = res && res.data ? res.data.post : null;
              if (ui && ui.toast) {
                ui.toast.success(isEdit ? "Post updated." : "Post published.", "Community");
              }
              settled = true;
              if (typeof opts.onSuccess === "function") {
                opts.onSuccess(savedPost);
              }
              if (modalRef) {
                modalRef.close();
              }
              resolve(savedPost);
            })
            .catch(function (err) {
              controller = null;
              setBusy(false);
              if ((err && err.isAborted) || settled) {
                return;
              }
              alertBox.show(
                (err && err.message) || "Could not save post. Please try again.",
                Boolean(err && (err.status === 429 || err.status === 503 || err.status === 403))
              );
            });
        });

        modalRef = ui.modal.open({
          title: isEdit ? "Edit Community Post" : "New Community Post",
          content: form,
          size: "md",
          onOpen: function () {
            titleField.control.focus();
          },
          onClose: function () {
            if (controller) {
              controller.abort();
              controller = null;
            }
            if (!settled) {
              settled = true;
              resolve(null);
            }
          }
        });
      });
    });
  }

  function openReviewComposer(options) {
    var opts = options || {};
    var isEdit = opts.mode === "edit" && opts.review;
    var existing = isEdit ? opts.review : null;

    var authCheck =
      auth && typeof auth.requireAuth === "function"
        ? auth.requireAuth({ tab: "login" })
        : Promise.resolve(getActiveViewer());

    return authCheck.then(function (user) {
      if (!user || !ui || !ui.modal || !api) {
        return null;
      }

      return new Promise(function (resolve) {
        var settled = false;
        var isSubmitting = false;
        var controller = null;
        var modalRef = null;

        var form = createEl("form", "auth-form");
        form.noValidate = true;

        var alertBox = createFormAlert();
        form.appendChild(alertBox.element);

        var ratingOptions = [];
        for (var score = MAX_RATING; score >= MIN_RATING; score -= 1) {
          ratingOptions.push({ value: score, label: score + " / 10" });
        }

        var ratingField = createModalField({
          id: nextLocalId("review-rating"),
          name: "rating",
          kind: "select",
          label: "Rating (1 to 10)",
          options: ratingOptions,
          value: existing ? existing.rating : 8,
          required: true
        });

        var presetAnimeId = existing ? existing.anilistId : opts.anilistId;
        var animeField = createModalField({
          id: nextLocalId("review-anime"),
          name: "anilistId",
          type: "number",
          min: 1,
          label: "AniList Anime ID",
          placeholder: "Enter AniList anime ID (e.g., 154587)",
          hint: isEdit
            ? "Reviews remain linked to this anime."
            : opts.animeTitle
              ? "Reviewing: " + opts.animeTitle
              : "Required — verified with AniList before saving.",
          value: presetAnimeId !== undefined && presetAnimeId !== null ? presetAnimeId : "",
          disabled: isEdit || Boolean(opts.lockAnime && presetAnimeId),
          required: true
        });

        var titleField = createModalField({
          id: nextLocalId("review-title"),
          name: "title",
          label: "Review headline",
          placeholder: "Summarize your verdict",
          maxLength: MAX_TITLE_LENGTH,
          showCount: true,
          value: existing ? existing.title : "",
          required: true
        });

        var bodyField = createModalField({
          id: nextLocalId("review-body"),
          name: "body",
          kind: "textarea",
          rows: 6,
          label: "Review",
          placeholder: "Share your critique of story, animation, pacing, and characters...",
          maxLength: MAX_REVIEW_BODY_LENGTH,
          showCount: true,
          value: existing ? existing.body : "",
          required: true
        });

        var spoilerWrap = createEl("label", "form-checkbox-row");
        var spoilerInput = document.createElement("input");
        spoilerInput.type = "checkbox";
        spoilerInput.id = nextLocalId("review-spoiler");
        spoilerInput.checked = Boolean(existing && existing.spoiler);
        spoilerWrap.appendChild(spoilerInput);
        spoilerWrap.appendChild(createEl("span", null, "This review contains plot spoilers"));

        var actionsRow = createEl("div", "auth-form__actions");
        var cancelBtn = createEl("button", "btn btn--ghost", "Cancel");
        cancelBtn.type = "button";
        var submitBtn = createEl(
          "button",
          "btn btn--primary",
          isEdit ? "Save Review" : "Publish Review"
        );
        submitBtn.type = "submit";
        actionsRow.appendChild(cancelBtn);
        actionsRow.appendChild(submitBtn);

        form.appendChild(ratingField.element);
        form.appendChild(animeField.element);
        form.appendChild(titleField.element);
        form.appendChild(bodyField.element);
        form.appendChild(spoilerWrap);
        form.appendChild(actionsRow);

        function setBusy(busy) {
          isSubmitting = busy;
          submitBtn.disabled = busy;
          cancelBtn.disabled = busy;
          submitBtn.textContent = busy
            ? isEdit
              ? "Saving..."
              : "Publishing..."
            : isEdit
              ? "Save Review"
              : "Publish Review";
          ratingField.control.disabled = busy;
          animeField.control.disabled = busy || isEdit || Boolean(opts.lockAnime && presetAnimeId);
          titleField.control.disabled = busy;
          bodyField.control.disabled = busy;
          spoilerInput.disabled = busy;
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
          alertBox.clear();
          ratingField.setError("");
          animeField.setError("");
          titleField.setError("");
          bodyField.setError("");

          var ratingVal = Number(ratingField.control.value);
          var ratingValid =
            Number.isInteger(ratingVal) && ratingVal >= MIN_RATING && ratingVal <= MAX_RATING;
          if (!ratingValid) {
            ratingField.setError("Rating must be a whole number between 1 and 10.");
          }

          var animeCheck = isEdit
            ? { ok: true, value: existing.anilistId }
            : parseOptionalPositiveInt(animeField.control.value);
          if (animeCheck.ok && animeCheck.value === null) {
            animeCheck = { ok: false, message: "An AniList anime ID is required for reviews." };
          }
          if (!animeCheck.ok) {
            animeField.setError(animeCheck.message);
          }

          var titleCheck = validateTitleValue(titleField.control.value);
          if (!titleCheck.ok) {
            titleField.setError(titleCheck.message);
          }

          var bodyCheck = validateBodyValue(
            bodyField.control.value,
            MAX_REVIEW_BODY_LENGTH,
            "Review body"
          );
          if (!bodyCheck.ok) {
            bodyField.setError(bodyCheck.message);
          }

          if (!ratingValid || !animeCheck.ok || !titleCheck.ok || !bodyCheck.ok) {
            var badEl = !animeCheck.ok
              ? animeField.control
              : !ratingValid
                ? ratingField.control
                : !titleCheck.ok
                  ? titleField.control
                  : bodyField.control;
            badEl.focus();
            return;
          }

          controller = typeof AbortController === "function" ? new AbortController() : null;
          setBusy(true);

          var reqPromise = isEdit
            ? api.updateReview(
                existing.id,
                {
                  rating: ratingVal,
                  title: titleCheck.value,
                  body: bodyCheck.value,
                  spoiler: Boolean(spoilerInput.checked)
                },
                { signal: controller ? controller.signal : null }
              )
            : api.createReview(
                {
                  anilistId: animeCheck.value,
                  rating: ratingVal,
                  title: titleCheck.value,
                  body: bodyCheck.value,
                  spoiler: Boolean(spoilerInput.checked)
                },
                { signal: controller ? controller.signal : null }
              );

          reqPromise
            .then(function (res) {
              if (settled) {
                return;
              }
              controller = null;
              setBusy(false);
              var savedReview = res && res.data ? res.data.review : null;
              if (ui && ui.toast) {
                ui.toast.success(isEdit ? "Review updated." : "Review published.", "Reviews");
              }
              settled = true;
              if (typeof opts.onSuccess === "function") {
                opts.onSuccess(savedReview);
              }
              if (modalRef) {
                modalRef.close();
              }
              resolve(savedReview);
            })
            .catch(function (err) {
              controller = null;
              setBusy(false);
              if ((err && err.isAborted) || settled) {
                return;
              }
              alertBox.show(
                (err && err.message) || "Could not save review. Please try again.",
                Boolean(err && (err.status === 429 || err.status === 503 || err.status === 409))
              );
            });
        });

        modalRef = ui.modal.open({
          title: isEdit ? "Edit Anime Review" : "Write an Anime Review",
          content: form,
          size: "md",
          onOpen: function () {
            if (!isEdit && !animeField.control.disabled && !animeField.control.value) {
              animeField.control.focus();
            } else {
              titleField.control.focus();
            }
          },
          onClose: function () {
            if (controller) {
              controller.abort();
              controller = null;
            }
            if (!settled) {
              settled = true;
              resolve(null);
            }
          }
        });
      });
    });
  }

  /* ========================================================================
     Comment Threads (Top-level + 1-level replies)
     ======================================================================== */

  function createCommentForm(options) {
    var opts = options || {};
    var form = createEl("form", opts.compact ? "comment-inline-form" : "comment-composer");
    form.noValidate = true;

    var textareaId = nextLocalId("comment-input");
    var label = createEl(
      "label",
      "visually-hidden",
      opts.label || "Comment text"
    );
    label.setAttribute("for", textareaId);
    form.appendChild(label);

    var textarea = createEl("textarea", "form-textarea");
    textarea.id = textareaId;
    textarea.maxLength = MAX_COMMENT_BODY_LENGTH;
    textarea.rows = opts.compact ? 2 : 3;
    textarea.placeholder = opts.placeholder || "Write a thoughtful comment...";
    if (opts.initialValue) {
      textarea.value = opts.initialValue;
    }

    var errorEl = createEl("p", "form-error");
    errorEl.hidden = true;
    errorEl.setAttribute("role", "alert");

    var footer = createEl("div", "comment-composer__footer");
    var countEl = createEl(
      "span",
      "form-hint",
      String(textarea.value.length) + " / " + MAX_COMMENT_BODY_LENGTH
    );

    var btnGroup = createEl("div", "community-card__actions");
    var cancelBtn = null;
    if (typeof opts.onCancel === "function") {
      cancelBtn = createEl("button", "btn btn--ghost btn--sm", "Cancel");
      cancelBtn.type = "button";
      cancelBtn.addEventListener("click", opts.onCancel);
      btnGroup.appendChild(cancelBtn);
    }

    var submitBtn = createEl("button", "btn btn--primary btn--sm", opts.submitLabel || "Post Comment");
    submitBtn.type = "submit";
    btnGroup.appendChild(submitBtn);

    footer.appendChild(countEl);
    footer.appendChild(btnGroup);

    form.appendChild(textarea);
    form.appendChild(errorEl);
    form.appendChild(footer);

    textarea.addEventListener("input", function () {
      countEl.textContent = String(textarea.value.length) + " / " + MAX_COMMENT_BODY_LENGTH;
      if (!errorEl.hidden) {
        textarea.removeAttribute("aria-invalid");
        errorEl.textContent = "";
        errorEl.hidden = true;
      }
    });

    var busy = false;
    function setBusy(nextBusy) {
      busy = nextBusy;
      textarea.disabled = nextBusy;
      submitBtn.disabled = nextBusy;
      submitBtn.textContent = nextBusy ? opts.busyLabel || "Saving..." : opts.submitLabel || "Post Comment";
      if (cancelBtn) {
        cancelBtn.disabled = nextBusy;
      }
    }

    form.addEventListener("submit", function (event) {
      event.preventDefault();
      if (busy) {
        return;
      }
      var check = validateBodyValue(textarea.value, MAX_COMMENT_BODY_LENGTH, "Comment");
      if (!check.ok) {
        textarea.setAttribute("aria-invalid", "true");
        errorEl.textContent = check.message;
        errorEl.hidden = false;
        textarea.focus();
        return;
      }

      var authPromise =
        auth && typeof auth.requireAuth === "function"
          ? auth.requireAuth({ tab: "login" })
          : Promise.resolve(getActiveViewer());

      authPromise.then(function (user) {
        if (!user || busy || typeof opts.onSubmit !== "function") {
          return;
        }
        setBusy(true);
        Promise.resolve(opts.onSubmit(check.value))
          .then(function () {
            setBusy(false);
            if (!opts.keepValueOnSuccess) {
              textarea.value = "";
              countEl.textContent = "0 / " + MAX_COMMENT_BODY_LENGTH;
            }
          })
          .catch(function (err) {
            setBusy(false);
            if (err && err.isAborted) {
              return;
            }
            var message = (err && err.message) || "Could not submit comment.";
            textarea.setAttribute("aria-invalid", "true");
            errorEl.textContent = message;
            errorEl.hidden = false;
          });
      });
    });

    return {
      element: form,
      textarea: textarea,
      focus: function () {
        textarea.focus();
      }
    };
  }

  function createCommentThread(options) {
    var opts = options || {};
    var targetType = opts.targetType;
    var targetId = opts.targetId;
    var totalCount = typeof opts.totalComments === "number" ? opts.totalComments : 0;
    var viewer = opts.viewer !== undefined ? opts.viewer : getActiveViewer();

    var section = createEl("section", "comment-section");
    section.setAttribute("aria-label", "Comments");

    var header = createEl("div", "comment-section__header");
    var heading = createEl("h3", "comment-section__title", "Comments (" + totalCount + ")");
    header.appendChild(heading);
    section.appendChild(header);

    var threadList = createEl("div", "comment-thread");

    function updateTotal(delta) {
      totalCount = Math.max(0, totalCount + delta);
      heading.textContent = "Comments (" + totalCount + ")";
    }

    function notifyParent(reason, detail) {
      if (typeof opts.onChanged === "function") {
        opts.onChanged({
          reason: reason,
          targetType: targetType,
          targetId: targetId,
          totalComments: totalCount,
          detail: detail || null
        });
      }
    }

    function ensureEmptyNoticeIfZero() {
      if (!threadList.children.length) {
        var empty = createEl("p", "form-hint", "No comments yet. Start the conversation above.");
        empty.dataset.emptyComments = "true";
        threadList.appendChild(empty);
      }
    }

    function clearEmptyNotice() {
      var placeholder = threadList.querySelector("[data-empty-comments]");
      if (placeholder) {
        placeholder.remove();
      }
    }

    function renderCommentCard(comment, isReply, repliesContainer) {
      var card = createEl("article", "comment-card" + (isReply ? " comment-card--reply" : ""));
      card.dataset.commentId = String(comment.id);

      var badges = [];
      if (isReply && ui && typeof ui.createGenreBadge === "function") {
        badges.push(ui.createGenreBadge("Reply"));
      }
      var headerEl = buildAuthorHeader(comment, badges, true);
      card.appendChild(headerEl);

      var bodySlot = createEl("div");
      var bodyEl = createEl("p", "comment-card__body", comment.body || "");
      bodySlot.appendChild(bodyEl);
      card.appendChild(bodySlot);

      var inlineSlot = createEl("div");
      card.appendChild(inlineSlot);

      var footer = createEl("footer", "comment-card__footer");
      var leftActions = createEl("div", "community-card__actions");
      leftActions.appendChild(
        createReactionBar("comment", comment.id, comment.reactionCounts, comment.viewerReactions)
      );

      // Strictly allow Reply ONLY on top-level comments (comment.parentId === null).
      if (!isReply && comment.parentId === null) {
        var replyBtn = createEl("button", "btn btn--ghost btn--sm", "Reply");
        replyBtn.type = "button";
        replyBtn.addEventListener("click", function () {
          var authPromise =
            auth && typeof auth.requireAuth === "function"
              ? auth.requireAuth({ tab: "login" })
              : Promise.resolve(getActiveViewer());
          authPromise.then(function (user) {
            if (!user || !card.isConnected) {
              return;
            }
            bodySlot.hidden = false;
            inlineSlot.textContent = "";
            var replyForm = createCommentForm({
              compact: true,
              label: "Write a reply",
              placeholder: "Write a reply...",
              submitLabel: "Post Reply",
              busyLabel: "Replying...",
              onCancel: function () {
                inlineSlot.textContent = "";
              },
              onSubmit: function (replyText) {
                return api
                  .createComment({
                    targetType: targetType,
                    targetId: targetId,
                    parentId: comment.id,
                    body: replyText
                  })
                  .then(function (res) {
                    var created = res && res.data ? res.data.comment : null;
                    inlineSlot.textContent = "";
                    if (created && repliesContainer) {
                      repliesContainer.hidden = false;
                      repliesContainer.appendChild(renderCommentCard(created, true, null));
                      updateTotal(1);
                      notifyParent("reply-created", created);
                    }
                  });
              }
            });
            inlineSlot.appendChild(replyForm.element);
            replyForm.focus();
          });
        });
        leftActions.appendChild(replyBtn);
      }

      footer.appendChild(leftActions);

      if (isOwner(comment, viewer)) {
        var ownerActions = createEl("div", "community-card__owner");
        var editBtn = createEl("button", "btn btn--secondary btn--sm", "Edit");
        editBtn.type = "button";
        editBtn.addEventListener("click", function () {
          inlineSlot.textContent = "";
          bodySlot.hidden = true;
          var editForm = createCommentForm({
            compact: true,
            label: "Edit comment",
            placeholder: "Update your comment...",
            initialValue: comment.body || "",
            submitLabel: "Save",
            busyLabel: "Saving...",
            keepValueOnSuccess: true,
            onCancel: function () {
              inlineSlot.textContent = "";
              bodySlot.hidden = false;
            },
            onSubmit: function (newBody) {
              return api.updateComment(comment.id, { body: newBody }).then(function (res) {
                var updated = res && res.data ? res.data.comment : null;
                if (updated) {
                  comment.body = updated.body;
                  comment.updatedAt = updated.updatedAt;
                  bodyEl.textContent = updated.body || "";
                  // Update header timestamp/edited indicator while leaving repliesContainer intact.
                  var nextHeader = buildAuthorHeader(comment, badges, true);
                  headerEl.replaceWith(nextHeader);
                  headerEl = nextHeader;
                }
                inlineSlot.textContent = "";
                bodySlot.hidden = false;
                if (ui && ui.toast) {
                  ui.toast.success("Comment updated.", "Saved");
                }
                notifyParent("comment-updated", updated);
              });
            }
          });
          inlineSlot.appendChild(editForm.element);
          editForm.focus();
        });

        var deleteBtn = createEl("button", "btn btn--ghost btn--sm", "Delete");
        deleteBtn.type = "button";
        deleteBtn.addEventListener("click", function () {
          confirmDeleteModal({
            title: isReply ? "Delete Reply" : "Delete Comment",
            message: isReply
              ? "Delete this reply?"
              : "Delete this comment and all of its replies?",
            confirmLabel: "Delete",
            onConfirm: function () {
              return api.deleteComment(comment.id).then(function () {
                if (!isReply) {
                  var replyNodes = repliesContainer ? repliesContainer.children.length : 0;
                  var nodeWrapper = card.closest(".comment-node");
                  if (nodeWrapper) {
                    nodeWrapper.remove();
                  } else {
                    card.remove();
                  }
                  updateTotal(-(1 + replyNodes));
                } else {
                  card.remove();
                  if (repliesContainer && !repliesContainer.children.length) {
                    repliesContainer.hidden = true;
                  }
                  updateTotal(-1);
                }
                ensureEmptyNoticeIfZero();
                if (ui && ui.toast) {
                  ui.toast.info("Comment removed.", "Deleted");
                }
                notifyParent("comment-deleted", comment);
              });
            }
          });
        });

        ownerActions.appendChild(editBtn);
        ownerActions.appendChild(deleteBtn);
        footer.appendChild(ownerActions);
      }

      card.appendChild(footer);
      return card;
    }

    function buildTopLevelNode(topComment) {
      var node = createEl("div", "comment-node");
      var repliesWrap = createEl("div", "comment-replies");
      var replies = Array.isArray(topComment.replies) ? topComment.replies : [];
      repliesWrap.hidden = replies.length === 0;

      node.appendChild(renderCommentCard(topComment, false, repliesWrap));
      for (var i = 0; i < replies.length; i += 1) {
        repliesWrap.appendChild(renderCommentCard(replies[i], true, null));
      }
      node.appendChild(repliesWrap);
      return node;
    }

    var composer = createCommentForm({
      label: "Add a comment",
      placeholder: "Join the discussion...",
      submitLabel: "Post Comment",
      busyLabel: "Posting...",
      onSubmit: function (commentText) {
        return api
          .createComment({
            targetType: targetType,
            targetId: targetId,
            body: commentText
          })
          .then(function (res) {
            var created = res && res.data ? res.data.comment : null;
            if (created) {
              clearEmptyNotice();
              created.replies = [];
              threadList.appendChild(buildTopLevelNode(created));
              updateTotal(1);
              notifyParent("comment-created", created);
            }
          });
      }
    });
    section.appendChild(composer.element);

    var items = Array.isArray(opts.comments) ? opts.comments : [];
    for (var i = 0; i < items.length; i += 1) {
      threadList.appendChild(buildTopLevelNode(items[i]));
    }
    ensureEmptyNoticeIfZero();
    section.appendChild(threadList);

    if (opts.pagination && typeof opts.onPageChange === "function") {
      var pager = createPagination(opts.pagination, opts.onPageChange);
      if (pager) {
        section.appendChild(pager);
      }
    }

    return section;
  }

  var MOUNT_DESTROY_KEY = "_animatrixCommentThreadDestroy";

  function mountCommentThread(container, options) {
    if (!container || !api) {
      return null;
    }
    if (typeof container[MOUNT_DESTROY_KEY] === "function") {
      container[MOUNT_DESTROY_KEY]();
    }

    var opts = options || {};
    var currentPage = typeof opts.page === "number" && opts.page >= 1 ? opts.page : 1;
    var perPage = typeof opts.perPage === "number" && opts.perPage >= 1 ? opts.perPage : 20;
    var seq = 0;
    var activeController = null;
    var unsubscribe = null;

    function destroy() {
      seq += 1;
      if (activeController) {
        activeController.abort();
        activeController = null;
      }
      if (unsubscribe) {
        unsubscribe();
        unsubscribe = null;
      }
      if (container[MOUNT_DESTROY_KEY] === destroy) {
        delete container[MOUNT_DESTROY_KEY];
      }
    }

    container[MOUNT_DESTROY_KEY] = destroy;

    function load(pageNumber) {
      currentPage = pageNumber || currentPage;
      seq += 1;
      var mySeq = seq;
      if (activeController) {
        activeController.abort();
      }
      activeController = typeof AbortController === "function" ? new AbortController() : null;

      renderSkeletonList(container, 2, "comment");

      api
        .listComments(opts.targetType, opts.targetId, {
          page: currentPage,
          perPage: perPage,
          signal: activeController ? activeController.signal : null
        })
        .then(function (res) {
          if (mySeq !== seq || !document.body.contains(container)) {
            return;
          }
          activeController = null;
          var data = res && res.data ? res.data : {};
          var pagination = res && res.meta ? res.meta.pagination : null;
          container.removeAttribute("aria-busy");
          container.textContent = "";
          container.appendChild(
            createCommentThread({
              targetType: opts.targetType,
              targetId: opts.targetId,
              comments: data.items || [],
              totalComments: typeof data.totalComments === "number" ? data.totalComments : 0,
              pagination: pagination,
              onPageChange: function (nextPage) {
                load(nextPage);
              },
              onChanged: opts.onChanged
            })
          );
        })
        .catch(function (err) {
          if ((err && err.isAborted) || mySeq !== seq || !document.body.contains(container)) {
            return;
          }
          renderErrorState(container, {
            title: "Unable to load comments",
            message: (err && err.message) || "Could not load comments right now.",
            onRetry: function () {
              load(currentPage);
            }
          });
        });
    }

    if (auth && typeof auth.onChange === "function") {
      unsubscribe = auth.onChange(function () {
        if (!document.body.contains(container)) {
          destroy();
          return;
        }
        load(currentPage);
      });
    }

    load(currentPage);

    return {
      reload: function () {
        load(currentPage);
      },
      destroy: destroy
    };
  }

  /* ========================================================================
     Shared States & Pagination
     ======================================================================== */

  function createCommunitySkeletonCard(kind) {
    var card = createEl("div", "community-skeleton");
    card.setAttribute("aria-hidden", "true");

    var head = createEl("div", "community-skeleton__head");
    head.appendChild(createEl("div", "skeleton community-skeleton__avatar"));
    var meta = createEl("div", "community-skeleton__meta");
    meta.appendChild(createEl("div", "skeleton skeleton-line"));
    meta.appendChild(createEl("div", "skeleton skeleton-line skeleton-line--short"));
    head.appendChild(meta);
    card.appendChild(head);

    if (kind !== "comment") {
      card.appendChild(createEl("div", "skeleton skeleton-line skeleton-line--title"));
    }
    card.appendChild(createEl("div", "skeleton skeleton-line"));
    card.appendChild(createEl("div", "skeleton skeleton-line skeleton-line--short"));
    return card;
  }

  function renderSkeletonList(container, count, kind) {
    if (!container) {
      return null;
    }
    var total = typeof count === "number" && count > 0 ? count : 3;
    container.textContent = "";
    container.setAttribute("aria-busy", "true");
    var list = createEl("div", "community-list");
    for (var i = 0; i < total; i += 1) {
      list.appendChild(createCommunitySkeletonCard(kind || "post"));
    }
    container.appendChild(list);
    return list;
  }

  function renderEmptyState(container, options) {
    if (!container || !ui) {
      return null;
    }
    return ui.renderState(container, ui.createEmptyState(options || {}), false);
  }

  function renderErrorState(container, options) {
    if (!container || !ui) {
      return null;
    }
    return ui.renderState(container, ui.createErrorState(options || {}), false);
  }

  function createPagination(pagination, onPageChange) {
    if (!pagination || typeof pagination !== "object") {
      return null;
    }
    var page = typeof pagination.page === "number" ? pagination.page : 1;
    var totalPages = typeof pagination.totalPages === "number" ? pagination.totalPages : 1;
    var total = typeof pagination.total === "number" ? pagination.total : 0;
    if (totalPages <= 1 && page <= 1) {
      return null;
    }

    var nav = createEl("nav", "community-pagination");
    nav.setAttribute("aria-label", "Pagination");

    nav.appendChild(
      createEl(
        "p",
        "community-pagination__summary",
        "Page " + page + " of " + totalPages + " · " + total + (total === 1 ? " item" : " items")
      )
    );

    var btnGroup = createEl("div", "community-pagination__buttons");
    var prevBtn = createEl("button", "btn btn--secondary btn--sm", "Previous");
    prevBtn.type = "button";
    prevBtn.disabled = page <= 1;
    prevBtn.addEventListener("click", function () {
      if (page > 1 && typeof onPageChange === "function") {
        onPageChange(page - 1);
      }
    });

    var nextBtn = createEl("button", "btn btn--secondary btn--sm", "Next");
    nextBtn.type = "button";
    nextBtn.disabled = !pagination.hasNextPage && page >= totalPages;
    nextBtn.addEventListener("click", function () {
      if ((pagination.hasNextPage || page < totalPages) && typeof onPageChange === "function") {
        onPageChange(page + 1);
      }
    });

    btnGroup.appendChild(prevBtn);
    btnGroup.appendChild(nextBtn);
    nav.appendChild(btnGroup);
    return nav;
  }

  global.AnimatrixCommunityUI = {
    POST_CATEGORIES: POST_CATEGORIES,
    CATEGORY_LABELS: CATEGORY_LABELS,
    formatTimestamp: formatTimestamp,
    isSafeHttpUrl: isSafeHttpUrl,
    createSpoilerBody: createSpoilerBody,
    createAnimeSnapshotChip: createAnimeSnapshotChip,
    createReactionBar: createReactionBar,
    createPostCard: createPostCard,
    createReviewCard: createReviewCard,
    createCommentThread: createCommentThread,
    mountCommentThread: mountCommentThread,
    openPostComposer: openPostComposer,
    openReviewComposer: openReviewComposer,
    confirmDeleteModal: confirmDeleteModal,
    renderSkeletonList: renderSkeletonList,
    renderEmptyState: renderEmptyState,
    renderErrorState: renderErrorState,
    createPagination: createPagination
  };
})(window);
