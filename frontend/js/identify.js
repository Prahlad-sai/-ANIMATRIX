/*
  ANIMATRIX — Screenshot Identification UI
  Phase 3, step 3. Drag-and-drop, file browse, clipboard paste, local preview, validation,
  POST /api/identify/frame integration, controlled scene preview, and AniList detail modal.
*/
(function (global) {
  "use strict";

  var ui = global.AnimatrixUI;
  var api = global.AnimatrixAPI;
  if (!ui || !api) {
    return;
  }

  var MAX_FILE_BYTES = 8 * 1024 * 1024;
  var ALLOWED_MIME_TYPES = {
    "image/jpeg": true,
    "image/jpg": true,
    "image/png": true,
    "image/webp": true
  };
  var ALLOWED_EXT_RE = /\.(jpe?g|png|webp)$/i;

  var refs = {
    form: document.querySelector("[data-identify-form]"),
    fileInput: document.querySelector("[data-file-input]"),
    dropzone: document.querySelector("[data-dropzone]"),
    browseBtn: document.querySelector("[data-browse-btn]"),
    cutBorders: document.querySelector("[data-cut-borders]"),
    submitBtn: document.querySelector("[data-identify-submit]"),
    clearBtn: document.querySelector("[data-identify-clear]"),
    previewMeta: document.querySelector("[data-preview-meta]"),
    previewEmpty: document.querySelector("[data-preview-empty]"),
    previewImg: document.querySelector("[data-preview-img]"),
    previewFilename: document.querySelector("[data-preview-filename]"),
    resultsStatus: document.querySelector("[data-results-status]"),
    resultsContainer: document.querySelector("[data-identify-results]")
  };

  var state = {
    file: null,
    objectUrl: "",
    isSubmitting: false,
    controller: null,
    detailController: null
  };

  function isSafeHttpsUrl(url) {
    return typeof url === "string" && /^https:\/\/\S+$/i.test(url.trim());
  }

  function formatBytes(bytes) {
    if (bytes < 1024) {
      return bytes + " B";
    }
    if (bytes < 1024 * 1024) {
      return (bytes / 1024).toFixed(1) + " KB";
    }
    return (bytes / (1024 * 1024)).toFixed(2) + " MB";
  }

  function revokePreviewUrl() {
    if (state.objectUrl && typeof URL !== "undefined" && typeof URL.revokeObjectURL === "function") {
      URL.revokeObjectURL(state.objectUrl);
      state.objectUrl = "";
    }
  }

  function validateFile(file) {
    if (!file) {
      return { ok: false, message: "No image file was provided." };
    }
    if (file.size === 0) {
      return { ok: false, message: "The selected file is empty. Choose a valid screenshot." };
    }

    var mime = (file.type || "").toLowerCase();
    var hasValidMime = Boolean(ALLOWED_MIME_TYPES[mime]);
    var hasValidExt = ALLOWED_EXT_RE.test(file.name || "");

    if (mime && !hasValidMime) {
      return {
        ok: false,
        message: "Unsupported image format (" + mime + "). Please use JPEG, PNG, or WebP."
      };
    }
    if (!mime && !hasValidExt) {
      return {
        ok: false,
        message: "Unsupported file type. Please choose a JPEG, PNG, or WebP screenshot."
      };
    }
    if (file.size > MAX_FILE_BYTES) {
      return {
        ok: false,
        message:
          "Image is too large (" + formatBytes(file.size) + "). Maximum allowed size is 8 MB."
      };
    }

    return { ok: true };
  }

  function renderInitialResultsHint() {
    if (!refs.resultsContainer) {
      return;
    }
    if (refs.resultsStatus) {
      refs.resultsStatus.textContent = "Upload a screenshot and click Identify Anime to scan.";
    }
    ui.renderState(
      refs.resultsContainer,
      ui.createEmptyState({
        title: "No scan run yet",
        message:
          "Stage an anime screenshot above and click Identify Anime to match its title, episode, and timestamp."
      })
    );
  }

  function updateControls() {
    var hasFile = Boolean(state.file);
    if (refs.submitBtn) {
      refs.submitBtn.disabled = !hasFile || state.isSubmitting;
      refs.submitBtn.textContent = state.isSubmitting ? "Identifying..." : "Identify Anime";
    }
    if (refs.clearBtn) {
      refs.clearBtn.disabled = !hasFile && !state.isSubmitting;
    }
    if (refs.browseBtn) {
      refs.browseBtn.disabled = state.isSubmitting;
    }
  }

  function clearSelection(resetResults) {
    if (state.controller) {
      state.controller.abort();
      state.controller = null;
    }
    state.isSubmitting = false;
    state.file = null;
    revokePreviewUrl();

    if (refs.fileInput) {
      refs.fileInput.value = "";
    }
    if (refs.previewImg) {
      refs.previewImg.removeAttribute("src");
      refs.previewImg.hidden = true;
    }
    if (refs.previewEmpty) {
      refs.previewEmpty.hidden = false;
    }
    if (refs.previewMeta) {
      refs.previewMeta.textContent = "No file selected";
    }
    if (refs.previewFilename) {
      refs.previewFilename.textContent = "Select or paste an image to inspect it before scanning.";
    }

    updateControls();
    if (resetResults !== false) {
      renderInitialResultsHint();
    }
  }

  function stageFile(file) {
    var check = validateFile(file);
    if (!check.ok) {
      clearSelection(false);
      if (refs.resultsStatus) {
        refs.resultsStatus.textContent = "Unsupported or invalid image";
      }
      if (refs.resultsContainer) {
        ui.renderState(
          refs.resultsContainer,
          ui.createErrorState({
            title: "Cannot use this file",
            message: check.message
          })
        );
      }
      ui.toast.error(check.message, "Invalid Screenshot");
      return;
    }

    revokePreviewUrl();
    state.file = file;
    state.objectUrl = URL.createObjectURL(file);

    if (refs.previewImg) {
      refs.previewImg.src = state.objectUrl;
      refs.previewImg.hidden = false;
    }
    if (refs.previewEmpty) {
      refs.previewEmpty.hidden = true;
    }
    if (refs.previewMeta) {
      var shortType = (file.type || "image").replace("image/", "").toUpperCase();
      refs.previewMeta.textContent = shortType + " · " + formatBytes(file.size);
    }
    if (refs.previewFilename) {
      refs.previewFilename.textContent = file.name || "Pasted screenshot";
    }

    updateControls();
    if (refs.resultsStatus) {
      refs.resultsStatus.textContent = "Screenshot ready. Click Identify Anime to search.";
    }
  }

  function openAnimeDetailsModal(match) {
    if (!match || !match.anilistId) {
      return;
    }
    if (state.detailController) {
      state.detailController.abort();
    }
    state.detailController = typeof AbortController === "function" ? new AbortController() : null;

    var modalRef = ui.modal.open({
      title: match.title || "Anime Details",
      content: ui.createLoadingState({
        title: "Loading details",
        message: "Fetching anime metadata from AniList..."
      }),
      size: "md",
      actions: [{ label: "Close", variant: "secondary" }],
      onClose: function () {
        if (state.detailController) {
          state.detailController.abort();
        }
      }
    });

    api
      .getAnimeById(match.anilistId, {
        signal: state.detailController ? state.detailController.signal : null
      })
      .then(function (payload) {
        if (!ui.modal.isOpen()) {
          return;
        }
        var anime = payload && payload.data ? payload.data.anime : null;
        if (!anime) {
          throw new api.ApiError("Anime details were unavailable.");
        }

        var body = modalRef.body;
        body.textContent = "";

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
          metaRow.appendChild(ui.createGenreBadge([anime.season, anime.year].filter(Boolean).join(" ")));
        }
        if (typeof anime.episodes === "number" && anime.episodes > 0) {
          metaRow.appendChild(ui.createGenreBadge(anime.episodes + " Episodes"));
        }
        body.appendChild(metaRow);

        if (Array.isArray(anime.genres) && anime.genres.length) {
          var genresRow = document.createElement("div");
          genresRow.className = "genre-list sample-modal-meta";
          for (var i = 0; i < anime.genres.length; i += 1) {
            genresRow.appendChild(ui.createGenreBadge(anime.genres[i], { variant: "violet" }));
          }
          body.appendChild(genresRow);
        }

        var synopsis = document.createElement("p");
        synopsis.className = "sample-modal-synopsis";
        synopsis.textContent = anime.description || "No synopsis available.";
        body.appendChild(synopsis);

        if (isSafeHttpsUrl(anime.siteUrl)) {
          var actions = document.createElement("div");
          actions.className = "spotlight-banner__actions";
          var link = document.createElement("a");
          link.className = "btn btn--primary btn--sm";
          link.href = anime.siteUrl;
          link.target = "_blank";
          link.rel = "noopener noreferrer";
          link.textContent = "View on AniList";
          actions.appendChild(link);
          body.appendChild(actions);
        }
      })
      .catch(function (err) {
        if ((err && err.isAborted) || !ui.modal.isOpen()) {
          return;
        }
        modalRef.body.textContent = "";
        modalRef.body.appendChild(
          ui.createErrorState({
            title: "Unable to load details",
            message: err.message || "Could not load details for this anime.",
            retryLabel: "Try again",
            onRetry: function () {
              openAnimeDetailsModal(match);
            }
          })
        );
      });
  }

  function createMatchCard(match, index) {
    var card = document.createElement("article");
    card.className = "match-card" + (index === 0 ? " match-card--top" : "");

    // Poster column
    var posterCol = document.createElement("div");
    posterCol.className = "match-card__poster";
    var safePoster = isSafeHttpsUrl(match.posterUrl) ? match.posterUrl : "";
    if (safePoster) {
      var posterImg = document.createElement("img");
      posterImg.className = "match-card__poster-img";
      posterImg.src = safePoster;
      posterImg.alt = (match.title || "Anime") + " poster";
      posterImg.loading = "lazy";
      posterImg.decoding = "async";
      posterImg.addEventListener("error", function () {
        var placeholder = document.createElement("div");
        placeholder.className = "poster-card__placeholder";
        placeholder.textContent = match.title || "Unknown Anime";
        posterImg.replaceWith(placeholder);
      });
      posterCol.appendChild(posterImg);
    } else {
      var fallbackPoster = document.createElement("div");
      fallbackPoster.className = "poster-card__placeholder";
      fallbackPoster.textContent = match.title || "Unknown Anime";
      posterCol.appendChild(fallbackPoster);
    }
    card.appendChild(posterCol);

    // Body column
    var bodyCol = document.createElement("div");
    bodyCol.className = "match-card__body";

    var header = document.createElement("div");
    header.className = "match-card__header";

    var titleGroup = document.createElement("div");
    titleGroup.className = "match-card__titles";

    if (index === 0) {
      var topBadge = document.createElement("span");
      topBadge.className = "genre-badge genre-badge--cyan";
      topBadge.textContent = "Best Match";
      titleGroup.appendChild(topBadge);
    }

    var titleEl = document.createElement("h3");
    titleEl.className = "match-card__title";
    titleEl.textContent = match.title || "Unknown Anime";
    titleGroup.appendChild(titleEl);

    if (match.titleRomaji && match.titleRomaji !== match.title) {
      var altTitle = document.createElement("p");
      altTitle.className = "match-card__subtitle";
      altTitle.textContent = match.titleRomaji;
      titleGroup.appendChild(altTitle);
    }
    header.appendChild(titleGroup);

    var similarityText =
      typeof match.similarityPercent === "number"
        ? match.similarityPercent.toFixed(1) + "% Match"
        : "Match";
    var badgeVariant = match.lowConfidence ? "sakura" : "high";
    header.appendChild(
      ui.createRatingBadge(similarityText, {
        variant: badgeVariant,
        label: similarityText
      })
    );
    bodyCol.appendChild(header);

    // Metadata chips (episode, timestamp, format/status)
    var metaRow = document.createElement("div");
    metaRow.className = "genre-list";

    var epLabel =
      match.episode !== null && match.episode !== undefined && match.episode !== ""
        ? "Episode " + match.episode
        : "Episode —";
    metaRow.appendChild(ui.createGenreBadge(epLabel, { variant: "violet" }));

    var timeLabel = match.timestampRange || match.timestamp || "00:00";
    metaRow.appendChild(ui.createGenreBadge("Timestamp " + timeLabel, { variant: "cyan" }));

    if (match.format || match.status) {
      metaRow.appendChild(
        ui.createGenreBadge([match.format, match.status].filter(Boolean).join(" · "))
      );
    }
    bodyCol.appendChild(metaRow);

    if (match.lowConfidence) {
      var warn = document.createElement("p");
      warn.className = "confidence-warning";
      warn.textContent =
        "Low confidence match (< 87%). Cropped faces, fanart, or edited frames can produce inaccurate results.";
      bodyCol.appendChild(warn);
    }

    // Scene preview & actions
    var safePreviewImg = isSafeHttpsUrl(match.previewImage) ? match.previewImage : "";
    var safePreviewVideo = isSafeHttpsUrl(match.previewVideo) ? match.previewVideo : "";
    var clipWrap = null;

    if (safePreviewImg || safePreviewVideo) {
      var mediaWrap = document.createElement("div");
      mediaWrap.className = "match-card__scene";

      if (safePreviewImg) {
        var sceneImg = document.createElement("img");
        sceneImg.className = "match-card__scene-img";
        sceneImg.src = safePreviewImg;
        sceneImg.alt = "Matched scene frame at " + (match.timestamp || "00:00");
        sceneImg.loading = "lazy";
        sceneImg.decoding = "async";
        sceneImg.addEventListener("error", function () {
          sceneImg.hidden = true;
        });
        mediaWrap.appendChild(sceneImg);
      }

      if (safePreviewVideo) {
        clipWrap = document.createElement("div");
        clipWrap.className = "match-card__clip";
        clipWrap.hidden = true;
        mediaWrap.appendChild(clipWrap);
      }

      bodyCol.appendChild(mediaWrap);
    }

    var actions = document.createElement("div");
    actions.className = "match-card__actions";

    if (match.anilistId) {
      var detailBtn = document.createElement("button");
      detailBtn.type = "button";
      detailBtn.className = "btn btn--primary btn--sm";
      detailBtn.textContent = "Open Anime Details";
      detailBtn.addEventListener("click", function () {
        openAnimeDetailsModal(match);
      });
      actions.appendChild(detailBtn);
    }

    if (safePreviewVideo && clipWrap) {
      var clipBtn = document.createElement("button");
      clipBtn.type = "button";
      clipBtn.className = "btn btn--secondary btn--sm";
      clipBtn.textContent = "Preview Scene Clip";
      clipBtn.setAttribute("aria-expanded", "false");

      clipBtn.addEventListener("click", function () {
        var isHidden = clipWrap.hidden;
        if (isHidden) {
          if (!clipWrap.firstChild) {
            var video = document.createElement("video");
            video.className = "match-card__video";
            video.controls = true;
            video.muted = true;
            video.playsInline = true;
            video.preload = "none";
            video.src = safePreviewVideo;
            clipWrap.appendChild(video);
          }
          clipWrap.hidden = false;
          clipBtn.textContent = "Hide Scene Clip";
          clipBtn.setAttribute("aria-expanded", "true");
        } else {
          var existingVideo = clipWrap.querySelector("video");
          if (existingVideo && typeof existingVideo.pause === "function") {
            existingVideo.pause();
          }
          clipWrap.hidden = true;
          clipBtn.textContent = "Preview Scene Clip";
          clipBtn.setAttribute("aria-expanded", "false");
        }
      });
      actions.appendChild(clipBtn);
    }

    if (isSafeHttpsUrl(match.siteUrl)) {
      var siteLink = document.createElement("a");
      siteLink.className = "btn btn--ghost btn--sm";
      siteLink.href = match.siteUrl;
      siteLink.target = "_blank";
      siteLink.rel = "noopener noreferrer";
      siteLink.textContent = "AniList";
      actions.appendChild(siteLink);
    }

    if (actions.children.length) {
      bodyCol.appendChild(actions);
    }

    card.appendChild(bodyCol);
    return card;
  }

  function renderResults(payload) {
    if (!refs.resultsContainer) {
      return;
    }
    refs.resultsContainer.removeAttribute("aria-busy");
    refs.resultsContainer.textContent = "";

    var data = payload && payload.data ? payload.data : {};
    var matches = Array.isArray(data.matches) ? data.matches : [];
    var filteredAdultCount = typeof data.filteredAdultCount === "number" ? data.filteredAdultCount : 0;

    if (refs.resultsStatus) {
      var frameInfo =
        typeof data.frameCount === "number" && data.frameCount > 0
          ? " · Searched " + data.frameCount.toLocaleString() + " indexed frames"
          : "";
      refs.resultsStatus.textContent =
        matches.length + " matching " + (matches.length === 1 ? "scene" : "scenes") + frameInfo;
    }

    if (filteredAdultCount > 0) {
      var filterNotice = document.createElement("p");
      filterNotice.className = "adult-filter-notice";
      filterNotice.textContent =
        filteredAdultCount +
        " adult-rated " +
        (filteredAdultCount === 1 ? "match was" : "matches were") +
        " hidden by default content filtering.";
      refs.resultsContainer.appendChild(filterNotice);
    }

    if (!matches.length) {
      refs.resultsContainer.appendChild(
        ui.createEmptyState({
          title: "No matching anime scene found",
          message:
            filteredAdultCount > 0
              ? "Matches were filtered by adult-content settings. Try another screenshot."
              : "Try uploading a clearer, uncropped screenshot from the anime episode.",
          actionLabel: "Clear Screenshot",
          onAction: function () {
            clearSelection(true);
          }
        })
      );
      return;
    }

    var list = document.createElement("div");
    list.className = "match-list";
    var fragment = document.createDocumentFragment();
    for (var i = 0; i < matches.length; i += 1) {
      fragment.appendChild(createMatchCard(matches[i], i));
    }
    list.appendChild(fragment);
    refs.resultsContainer.appendChild(list);
  }

  function submitIdentify() {
    if (!state.file || state.isSubmitting) {
      return;
    }

    var check = validateFile(state.file);
    if (!check.ok) {
      ui.toast.error(check.message, "Invalid Screenshot");
      return;
    }

    if (state.controller) {
      state.controller.abort();
    }
    state.controller = typeof AbortController === "function" ? new AbortController() : null;
    state.isSubmitting = true;
    updateControls();

    if (refs.resultsStatus) {
      refs.resultsStatus.textContent = "Scanning screenshot against trace.moe...";
    }
    if (refs.resultsContainer) {
      ui.renderState(
        refs.resultsContainer,
        ui.createLoadingState({
          title: "Scanning frame...",
          message: "Matching your screenshot with trace.moe and fetching AniList details."
        }),
        true
      );
    }

    var cutBorders = refs.cutBorders ? refs.cutBorders.checked : true;

    api
      .identifyFrame(state.file, {
        cutBorders: cutBorders,
        signal: state.controller ? state.controller.signal : null
      })
      .then(function (payload) {
        state.isSubmitting = false;
        state.controller = null;
        updateControls();
        renderResults(payload);
      })
      .catch(function (err) {
        state.isSubmitting = false;
        state.controller = null;
        updateControls();

        if (err && err.isAborted) {
          return;
        }

        if (refs.resultsStatus) {
          refs.resultsStatus.textContent = "Identification failed";
        }
        if (refs.resultsContainer) {
          ui.renderState(
            refs.resultsContainer,
            ui.createErrorState({
              title: err && err.status === 429 ? "Rate limit reached" : "Could not identify screenshot",
              message: err && err.message ? err.message : "An unexpected error occurred.",
              retryLabel: "Try again",
              onRetry: submitIdentify
            })
          );
        }
        ui.toast.error(err && err.message ? err.message : "Screenshot identification failed.", "Identify Error");
      });
  }

  function bindEvents() {
    if (refs.browseBtn && refs.fileInput) {
      refs.browseBtn.addEventListener("click", function (event) {
        event.stopPropagation();
        refs.fileInput.click();
      });
    }

    if (refs.fileInput) {
      refs.fileInput.addEventListener("change", function () {
        var file = refs.fileInput.files && refs.fileInput.files[0];
        if (file) {
          stageFile(file);
        }
      });
    }

    if (refs.dropzone && refs.fileInput) {
      refs.dropzone.addEventListener("click", function () {
        if (!state.isSubmitting) {
          refs.fileInput.click();
        }
      });

      refs.dropzone.addEventListener("keydown", function (event) {
        if ((event.key === "Enter" || event.key === " ") && !state.isSubmitting) {
          event.preventDefault();
          refs.fileInput.click();
        }
      });

      refs.dropzone.addEventListener("dragenter", function (event) {
        event.preventDefault();
        refs.dropzone.classList.add("is-dragover");
      });

      refs.dropzone.addEventListener("dragover", function (event) {
        event.preventDefault();
        refs.dropzone.classList.add("is-dragover");
      });

      refs.dropzone.addEventListener("dragleave", function (event) {
        if (event.target === refs.dropzone || !refs.dropzone.contains(event.relatedTarget)) {
          refs.dropzone.classList.remove("is-dragover");
        }
      });

      refs.dropzone.addEventListener("drop", function (event) {
        event.preventDefault();
        refs.dropzone.classList.remove("is-dragover");
        if (state.isSubmitting) {
          return;
        }
        var files = event.dataTransfer && event.dataTransfer.files;
        if (files && files[0]) {
          stageFile(files[0]);
        }
      });
    }

    document.addEventListener("paste", function (event) {
      if (state.isSubmitting) {
        return;
      }
      var clipboard = event.clipboardData;
      if (!clipboard || !clipboard.items) {
        return;
      }
      for (var i = 0; i < clipboard.items.length; i += 1) {
        var item = clipboard.items[i];
        if (item.kind === "file" && item.type.indexOf("image/") === 0) {
          var pastedFile = item.getAsFile();
          if (pastedFile) {
            event.preventDefault();
            stageFile(pastedFile);
            ui.toast.info("Screenshot pasted from clipboard.", "Frame Staged");
          }
          break;
        }
      }
    });

    if (refs.form) {
      refs.form.addEventListener("submit", function (event) {
        event.preventDefault();
        submitIdentify();
      });
    }

    if (refs.clearBtn) {
      refs.clearBtn.addEventListener("click", function () {
        clearSelection(true);
      });
    }

    global.addEventListener("beforeunload", revokePreviewUrl);
  }

  bindEvents();
  updateControls();
  renderInitialResultsHint();
})(window);
