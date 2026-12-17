/*
  ANIMATRIX — ANIMAI Conversational Assistant UI
  Phase 4, step 4. Session-scoped chat history, suggested prompts, Gemini readiness status,
  AbortController cancellation, retry handling, and grounded AniList poster cards + modal.
*/
(function (global) {
  "use strict";

  var ui = global.AnimatrixUI;
  var api = global.AnimatrixAPI;
  if (!ui || !api) {
    return;
  }

  var STORAGE_KEY = "animatrix_animai_history_v1";
  var MAX_MESSAGE_CHARS = 1000;
  var MAX_STORED_MESSAGES = 10;
  var ART_THEMES = ["neon", "sakura", "astral", "mecha", "sunset", "emerald"];

  var SUGGESTED_PROMPTS = [
    "Recommend a cozy fantasy anime",
    "What anime is trending right now?",
    "Best sci-fi thrillers like Steins;Gate",
    "Explain the premise of Frieren without spoilers"
  ];

  var refs = {
    statusPill: document.querySelector("[data-status-pill]"),
    statusText: document.querySelector("[data-status-text]"),
    refreshStatusBtn: document.querySelector("[data-refresh-status]"),
    clearChatBtn: document.querySelector("[data-clear-chat]"),
    statusBanner: document.querySelector("[data-status-banner]"),
    bannerTitle: document.querySelector("[data-banner-title]"),
    bannerText: document.querySelector("[data-banner-text]"),
    bannerTip: document.querySelector("[data-banner-tip]"),
    bannerRecheckBtn: document.querySelector("[data-banner-recheck]"),
    promptChips: document.querySelector("[data-prompt-chips]"),
    chatLog: document.querySelector("[data-chat-log]"),
    chatForm: document.querySelector("[data-chat-form]"),
    chatInput: document.querySelector("[data-chat-input]"),
    charCount: document.querySelector("[data-char-count]"),
    sendBtn: document.querySelector("[data-send-btn]"),
    cancelBtn: document.querySelector("[data-cancel-btn]")
  };

  var state = {
    messages: [],
    isSending: false,
    statusReady: null,
    statusController: null,
    chatController: null,
    detailController: null,
    lastFailedRequest: null
  };

  function isSafeHttpsUrl(url) {
    return typeof url === "string" && /^https:\/\/\S+$/i.test(url.trim());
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
      posterUrl: isSafeHttpsUrl(item.posterUrl) ? item.posterUrl : "",
      artTheme: themeForId(item.id),
      raw: item
    };
  }

  function loadSessionMessages() {
    try {
      var raw = global.sessionStorage ? global.sessionStorage.getItem(STORAGE_KEY) : null;
      if (!raw) {
        return [];
      }
      var parsed = JSON.parse(raw);
      if (!Array.isArray(parsed)) {
        return [];
      }
      var valid = [];
      for (var i = 0; i < parsed.length; i += 1) {
        var entry = parsed[i];
        if (
          entry &&
          (entry.role === "user" || entry.role === "assistant") &&
          typeof entry.content === "string" &&
          entry.content.trim()
        ) {
          valid.push({
            role: entry.role,
            content: entry.content.slice(0, MAX_MESSAGE_CHARS * 4),
            model: typeof entry.model === "string" ? entry.model : "",
            grounded: Boolean(entry.grounded),
            relatedAnime: Array.isArray(entry.relatedAnime) ? entry.relatedAnime : []
          });
        }
      }
      return valid.slice(-MAX_STORED_MESSAGES);
    } catch (err) {
      return [];
    }
  }

  function saveSessionMessages() {
    try {
      if (!global.sessionStorage) {
        return;
      }
      var trimmed = state.messages.slice(-MAX_STORED_MESSAGES);
      global.sessionStorage.setItem(STORAGE_KEY, JSON.stringify(trimmed));
    } catch (err) {
      // Ignore storage quota or private-mode restrictions gracefully.
    }
  }

  function buildApiHistory(messageList) {
    var out = [];
    var sliceStart = Math.max(0, messageList.length - MAX_STORED_MESSAGES);
    for (var i = sliceStart; i < messageList.length; i += 1) {
      var msg = messageList[i];
      if (msg.role === "user" || msg.role === "assistant") {
        out.push({
          role: msg.role,
          content: String(msg.content || "").slice(0, MAX_MESSAGE_CHARS)
        });
      }
    }
    return out;
  }

  function openAnimeDetailsModal(cardModel) {
    var baseItem = cardModel.raw || cardModel;
    if (!baseItem || !baseItem.id) {
      return;
    }

    if (state.detailController) {
      state.detailController.abort();
    }
    state.detailController = typeof AbortController === "function" ? new AbortController() : null;

    var modalRef = ui.modal.open({
      title: baseItem.title || "Anime Details",
      content: ui.createLoadingState({
        title: "Loading details",
        message: "Fetching series metadata from AniList..."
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
      .getAnimeById(baseItem.id, {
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

        if (Array.isArray(anime.studios) && anime.studios.length) {
          var studioEl = document.createElement("p");
          studioEl.className = "poster-card__meta sample-modal-meta";
          studioEl.textContent = "Studio: " + anime.studios.join(", ");
          body.appendChild(studioEl);
        }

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
            message: err && err.message ? err.message : "Could not load details for this anime.",
            retryLabel: "Try again",
            onRetry: function () {
              openAnimeDetailsModal(cardModel);
            }
          })
        );
      });
  }

  function renderWelcomeCard() {
    var card = document.createElement("div");
    card.className = "animai-welcome";

    var badge = document.createElement("span");
    badge.className = "genre-badge genre-badge--violet";
    badge.textContent = "Screening Room Companion";
    card.appendChild(badge);

    var heading = document.createElement("h2");
    heading.className = "animai-welcome__title";
    heading.textContent = "Ask ANIMAI anything about anime";
    card.appendChild(heading);

    var desc = document.createElement("p");
    desc.className = "animai-welcome__desc";
    desc.textContent =
      "Ask for personalized mood picks, genre overviews, or series details. When matching titles exist on AniList, verified cards appear alongside ANIMAI's reply.";
    card.appendChild(desc);

    return card;
  }

  function renderRelatedAnime(items) {
    var section = document.createElement("div");
    section.className = "chat-related";

    var heading = document.createElement("p");
    heading.className = "chat-related__heading";
    heading.textContent = "Verified AniList Matches";
    section.appendChild(heading);

    var grid = document.createElement("div");
    grid.className = "chat-related__grid";
    for (var i = 0; i < items.length; i += 1) {
      var model = toCardModel(items[i]);
      var card = ui.createPosterCard(model, {
        maxGenres: 2,
        onSelect: openAnimeDetailsModal
      });
      card.setAttribute("data-art-theme", model.artTheme);
      grid.appendChild(card);
    }
    section.appendChild(grid);
    return section;
  }

  function renderMessageBubble(msg) {
    var isUser = msg.role === "user";
    var wrapper = document.createElement("article");
    wrapper.className = "chat-msg " + (isUser ? "chat-msg--user" : "chat-msg--assistant");

    var header = document.createElement("div");
    header.className = "chat-msg__header";

    var author = document.createElement("span");
    author.className = "chat-msg__author";
    author.textContent = isUser ? "You" : "ANIMAI";
    header.appendChild(author);

    if (!isUser) {
      var badges = document.createElement("div");
      badges.className = "chat-msg__badges";

      if (msg.grounded) {
        var groundedBadge = document.createElement("span");
        groundedBadge.className = "genre-badge genre-badge--cyan";
        groundedBadge.textContent = "AniList Grounded";
        badges.appendChild(groundedBadge);
      }
      if (msg.model) {
        var modelBadge = document.createElement("span");
        modelBadge.className = "genre-badge";
        modelBadge.textContent = msg.model;
        badges.appendChild(modelBadge);
      }
      if (badges.children.length) {
        header.appendChild(badges);
      }
    }
    wrapper.appendChild(header);

    var body = document.createElement("p");
    body.className = "chat-msg__content";
    body.textContent = msg.content;
    wrapper.appendChild(body);

    if (!isUser && Array.isArray(msg.relatedAnime) && msg.relatedAnime.length) {
      wrapper.appendChild(renderRelatedAnime(msg.relatedAnime));
    }

    return wrapper;
  }

  function renderTypingIndicator() {
    var bubble = document.createElement("div");
    bubble.className = "chat-msg chat-msg--assistant chat-msg--typing";
    bubble.setAttribute("role", "status");
    bubble.setAttribute("aria-label", "ANIMAI is thinking");

    var header = document.createElement("div");
    header.className = "chat-msg__header";
    var author = document.createElement("span");
    author.className = "chat-msg__author";
    author.textContent = "ANIMAI";
    header.appendChild(author);
    bubble.appendChild(header);

    var dots = document.createElement("div");
    dots.className = "typing-dots";
    dots.setAttribute("aria-hidden", "true");
    dots.appendChild(document.createElement("span"));
    dots.appendChild(document.createElement("span"));
    dots.appendChild(document.createElement("span"));

    var label = document.createElement("span");
    label.className = "typing-label";
    label.textContent = "Thinking with Gemini...";

    var row = document.createElement("div");
    row.className = "typing-row";
    row.appendChild(dots);
    row.appendChild(label);
    bubble.appendChild(row);

    return bubble;
  }

  function renderChatErrorCard(errorMsg) {
    var panel = ui.createErrorState({
      title: "ANIMAI could not reply",
      message: errorMsg,
      retryLabel: state.lastFailedRequest ? "Retry" : "",
      onRetry: state.lastFailedRequest
        ? function () {
            var retryReq = state.lastFailedRequest;
            submitMessage(retryReq.message, retryReq.historyBefore, true);
          }
        : null
    });
    return panel;
  }

  function scrollChatToBottom() {
    if (refs.chatLog) {
      refs.chatLog.scrollTop = refs.chatLog.scrollHeight;
    }
  }

  function renderChatLog(errorBannerText) {
    if (!refs.chatLog) {
      return;
    }
    refs.chatLog.textContent = "";

    if (!state.messages.length && !state.isSending && !errorBannerText) {
      refs.chatLog.appendChild(renderWelcomeCard());
    } else {
      var fragment = document.createDocumentFragment();
      for (var i = 0; i < state.messages.length; i += 1) {
        fragment.appendChild(renderMessageBubble(state.messages[i]));
      }
      if (state.isSending) {
        fragment.appendChild(renderTypingIndicator());
      }
      if (errorBannerText) {
        fragment.appendChild(renderChatErrorCard(errorBannerText));
      }
      refs.chatLog.appendChild(fragment);
    }

    scrollChatToBottom();
  }

  function updateControls() {
    var hasMessages = state.messages.length > 0;
    var inputText = refs.chatInput ? refs.chatInput.value : "";
    var hasInput = Boolean(inputText.trim());

    if (refs.charCount) {
      refs.charCount.textContent = inputText.length + " / " + MAX_MESSAGE_CHARS;
    }
    if (refs.sendBtn) {
      refs.sendBtn.disabled = state.isSending || !hasInput;
      refs.sendBtn.textContent = state.isSending ? "Sending..." : "Send";
    }
    if (refs.cancelBtn) {
      refs.cancelBtn.hidden = !state.isSending;
      refs.cancelBtn.disabled = !state.isSending;
    }
    if (refs.clearChatBtn) {
      refs.clearChatBtn.disabled = !hasMessages && !state.isSending;
    }
    if (refs.chatInput) {
      refs.chatInput.disabled = state.isSending;
    }
  }

  function renderStatusUI(payload, loadErr) {
    if (!refs.statusPill || !refs.statusText || !refs.statusBanner) {
      return;
    }

    refs.statusPill.classList.remove("is-ready", "is-warning", "is-offline");

    if (loadErr) {
      state.statusReady = false;
      refs.statusPill.classList.add("is-offline");
      refs.statusText.textContent = "Backend unreachable";
      refs.statusBanner.hidden = false;
      if (refs.bannerTitle) {
        refs.bannerTitle.textContent = "Cannot reach ANIMATRIX backend";
      }
      if (refs.bannerText) {
        refs.bannerText.textContent = loadErr.message || "Make sure the Flask server is running.";
      }
      if (refs.bannerTip) {
        refs.bannerTip.textContent = "Start Flask locally, then click Recheck Status.";
      }
      return;
    }

    var data = payload && payload.data ? payload.data : {};
    var configured = Boolean(data.configured);
    var ready = Boolean(data.ready);
    var modelName = data.modelConfigured || "gemini-3.8-flash";

    state.statusReady = ready;

    if (ready) {
      refs.statusPill.classList.add("is-ready");
      refs.statusText.textContent = "Ready · " + modelName;
      refs.statusBanner.hidden = true;
      return;
    }

    refs.statusPill.classList.add(configured ? "is-warning" : "is-offline");
    refs.statusText.textContent = configured ? "Model unconfigured" : "API key missing";
    refs.statusBanner.hidden = false;
    if (refs.bannerTitle) {
      refs.bannerTitle.textContent = "Gemini API is not configured on the server";
    }
    if (refs.bannerText) {
      refs.bannerText.textContent =
        data.message || "ANIMAI requires a server-side GEMINI_API_KEY in .env to generate replies.";
    }
    if (refs.bannerTip) {
      refs.bannerTip.textContent =
        "Add GEMINI_API_KEY to your root .env file, restart the Flask server, and click Recheck Status.";
    }
  }

  function refreshStatus() {
    if (state.statusController) {
      state.statusController.abort();
    }
    state.statusController = typeof AbortController === "function" ? new AbortController() : null;

    if (refs.statusText) {
      refs.statusText.textContent = "Checking Gemini status...";
    }

    api
      .getAnimaiStatus({
        signal: state.statusController ? state.statusController.signal : null
      })
      .then(function (payload) {
        renderStatusUI(payload, null);
      })
      .catch(function (err) {
        if (err && err.isAborted) {
          return;
        }
        renderStatusUI(null, err);
      });
  }

  function submitMessage(rawText, overrideHistory, isRetry) {
    if (state.isSending) {
      return;
    }
    var cleanText = typeof rawText === "string" ? rawText.trim() : "";
    if (!cleanText) {
      return;
    }
    if (cleanText.length > MAX_MESSAGE_CHARS) {
      ui.toast.error("Messages must be " + MAX_MESSAGE_CHARS + " characters or fewer.", "Message Too Long");
      return;
    }

    var historyBefore = Array.isArray(overrideHistory)
      ? overrideHistory
      : buildApiHistory(state.messages);

    if (!isRetry) {
      state.messages.push({
        role: "user",
        content: cleanText,
        model: "",
        grounded: false,
        relatedAnime: []
      });
      state.messages = state.messages.slice(-MAX_STORED_MESSAGES);
      saveSessionMessages();
      if (refs.chatInput) {
        refs.chatInput.value = "";
      }
    }

    state.lastFailedRequest = null;
    if (state.chatController) {
      state.chatController.abort();
    }
    state.chatController = typeof AbortController === "function" ? new AbortController() : null;
    state.isSending = true;

    updateControls();
    renderChatLog("");

    api
      .sendAnimaiMessage(cleanText, historyBefore, {
        signal: state.chatController ? state.chatController.signal : null
      })
      .then(function (payload) {
        state.isSending = false;
        state.chatController = null;

        var data = payload && payload.data ? payload.data : {};
        state.messages.push({
          role: "assistant",
          content: data.reply || "No reply returned.",
          model: data.model || "",
          grounded: Boolean(data.grounded),
          relatedAnime: Array.isArray(data.relatedAnime) ? data.relatedAnime : []
        });
        state.messages = state.messages.slice(-MAX_STORED_MESSAGES);
        saveSessionMessages();

        updateControls();
        renderChatLog("");
        if (refs.chatInput) {
          refs.chatInput.focus();
        }
      })
      .catch(function (err) {
        state.isSending = false;
        state.chatController = null;
        state.lastFailedRequest = {
          message: cleanText,
          historyBefore: historyBefore
        };

        updateControls();

        if (err && err.isAborted) {
          renderChatLog("Request was cancelled.");
          return;
        }

        var message = err && err.message ? err.message : "Could not get a reply from ANIMAI.";
        renderChatLog(message);
        ui.toast.error(message, "ANIMAI Error");

        if (err && (err.status === 503 || err.code === "GEMINI_NOT_CONFIGURED" || err.code === "GEMINI_AUTH_ERROR")) {
          refreshStatus();
        }
      });
  }

  function clearChat() {
    if (state.chatController) {
      state.chatController.abort();
      state.chatController = null;
    }
    state.isSending = false;
    state.messages = [];
    state.lastFailedRequest = null;
    try {
      if (global.sessionStorage) {
        global.sessionStorage.removeItem(STORAGE_KEY);
      }
    } catch (err) {
      // Ignore storage errors.
    }
    updateControls();
    renderChatLog("");
    if (refs.chatInput) {
      refs.chatInput.focus();
    }
  }

  function renderPromptChips() {
    if (!refs.promptChips) {
      return;
    }
    refs.promptChips.textContent = "";
    for (var i = 0; i < SUGGESTED_PROMPTS.length; i += 1) {
      (function (promptText) {
        var chip = ui.createGenreBadge(promptText, {
          interactive: true,
          variant: i % 2 === 0 ? "violet" : "cyan",
          onClick: function () {
            if (state.isSending) {
              return;
            }
            if (refs.chatInput) {
              refs.chatInput.value = promptText;
              updateControls();
              refs.chatInput.focus();
            }
            submitMessage(promptText, null, false);
          }
        });
        refs.promptChips.appendChild(chip);
      })(SUGGESTED_PROMPTS[i]);
    }
  }

  function cleanupControllers() {
    if (state.statusController) {
      state.statusController.abort();
    }
    if (state.chatController) {
      state.chatController.abort();
    }
    if (state.detailController) {
      state.detailController.abort();
    }
  }

  function bindEvents() {
    if (refs.refreshStatusBtn) {
      refs.refreshStatusBtn.addEventListener("click", refreshStatus);
    }
    if (refs.bannerRecheckBtn) {
      refs.bannerRecheckBtn.addEventListener("click", refreshStatus);
    }
    if (refs.clearChatBtn) {
      refs.clearChatBtn.addEventListener("click", clearChat);
    }
    if (refs.cancelBtn) {
      refs.cancelBtn.addEventListener("click", function () {
        if (state.chatController) {
          state.chatController.abort();
        }
      });
    }
    if (refs.chatInput) {
      refs.chatInput.addEventListener("input", updateControls);
      refs.chatInput.addEventListener("keydown", function (event) {
        if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
          event.preventDefault();
          if (!state.isSending && refs.chatInput.value.trim()) {
            submitMessage(refs.chatInput.value, null, false);
          }
        }
      });
    }
    if (refs.chatForm) {
      refs.chatForm.addEventListener("submit", function (event) {
        event.preventDefault();
        if (refs.chatInput) {
          submitMessage(refs.chatInput.value, null, false);
        }
      });
    }
    global.addEventListener("beforeunload", cleanupControllers);
  }

  state.messages = loadSessionMessages();
  renderPromptChips();
  bindEvents();
  updateControls();
  renderChatLog("");
  refreshStatus();
})(window);
