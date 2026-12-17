/*
  ANIMATRIX — shared Authentication UI controller
  Phase 5, step 5.2. Manages session restoration, Login/Register modal,
  client validation, topbar/drawer account controls, and logout across pages.
  Uses window.AnimatrixAPI and window.AnimatrixUI. No Web Storage for auth/CSRF.
*/
(function (global) {
  "use strict";

  var api = global.AnimatrixAPI;
  var ui = global.AnimatrixUI;

  var EMAIL_RE =
    /^[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$/i;
  var USERNAME_RE = /^[a-z0-9_]{3,24}$/;
  var VISIBILITY_THROTTLE_MS = 15000;

  var state = {
    status: "loading", // "loading" | "authenticated" | "guest" | "unavailable"
    user: null,
    unavailableReason: "",
    initialized: false,
    listeners: [],
    refreshPromise: null,
    logoutPromise: null,
    lastCheckedAt: 0,
    eventsBound: false
  };

  var modalSession = {
    ref: null,
    tabs: null,
    activeTab: "login",
    seq: 0,
    controller: null,
    isSubmitting: false,
    pendingResolvers: [],
    forms: null
  };

  function cloneUser(user) {
    if (!user || typeof user !== "object") {
      return null;
    }
    return {
      id: user.id,
      email: user.email,
      username: user.username,
      displayName: user.displayName,
      bio: user.bio,
      createdAt: user.createdAt,
      updatedAt: user.updatedAt
    };
  }

  function hasControlChars(text) {
    for (var i = 0; i < text.length; i += 1) {
      var code = text.charCodeAt(i);
      if (code < 32 || code === 127) {
        return true;
      }
    }
    return false;
  }

  function validateEmailField(raw) {
    if (typeof raw !== "string") {
      return { ok: false, message: "Please enter your email address." };
    }
    var trimmed = raw.trim();
    if (!trimmed || trimmed.length > 254 || hasControlChars(trimmed) || !EMAIL_RE.test(trimmed)) {
      return { ok: false, message: "Please enter a valid email address (max 254 characters)." };
    }
    return { ok: true, value: trimmed.toLowerCase() };
  }

  function validateUsernameField(raw) {
    if (typeof raw !== "string") {
      return { ok: false, message: "Please choose a username." };
    }
    var trimmed = raw.trim().toLowerCase();
    if (!USERNAME_RE.test(trimmed)) {
      return {
        ok: false,
        message: "Username must be 3 to 24 characters using only letters, numbers, and underscores."
      };
    }
    return { ok: true, value: trimmed };
  }

  function validateDisplayNameField(raw) {
    if (typeof raw !== "string") {
      return { ok: false, message: "Please enter a display name." };
    }
    var normalized = raw.trim().replace(/\s+/g, " ");
    if (!normalized || normalized.length > 50 || hasControlChars(normalized)) {
      return { ok: false, message: "Display name must be 1 to 50 characters without control characters." };
    }
    return { ok: true, value: normalized };
  }

  function validatePasswordField(raw, isRegistration) {
    if (typeof raw !== "string" || !raw) {
      return { ok: false, message: "Please enter a password." };
    }
    if (raw.length > 128) {
      return { ok: false, message: "Password must be 128 characters or fewer." };
    }
    if (isRegistration) {
      if (raw.length < 8) {
        return { ok: false, message: "Password must be at least 8 characters long." };
      }
      if (!raw.trim()) {
        return { ok: false, message: "Password cannot contain only whitespace." };
      }
    }
    return { ok: true, value: raw };
  }

  function formatAuthError(err, fallback) {
    if (!err) {
      return { message: fallback || "Authentication request failed.", warning: false, field: null };
    }
    if (err.code === "AUTH_NOT_CONFIGURED" || err.status === 503) {
      return {
        message:
          err.message ||
          "Authentication is currently unavailable because server sessions are not configured.",
        warning: true,
        field: null
      };
    }
    if (err.code === "RATE_LIMITED" || err.status === 429) {
      var retryNote =
        typeof err.retryAfter === "number" && err.retryAfter > 0
          ? " Please wait " + err.retryAfter + "s before trying again."
          : "";
      return {
        message: (err.message || "Too many authentication attempts.") + retryNote,
        warning: true,
        field: null
      };
    }
    if (err.code === "EMAIL_TAKEN") {
      return { message: err.message || "An account with this email already exists.", warning: false, field: "email" };
    }
    if (err.code === "USERNAME_TAKEN") {
      return { message: err.message || "This username is already taken.", warning: false, field: "username" };
    }
    if (err.code === "CSRF_INVALID" || err.status === 403) {
      return {
        message: "Security token expired or could not be verified. Please try submitting again.",
        warning: true,
        field: null
      };
    }
    return {
      message: err.message || fallback || "Unable to complete authentication.",
      warning: false,
      field: null
    };
  }

  function snapshot() {
    return {
      status: state.status,
      user: cloneUser(state.user),
      isAuthenticated: isAuthenticated(),
      unavailableReason: state.unavailableReason
    };
  }

  function notifyListeners() {
    var current = snapshot();
    var copy = state.listeners.slice();
    for (var i = 0; i < copy.length; i += 1) {
      try {
        copy[i](current);
      } catch (err) {
        // Keep other listeners insulated from callback errors.
      }
    }
  }

  function buildProfileHref(username) {
    if (typeof username !== "string") {
      return "";
    }
    var trimmed = username.trim().toLowerCase();
    if (!USERNAME_RE.test(trimmed)) {
      return "";
    }
    return "profile.html?username=" + encodeURIComponent(trimmed);
  }

  function makeButton(className, text, attrs) {
    var btn = document.createElement("button");
    btn.type = "button";
    btn.className = className;
    btn.textContent = text;
    if (attrs) {
      var keys = Object.keys(attrs);
      for (var i = 0; i < keys.length; i += 1) {
        btn.setAttribute(keys[i], attrs[keys[i]]);
      }
    }
    return btn;
  }

  function renderAuthSlots() {
    var slots = document.querySelectorAll("[data-auth-slot]");
    for (var i = 0; i < slots.length; i += 1) {
      var slot = slots[i];
      var isDrawer = slot.getAttribute("data-auth-slot") === "drawer";
      var btnSizeClass = isDrawer ? "" : " btn--sm";
      slot.textContent = "";

      if (state.status === "loading") {
        var loadingBadge = document.createElement("span");
        loadingBadge.className = "guest-library";
        loadingBadge.textContent = "Checking account...";
        slot.appendChild(loadingBadge);
        continue;
      }

      if (state.status === "authenticated" && state.user) {
        var authWrap = document.createElement("div");
        authWrap.className = "auth-controls";

        var profileHref = buildProfileHref(state.user.username);
        var displayLabel = state.user.displayName || state.user.username || "Member";
        var normalizedHandle =
          typeof state.user.username === "string" && state.user.username.trim()
            ? state.user.username.trim().toLowerCase()
            : "user";

        var chip = document.createElement(profileHref ? "a" : "div");
        chip.className = profileHref ? "account-chip account-chip--link" : "account-chip";
        if (profileHref) {
          chip.href = profileHref;
          chip.setAttribute(
            "aria-label",
            "View profile for " + displayLabel + " (@" + normalizedHandle + ")"
          );
        }

        var avatar = document.createElement("span");
        avatar.className = "account-chip__avatar";
        avatar.setAttribute("aria-hidden", "true");
        var initialSource = state.user.displayName || state.user.username || "A";
        avatar.textContent = initialSource.charAt(0).toUpperCase();

        var textWrap = document.createElement("span");
        textWrap.className = "account-chip__text";

        var nameEl = document.createElement("span");
        nameEl.className = "account-chip__name";
        nameEl.textContent = displayLabel;

        var handleEl = document.createElement("span");
        handleEl.className = "account-chip__handle";
        handleEl.textContent = "@" + normalizedHandle;

        textWrap.appendChild(nameEl);
        textWrap.appendChild(handleEl);
        chip.appendChild(avatar);
        chip.appendChild(textWrap);

        var logoutBtn = makeButton("btn btn--ghost" + btnSizeClass, "Sign Out", {
          "data-auth-logout": "true"
        });
        if (state.logoutPromise) {
          logoutBtn.disabled = true;
          logoutBtn.textContent = "Signing out...";
        }

        authWrap.appendChild(chip);
        authWrap.appendChild(logoutBtn);
        slot.appendChild(authWrap);
        continue;
      }

      if (state.status === "unavailable") {
        var unavailWrap = document.createElement("div");
        unavailWrap.className = "auth-controls";

        var statusPill = document.createElement("span");
        statusPill.className = "auth-status-pill";
        statusPill.title = state.unavailableReason || "Could not verify your session.";
        statusPill.textContent = "Auth unavailable";

        var retryBtn = makeButton("btn btn--ghost" + btnSizeClass, "Retry", {
          "data-auth-retry": "true",
          title: state.unavailableReason || "Retry checking authentication status"
        });

        var fallbackSignIn = makeButton("btn btn--secondary" + btnSizeClass, "Sign In", {
          "data-auth-open": "login"
        });

        unavailWrap.appendChild(statusPill);
        unavailWrap.appendChild(retryBtn);
        unavailWrap.appendChild(fallbackSignIn);
        slot.appendChild(unavailWrap);
        continue;
      }

      // Guest state
      var guestWrap = document.createElement("div");
      guestWrap.className = "auth-controls";
      guestWrap.appendChild(
        makeButton("btn btn--ghost" + btnSizeClass, "Sign In", {
          "data-auth-open": "login"
        })
      );
      guestWrap.appendChild(
        makeButton("btn btn--secondary" + btnSizeClass, "Create Account", {
          "data-auth-open": "register"
        })
      );
      slot.appendChild(guestWrap);
    }
  }

  function applySessionState(nextStatus, nextUser, nextReason) {
    var prevKey = state.status + "|" + (state.user ? state.user.id : "") + "|" + state.unavailableReason;
    state.status = nextStatus;
    state.user = cloneUser(nextUser);
    state.unavailableReason = nextReason || "";
    var nextKey = state.status + "|" + (state.user ? state.user.id : "") + "|" + state.unavailableReason;

    renderAuthSlots();
    if (prevKey !== nextKey) {
      notifyListeners();
    }
  }

  function resolvePendingAuth(user) {
    var waiters = modalSession.pendingResolvers.splice(0, modalSession.pendingResolvers.length);
    for (var i = 0; i < waiters.length; i += 1) {
      waiters[i](user ? cloneUser(user) : null);
    }
  }

  function abortActiveModalRequest() {
    modalSession.seq += 1;
    if (modalSession.controller) {
      modalSession.controller.abort();
      modalSession.controller = null;
    }
    modalSession.isSubmitting = false;
  }

  function createPasswordToggle(inputEl) {
    var toggleBtn = document.createElement("button");
    toggleBtn.type = "button";
    toggleBtn.className = "password-toggle";
    toggleBtn.textContent = "Show";
    toggleBtn.setAttribute("aria-pressed", "false");
    toggleBtn.setAttribute("aria-label", "Show password");

    toggleBtn.addEventListener("click", function () {
      var show = inputEl.type === "password";
      inputEl.type = show ? "text" : "password";
      toggleBtn.textContent = show ? "Hide" : "Show";
      toggleBtn.setAttribute("aria-pressed", show ? "true" : "false");
      toggleBtn.setAttribute("aria-label", show ? "Hide password" : "Show password");
      inputEl.focus();
    });

    return toggleBtn;
  }

  function createField(options) {
    var wrapper = document.createElement("div");
    wrapper.className = "form-field";

    var label = document.createElement("label");
    label.className = "form-label";
    label.setAttribute("for", options.id);
    label.textContent = options.label;
    wrapper.appendChild(label);

    var inputWrap = document.createElement("div");
    inputWrap.className = "form-input-wrap";

    var input = document.createElement("input");
    input.id = options.id;
    input.name = options.name;
    input.type = options.type || "text";
    input.className = "form-input" + (options.type === "password" ? " form-input--password" : "");
    input.required = Boolean(options.required);
    if (options.placeholder) {
      input.placeholder = options.placeholder;
    }
    if (options.autocomplete) {
      input.setAttribute("autocomplete", options.autocomplete);
    }
    if (typeof options.maxLength === "number") {
      input.maxLength = options.maxLength;
    }

    inputWrap.appendChild(input);

    var toggleBtn = null;
    if (options.type === "password") {
      toggleBtn = createPasswordToggle(input);
      inputWrap.appendChild(toggleBtn);
    }

    wrapper.appendChild(inputWrap);

    var describedBy = [];
    var hintEl = null;
    if (options.hint) {
      hintEl = document.createElement("p");
      hintEl.id = options.id + "-hint";
      hintEl.className = "form-hint";
      hintEl.textContent = options.hint;
      describedBy.push(hintEl.id);
      wrapper.appendChild(hintEl);
    }

    var errorEl = document.createElement("p");
    errorEl.id = options.id + "-error";
    errorEl.className = "form-error";
    errorEl.hidden = true;
    errorEl.setAttribute("role", "alert");
    describedBy.push(errorEl.id);
    wrapper.appendChild(errorEl);

    input.setAttribute("aria-describedby", describedBy.join(" "));

    function setError(message) {
      if (message) {
        input.setAttribute("aria-invalid", "true");
        errorEl.textContent = message;
        errorEl.hidden = false;
      } else {
        input.removeAttribute("aria-invalid");
        errorEl.textContent = "";
        errorEl.hidden = true;
      }
    }

    input.addEventListener("input", function () {
      if (input.getAttribute("aria-invalid") === "true") {
        setError("");
      }
    });

    return {
      element: wrapper,
      input: input,
      toggleBtn: toggleBtn,
      setError: setError
    };
  }

  function createAlertBanner() {
    var box = document.createElement("div");
    box.className = "auth-alert";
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

  function setFormSubmitting(formState, submitting, busyLabel, idleLabel) {
    modalSession.isSubmitting = submitting;
    formState.submitBtn.disabled = submitting;
    formState.submitBtn.textContent = submitting ? busyLabel : idleLabel;

    var fieldKeys = Object.keys(formState.fields);
    for (var i = 0; i < fieldKeys.length; i += 1) {
      var field = formState.fields[fieldKeys[i]];
      field.input.disabled = submitting;
      if (field.toggleBtn) {
        field.toggleBtn.disabled = submitting;
      }
    }
  }

  function buildLoginPanel() {
    var form = document.createElement("form");
    form.className = "auth-form";
    form.noValidate = true;

    var alertBox = createAlertBanner();
    form.appendChild(alertBox.element);

    var fields = {
      email: createField({
        id: "auth-login-email",
        name: "email",
        type: "email",
        label: "Email address",
        placeholder: "you@example.com",
        autocomplete: "email",
        maxLength: 254,
        required: true
      }),
      password: createField({
        id: "auth-login-password",
        name: "password",
        type: "password",
        label: "Password",
        placeholder: "Enter your password",
        autocomplete: "current-password",
        maxLength: 128,
        required: true
      })
    };

    form.appendChild(fields.email.element);
    form.appendChild(fields.password.element);

    var actions = document.createElement("div");
    actions.className = "auth-form__actions";
    var submitBtn = document.createElement("button");
    submitBtn.type = "submit";
    submitBtn.className = "btn btn--primary auth-form__submit";
    submitBtn.textContent = "Sign In";
    actions.appendChild(submitBtn);
    form.appendChild(actions);

    var formState = {
      form: form,
      alertBox: alertBox,
      fields: fields,
      submitBtn: submitBtn,
      idleLabel: "Sign In",
      resetFeedback: function () {
        alertBox.clear();
        fields.email.setError("");
        fields.password.setError("");
      }
    };

    if (state.status === "unavailable" && state.unavailableReason) {
      alertBox.show(state.unavailableReason, true);
    }

    form.addEventListener("submit", function (event) {
      event.preventDefault();
      if (modalSession.isSubmitting) {
        return;
      }

      formState.resetFeedback();

      var emailCheck = validateEmailField(fields.email.input.value);
      var passCheck = validatePasswordField(fields.password.input.value, false);
      if (!emailCheck.ok) {
        fields.email.setError(emailCheck.message);
      }
      if (!passCheck.ok) {
        fields.password.setError(passCheck.message);
      }
      if (!emailCheck.ok || !passCheck.ok) {
        var firstInvalid = !emailCheck.ok ? fields.email.input : fields.password.input;
        firstInvalid.focus();
        return;
      }

      if (!api) {
        alertBox.show("Authentication client failed to load.", false);
        return;
      }

      abortActiveModalRequest();
      var seq = modalSession.seq;
      var controller = typeof AbortController === "function" ? new AbortController() : null;
      modalSession.controller = controller;
      setFormSubmitting(formState, true, "Signing in...", "Sign In");

      api
        .login(
          {
            email: emailCheck.value,
            password: passCheck.value
          },
          { signal: controller ? controller.signal : null }
        )
        .then(function (res) {
          if (seq !== modalSession.seq || !modalSession.ref) {
            return;
          }
          modalSession.controller = null;
          setFormSubmitting(formState, false, "Signing in...", "Sign In");

          var user = res && res.data ? res.data.user : null;
          state.lastCheckedAt = Date.now();
          applySessionState("authenticated", user, "");
          if (ui && ui.toast) {
            ui.toast.success(
              "Signed in as " + ((user && (user.displayName || user.username)) || "member") + ".",
              "Welcome back"
            );
          }
          var closeTarget = modalSession.ref;
          resolvePendingAuth(user);
          modalSession.ref = null;
          modalSession.tabs = null;
          modalSession.forms = null;
          closeTarget.close();
        })
        .catch(function (err) {
          if (seq !== modalSession.seq || !modalSession.ref) {
            return;
          }
          modalSession.controller = null;
          setFormSubmitting(formState, false, "Signing in...", "Sign In");

          if (err && err.isAborted) {
            return;
          }
          if (err && (err.status === 503 || err.code === "AUTH_NOT_CONFIGURED")) {
            applySessionState("unavailable", null, err.message);
          }
          var info = formatAuthError(err, "Sign in failed. Please check your credentials.");
          alertBox.show(info.message, info.warning);
        });
    });

    return formState;
  }

  function buildRegisterPanel() {
    var form = document.createElement("form");
    form.className = "auth-form";
    form.noValidate = true;

    var alertBox = createAlertBanner();
    form.appendChild(alertBox.element);

    var fields = {
      displayName: createField({
        id: "auth-reg-display-name",
        name: "displayName",
        type: "text",
        label: "Display name",
        placeholder: "How others see you",
        autocomplete: "name",
        maxLength: 50,
        hint: "1 to 50 characters.",
        required: true
      }),
      username: createField({
        id: "auth-reg-username",
        name: "username",
        type: "text",
        label: "Username",
        placeholder: "anime_explorer",
        autocomplete: "username",
        maxLength: 24,
        hint: "3–24 letters, numbers, or underscores (saved lowercase).",
        required: true
      }),
      email: createField({
        id: "auth-reg-email",
        name: "email",
        type: "email",
        label: "Email address",
        placeholder: "you@example.com",
        autocomplete: "email",
        maxLength: 254,
        required: true
      }),
      password: createField({
        id: "auth-reg-password",
        name: "password",
        type: "password",
        label: "Password",
        placeholder: "At least 8 characters",
        autocomplete: "new-password",
        maxLength: 128,
        hint: "8 to 128 characters.",
        required: true
      })
    };

    form.appendChild(fields.displayName.element);
    form.appendChild(fields.username.element);
    form.appendChild(fields.email.element);
    form.appendChild(fields.password.element);

    var actions = document.createElement("div");
    actions.className = "auth-form__actions";
    var submitBtn = document.createElement("button");
    submitBtn.type = "submit";
    submitBtn.className = "btn btn--primary auth-form__submit";
    submitBtn.textContent = "Create Account";
    actions.appendChild(submitBtn);
    form.appendChild(actions);

    var formState = {
      form: form,
      alertBox: alertBox,
      fields: fields,
      submitBtn: submitBtn,
      idleLabel: "Create Account",
      resetFeedback: function () {
        alertBox.clear();
        fields.displayName.setError("");
        fields.username.setError("");
        fields.email.setError("");
        fields.password.setError("");
      }
    };

    if (state.status === "unavailable" && state.unavailableReason) {
      alertBox.show(state.unavailableReason, true);
    }

    form.addEventListener("submit", function (event) {
      event.preventDefault();
      if (modalSession.isSubmitting) {
        return;
      }

      formState.resetFeedback();

      var displayCheck = validateDisplayNameField(fields.displayName.input.value);
      var usernameCheck = validateUsernameField(fields.username.input.value);
      var emailCheck = validateEmailField(fields.email.input.value);
      var passCheck = validatePasswordField(fields.password.input.value, true);

      if (!displayCheck.ok) {
        fields.displayName.setError(displayCheck.message);
      }
      if (!usernameCheck.ok) {
        fields.username.setError(usernameCheck.message);
      }
      if (!emailCheck.ok) {
        fields.email.setError(emailCheck.message);
      }
      if (!passCheck.ok) {
        fields.password.setError(passCheck.message);
      }

      if (!displayCheck.ok || !usernameCheck.ok || !emailCheck.ok || !passCheck.ok) {
        var invalidInput = !displayCheck.ok
          ? fields.displayName.input
          : !usernameCheck.ok
            ? fields.username.input
            : !emailCheck.ok
              ? fields.email.input
              : fields.password.input;
        invalidInput.focus();
        return;
      }

      if (!api) {
        alertBox.show("Authentication client failed to load.", false);
        return;
      }

      abortActiveModalRequest();
      var seq = modalSession.seq;
      var controller = typeof AbortController === "function" ? new AbortController() : null;
      modalSession.controller = controller;
      setFormSubmitting(formState, true, "Creating account...", "Create Account");

      api
        .register(
          {
            displayName: displayCheck.value,
            username: usernameCheck.value,
            email: emailCheck.value,
            password: passCheck.value
          },
          { signal: controller ? controller.signal : null }
        )
        .then(function (res) {
          if (seq !== modalSession.seq || !modalSession.ref) {
            return;
          }
          modalSession.controller = null;
          setFormSubmitting(formState, false, "Creating account...", "Create Account");

          var user = res && res.data ? res.data.user : null;
          state.lastCheckedAt = Date.now();
          applySessionState("authenticated", user, "");
          if (ui && ui.toast) {
            ui.toast.success(
              "Account created for @" + ((user && user.username) || usernameCheck.value) + ".",
              "Welcome to ANIMATRIX"
            );
          }
          var closeTarget = modalSession.ref;
          resolvePendingAuth(user);
          modalSession.ref = null;
          modalSession.tabs = null;
          modalSession.forms = null;
          closeTarget.close();
        })
        .catch(function (err) {
          if (seq !== modalSession.seq || !modalSession.ref) {
            return;
          }
          modalSession.controller = null;
          setFormSubmitting(formState, false, "Creating account...", "Create Account");

          if (err && err.isAborted) {
            return;
          }
          if (err && (err.status === 503 || err.code === "AUTH_NOT_CONFIGURED")) {
            applySessionState("unavailable", null, err.message);
          }
          var info = formatAuthError(err, "Registration failed. Please check your details.");
          if (info.field && fields[info.field]) {
            fields[info.field].setError(info.message);
            fields[info.field].input.focus();
          }
          alertBox.show(info.message, info.warning);
        });
    });

    return formState;
  }

  function updateModalHeading(tabKey) {
    if (!modalSession.ref || !modalSession.ref.dialog) {
      return;
    }
    var titleEl = modalSession.ref.dialog.querySelector(".modal__title");
    if (titleEl) {
      titleEl.textContent = tabKey === "register" ? "Create Account" : "Sign In to ANIMATRIX";
    }
  }

  function openAuthModal(tab) {
    var targetTab = tab === "register" ? "register" : "login";
    if (!ui || !ui.modal || typeof ui.createTabs !== "function") {
      return Promise.resolve(null);
    }

    if (isAuthenticated()) {
      return Promise.resolve(cloneUser(state.user));
    }

    if (modalSession.ref && ui.modal.isOpen()) {
      if (modalSession.tabs) {
        modalSession.tabs.activate(targetTab);
      }
      return Promise.resolve(cloneUser(state.user));
    }

    var container = document.createElement("div");
    container.className = "auth-modal";

    var intro = document.createElement("p");
    intro.className = "auth-modal__intro";
    intro.textContent =
      "Sign in or create an ANIMATRIX account to join discussions, write reviews, and manage your session.";
    container.appendChild(intro);

    var loginFormState = buildLoginPanel();
    var registerFormState = buildRegisterPanel();
    var formsByTab = {
      login: loginFormState,
      register: registerFormState
    };
    modalSession.forms = formsByTab;
    modalSession.activeTab = targetTab;

    var tabsInitialized = false;
    var tabsCtrl = ui.createTabs({
      label: "Authentication mode",
      activeId: targetTab,
      tabs: [
        { id: "login", label: "Sign In", content: loginFormState.form },
        { id: "register", label: "Create Account", content: registerFormState.form }
      ],
      onChange: function (tabKey) {
        if (!tabsInitialized) {
          modalSession.activeTab = tabKey;
          return;
        }
        if (modalSession.activeTab === tabKey) {
          return;
        }
        // Cancel any active submit from the previous tab so it cannot affect the newly visible form.
        abortActiveModalRequest();
        setFormSubmitting(loginFormState, false, "Signing in...", "Sign In");
        setFormSubmitting(registerFormState, false, "Creating account...", "Create Account");
        loginFormState.resetFeedback();
        registerFormState.resetFeedback();
        modalSession.activeTab = tabKey;
        updateModalHeading(tabKey);

        var targetForm = formsByTab[tabKey];
        if (targetForm) {
          var firstInput = tabKey === "register" ? targetForm.fields.displayName.input : targetForm.fields.email.input;
          firstInput.focus();
        }
      }
    });
    tabsInitialized = true;
    modalSession.tabs = tabsCtrl;
    container.appendChild(tabsCtrl.element);

    var modalRef = ui.modal.open({
      title: targetTab === "register" ? "Create Account" : "Sign In to ANIMATRIX",
      content: container,
      size: "sm",
      onOpen: function () {
        var firstInput =
          targetTab === "register"
            ? registerFormState.fields.displayName.input
            : loginFormState.fields.email.input;
        firstInput.focus();
      },
      onClose: function () {
        abortActiveModalRequest();
        modalSession.ref = null;
        modalSession.tabs = null;
        modalSession.forms = null;
        resolvePendingAuth(state.user);
      }
    });

    modalSession.ref = modalRef;
    return Promise.resolve(cloneUser(state.user));
  }

  function refreshSession(options) {
    var opts = options || {};
    if (!api || typeof api.getCurrentUser !== "function") {
      applySessionState("unavailable", null, "API client unavailable.");
      return Promise.resolve(null);
    }

    if (state.refreshPromise && !opts.force) {
      return state.refreshPromise;
    }

    if (state.status === "loading") {
      renderAuthSlots();
    }

    var pending = api
      .getCurrentUser()
      .then(function (res) {
        var user = res && res.data ? res.data.user : null;
        state.lastCheckedAt = Date.now();
        if (user) {
          applySessionState("authenticated", user, "");
        } else {
          applySessionState("guest", null, "");
        }
        return cloneUser(state.user);
      })
      .catch(function (err) {
        state.lastCheckedAt = Date.now();
        if (err && err.status === 401) {
          applySessionState("guest", null, "");
          return null;
        }
        var reason =
          err && err.message
            ? err.message
            : "Could not verify authentication status with the server.";
        applySessionState("unavailable", null, reason);
        if (opts.notifyOnUnavailable && ui && ui.toast) {
          ui.toast.warning(reason, "Authentication Unavailable");
        }
        return null;
      })
      .finally(function () {
        if (state.refreshPromise === pending) {
          state.refreshPromise = null;
        }
      });

    state.refreshPromise = pending;
    return pending;
  }

  function logout() {
    if (!api || typeof api.logout !== "function") {
      return Promise.resolve(false);
    }
    if (state.logoutPromise) {
      return state.logoutPromise;
    }

    var pending = api
      .logout()
      .then(function () {
        state.lastCheckedAt = Date.now();
        applySessionState("guest", null, "");
        if (ui && ui.toast) {
          ui.toast.info("You have been signed out.", "Signed Out");
        }
        return true;
      })
      .catch(function (err) {
        if (err && err.status === 401) {
          applySessionState("guest", null, "");
          return true;
        }
        if (ui && ui.toast) {
          ui.toast.error(
            (err && err.message) || "Could not sign out right now. Please try again.",
            "Sign Out Failed"
          );
        }
        refreshSession({ force: true });
        return false;
      })
      .finally(function () {
        if (state.logoutPromise === pending) {
          state.logoutPromise = null;
        }
        renderAuthSlots();
      });

    state.logoutPromise = pending;
    renderAuthSlots();
    return pending;
  }

  function getUser() {
    return cloneUser(state.user);
  }

  function isAuthenticated() {
    return Boolean(state.status === "authenticated" && state.user && state.user.id);
  }

  function requireAuth(options) {
    var opts = options || {};
    var checkPromise =
      state.status === "loading" || opts.recheck ? refreshSession() : Promise.resolve(getUser());

    return checkPromise.then(function (user) {
      if (user && isAuthenticated()) {
        return user;
      }
      if (state.status === "unavailable") {
        if (ui && ui.toast) {
          ui.toast.warning(
            state.unavailableReason || "Authentication is currently unavailable.",
            "Authentication Unavailable"
          );
        }
        return null;
      }
      return new Promise(function (resolve) {
        modalSession.pendingResolvers.push(resolve);
        openAuthModal(opts.tab === "register" ? "register" : "login");
      });
    });
  }

  function onChange(listener) {
    if (typeof listener !== "function") {
      return function () {};
    }
    state.listeners.push(listener);
    return function unsubscribe() {
      var idx = state.listeners.indexOf(listener);
      if (idx !== -1) {
        state.listeners.splice(idx, 1);
      }
    };
  }

  function bindGlobalEvents() {
    if (state.eventsBound) {
      return;
    }
    state.eventsBound = true;

    document.addEventListener("click", function (event) {
      var openTrigger = event.target.closest("[data-auth-open]");
      if (openTrigger) {
        event.preventDefault();
        openAuthModal(openTrigger.getAttribute("data-auth-open") || "login");
        return;
      }

      var logoutTrigger = event.target.closest("[data-auth-logout]");
      if (logoutTrigger) {
        event.preventDefault();
        logout();
        return;
      }

      var retryTrigger = event.target.closest("[data-auth-retry]");
      if (retryTrigger) {
        event.preventDefault();
        refreshSession({ force: true, notifyOnUnavailable: true });
      }
    });

    document.addEventListener("visibilitychange", function () {
      if (document.hidden || state.refreshPromise || modalSession.isSubmitting) {
        return;
      }
      var elapsed = Date.now() - state.lastCheckedAt;
      if (elapsed >= VISIBILITY_THROTTLE_MS) {
        refreshSession();
      }
    });
  }

  function init() {
    if (state.initialized) {
      return state.refreshPromise || Promise.resolve(getUser());
    }
    state.initialized = true;
    bindGlobalEvents();
    renderAuthSlots();
    return refreshSession();
  }

  global.AnimatrixAuth = {
    init: init,
    getUser: getUser,
    isAuthenticated: isAuthenticated,
    refreshSession: refreshSession,
    openAuthModal: openAuthModal,
    logout: logout,
    requireAuth: requireAuth,
    onChange: onChange
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init, { once: true });
  } else {
    init();
  }
})(window);
