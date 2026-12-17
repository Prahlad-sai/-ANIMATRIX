/*
  ANIMATRIX — backend API client
  Phase 2, step 5. Fetch API wrapper for the local Flask /api/anime/* endpoints.
  Exposes window.AnimatrixAPI. Zero external dependencies or API keys.
*/
(function (global) {
  "use strict";

  var API_BASE = "/api/anime";
  var AUTH_BASE = "/api/auth";
  var COMMUNITY_BASE = "/api/community";
  var PROFILES_BASE = "/api/profiles";
  var LIBRARY_BASE = "/api/library";
  var RECOMMENDATIONS_URL = "/api/recommendations";
  var CHARACTERS_BASE = "/api/characters";
  var IDENTIFY_URL = "/api/identify/frame";
  var ANIMAI_STATUS_URL = "/api/animai/status";
  var ANIMAI_CHAT_URL = "/api/animai/chat";
  var DEFAULT_TIMEOUT_MS = 12000;
  var IDENTIFY_TIMEOUT_MS = 25000;
  var ANIMAI_CHAT_TIMEOUT_MS = 95000;

  var csrfToken = null;
  var csrfRequestPromise = null;
  var csrfEpoch = 0;

  function ApiError(message, options) {
    var opts = options || {};
    this.name = "ApiError";
    this.message = message || "Unable to complete request.";
    this.code = opts.code || "API_ERROR";
    this.status = typeof opts.status === "number" ? opts.status : 0;
    this.retryAfter = opts.retryAfter || null;
    this.isAborted = Boolean(opts.isAborted);
  }
  ApiError.prototype = Object.create(Error.prototype);
  ApiError.prototype.constructor = ApiError;

  function buildQueryUrl(baseUrl, params) {
    if (!params) {
      return baseUrl;
    }
    var pairs = [];
    var keys = Object.keys(params);
    for (var i = 0; i < keys.length; i += 1) {
      var key = keys[i];
      var val = params[key];
      if (val !== undefined && val !== null && String(val).trim() !== "") {
        pairs.push(encodeURIComponent(key) + "=" + encodeURIComponent(String(val)));
      }
    }
    return pairs.length ? baseUrl + "?" + pairs.join("&") : baseUrl;
  }

  function buildUrl(path, params) {
    return buildQueryUrl(API_BASE + path, params);
  }

  function friendlyErrorMessage(status, payload) {
    if (payload && payload.error && payload.error.message) {
      return payload.error.message;
    }
    if (status === 400) {
      return "Invalid request parameters. Please check your input and try again.";
    }
    if (status === 401) {
      return "Authentication is required to perform this action.";
    }
    if (status === 403) {
      return "You do not have permission or a valid security token for this request.";
    }
    if (status === 404) {
      return "The requested resource could not be found.";
    }
    if (status === 429) {
      return "Rate limit reached. Please wait a moment and try again.";
    }
    if (status >= 500) {
      return "The anime service is temporarily unavailable. Please try again shortly.";
    }
    return "Unexpected response from the ANIMATRIX server.";
  }

  function requestUrl(url, options) {
    var opts = options || {};
    var timeoutMs = typeof opts.timeout === "number" && opts.timeout > 0 ? opts.timeout : DEFAULT_TIMEOUT_MS;
    var externalSignal = opts.signal || null;

    if (externalSignal && externalSignal.aborted) {
      return Promise.reject(
        new ApiError("Request was cancelled.", {
          code: "ABORTED",
          isAborted: true
        })
      );
    }

    var controller = typeof AbortController === "function" ? new AbortController() : null;
    var timedOut = false;
    var timeoutId = null;
    var abortHandler = null;

    if (controller) {
      timeoutId = setTimeout(function () {
        timedOut = true;
        controller.abort();
      }, timeoutMs);

      if (externalSignal) {
        abortHandler = function () {
          controller.abort();
        };
        externalSignal.addEventListener("abort", abortHandler, { once: true });
      }
    }

    var fetchOptions = {
      method: opts.method || "GET",
      credentials: "same-origin",
      headers: opts.headers || {
        Accept: "application/json"
      }
    };
    if (opts.body !== undefined) {
      fetchOptions.body = opts.body;
    }
    if (controller) {
      fetchOptions.signal = controller.signal;
    }

    return fetch(url, fetchOptions)
      .then(function (response) {
        return response.text().then(function (rawText) {
          var payload = null;
          if (rawText) {
            try {
              payload = JSON.parse(rawText);
            } catch (parseErr) {
              throw new ApiError(
                "Received an invalid response from the backend server. Ensure Flask is running.",
                {
                  code: "INVALID_JSON",
                  status: response.status
                }
              );
            }
          }

          if (!response.ok || !payload || payload.ok !== true) {
            var errObj = payload && payload.error ? payload.error : {};
            throw new ApiError(friendlyErrorMessage(response.status, payload), {
              code: errObj.code || "HTTP_ERROR",
              status: response.status,
              retryAfter: errObj.retryAfter || null
            });
          }

          return payload;
        });
      })
      .catch(function (err) {
        if (err instanceof ApiError) {
          throw err;
        }
        if (err && err.name === "AbortError") {
          if (timedOut) {
            throw new ApiError("Request timed out while waiting for anime data. Please try again.", {
              code: "TIMEOUT"
            });
          }
          throw new ApiError("Request was cancelled.", {
            code: "ABORTED",
            isAborted: true
          });
        }
        throw new ApiError(
          "Could not connect to the ANIMATRIX backend. Make sure the Flask server is running.",
          {
            code: "NETWORK_ERROR"
          }
        );
      })
      .finally(function () {
        if (timeoutId !== null) {
          clearTimeout(timeoutId);
        }
        if (externalSignal && abortHandler) {
          externalSignal.removeEventListener("abort", abortHandler);
        }
      });
  }

  function request(path, options) {
    var opts = options || {};
    return requestUrl(buildUrl(path, opts.params), {
      method: "GET",
      signal: opts.signal,
      timeout: opts.timeout
    });
  }

  function getTrending(options) {
    var opts = options || {};
    return request("/trending", {
      params: {
        page: opts.page || 1,
        perPage: opts.perPage || 6
      },
      signal: opts.signal,
      timeout: opts.timeout
    });
  }

  function getPopular(options) {
    var opts = options || {};
    return request("/popular", {
      params: {
        page: opts.page || 1,
        perPage: opts.perPage || 6
      },
      signal: opts.signal,
      timeout: opts.timeout
    });
  }

  function searchAnime(options) {
    var opts = options || {};
    var genre = opts.genre && String(opts.genre).toLowerCase() !== "all" ? opts.genre : "";
    return request("/search", {
      params: {
        q: opts.q || "",
        genre: genre,
        sort: opts.sort || "popular-desc",
        page: opts.page || 1,
        perPage: opts.perPage || 12
      },
      signal: opts.signal,
      timeout: opts.timeout
    });
  }

  function getSeasonal(options) {
    var opts = options || {};
    return request("/seasonal", {
      params: {
        season: opts.season || "",
        year: opts.year || "",
        sort: opts.sort || "popular-desc",
        page: opts.page || 1,
        perPage: opts.perPage || 8
      },
      signal: opts.signal,
      timeout: opts.timeout
    });
  }

  function getByGenre(genreName, options) {
    var opts = options || {};
    var encoded = encodeURIComponent(String(genreName || "").trim());
    return request("/genre/" + encoded, {
      params: {
        sort: opts.sort || "popular-desc",
        page: opts.page || 1,
        perPage: opts.perPage || 12
      },
      signal: opts.signal,
      timeout: opts.timeout
    });
  }

  function getAnimeById(animeId, options) {
    var opts = options || {};
    var idNum = Number(animeId);
    if (!Number.isInteger(idNum) || idNum < 1) {
      return Promise.reject(
        new ApiError("Invalid anime ID.", {
          code: "VALIDATION_ERROR",
          status: 400
        })
      );
    }
    return request("/" + idNum, {
      signal: opts.signal,
      timeout: opts.timeout
    });
  }

  function identifyFrame(file, options) {
    var opts = options || {};
    if (!file) {
      return Promise.reject(
        new ApiError("Please select an anime screenshot to identify.", {
          code: "MISSING_IMAGE",
          status: 400
        })
      );
    }

    var formData = new FormData();
    formData.append("image", file);
    formData.append("cutBorders", opts.cutBorders === false ? "0" : "1");

    return requestUrl(IDENTIFY_URL, {
      method: "POST",
      body: formData,
      headers: {
        Accept: "application/json"
      },
      signal: opts.signal,
      timeout: typeof opts.timeout === "number" ? opts.timeout : IDENTIFY_TIMEOUT_MS
    });
  }

  function getAnimaiStatus(options) {
    var opts = options || {};
    return requestUrl(ANIMAI_STATUS_URL, {
      method: "GET",
      signal: opts.signal,
      timeout: opts.timeout
    });
  }

  function sendAnimaiMessage(message, history, options) {
    var opts = options || {};
    var cleanMessage = typeof message === "string" ? message.trim() : "";
    if (!cleanMessage) {
      return Promise.reject(
        new ApiError("Please enter a message for ANIMAI.", {
          code: "VALIDATION_ERROR",
          status: 400
        })
      );
    }

    var body = {
      message: cleanMessage,
      history: Array.isArray(history) ? history : []
    };

    if (opts.contextAnimeId !== undefined && opts.contextAnimeId !== null) {
      var ctxId = Number(opts.contextAnimeId);
      if (Number.isInteger(ctxId) && ctxId > 0) {
        body.contextAnimeId = ctxId;
      }
    }

    return requestUrl(ANIMAI_CHAT_URL, {
      method: "POST",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json"
      },
      body: JSON.stringify(body),
      signal: opts.signal,
      timeout: typeof opts.timeout === "number" ? opts.timeout : ANIMAI_CHAT_TIMEOUT_MS
    });
  }

  function requirePositiveInt(value, fieldName, code) {
    var num = Number(value);
    if (typeof value === "boolean" || value === null || value === "" || !Number.isInteger(num) || num < 1) {
      return {
        ok: false,
        error: new ApiError("Invalid " + fieldName + ".", {
          code: code || "VALIDATION_ERROR",
          status: 400
        })
      };
    }
    return { ok: true, value: num };
  }

  function createAbortedError() {
    return new ApiError("Request was cancelled.", {
      code: "ABORTED",
      isAborted: true
    });
  }

  function withAbortSignal(promise, signal) {
    if (!signal) {
      return promise;
    }
    if (signal.aborted) {
      return Promise.reject(createAbortedError());
    }
    return new Promise(function (resolve, reject) {
      var settled = false;

      function cleanup() {
        signal.removeEventListener("abort", onAbort);
      }

      function onAbort() {
        if (settled) {
          return;
        }
        settled = true;
        cleanup();
        reject(createAbortedError());
      }

      signal.addEventListener("abort", onAbort, { once: true });

      promise.then(
        function (value) {
          if (settled) {
            return;
          }
          settled = true;
          cleanup();
          resolve(value);
        },
        function (err) {
          if (settled) {
            return;
          }
          settled = true;
          cleanup();
          reject(err);
        }
      );
    });
  }

  function setCsrfToken(token) {
    csrfEpoch += 1;
    csrfToken = typeof token === "string" && token.trim() ? token : null;
  }

  function clearCsrfToken() {
    csrfEpoch += 1;
    csrfToken = null;
    csrfRequestPromise = null;
  }

  function getCsrf(options) {
    var opts = options || {};
    if (opts.signal && opts.signal.aborted) {
      return Promise.reject(createAbortedError());
    }
    if (csrfRequestPromise && !opts.force) {
      return withAbortSignal(csrfRequestPromise, opts.signal);
    }

    var requestEpoch = ++csrfEpoch;
    var inFlight = null;
    inFlight = requestUrl(AUTH_BASE + "/csrf", {
      method: "GET",
      timeout: opts.timeout
    })
      .then(function (payload) {
        if (requestEpoch === csrfEpoch) {
          var token = payload && payload.data ? payload.data.csrfToken : null;
          setCsrfToken(token);
        }
        return payload;
      })
      .finally(function () {
        if (csrfRequestPromise === inFlight) {
          csrfRequestPromise = null;
        }
      });

    csrfRequestPromise = inFlight;
    return withAbortSignal(inFlight, opts.signal);
  }

  function ensureCsrfToken(options) {
    var opts = options || {};
    if (opts.signal && opts.signal.aborted) {
      return Promise.reject(createAbortedError());
    }
    if (csrfToken && !opts.forceRefresh) {
      return Promise.resolve(csrfToken);
    }
    return getCsrf({
      signal: opts.signal,
      timeout: opts.timeout,
      force: Boolean(opts.forceRefresh)
    }).then(function () {
      if (!csrfToken) {
        throw new ApiError("Could not obtain a valid CSRF token from the server.", {
          code: "CSRF_UNAVAILABLE",
          status: 500
        });
      }
      return csrfToken;
    });
  }

  function requestProtected(url, options) {
    var opts = options || {};
    return ensureCsrfToken({
      signal: opts.signal,
      timeout: opts.timeout
    }).then(function (token) {
      var headers = {
        Accept: "application/json",
        "X-CSRF-Token": token
      };
      var fetchBody;
      if (opts.json !== undefined) {
        headers["Content-Type"] = "application/json";
        fetchBody = JSON.stringify(opts.json);
      }

      return requestUrl(url, {
        method: opts.method || "POST",
        headers: headers,
        body: fetchBody,
        signal: opts.signal,
        timeout: opts.timeout
      }).catch(function (err) {
        if (err instanceof ApiError && err.code === "CSRF_INVALID") {
          clearCsrfToken();
        }
        throw err;
      });
    });
  }

  function register(payload, options) {
    var data = payload && typeof payload === "object" ? payload : {};
    return requestProtected(AUTH_BASE + "/register", {
      method: "POST",
      json: {
        email: data.email,
        password: data.password,
        username: data.username,
        displayName: data.displayName
      },
      signal: options && options.signal,
      timeout: options && options.timeout
    }).then(function (res) {
      setCsrfToken(res && res.data ? res.data.csrfToken : null);
      return res;
    });
  }

  function login(payload, options) {
    var data = payload && typeof payload === "object" ? payload : {};
    return requestProtected(AUTH_BASE + "/login", {
      method: "POST",
      json: {
        email: data.email,
        password: data.password
      },
      signal: options && options.signal,
      timeout: options && options.timeout
    }).then(function (res) {
      setCsrfToken(res && res.data ? res.data.csrfToken : null);
      return res;
    });
  }

  function logout(options) {
    return requestProtected(AUTH_BASE + "/logout", {
      method: "POST",
      signal: options && options.signal,
      timeout: options && options.timeout
    }).then(function (res) {
      clearCsrfToken();
      return res;
    });
  }

  function getCurrentUser(options) {
    var opts = options || {};
    return requestUrl(AUTH_BASE + "/me", {
      method: "GET",
      signal: opts.signal,
      timeout: opts.timeout
    })
      .then(function (res) {
        setCsrfToken(res && res.data ? res.data.csrfToken : null);
        return res;
      })
      .catch(function (err) {
        if (err instanceof ApiError && err.status === 401) {
          clearCsrfToken();
        }
        throw err;
      });
  }

  function listPosts(options) {
    var opts = options || {};
    var anilistParam = opts.anilistId !== undefined ? opts.anilistId : opts.animeId;
    var authorParam = opts.author !== undefined ? opts.author : opts.username;
    return requestUrl(
      buildQueryUrl(COMMUNITY_BASE + "/posts", {
        anilistId: anilistParam,
        category: opts.category,
        author: authorParam,
        sort: opts.sort || "newest",
        page: opts.page || 1,
        perPage: opts.perPage || 12
      }),
      {
        method: "GET",
        signal: opts.signal,
        timeout: opts.timeout
      }
    );
  }

  function getPost(postId, options) {
    var check = requirePositiveInt(postId, "post ID");
    if (!check.ok) {
      return Promise.reject(check.error);
    }
    var opts = options || {};
    return requestUrl(COMMUNITY_BASE + "/posts/" + check.value, {
      method: "GET",
      signal: opts.signal,
      timeout: opts.timeout
    });
  }

  function createPost(payload, options) {
    var data = payload && typeof payload === "object" ? payload : {};
    var body = {
      title: data.title,
      body: data.body
    };
    if (Object.prototype.hasOwnProperty.call(data, "category")) {
      body.category = data.category;
    }
    if (Object.prototype.hasOwnProperty.call(data, "anilistId") && data.anilistId !== null) {
      body.anilistId = data.anilistId;
    }
    if (Object.prototype.hasOwnProperty.call(data, "spoiler")) {
      body.spoiler = data.spoiler;
    }
    return requestProtected(COMMUNITY_BASE + "/posts", {
      method: "POST",
      json: body,
      signal: options && options.signal,
      timeout: options && options.timeout
    });
  }

  function updatePost(postId, updates, options) {
    var check = requirePositiveInt(postId, "post ID");
    if (!check.ok) {
      return Promise.reject(check.error);
    }
    var body = updates && typeof updates === "object" ? updates : {};
    return requestProtected(COMMUNITY_BASE + "/posts/" + check.value, {
      method: "PATCH",
      json: body,
      signal: options && options.signal,
      timeout: options && options.timeout
    });
  }

  function deletePost(postId, options) {
    var check = requirePositiveInt(postId, "post ID");
    if (!check.ok) {
      return Promise.reject(check.error);
    }
    return requestProtected(COMMUNITY_BASE + "/posts/" + check.value, {
      method: "DELETE",
      signal: options && options.signal,
      timeout: options && options.timeout
    });
  }

  function listReviews(options) {
    var opts = options || {};
    var anilistParam = opts.anilistId !== undefined ? opts.anilistId : opts.animeId;
    var authorParam = opts.author !== undefined ? opts.author : opts.username;
    return requestUrl(
      buildQueryUrl(COMMUNITY_BASE + "/reviews", {
        anilistId: anilistParam,
        author: authorParam,
        sort: opts.sort || "newest",
        page: opts.page || 1,
        perPage: opts.perPage || 12
      }),
      {
        method: "GET",
        signal: opts.signal,
        timeout: opts.timeout
      }
    );
  }

  function createReview(payload, options) {
    var data = payload && typeof payload === "object" ? payload : {};
    var body = {
      anilistId: data.anilistId,
      rating: data.rating,
      title: data.title,
      body: data.body
    };
    if (Object.prototype.hasOwnProperty.call(data, "spoiler")) {
      body.spoiler = data.spoiler;
    }
    return requestProtected(COMMUNITY_BASE + "/reviews", {
      method: "POST",
      json: body,
      signal: options && options.signal,
      timeout: options && options.timeout
    });
  }

  function updateReview(reviewId, updates, options) {
    var check = requirePositiveInt(reviewId, "review ID");
    if (!check.ok) {
      return Promise.reject(check.error);
    }
    var body = updates && typeof updates === "object" ? updates : {};
    return requestProtected(COMMUNITY_BASE + "/reviews/" + check.value, {
      method: "PATCH",
      json: body,
      signal: options && options.signal,
      timeout: options && options.timeout
    });
  }

  function deleteReview(reviewId, options) {
    var check = requirePositiveInt(reviewId, "review ID");
    if (!check.ok) {
      return Promise.reject(check.error);
    }
    return requestProtected(COMMUNITY_BASE + "/reviews/" + check.value, {
      method: "DELETE",
      signal: options && options.signal,
      timeout: options && options.timeout
    });
  }

  function listComments(targetType, targetId, options) {
    var cleanType = typeof targetType === "string" ? targetType.trim().toLowerCase() : "";
    if (cleanType !== "post" && cleanType !== "review") {
      return Promise.reject(
        new ApiError("Target type must be 'post' or 'review'.", {
          code: "VALIDATION_ERROR",
          status: 400
        })
      );
    }
    var check = requirePositiveInt(targetId, "target ID");
    if (!check.ok) {
      return Promise.reject(check.error);
    }
    var opts = options || {};
    return requestUrl(
      buildQueryUrl(
        COMMUNITY_BASE + "/" + encodeURIComponent(cleanType) + "/" + check.value + "/comments",
        {
          page: opts.page || 1,
          perPage: opts.perPage || 20
        }
      ),
      {
        method: "GET",
        signal: opts.signal,
        timeout: opts.timeout
      }
    );
  }

  function createComment(payload, options) {
    var data = payload && typeof payload === "object" ? payload : {};
    var body = {
      targetType: data.targetType,
      targetId: data.targetId,
      body: data.body
    };
    if (Object.prototype.hasOwnProperty.call(data, "parentId") && data.parentId !== null) {
      body.parentId = data.parentId;
    }
    return requestProtected(COMMUNITY_BASE + "/comments", {
      method: "POST",
      json: body,
      signal: options && options.signal,
      timeout: options && options.timeout
    });
  }

  function updateComment(commentId, updatesOrBody, options) {
    var check = requirePositiveInt(commentId, "comment ID");
    if (!check.ok) {
      return Promise.reject(check.error);
    }
    var bodyPayload =
      typeof updatesOrBody === "string"
        ? { body: updatesOrBody }
        : updatesOrBody && typeof updatesOrBody === "object"
          ? { body: updatesOrBody.body }
          : {};
    return requestProtected(COMMUNITY_BASE + "/comments/" + check.value, {
      method: "PATCH",
      json: bodyPayload,
      signal: options && options.signal,
      timeout: options && options.timeout
    });
  }

  function deleteComment(commentId, options) {
    var check = requirePositiveInt(commentId, "comment ID");
    if (!check.ok) {
      return Promise.reject(check.error);
    }
    return requestProtected(COMMUNITY_BASE + "/comments/" + check.value, {
      method: "DELETE",
      signal: options && options.signal,
      timeout: options && options.timeout
    });
  }

  function toggleReaction(payload, options) {
    var data = payload && typeof payload === "object" ? payload : {};
    return requestProtected(COMMUNITY_BASE + "/reactions/toggle", {
      method: "POST",
      json: {
        targetType: data.targetType,
        targetId: data.targetId,
        reactionType: data.reactionType
      },
      signal: options && options.signal,
      timeout: options && options.timeout
    });
  }

  function getProfileActivity(username, options) {
    var cleanUsername = typeof username === "string" ? username.trim() : "";
    if (!cleanUsername) {
      return Promise.reject(
        new ApiError("Username is required.", {
          code: "VALIDATION_ERROR",
          status: 400
        })
      );
    }
    var opts = options || {};
    return requestUrl(
      buildQueryUrl(
        PROFILES_BASE + "/" + encodeURIComponent(cleanUsername.toLowerCase()) + "/activity",
        {
          limit: opts.limit || 10
        }
      ),
      {
        method: "GET",
        signal: opts.signal,
        timeout: opts.timeout
      }
    );
  }

  function updateProfile(updates, options) {
    var body = updates && typeof updates === "object" && !Array.isArray(updates) ? updates : {};
    return requestProtected(PROFILES_BASE + "/me", {
      method: "PATCH",
      json: body,
      signal: options && options.signal,
      timeout: options && options.timeout
    });
  }

  var LIBRARY_WRITE_FIELDS = ["status", "score", "progress", "notes"];

  function normalizeOptions(options) {
    return options && typeof options === "object" && !Array.isArray(options) ? options : {};
  }

  function buildLibraryWriteBody(source) {
    var data = source && typeof source === "object" && !Array.isArray(source) ? source : {};
    var body = {};
    for (var i = 0; i < LIBRARY_WRITE_FIELDS.length; i += 1) {
      var field = LIBRARY_WRITE_FIELDS[i];
      if (Object.prototype.hasOwnProperty.call(data, field) && data[field] !== undefined) {
        body[field] = data[field];
      }
    }
    return body;
  }

  function getLibrary(options) {
    var opts = normalizeOptions(options);
    return requestUrl(
      buildQueryUrl(LIBRARY_BASE, {
        status: opts.status,
        sort: opts.sort,
        page: opts.page,
        limit: opts.limit
      }),
      {
        method: "GET",
        signal: opts.signal,
        timeout: opts.timeout
      }
    );
  }

  function getLibraryEntry(anilistId, options) {
    var check = requirePositiveInt(anilistId, "AniList ID");
    if (!check.ok) {
      return Promise.reject(check.error);
    }
    var opts = normalizeOptions(options);
    return requestUrl(LIBRARY_BASE + "/entry/" + check.value, {
      method: "GET",
      signal: opts.signal,
      timeout: opts.timeout
    });
  }

  function upsertLibraryEntry(anilistId, payload, options) {
    var check = requirePositiveInt(anilistId, "AniList ID");
    if (!check.ok) {
      return Promise.reject(check.error);
    }
    var opts = normalizeOptions(options);
    return requestProtected(LIBRARY_BASE + "/" + check.value, {
      method: "PUT",
      json: buildLibraryWriteBody(payload),
      signal: opts.signal,
      timeout: opts.timeout
    });
  }

  function updateLibraryEntry(anilistId, updates, options) {
    var check = requirePositiveInt(anilistId, "AniList ID");
    if (!check.ok) {
      return Promise.reject(check.error);
    }
    var opts = normalizeOptions(options);
    return requestProtected(LIBRARY_BASE + "/" + check.value, {
      method: "PATCH",
      json: buildLibraryWriteBody(updates),
      signal: opts.signal,
      timeout: opts.timeout
    });
  }

  function deleteLibraryEntry(anilistId, options) {
    var check = requirePositiveInt(anilistId, "AniList ID");
    if (!check.ok) {
      return Promise.reject(check.error);
    }
    var opts = normalizeOptions(options);
    return requestProtected(LIBRARY_BASE + "/" + check.value, {
      method: "DELETE",
      signal: opts.signal,
      timeout: opts.timeout
    });
  }

  function getRecommendations(options) {
    var opts = normalizeOptions(options);
    var page = opts.page !== undefined && opts.page !== null ? opts.page : 1;
    var perPage = opts.perPage !== undefined && opts.perPage !== null ? opts.perPage : 12;
    return requestUrl(
      buildQueryUrl(RECOMMENDATIONS_URL, {
        page: page,
        perPage: perPage
      }),
      {
        method: "GET",
        signal: opts.signal,
        timeout: opts.timeout
      }
    );
  }

  function getPopularCharacters(options) {
    var opts = normalizeOptions(options);
    return requestUrl(
      buildQueryUrl(CHARACTERS_BASE + "/popular", {
        page: opts.page || 1,
        perPage: opts.perPage || 12
      }),
      {
        method: "GET",
        signal: opts.signal,
        timeout: opts.timeout
      }
    );
  }

  function searchCharacters(options) {
    var opts = normalizeOptions(options);
    return requestUrl(
      buildQueryUrl(CHARACTERS_BASE + "/search", {
        q: opts.q || "",
        sort: opts.sort || "",
        page: opts.page || 1,
        perPage: opts.perPage || 12
      }),
      {
        method: "GET",
        signal: opts.signal,
        timeout: opts.timeout
      }
    );
  }

  function getCharacterById(characterId, options) {
    var check = requirePositiveInt(characterId, "Character ID");
    if (!check.ok) {
      return Promise.reject(
        new ApiError("Invalid character ID.", {
          code: "VALIDATION_ERROR",
          status: 400
        })
      );
    }
    var opts = normalizeOptions(options);
    return requestUrl(CHARACTERS_BASE + "/" + check.value, {
      method: "GET",
      signal: opts.signal,
      timeout: opts.timeout
    });
  }

  global.AnimatrixAPI = {
    ApiError: ApiError,
    getTrending: getTrending,
    getPopular: getPopular,
    searchAnime: searchAnime,
    getSeasonal: getSeasonal,
    getByGenre: getByGenre,
    getAnimeById: getAnimeById,
    identifyFrame: identifyFrame,
    getAnimaiStatus: getAnimaiStatus,
    sendAnimaiMessage: sendAnimaiMessage,
    getCsrf: getCsrf,
    register: register,
    login: login,
    logout: logout,
    getCurrentUser: getCurrentUser,
    listPosts: listPosts,
    getPost: getPost,
    createPost: createPost,
    updatePost: updatePost,
    deletePost: deletePost,
    listReviews: listReviews,
    createReview: createReview,
    updateReview: updateReview,
    deleteReview: deleteReview,
    listComments: listComments,
    createComment: createComment,
    updateComment: updateComment,
    deleteComment: deleteComment,
    toggleReaction: toggleReaction,
    getProfileActivity: getProfileActivity,
    updateProfile: updateProfile,
    getLibrary: getLibrary,
    getLibraryEntry: getLibraryEntry,
    upsertLibraryEntry: upsertLibraryEntry,
    updateLibraryEntry: updateLibraryEntry,
    deleteLibraryEntry: deleteLibraryEntry,
    getRecommendations: getRecommendations,
    getPopularCharacters: getPopularCharacters,
    searchCharacters: searchCharacters,
    getCharacterById: getCharacterById
  };
})(window);
