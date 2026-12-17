/*
  ANIMATRIX — shared Personal Anime Library UI components
  Phase 5, step 5.6b-2. Reusable anime library status/progress panel,
  guest sign-in prompt, add/edit/remove forms, and safe lifecycle cleanup.
  Uses window.AnimatrixAPI, window.AnimatrixAuth, and window.AnimatrixUI.
  Pure safe DOM construction with textContent; zero innerHTML or Web Storage.
*/
(function (global) {
  "use strict";

  var MAX_NOTES_LENGTH = 500;
  var DEFAULT_ADD_STATUS = "plan_to_watch";

  var STATUS_LIST = [
    { value: "watching", label: "Watching", modifier: "watching" },
    { value: "completed", label: "Completed", modifier: "completed" },
    { value: "plan_to_watch", label: "Plan to Watch", modifier: "plan" },
    { value: "on_hold", label: "On Hold", modifier: "hold" },
    { value: "dropped", label: "Dropped", modifier: "dropped" }
  ];

  var STATUS_BY_VALUE = {};
  for (var idx = 0; idx < STATUS_LIST.length; idx += 1) {
    STATUS_BY_VALUE[STATUS_LIST[idx].value] = STATUS_LIST[idx];
  }

  var SCORE_LABELS = {
    10: "10 · Masterpiece",
    9: "9 · Great",
    8: "8 · Very Good",
    7: "7 · Good",
    6: "6 · Fine",
    5: "5 · Average",
    4: "4 · Below Average",
    3: "3 · Poor",
    2: "2 · Weak",
    1: "1 · Appalling"
  };

  var localIdCounter = 0;

  function nextId(prefix) {
    localIdCounter += 1;
    return (prefix || "library") + "-" + localIdCounter;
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

  function hasInvalidControlChars(text) {
    for (var i = 0; i < text.length; i += 1) {
      var code = text.charCodeAt(i);
      if ((code < 32 && code !== 10) || code === 127) {
        return true;
      }
    }
    return false;
  }

  function normalizeAnimeInput(anime) {
    if (!anime || typeof anime !== "object") {
      return null;
    }
    var idNum = Number(anime.id);
    if (!Number.isInteger(idNum) || idNum < 1) {
      return null;
    }
    var rawEpisodes = anime.episodes;
    var episodesTotal =
      typeof rawEpisodes === "number" &&
      Number.isInteger(rawEpisodes) &&
      rawEpisodes > 0
        ? rawEpisodes
        : null;

    return {
      id: idNum,
      title: typeof anime.title === "string" && anime.title.trim() ? anime.title.trim() : "This anime",
      posterUrl: typeof anime.posterUrl === "string" ? anime.posterUrl.trim() : "",
      episodes: episodesTotal
    };
  }

  function getStatusMeta(status) {
    if (typeof status === "string" && STATUS_BY_VALUE[status]) {
      return STATUS_BY_VALUE[status];
    }
    return {
      value: status || "plan_to_watch",
      label: typeof status === "string" && status ? status : "Unknown",
      modifier: "plan"
    };
  }

  function createStatusBadge(status) {
    var meta = getStatusMeta(status);
    var badge = createEl(
      "span",
      "genre-badge library-status-badge library-status-badge--" + meta.modifier,
      meta.label
    );
    return badge;
  }

  function formatProgressText(progress, episodesTotal) {
    var count = typeof progress === "number" && Number.isInteger(progress) && progress >= 0 ? progress : 0;
    if (typeof episodesTotal === "number" && episodesTotal > 0) {
      return count + " / " + episodesTotal + (episodesTotal === 1 ? " ep" : " eps");
    }
    return count + (count === 1 ? " ep watched" : " eps watched");
  }

  function createProgressDisplay(progress, episodesTotal) {
    var count = typeof progress === "number" && Number.isInteger(progress) && progress >= 0 ? progress : 0;
    var hasKnownTotal = typeof episodesTotal === "number" && episodesTotal > 0;

    var wrap = createEl("div", "library-progress");
    var labelRow = createEl("div", "library-progress__meta");
    labelRow.appendChild(createEl("span", "library-progress__label", "Progress"));
    labelRow.appendChild(createEl("span", "library-progress__value", formatProgressText(count, episodesTotal)));
    wrap.appendChild(labelRow);

    if (hasKnownTotal) {
      var pct = Math.max(0, Math.min(100, Math.round((count / episodesTotal) * 100)));
      var track = createEl("div", "library-progress__track");
      track.setAttribute("role", "progressbar");
      track.setAttribute("aria-label", "Episode progress");
      track.setAttribute("aria-valuemin", "0");
      track.setAttribute("aria-valuemax", String(episodesTotal));
      track.setAttribute("aria-valuenow", String(Math.min(count, episodesTotal)));
      var fill = createEl("div", "library-progress__fill");
      fill.style.width = pct + "%";
      track.appendChild(fill);
      wrap.appendChild(track);
    }

    return wrap;
  }

  function formatScoreText(score) {
    if (typeof score === "number" && Number.isInteger(score) && score >= 1 && score <= 10) {
      return score + " / 10";
    }
    return "Unrated";
  }

  function resolveEffectiveEpisodesTotal(baseAnime, entry) {
    if (entry && entry.anime && typeof entry.anime.episodes === "number" && entry.anime.episodes > 0) {
      return entry.anime.episodes;
    }
    if (baseAnime && typeof baseAnime.episodes === "number" && baseAnime.episodes > 0) {
      return baseAnime.episodes;
    }
    return null;
  }

  function mount(container, animeInput, options) {
    if (!container) {
      return {
        refresh: function () {
          return Promise.resolve(null);
        },
        destroy: function () {}
      };
    }

    var opts = options && typeof options === "object" ? options : {};
    var api = global.AnimatrixAPI;
    var auth = global.AnimatrixAuth;
    var ui = global.AnimatrixUI;
    var anime = normalizeAnimeInput(animeInput);

    var initialAuthStatus =
      typeof opts.authStatus === "string" && opts.authStatus
        ? opts.authStatus
        : auth && typeof auth.isAuthenticated === "function" && auth.isAuthenticated()
          ? "authenticated"
          : "loading";

    var inst = {
      destroyed: false,
      seq: 0,
      controller: null,
      unsubscribeAuth: null,
      listeners: [],
      authStatus: initialAuthStatus,
      authReason: typeof opts.authReason === "string" ? opts.authReason : "",
      authSnapshotReceived: false,
      viewState: "loading", // "loading" | "guest" | "unavailable" | "error" | "ready"
      errorMessage: "",
      entry: null,
      formNotice: "",
      entryLoadInFlight: false,
      isEditing: false,
      isConfirmingDelete: false,
      isSubmitting: false
    };

    function registerListener(el, type, handler) {
      if (!el || typeof el.addEventListener !== "function") {
        return;
      }
      el.addEventListener(type, handler);
      inst.listeners.push({ el: el, type: type, handler: handler });
    }

    function clearDomListeners() {
      for (var i = 0; i < inst.listeners.length; i += 1) {
        var rec = inst.listeners[i];
        rec.el.removeEventListener(rec.type, rec.handler);
      }
      inst.listeners = [];
    }

    function beginAsyncRequest() {
      if (inst.controller) {
        inst.controller.abort();
        inst.controller = null;
      }
      inst.seq += 1;
      inst.controller = typeof AbortController === "function" ? new AbortController() : null;
      return {
        seq: inst.seq,
        signal: inst.controller ? inst.controller.signal : null
      };
    }

    function abortActiveRequest() {
      inst.seq += 1;
      inst.entryLoadInFlight = false;
      if (inst.controller) {
        inst.controller.abort();
        inst.controller = null;
      }
    }

    function isCurrent(seq) {
      return !inst.destroyed && inst.seq === seq;
    }

    function hasSignalChanged(previousEntry, nextEntry) {
      if (!previousEntry || !nextEntry) {
        return true;
      }
      var prevStatus = typeof previousEntry.status === "string" ? previousEntry.status : null;
      var nextStatus = typeof nextEntry.status === "string" ? nextEntry.status : null;
      var prevScore = typeof previousEntry.score === "number" ? previousEntry.score : null;
      var nextScore = typeof nextEntry.score === "number" ? nextEntry.score : null;
      return prevStatus !== nextStatus || prevScore !== nextScore;
    }

    function notifyParentChange(action, previousEntry, signalsChanged) {
      if (typeof opts.onChange === "function") {
        try {
          opts.onChange({
            action: action,
            anilistId: anime ? anime.id : null,
            entry: inst.entry,
            previousEntry: previousEntry || null,
            signalsChanged: Boolean(signalsChanged)
          });
        } catch (err) {
          // Keep panel state insulated from caller listener errors.
        }
      }
    }

    function triggerAuthRequired(tab) {
      if (inst.destroyed) {
        return;
      }
      if (typeof opts.onAuthRequired === "function") {
        opts.onAuthRequired({
          tab: tab === "register" ? "register" : "login",
          anime: anime
        });
      }
    }

    function createPanelShell(headerTitle, headerRightNode) {
      var panel = createEl("section", "library-panel");
      panel.setAttribute("aria-label", "Personal Anime Library");

      var head = createEl("div", "library-panel__header");
      var titleGroup = createEl("div", "library-panel__title-group");
      titleGroup.appendChild(createEl("h3", "library-panel__title", headerTitle || "My Library"));
      head.appendChild(titleGroup);

      if (headerRightNode) {
        head.appendChild(headerRightNode);
      }
      panel.appendChild(head);
      return panel;
    }

    function validateFormInputs(statusEl, scoreEl, progressEl, notesEl, episodesTotal) {
      var status = statusEl.value;
      if (!STATUS_BY_VALUE[status]) {
        return { ok: false, message: "Please select a valid library status.", target: statusEl };
      }

      var rawScore = scoreEl.value;
      var scoreValue = null;
      if (rawScore !== "") {
        var parsedScore = Number(rawScore);
        if (!Number.isInteger(parsedScore) || parsedScore < 1 || parsedScore > 10) {
          return { ok: false, message: "Score must be between 1 and 10, or Unrated.", target: scoreEl };
        }
        scoreValue = parsedScore;
      }

      var rawProgress = typeof progressEl.value === "string" ? progressEl.value.trim() : "";
      if (!/^\d+$/.test(rawProgress)) {
        return {
          ok: false,
          message: "Episode progress must be a non-negative whole number.",
          target: progressEl
        };
      }
      var progressValue = Number(rawProgress);
      if (!Number.isSafeInteger(progressValue) || progressValue < 0) {
        return {
          ok: false,
          message: "Episode progress must be a non-negative integer.",
          target: progressEl
        };
      }
      if (typeof episodesTotal === "number" && episodesTotal > 0 && progressValue > episodesTotal) {
        return {
          ok: false,
          message: "Episode progress cannot exceed " + episodesTotal + " episodes.",
          target: progressEl
        };
      }

      var normalizedNotes = notesEl.value.replace(/\r\n/g, "\n").replace(/\r/g, "\n");
      if (hasInvalidControlChars(normalizedNotes)) {
        return {
          ok: false,
          message: "Notes cannot contain invalid control characters.",
          target: notesEl
        };
      }
      var trimmedNotes = normalizedNotes.trim();
      if (trimmedNotes.length > MAX_NOTES_LENGTH) {
        return {
          ok: false,
          message: "Notes cannot exceed " + MAX_NOTES_LENGTH + " characters.",
          target: notesEl
        };
      }

      return {
        ok: true,
        payload: {
          status: status,
          score: scoreValue,
          progress: progressValue,
          notes: trimmedNotes ? trimmedNotes : null
        }
      };
    }

    function renderLoadingView() {
      var panel = createPanelShell("My Library");
      var row = createEl("div", "library-panel__loading");
      row.setAttribute("role", "status");
      row.setAttribute("aria-live", "polite");
      row.appendChild(createEl("div", "spinner library-panel__spinner"));
      row.appendChild(createEl("span", "library-panel__hint", "Checking your library..."));
      panel.appendChild(row);
      container.appendChild(panel);
    }

    function renderGuestView() {
      var panel = createPanelShell("My Library", createEl("span", "genre-badge", "Account Required"));
      panel.appendChild(
        createEl(
          "p",
          "library-panel__desc",
          "Sign in to track watch status, rate this series, and save episode progress to your personal library."
        )
      );

      var actions = createEl("div", "library-panel__actions");
      var signInBtn = createEl("button", "btn btn--primary btn--sm", "Sign In to Track");
      signInBtn.type = "button";
      registerListener(signInBtn, "click", function () {
        triggerAuthRequired("login");
      });

      var registerBtn = createEl("button", "btn btn--secondary btn--sm", "Create Account");
      registerBtn.type = "button";
      registerListener(registerBtn, "click", function () {
        triggerAuthRequired("register");
      });

      actions.appendChild(signInBtn);
      actions.appendChild(registerBtn);
      panel.appendChild(actions);
      container.appendChild(panel);
    }

    function renderUnavailableView() {
      var panel = createPanelShell("My Library", createEl("span", "genre-badge genre-badge--sakura", "Auth Unavailable"));
      var alertEl = createEl(
        "div",
        "auth-alert auth-alert--warning",
        inst.authReason || "Account sessions are temporarily unavailable."
      );
      alertEl.setAttribute("role", "alert");
      panel.appendChild(alertEl);

      if (auth && typeof auth.refreshSession === "function") {
        var actions = createEl("div", "library-panel__actions");
        var retryBtn = createEl("button", "btn btn--secondary btn--sm", "Retry Session Check");
        retryBtn.type = "button";
        registerListener(retryBtn, "click", function () {
          retryBtn.disabled = true;
          auth.refreshSession({ force: true, notifyOnUnavailable: false }).finally(function () {
            if (!inst.destroyed) {
              retryBtn.disabled = false;
            }
          });
        });
        actions.appendChild(retryBtn);
        panel.appendChild(actions);
      }
      container.appendChild(panel);
    }

    function renderErrorView() {
      var panel = createPanelShell("My Library");
      var alertEl = createEl(
        "div",
        "auth-alert",
        inst.errorMessage || "Unable to load your library status right now."
      );
      alertEl.setAttribute("role", "alert");
      panel.appendChild(alertEl);

      var actions = createEl("div", "library-panel__actions");
      var retryBtn = createEl("button", "btn btn--secondary btn--sm", "Try Again");
      retryBtn.type = "button";
      registerListener(retryBtn, "click", function () {
        loadEntry();
      });
      actions.appendChild(retryBtn);
      panel.appendChild(actions);
      container.appendChild(panel);
    }

    function renderSummaryView() {
      var entry = inst.entry;
      var episodesTotal = resolveEffectiveEpisodesTotal(anime, entry);
      var statusBadge = createStatusBadge(entry.status);
      var panel = createPanelShell("In Your Library", statusBadge);

      var statsRow = createEl("div", "library-summary");

      var scoreChip = createEl("div", "library-summary__item");
      scoreChip.appendChild(createEl("span", "library-summary__label", "Your Score"));
      scoreChip.appendChild(
        createEl(
          "span",
          "library-summary__val" + (entry.score === null ? " is-muted" : ""),
          formatScoreText(entry.score)
        )
      );
      statsRow.appendChild(scoreChip);

      var progressBox = createEl("div", "library-summary__progress");
      progressBox.appendChild(createProgressDisplay(entry.progress, episodesTotal));
      statsRow.appendChild(progressBox);

      panel.appendChild(statsRow);

      if (entry.notes) {
        var notesBox = createEl("div", "library-summary__notes");
        notesBox.appendChild(createEl("span", "library-summary__label", "Personal Notes"));
        notesBox.appendChild(createEl("p", "library-summary__notes-body", entry.notes));
        panel.appendChild(notesBox);
      }

      if (inst.isConfirmingDelete) {
        var confirmBox = createEl("div", "library-confirm");
        confirmBox.setAttribute("role", "region");
        confirmBox.setAttribute("aria-label", "Confirm removal");
        confirmBox.appendChild(
          createEl(
            "p",
            "library-confirm__text",
            "Remove " + anime.title + " from your personal library?"
          )
        );
        var confirmActions = createEl("div", "library-panel__actions");

        var confirmBtn = createEl(
          "button",
          "btn btn--sakura btn--sm",
          inst.isSubmitting ? "Removing..." : "Confirm Remove"
        );
        confirmBtn.type = "button";
        confirmBtn.disabled = inst.isSubmitting;
        registerListener(confirmBtn, "click", handleDeleteConfirmed);

        var cancelRemoveBtn = createEl("button", "btn btn--ghost btn--sm", "Cancel");
        cancelRemoveBtn.type = "button";
        cancelRemoveBtn.disabled = inst.isSubmitting;
        registerListener(cancelRemoveBtn, "click", function () {
          inst.isConfirmingDelete = false;
          render();
        });

        confirmActions.appendChild(confirmBtn);
        confirmActions.appendChild(cancelRemoveBtn);
        confirmBox.appendChild(confirmActions);
        panel.appendChild(confirmBox);
      } else {
        var actions = createEl("div", "library-panel__actions");
        var editBtn = createEl("button", "btn btn--primary btn--sm", "Edit Entry");
        editBtn.type = "button";
        registerListener(editBtn, "click", function () {
          inst.isConfirmingDelete = false;
          inst.isEditing = true;
          render();
        });

        var removeBtn = createEl("button", "btn btn--ghost btn--sm", "Remove");
        removeBtn.type = "button";
        registerListener(removeBtn, "click", function () {
          inst.isConfirmingDelete = true;
          render();
        });

        actions.appendChild(editBtn);
        actions.appendChild(removeBtn);
        panel.appendChild(actions);
      }

      container.appendChild(panel);
    }

    function renderFormView() {
      var isUpdate = Boolean(inst.entry);
      var episodesTotal = resolveEffectiveEpisodesTotal(anime, inst.entry);
      var headerBadge = isUpdate
        ? createStatusBadge(inst.entry.status)
        : createEl("span", "genre-badge genre-badge--violet", "Not in Library");
      var panel = createPanelShell(isUpdate ? "Update Library Entry" : "Add to Library", headerBadge);

      var form = createEl("form", "library-form");
      form.noValidate = true;

      var alertBox = createEl("div", "auth-alert");
      alertBox.hidden = true;
      alertBox.setAttribute("role", "alert");
      form.appendChild(alertBox);

      function showAlert(msg) {
        inst.formNotice = msg;
        alertBox.textContent = msg;
        alertBox.hidden = false;
      }

      function clearAlert() {
        inst.formNotice = "";
        alertBox.textContent = "";
        alertBox.hidden = true;
      }

      if (inst.formNotice) {
        showAlert(inst.formNotice);
      }

      var grid = createEl("div", "library-form__grid");

      // Status select
      var statusField = createEl("div", "form-field");
      var statusId = nextId("lib-status");
      var statusLabel = createEl("label", "form-label", "Status");
      statusLabel.setAttribute("for", statusId);
      var statusSelect = createEl("select", "form-select");
      statusSelect.id = statusId;
      statusSelect.name = "status";
      for (var i = 0; i < STATUS_LIST.length; i += 1) {
        var opt = document.createElement("option");
        opt.value = STATUS_LIST[i].value;
        opt.textContent = STATUS_LIST[i].label;
        statusSelect.appendChild(opt);
      }
      statusSelect.value = isUpdate ? inst.entry.status : DEFAULT_ADD_STATUS;
      registerListener(statusSelect, "change", clearAlert);
      statusField.appendChild(statusLabel);
      statusField.appendChild(statusSelect);
      grid.appendChild(statusField);

      // Score select
      var scoreField = createEl("div", "form-field");
      var scoreId = nextId("lib-score");
      var scoreLabel = createEl("label", "form-label", "Personal Score");
      scoreLabel.setAttribute("for", scoreId);
      var scoreSelect = createEl("select", "form-select");
      scoreSelect.id = scoreId;
      scoreSelect.name = "score";

      var unratedOpt = document.createElement("option");
      unratedOpt.value = "";
      unratedOpt.textContent = "Unrated";
      scoreSelect.appendChild(unratedOpt);

      for (var s = 10; s >= 1; s -= 1) {
        var sOpt = document.createElement("option");
        sOpt.value = String(s);
        sOpt.textContent = SCORE_LABELS[s] || String(s);
        scoreSelect.appendChild(sOpt);
      }
      scoreSelect.value = isUpdate && inst.entry.score !== null ? String(inst.entry.score) : "";
      registerListener(scoreSelect, "change", clearAlert);
      scoreField.appendChild(scoreLabel);
      scoreField.appendChild(scoreSelect);
      grid.appendChild(scoreField);

      form.appendChild(grid);

      // Episode progress field + stepper
      var progressField = createEl("div", "form-field");
      var progressId = nextId("lib-progress");
      var progressLabelRow = createEl("div", "library-form__label-row");
      var progressLabel = createEl("label", "form-label", "Episodes Watched");
      progressLabel.setAttribute("for", progressId);
      progressLabelRow.appendChild(progressLabel);
      progressLabelRow.appendChild(
        createEl(
          "span",
          "form-hint",
          typeof episodesTotal === "number" && episodesTotal > 0
            ? "Max " + episodesTotal + (episodesTotal === 1 ? " episode" : " episodes")
            : "Ongoing / total unknown"
        )
      );
      progressField.appendChild(progressLabelRow);

      var stepper = createEl("div", "library-stepper");
      var decBtn = createEl("button", "btn btn--secondary btn--sm library-stepper__btn", "-1");
      decBtn.type = "button";
      decBtn.setAttribute("aria-label", "Decrease episodes watched");

      var progressInput = createEl("input", "form-input library-stepper__input");
      progressInput.id = progressId;
      progressInput.name = "progress";
      progressInput.type = "number";
      progressInput.min = "0";
      progressInput.step = "1";
      progressInput.inputMode = "numeric";
      if (typeof episodesTotal === "number" && episodesTotal > 0) {
        progressInput.max = String(episodesTotal);
      }
      var initialProgress =
        isUpdate && typeof inst.entry.progress === "number" && inst.entry.progress >= 0
          ? inst.entry.progress
          : 0;
      progressInput.value = String(initialProgress);

      var incBtn = createEl("button", "btn btn--secondary btn--sm library-stepper__btn", "+1");
      incBtn.type = "button";
      incBtn.setAttribute("aria-label", "Increase episodes watched");

      stepper.appendChild(decBtn);
      stepper.appendChild(progressInput);
      stepper.appendChild(incBtn);
      progressField.appendChild(stepper);
      form.appendChild(progressField);

      function syncStepperButtons() {
        var currentVal = Number(progressInput.value);
        var validInt = Number.isInteger(currentVal) && currentVal >= 0;
        decBtn.disabled = inst.isSubmitting || !validInt || currentVal <= 0;
        if (typeof episodesTotal === "number" && episodesTotal > 0) {
          incBtn.disabled = inst.isSubmitting || (validInt && currentVal >= episodesTotal);
        } else {
          incBtn.disabled = inst.isSubmitting;
        }
      }

      registerListener(decBtn, "click", function () {
        var val = Number(progressInput.value);
        var next = Number.isInteger(val) && val > 0 ? val - 1 : 0;
        progressInput.value = String(next);
        clearAlert();
        syncStepperButtons();
      });

      registerListener(incBtn, "click", function () {
        var val = Number(progressInput.value);
        var base = Number.isInteger(val) && val >= 0 ? val : 0;
        var next = base + 1;
        if (typeof episodesTotal === "number" && episodesTotal > 0) {
          next = Math.min(episodesTotal, next);
        }
        progressInput.value = String(next);
        clearAlert();
        syncStepperButtons();
      });

      registerListener(progressInput, "input", function () {
        clearAlert();
        syncStepperButtons();
      });

      // Notes field
      var notesField = createEl("div", "form-field");
      var notesId = nextId("lib-notes");
      var notesLabelRow = createEl("div", "library-form__label-row");
      var notesLabel = createEl("label", "form-label", "Notes (optional)");
      notesLabel.setAttribute("for", notesId);
      var notesCounter = createEl("span", "form-hint");
      notesLabelRow.appendChild(notesLabel);
      notesLabelRow.appendChild(notesCounter);

      var notesInput = createEl("textarea", "form-textarea library-form__notes");
      notesInput.id = notesId;
      notesInput.name = "notes";
      notesInput.rows = 2;
      notesInput.maxLength = MAX_NOTES_LENGTH;
      notesInput.placeholder = "Add quick thoughts, rewatch notes, or favorite moments...";
      notesInput.value = isUpdate && typeof inst.entry.notes === "string" ? inst.entry.notes : "";

      function syncNotesCounter() {
        var len = notesInput.value.replace(/\r\n/g, "\n").replace(/\r/g, "\n").length;
        notesCounter.textContent = len + " / " + MAX_NOTES_LENGTH;
      }
      registerListener(notesInput, "input", function () {
        clearAlert();
        syncNotesCounter();
      });
      syncNotesCounter();

      notesField.appendChild(notesLabelRow);
      notesField.appendChild(notesInput);
      form.appendChild(notesField);

      // Action row
      var actions = createEl("div", "library-panel__actions");
      var submitBtn = createEl(
        "button",
        "btn btn--primary btn--sm",
        inst.isSubmitting
          ? isUpdate
            ? "Saving..."
            : "Adding..."
          : isUpdate
            ? "Save Changes"
            : "Add to Library"
      );
      submitBtn.type = "submit";
      submitBtn.disabled = inst.isSubmitting;
      actions.appendChild(submitBtn);

      var cancelBtn = null;
      if (isUpdate) {
        cancelBtn = createEl("button", "btn btn--ghost btn--sm", "Cancel");
        cancelBtn.type = "button";
        cancelBtn.disabled = inst.isSubmitting;
        registerListener(cancelBtn, "click", function () {
          inst.formNotice = "";
          inst.isEditing = false;
          render();
        });
        actions.appendChild(cancelBtn);
      }

      function setBusy(busy) {
        inst.isSubmitting = busy;
        statusSelect.disabled = busy;
        scoreSelect.disabled = busy;
        progressInput.disabled = busy;
        notesInput.disabled = busy;
        submitBtn.disabled = busy;
        submitBtn.textContent = busy
          ? isUpdate
            ? "Saving..."
            : "Adding..."
          : isUpdate
            ? "Save Changes"
            : "Add to Library";
        if (cancelBtn) {
          cancelBtn.disabled = busy;
        }
        syncStepperButtons();
      }

      syncStepperButtons();

      registerListener(form, "submit", function (event) {
        event.preventDefault();
        if (inst.destroyed || inst.isSubmitting || !api) {
          return;
        }
        clearAlert();

        var check = validateFormInputs(statusSelect, scoreSelect, progressInput, notesInput, episodesTotal);
        if (!check.ok) {
          showAlert(check.message);
          if (check.target && typeof check.target.focus === "function") {
            check.target.focus();
          }
          return;
        }

        var req = beginAsyncRequest();
        setBusy(true);

        var requestPromise = isUpdate
          ? api.updateLibraryEntry(anime.id, check.payload, { signal: req.signal })
          : api.upsertLibraryEntry(anime.id, check.payload, { signal: req.signal });

        requestPromise
          .then(function (res) {
            if (!isCurrent(req.seq)) {
              return;
            }
            var previousEntry = inst.entry;
            var nextEntry = res && res.data ? res.data.entry : null;
            var signalsChanged = !isUpdate || hasSignalChanged(previousEntry, nextEntry);
            inst.controller = null;
            inst.isSubmitting = false;
            inst.entry = nextEntry;
            inst.formNotice = "";
            inst.isEditing = false;
            inst.isConfirmingDelete = false;
            inst.viewState = "ready";
            if (ui && ui.toast) {
              ui.toast.success(
                isUpdate
                  ? "Updated " + anime.title + " in your library."
                  : "Added " + anime.title + " to your library.",
                "Library Saved"
              );
            }
            notifyParentChange(isUpdate ? "updated" : "added", previousEntry, signalsChanged);
            render();
          })
          .catch(function (err) {
            if (err && err.isAborted) {
              return;
            }
            if (!isCurrent(req.seq)) {
              return;
            }
            inst.controller = null;
            setBusy(false);

            if (err && err.status === 401) {
              inst.entry = null;
              inst.isEditing = false;
              inst.authStatus = "guest";
              inst.viewState = "guest";
              if (auth && typeof auth.refreshSession === "function") {
                auth.refreshSession({ force: true });
              }
              render();
              return;
            }

            if (err && (err.status === 503 && err.code === "AUTH_NOT_CONFIGURED")) {
              inst.authStatus = "unavailable";
              inst.authReason = err.message || "";
              inst.viewState = "unavailable";
              render();
              return;
            }

            if (err && err.status === 404 && err.code === "LIBRARY_ENTRY_NOT_FOUND" && isUpdate) {
              inst.entry = null;
              inst.isEditing = false;
              inst.formNotice = "This entry is no longer in your library. Submit again to re-add it.";
              render();
              return;
            }

            showAlert((err && err.message) || "Could not save changes to your library.");
          });
      });

      form.appendChild(actions);
      panel.appendChild(form);
      container.appendChild(panel);
    }

    function handleDeleteConfirmed() {
      if (inst.destroyed || inst.isSubmitting || !api || !anime) {
        return;
      }
      var req = beginAsyncRequest();
      inst.isSubmitting = true;
      render();

      api
        .deleteLibraryEntry(anime.id, { signal: req.signal })
        .then(function () {
          if (!isCurrent(req.seq)) {
            return;
          }
          var previousEntry = inst.entry;
          inst.controller = null;
          inst.isSubmitting = false;
          inst.entry = null;
          inst.isEditing = false;
          inst.isConfirmingDelete = false;
          inst.viewState = "ready";
          if (ui && ui.toast) {
            ui.toast.info("Removed " + anime.title + " from your library.", "Removed");
          }
          notifyParentChange("deleted", previousEntry, true);
          render();
        })
        .catch(function (err) {
          if (err && err.isAborted) {
            return;
          }
          if (!isCurrent(req.seq)) {
            return;
          }
          inst.controller = null;
          inst.isSubmitting = false;
          inst.isConfirmingDelete = false;

          if (err && err.status === 401) {
            inst.entry = null;
            inst.authStatus = "guest";
            inst.viewState = "guest";
            if (auth && typeof auth.refreshSession === "function") {
              auth.refreshSession({ force: true });
            }
            render();
            return;
          }

          if (err && err.status === 404 && err.code === "LIBRARY_ENTRY_NOT_FOUND") {
            var previousEntryOnMissing = inst.entry;
            inst.entry = null;
            inst.viewState = "ready";
            notifyParentChange("deleted", previousEntryOnMissing, Boolean(previousEntryOnMissing));
            render();
            return;
          }

          if (ui && ui.toast) {
            ui.toast.error((err && err.message) || "Could not remove this anime from your library.", "Error");
          }
          render();
        });
    }

    function render() {
      if (inst.destroyed) {
        return;
      }
      clearDomListeners();
      container.textContent = "";

      if (!anime) {
        inst.errorMessage = "Invalid anime identifier.";
        inst.viewState = "error";
      }

      if (inst.viewState === "loading") {
        renderLoadingView();
        return;
      }
      if (inst.viewState === "guest") {
        renderGuestView();
        return;
      }
      if (inst.viewState === "unavailable") {
        renderUnavailableView();
        return;
      }
      if (inst.viewState === "error") {
        renderErrorView();
        return;
      }

      if (inst.entry && !inst.isEditing) {
        renderSummaryView();
      } else {
        renderFormView();
      }
    }

    function loadEntry() {
      if (inst.destroyed) {
        return Promise.resolve(null);
      }
      if (!anime) {
        inst.viewState = "error";
        inst.errorMessage = "Invalid anime identifier.";
        render();
        return Promise.resolve(null);
      }
      if (!api || typeof api.getLibraryEntry !== "function") {
        inst.viewState = "error";
        inst.errorMessage = "Library API client is unavailable.";
        render();
        return Promise.resolve(null);
      }

      var req = beginAsyncRequest();
      inst.formNotice = "";
      inst.viewState = "loading";
      inst.errorMessage = "";
      inst.isConfirmingDelete = false;
      inst.entryLoadInFlight = true;
      render();

      return api
        .getLibraryEntry(anime.id, { signal: req.signal })
        .then(function (res) {
          if (!isCurrent(req.seq)) {
            return null;
          }
          inst.entryLoadInFlight = false;
          inst.controller = null;
          inst.entry = res && res.data ? res.data.entry : null;
          inst.formNotice = "";
          inst.isEditing = false;
          inst.viewState = "ready";
          render();
          return inst.entry;
        })
        .catch(function (err) {
          if (err && err.isAborted) {
            return null;
          }
          if (!isCurrent(req.seq)) {
            return null;
          }
          inst.entryLoadInFlight = false;
          inst.controller = null;

          if (err && err.status === 404 && err.code === "LIBRARY_ENTRY_NOT_FOUND") {
            inst.entry = null;
            inst.isEditing = false;
            inst.viewState = "ready";
            render();
            return null;
          }

          if (err && err.status === 401) {
            inst.entry = null;
            inst.isEditing = false;
            inst.authStatus = "guest";
            inst.viewState = "guest";
            render();
            return null;
          }

          if (err && err.status === 503 && err.code === "AUTH_NOT_CONFIGURED") {
            inst.entry = null;
            inst.authStatus = "unavailable";
            inst.authReason = err.message || "";
            inst.viewState = "unavailable";
            render();
            return null;
          }

          inst.errorMessage = (err && err.message) || "Could not load library entry.";
          inst.viewState = "error";
          render();
          return null;
        });
    }

    function applyAuthSnapshot(snap) {
      if (inst.destroyed || !snap) {
        return;
      }
      inst.authSnapshotReceived = true;
      var nextStatus = snap.status || "guest";
      var nextReason = snap.unavailableReason || "";
      var prevStatus = inst.authStatus;
      inst.authStatus = nextStatus;
      inst.authReason = nextReason;

      if (nextStatus === "loading") {
        inst.viewState = "loading";
        render();
        return;
      }
      if (nextStatus === "unavailable") {
        abortActiveRequest();
        inst.entry = null;
        inst.formNotice = "";
        inst.isEditing = false;
        inst.isConfirmingDelete = false;
        inst.viewState = "unavailable";
        render();
        return;
      }
      if (nextStatus !== "authenticated") {
        abortActiveRequest();
        inst.entry = null;
        inst.formNotice = "";
        inst.isEditing = false;
        inst.isConfirmingDelete = false;
        inst.viewState = "guest";
        render();
        return;
      }

      if (prevStatus !== "authenticated" || inst.viewState !== "ready") {
        loadEntry();
      }
    }

    function refresh() {
      if (inst.destroyed) {
        return Promise.resolve(null);
      }
      if (auth && typeof auth.isAuthenticated === "function" && auth.isAuthenticated()) {
        inst.authStatus = "authenticated";
        return loadEntry();
      }
      if (inst.authStatus === "unavailable") {
        inst.viewState = "unavailable";
        render();
        return Promise.resolve(null);
      }
      if (auth && typeof auth.init === "function") {
        inst.viewState = "loading";
        render();
        return auth.init().then(function (user) {
          if (inst.destroyed) {
            return null;
          }
          if (user && auth.isAuthenticated()) {
            if (
              inst.authStatus === "authenticated" &&
              (inst.entryLoadInFlight || inst.viewState === "ready" || inst.viewState === "error")
            ) {
              return inst.entry;
            }
            inst.authStatus = "authenticated";
            return loadEntry();
          }
          if (inst.authStatus === "unavailable" || (!opts.authStatus && document.querySelector("[data-auth-slot] .auth-status-pill"))) {
            inst.authStatus = "unavailable";
            if (!inst.authReason) {
              var pill = document.querySelector("[data-auth-slot] .auth-status-pill");
              if (pill && pill.getAttribute("title")) {
                inst.authReason = pill.getAttribute("title");
              }
            }
            inst.viewState = "unavailable";
            render();
            return null;
          }
          inst.authStatus = "guest";
          inst.viewState = "guest";
          render();
          return null;
        });
      }
      inst.authStatus = "guest";
      inst.viewState = "guest";
      render();
      return Promise.resolve(null);
    }

    function destroy() {
      if (inst.destroyed) {
        return;
      }
      inst.destroyed = true;
      abortActiveRequest();
      if (typeof inst.unsubscribeAuth === "function") {
        inst.unsubscribeAuth();
        inst.unsubscribeAuth = null;
      }
      clearDomListeners();
      container.textContent = "";
    }

    if (auth && typeof auth.onChange === "function") {
      inst.unsubscribeAuth = auth.onChange(applyAuthSnapshot);
    }

    refresh();

    return {
      refresh: refresh,
      destroy: destroy
    };
  }

  global.AnimatrixLibraryUI = {
    STATUS_LIST: STATUS_LIST,
    getStatusMeta: getStatusMeta,
    createStatusBadge: createStatusBadge,
    createProgressDisplay: createProgressDisplay,
    formatProgressText: formatProgressText,
    formatScoreText: formatScoreText,
    mount: mount
  };
})(window);
