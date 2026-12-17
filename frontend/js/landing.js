/*
  ANIMATRIX 2.0 — Public Landing Page Interactions & Live AniList Artwork Hydration
  Pure DOM creation (no innerHTML), zero extra dependencies, graceful fallbacks.
*/
(function (global) {
  "use strict";

  var ui = global.AnimatrixUI || null;
  var api = global.AnimatrixAPI || null;
  var auth = global.AnimatrixAuth || null;

  var docEl = document.documentElement;
  var reducedMotionQuery =
    typeof global.matchMedia === "function"
      ? global.matchMedia("(prefers-reduced-motion: reduce)")
      : null;

  function prefersReducedMotion() {
    return Boolean(reducedMotionQuery && reducedMotionQuery.matches);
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

  function safeHttpUrl(raw) {
    if (typeof raw !== "string") {
      return "";
    }
    var trimmed = raw.trim();
    return /^https?:\/\//i.test(trimmed) ? trimmed : "";
  }

  function safeHexColor(raw) {
    if (typeof raw !== "string") {
      return "";
    }
    var trimmed = raw.trim();
    return /^#([0-9a-f]{3}|[0-9a-f]{6}|[0-9a-f]{8})$/i.test(trimmed) ? trimmed : "";
  }

  function formatAnimeMeta(item) {
    if (!item || typeof item !== "object") {
      return "";
    }
    var parts = [];
    if (item.format) {
      parts.push(item.format);
    }
    if (item.season && item.year) {
      parts.push(item.season + " " + item.year);
    } else if (item.year) {
      parts.push(String(item.year));
    }
    if (typeof item.episodes === "number" && item.episodes > 0) {
      parts.push(item.episodes + (item.episodes === 1 ? " Ep" : " Eps"));
    }
    return parts.join(" · ");
  }

  function buildCoverImage(url, altText, className, options) {
    var opts = options || {};
    var safeUrl = safeHttpUrl(url);
    if (!safeUrl) {
      return null;
    }
    var img = document.createElement("img");
    img.className = className;
    img.src = safeUrl;
    img.alt = altText || "Anime artwork";
    img.loading = opts.eager ? "eager" : "lazy";
    img.decoding = "async";
    if (typeof opts.onError === "function") {
      img.addEventListener("error", function () {
        opts.onError(img);
      });
    }
    return img;
  }

  function createFallbackTile(className, titleText) {
    var box = createEl("div", className);
    box.appendChild(createEl("span", className + "-label", titleText || "ANIMATRIX"));
    return box;
  }

  /* ========================================================================
     Motion: Scroll Reveals + Subtle Hero Parallax
     ======================================================================== */

  function initScrollReveals() {
    var items = Array.prototype.slice.call(document.querySelectorAll(".landing-reveal"));
    if (!items.length) {
      return;
    }

    if (prefersReducedMotion() || typeof global.IntersectionObserver !== "function") {
      for (var i = 0; i < items.length; i += 1) {
        items[i].classList.add("is-revealed");
      }
      return;
    }

    docEl.classList.add("landing-motion-ready");

    var observer = new global.IntersectionObserver(
      function (entries) {
        for (var j = 0; j < entries.length; j += 1) {
          if (entries[j].isIntersecting) {
            entries[j].target.classList.add("is-revealed");
            observer.unobserve(entries[j].target);
          }
        }
      },
      {
        threshold: 0.1,
        rootMargin: "0px 0px -28px 0px"
      }
    );

    for (var k = 0; k < items.length; k += 1) {
      observer.observe(items[k]);
    }
  }

  function initHeroParallax() {
    var heroEl = document.getElementById("top");
    if (!heroEl || prefersReducedMotion()) {
      return;
    }

    var rafPending = false;
    function updateParallax() {
      rafPending = false;
      if (prefersReducedMotion()) {
        heroEl.style.setProperty("--hero-parallax", "0px");
        return;
      }
      var scrollY = global.scrollY || global.pageYOffset || 0;
      if (scrollY > 960) {
        return;
      }
      var offset = Math.max(0, Math.min(34, scrollY * 0.14));
      heroEl.style.setProperty("--hero-parallax", offset.toFixed(1) + "px");
    }

    global.addEventListener(
      "scroll",
      function () {
        if (!rafPending) {
          rafPending = true;
          global.requestAnimationFrame(updateParallax);
        }
      },
      { passive: true }
    );
  }

  /* ========================================================================
     Auth State Sync for Section G Guest CTA
     ======================================================================== */

  function syncFinaleAuthCta() {
    var actionsWrap = document.querySelector("[data-finale-actions]");
    if (!actionsWrap || !auth) {
      return;
    }

    var guestBtn = actionsWrap.querySelector("[data-landing-guest-cta]");
    var memberLink = actionsWrap.querySelector("[data-landing-member-cta]");
    var isSignedIn = typeof auth.isAuthenticated === "function" && auth.isAuthenticated();

    if (isSignedIn) {
      if (guestBtn) {
        guestBtn.hidden = true;
      }
      if (!memberLink) {
        memberLink = createEl("a", "btn btn--secondary", "Open My Library");
        memberLink.href = "library.html";
        memberLink.setAttribute("data-landing-member-cta", "true");
        actionsWrap.insertBefore(memberLink, actionsWrap.lastElementChild);
      }
      memberLink.hidden = false;
    } else {
      if (guestBtn) {
        guestBtn.hidden = false;
      }
      if (memberLink) {
        memberLink.hidden = true;
      }
    }
  }

  /* ========================================================================
     Section A, B, C, D, E, F, G Live Artwork Hydration
     ======================================================================== */

  var refs = {
    heroArtwork: document.querySelector("[data-hero-artwork]"),
    heroCollage: document.querySelector("[data-hero-collage]"),
    heroNow: document.querySelector("[data-hero-now]"),
    heroNowTitle: document.querySelector("[data-hero-now-title]"),
    heroSpotlightCard: document.querySelector("[data-hero-spotlight-card]"),

    spotlightStage: document.querySelector("[data-spotlight-stage]"),
    spotlightBackdrop: document.querySelector("[data-spotlight-backdrop]"),
    spotlightPoster: document.querySelector("[data-spotlight-poster]"),
    spotlightBadges: document.querySelector("[data-spotlight-badges]"),
    spotlightTitle: document.querySelector("[data-spotlight-title]"),
    spotlightMeta: document.querySelector("[data-spotlight-meta]"),
    spotlightGenres: document.querySelector("[data-spotlight-genres]"),
    spotlightDesc: document.querySelector("[data-spotlight-desc]"),
    spotlightActions: document.querySelector("[data-spotlight-actions]"),
    spotlightSwitcher: document.querySelector("[data-spotlight-switcher]"),

    universeTrack: document.querySelector("[data-universe-track]"),
    carouselPrev: document.querySelector("[data-carousel-prev]"),
    carouselNext: document.querySelector("[data-carousel-next]"),

    bentoPosters: document.querySelector("[data-bento-posters]"),
    bentoIdentifyArt: document.querySelector("[data-bento-identify-art]"),
    bentoCharacters: document.querySelector("[data-bento-characters]"),
    bentoRecsPoster: document.querySelector("[data-bento-recs-poster]"),

    identifyDemoMedia: document.querySelector("[data-identify-demo-media]"),
    identifyDemoTitle: document.querySelector("[data-identify-demo-title]"),
    identifyDemoMeta: document.querySelector("[data-identify-demo-meta]"),

    charactersGallery: document.querySelector("[data-characters-gallery]"),
    finaleBackdrop: document.querySelector("[data-finale-backdrop]")
  };

  var pageController = typeof AbortController === "function" ? new AbortController() : null;
  var spotlightController = null;
  var spotlightSeq = 0;
  var activeSpotlightId = null;
  var detailCache = {};
  var cachedPool = [];

  function resolveVerifiedCharacterName(ch) {
    if (!ch || typeof ch !== "object") {
      return "Character";
    }
    var rawName = typeof ch.name === "string" ? ch.name.trim() : "";
    var alts = Array.isArray(ch.alternatives) ? ch.alternatives : [];
    for (var i = 0; i < alts.length; i += 1) {
      if (typeof alts[i] === "string" && alts[i].trim().toLowerCase() === "monkey d. luffy") {
        return "Monkey D. Luffy";
      }
    }
    var topAnime = Array.isArray(ch.topAnime) ? ch.topAnime : [];
    var hasOnePiece = topAnime.some(function (entry) {
      return entry && typeof entry.title === "string" && entry.title.toLowerCase().indexOf("one piece") !== -1;
    });
    if ((ch.id === 40 || rawName.toLowerCase() === "luffy monkey") && (hasOnePiece || ch.id === 40)) {
      return "Monkey D. Luffy";
    }
    return rawName || (typeof ch.nameNative === "string" && ch.nameNative.trim()) || "Character";
  }

  function deduplicateAnime(listA, listB) {
    var seen = {};
    var merged = [];
    var combined = (Array.isArray(listA) ? listA : []).concat(Array.isArray(listB) ? listB : []);
    for (var i = 0; i < combined.length; i += 1) {
      var item = combined[i];
      if (!item || !item.id || seen[String(item.id)]) {
        continue;
      }
      seen[String(item.id)] = true;
      merged.push(item);
    }
    return merged;
  }

  function renderHeroArtwork(primaryAnime, allAnime) {
    if (refs.heroArtwork && primaryAnime) {
      refs.heroArtwork.textContent = "";
      var keyUrl = safeHttpUrl(primaryAnime.bannerImage) || safeHttpUrl(primaryAnime.posterUrl);
      if (keyUrl) {
        var bgImg = buildCoverImage(
          keyUrl,
          primaryAnime.title ? primaryAnime.title + " key visual" : "Featured anime key visual",
          "cinema-hero__bg-img" + (primaryAnime.bannerImage ? "" : " cinema-hero__bg-img--poster"),
          {
            eager: true,
            onError: function (imgEl) {
              imgEl.remove();
            }
          }
        );
        if (bgImg) {
          refs.heroArtwork.appendChild(bgImg);
        }
      }
    }

    if (refs.heroCollage && Array.isArray(allAnime) && allAnime.length > 2) {
      refs.heroCollage.textContent = "";
      var collageItems = allAnime.slice(-3);
      for (var i = 0; i < collageItems.length; i += 1) {
        (function (cItem, idx) {
          var posterUrl = safeHttpUrl(cItem.posterUrl);
          if (!posterUrl) {
            return;
          }
          var frame = createEl("div", "cinema-hero__collage-card cinema-hero__collage-card--" + (idx + 1));
          var img = buildCoverImage(posterUrl, "", "cinema-hero__collage-img", {
            eager: true,
            onError: function (imgEl) {
              if (imgEl.parentNode) {
                imgEl.parentNode.remove();
              }
            }
          });
          if (img) {
            frame.appendChild(img);
            refs.heroCollage.appendChild(frame);
          }
        })(collageItems[i], i);
      }
    }

    if (refs.heroNow && refs.heroNowTitle && primaryAnime && primaryAnime.title) {
      var scoreNote = typeof primaryAnime.score === "number" ? " · ★ " + primaryAnime.score.toFixed(1) : "";
      refs.heroNowTitle.textContent = primaryAnime.title + scoreNote;
      refs.heroNow.hidden = false;
    }

    if (refs.heroSpotlightCard && primaryAnime) {
      refs.heroSpotlightCard.textContent = "";
      var card = createEl("a", "hero-preview-card");
      card.href = "home.html";
      card.setAttribute("aria-label", "Explore " + (primaryAnime.title || "featured anime") + " in ANIMATRIX");

      var media = createEl("div", "hero-preview-card__media");
      var coverImg = buildCoverImage(
        primaryAnime.posterUrl,
        (primaryAnime.title || "Anime") + " poster",
        "hero-preview-card__img",
        {
          eager: true,
          onError: function (el) {
            el.replaceWith(createFallbackTile("hero-preview-card__fallback", primaryAnime.title));
          }
        }
      );
      if (coverImg) {
        media.appendChild(coverImg);
      } else {
        media.appendChild(createFallbackTile("hero-preview-card__fallback", primaryAnime.title));
      }
      media.appendChild(createEl("div", "hero-preview-card__scrim"));

      if (typeof primaryAnime.score === "number" && ui && typeof ui.createRatingBadge === "function") {
        var heroBadges = createEl("div", "hero-preview-card__badges");
        heroBadges.appendChild(
          ui.createRatingBadge(primaryAnime.score.toFixed(1), { label: "Score " + primaryAnime.score.toFixed(1) })
        );
        media.appendChild(heroBadges);
      }

      var foot = createEl("div", "hero-preview-card__body");
      foot.appendChild(createEl("span", "hero-preview-card__eyebrow", "#1 Trending Anime"));
      foot.appendChild(createEl("p", "hero-preview-card__title", primaryAnime.title || "Featured Anime"));
      var meta = formatAnimeMeta(primaryAnime);
      if (meta) {
        foot.appendChild(createEl("p", "hero-preview-card__meta", meta));
      }

      card.appendChild(media);
      card.appendChild(foot);
      refs.heroSpotlightCard.appendChild(card);
    }
  }

  function renderSpotlightContent(summary, detail) {
    var item = detail || summary;
    if (!item || !refs.spotlightStage) {
      return;
    }

    var accent = safeHexColor(item.coverColor);
    if (accent) {
      refs.spotlightStage.style.setProperty("--spotlight-accent", accent);
    } else {
      refs.spotlightStage.style.removeProperty("--spotlight-accent");
    }

    if (refs.spotlightBackdrop) {
      refs.spotlightBackdrop.textContent = "";
      var bannerUrl = safeHttpUrl(item.bannerImage) || safeHttpUrl(item.posterUrl);
      if (bannerUrl) {
        var bg = buildCoverImage(
          bannerUrl,
          "",
          "spotlight-stage__bg-img" + (item.bannerImage ? "" : " spotlight-stage__bg-img--poster"),
          {
            onError: function (el) {
              el.remove();
            }
          }
        );
        if (bg) {
          refs.spotlightBackdrop.appendChild(bg);
        }
      }
    }

    if (refs.spotlightPoster) {
      refs.spotlightPoster.textContent = "";
      var frame = createEl("div", "spotlight-stage__poster-frame");
      var posterImg = buildCoverImage(
        item.posterUrl,
        (item.title || "Anime") + " poster",
        "spotlight-stage__poster-img",
        {
          onError: function (el) {
            el.replaceWith(createFallbackTile("spotlight-stage__poster-fallback", item.title));
          }
        }
      );
      if (posterImg) {
        frame.appendChild(posterImg);
      } else {
        frame.appendChild(createFallbackTile("spotlight-stage__poster-fallback", item.title));
      }
      refs.spotlightPoster.appendChild(frame);
    }

    if (refs.spotlightBadges) {
      refs.spotlightBadges.textContent = "";
      if (typeof item.score === "number" && ui && typeof ui.createRatingBadge === "function") {
        refs.spotlightBadges.appendChild(
          ui.createRatingBadge(item.score.toFixed(1), { label: "AniList score " + item.score.toFixed(1) })
        );
      }
      if (item.status && item.status !== "Unknown") {
        refs.spotlightBadges.appendChild(createEl("span", "poster-card__tag", item.status));
      }
      if (item.format) {
        refs.spotlightBadges.appendChild(createEl("span", "poster-card__tag", item.format));
      }
    }

    if (refs.spotlightTitle) {
      refs.spotlightTitle.textContent = item.title || "Featured Anime";
    }

    if (refs.spotlightMeta) {
      var metaParts = [];
      if (Array.isArray(item.studios) && item.studios.length) {
        metaParts.push("Studio: " + item.studios.slice(0, 2).join(", "));
      }
      var line = formatAnimeMeta(item);
      if (line) {
        metaParts.push(line);
      }
      refs.spotlightMeta.textContent = metaParts.join(" · ") || "Verified AniList series metadata";
    }

    if (refs.spotlightGenres) {
      refs.spotlightGenres.textContent = "";
      var genres = Array.isArray(item.genres) ? item.genres.slice(0, 4) : [];
      for (var i = 0; i < genres.length; i += 1) {
        if (ui && typeof ui.createGenreBadge === "function") {
          refs.spotlightGenres.appendChild(ui.createGenreBadge(genres[i], { variant: i === 0 ? "sakura" : "violet" }));
        } else {
          refs.spotlightGenres.appendChild(createEl("span", "genre-badge", genres[i]));
        }
      }
    }

    if (refs.spotlightDesc) {
      refs.spotlightDesc.textContent =
        (detail && detail.description) ||
        "Explore full synopsis, cast details, and watchlist options inside the ANIMATRIX Explore workspace.";
    }

    if (refs.spotlightActions) {
      refs.spotlightActions.textContent = "";
      var exploreLink = createEl("a", "btn btn--primary", "Explore in ANIMATRIX");
      exploreLink.href = "home.html";
      refs.spotlightActions.appendChild(exploreLink);

      var siteHref = safeHttpUrl(item.siteUrl);
      if (siteHref) {
        var extLink = createEl("a", "btn btn--secondary", "View on AniList");
        extLink.href = siteHref;
        extLink.target = "_blank";
        extLink.rel = "noopener noreferrer";
        refs.spotlightActions.appendChild(extLink);
      }
    }
  }

  function renderSpotlightSwitcher(candidates) {
    if (!refs.spotlightSwitcher || !Array.isArray(candidates) || !candidates.length) {
      return;
    }
    refs.spotlightSwitcher.textContent = "";
    var picks = candidates.slice(0, 4);

    for (var i = 0; i < picks.length; i += 1) {
      (function (item) {
        var btn = createEl("button", "spotlight-thumb" + (item.id === activeSpotlightId ? " is-active" : ""));
        btn.type = "button";
        btn.setAttribute("aria-pressed", item.id === activeSpotlightId ? "true" : "false");
        btn.setAttribute("data-spotlight-id", String(item.id));

        var img = buildCoverImage(item.posterUrl, item.title || "Anime", "spotlight-thumb__img", {
          onError: function (el) {
            el.replaceWith(createFallbackTile("spotlight-thumb__fallback", item.title));
          }
        });
        if (img) {
          btn.appendChild(img);
        } else {
          btn.appendChild(createFallbackTile("spotlight-thumb__fallback", item.title));
        }

        var label = createEl("span", "spotlight-thumb__title", item.title || "Anime");
        btn.appendChild(label);

        btn.addEventListener("click", function () {
          selectSpotlightAnime(item);
        });
        refs.spotlightSwitcher.appendChild(btn);
      })(picks[i]);
    }
  }

  function updateSpotlightSwitcherState() {
    if (!refs.spotlightSwitcher) {
      return;
    }
    var buttons = refs.spotlightSwitcher.querySelectorAll("[data-spotlight-id]");
    for (var i = 0; i < buttons.length; i += 1) {
      var isCurrent = Number(buttons[i].getAttribute("data-spotlight-id")) === activeSpotlightId;
      buttons[i].classList.toggle("is-active", isCurrent);
      buttons[i].setAttribute("aria-pressed", isCurrent ? "true" : "false");
    }
  }

  function getCarouselItems() {
    if (!Array.isArray(cachedPool) || !cachedPool.length) {
      return [];
    }
    if (cachedPool.length === 1) {
      return cachedPool.slice();
    }
    return cachedPool.filter(function (item) {
      return item && item.id !== activeSpotlightId;
    });
  }

  function selectSpotlightAnime(summary) {
    if (!summary || !summary.id || !api) {
      return;
    }
    activeSpotlightId = summary.id;
    updateSpotlightSwitcherState();
    renderUniverseCarousel(getCarouselItems());

    if (detailCache[summary.id]) {
      renderSpotlightContent(summary, detailCache[summary.id]);
      return;
    }

    renderSpotlightContent(summary, null);

    if (spotlightController) {
      spotlightController.abort();
    }
    spotlightController = typeof AbortController === "function" ? new AbortController() : null;
    spotlightSeq += 1;
    var seq = spotlightSeq;

    api
      .getAnimeById(summary.id, { signal: spotlightController ? spotlightController.signal : null })
      .then(function (payload) {
        if (seq !== spotlightSeq) {
          return;
        }
        var anime = payload && payload.data ? payload.data.anime : null;
        if (!anime) {
          return;
        }
        detailCache[summary.id] = anime;
        renderSpotlightContent(summary, anime);
      })
      .catch(function () {
        // Summary content remains cleanly displayed if detail call fails or is aborted.
      });
  }

  function renderUniverseCarousel(items) {
    if (!refs.universeTrack) {
      return;
    }
    refs.universeTrack.textContent = "";
    refs.universeTrack.scrollLeft = 0;

    if (!Array.isArray(items) || !items.length) {
      var fallback = ui
        ? ui.createErrorState({
            title: "Live catalog preview unavailable",
            message: "Start the ANIMATRIX Flask server or check your connection to preview live AniList posters.",
            retryLabel: "Retry",
            onRetry: loadLandingShowcase
          })
        : createEl("p", "landing-inline-note", "Live anime posters unavailable right now.");
      refs.universeTrack.appendChild(fallback);
      syncCarouselButtons();
      return;
    }

    var fragment = document.createDocumentFragment();
    for (var i = 0; i < items.length; i += 1) {
      (function (item) {
        var card = createEl("article", "universe-card");

        var link = createEl("a", "universe-card__link");
        link.href = "home.html";
        link.setAttribute("aria-label", (item.title || "Anime") + " — open in Explore");

        var media = createEl("div", "universe-card__media");
        var img = buildCoverImage(item.posterUrl, (item.title || "Anime") + " poster", "universe-card__img", {
          onError: function (el) {
            el.replaceWith(createFallbackTile("universe-card__fallback", item.title));
          }
        });
        if (img) {
          media.appendChild(img);
        } else {
          media.appendChild(createFallbackTile("universe-card__fallback", item.title));
        }
        media.appendChild(createEl("div", "universe-card__scrim"));

        var topRow = createEl("div", "universe-card__badges");
        if (typeof item.score === "number" && ui && typeof ui.createRatingBadge === "function") {
          topRow.appendChild(ui.createRatingBadge(item.score.toFixed(1), { label: "Score " + item.score.toFixed(1) }));
        } else {
          topRow.appendChild(createEl("span"));
        }
        if (item.format) {
          topRow.appendChild(createEl("span", "poster-card__tag", item.format));
        }
        media.appendChild(topRow);

        var overlay = createEl("div", "universe-card__overlay");
        overlay.appendChild(createEl("h3", "universe-card__title", item.title || "Untitled Anime"));
        var meta = formatAnimeMeta(item);
        if (meta) {
          overlay.appendChild(createEl("p", "universe-card__meta", meta));
        }
        if (Array.isArray(item.genres) && item.genres.length) {
          overlay.appendChild(createEl("p", "universe-card__genres", item.genres.slice(0, 2).join(" · ")));
        }
        media.appendChild(overlay);

        link.appendChild(media);
        card.appendChild(link);
        fragment.appendChild(card);
      })(items[i]);
    }

    refs.universeTrack.appendChild(fragment);
    syncCarouselButtons();
  }

  function syncCarouselButtons() {
    var track = refs.universeTrack;
    if (!track || !refs.carouselPrev || !refs.carouselNext) {
      return;
    }
    var maxScroll = Math.max(0, track.scrollWidth - track.clientWidth);
    if (maxScroll <= 4) {
      refs.carouselPrev.disabled = true;
      refs.carouselNext.disabled = true;
      return;
    }
    refs.carouselPrev.disabled = track.scrollLeft <= 4;
    refs.carouselNext.disabled = track.scrollLeft >= maxScroll - 4;
  }

  function initCarouselControls() {
    var track = refs.universeTrack;
    if (!track) {
      return;
    }

    function stepScroll(direction) {
      var maxScroll = Math.max(0, track.scrollWidth - track.clientWidth);
      var amount = Math.max(220, Math.round(track.clientWidth * 0.72));
      var rawTarget = track.scrollLeft + direction * amount;
      var clampedTarget = Math.max(0, Math.min(maxScroll, rawTarget));
      if (direction > 0 && maxScroll - clampedTarget <= 32) {
        clampedTarget = maxScroll;
      } else if (direction < 0 && clampedTarget <= 32) {
        clampedTarget = 0;
      }
      track.scrollTo({
        left: clampedTarget,
        behavior: prefersReducedMotion() ? "auto" : "smooth"
      });
    }

    if (refs.carouselPrev) {
      refs.carouselPrev.addEventListener("click", function () {
        stepScroll(-1);
      });
    }
    if (refs.carouselNext) {
      refs.carouselNext.addEventListener("click", function () {
        stepScroll(1);
      });
    }

    track.addEventListener("keydown", function (event) {
      if (event.key === "ArrowRight") {
        event.preventDefault();
        stepScroll(1);
      } else if (event.key === "ArrowLeft") {
        event.preventDefault();
        stepScroll(-1);
      }
    });

    var rafScroll = false;
    track.addEventListener(
      "scroll",
      function () {
        if (!rafScroll) {
          rafScroll = true;
          global.requestAnimationFrame(function () {
            rafScroll = false;
            syncCarouselButtons();
          });
        }
      },
      { passive: true }
    );

    global.addEventListener(
      "resize",
      function () {
        syncCarouselButtons();
      },
      { passive: true }
    );
  }

  function renderBentoArtwork(animeItems, charItems) {
    if (refs.bentoPosters && Array.isArray(animeItems) && animeItems.length) {
      refs.bentoPosters.textContent = "";
      var strip = animeItems.length > 5 ? animeItems.slice(2, 5) : animeItems.slice(0, 3);
      for (var i = 0; i < strip.length; i += 1) {
        (function (anime, idx) {
          var img = buildCoverImage(
            anime.posterUrl,
            "",
            "bento-card__mini-poster bento-card__mini-poster--" + (idx + 1),
            {
              onError: function (el) {
                el.remove();
              }
            }
          );
          if (img) {
            refs.bentoPosters.appendChild(img);
          }
        })(strip[i], i);
      }
    }

    if (refs.bentoIdentifyArt && Array.isArray(animeItems) && animeItems.length) {
      refs.bentoIdentifyArt.textContent = "";
      var sample = animeItems[2] || animeItems[1] || animeItems[0];
      var sampleImg = buildCoverImage(sample.bannerImage || sample.posterUrl, "", "bento-card__scan-img", {
        onError: function (el) {
          el.remove();
        }
      });
      if (sampleImg) {
        refs.bentoIdentifyArt.appendChild(sampleImg);
      }
    }

    if (refs.bentoCharacters && Array.isArray(charItems) && charItems.length) {
      refs.bentoCharacters.textContent = "";
      var portraits = charItems.slice(0, 3);
      for (var j = 0; j < portraits.length; j += 1) {
        (function (ch) {
          var portraitImg = buildCoverImage(ch.imageUrl, "", "bento-card__mini-avatar", {
            onError: function (el) {
              el.remove();
            }
          });
          if (portraitImg) {
            refs.bentoCharacters.appendChild(portraitImg);
          }
        })(portraits[j]);
      }
    }

    if (refs.bentoRecsPoster && Array.isArray(animeItems) && animeItems.length) {
      refs.bentoRecsPoster.textContent = "";
      var recSample = animeItems[4] || animeItems[animeItems.length - 1] || animeItems[0];
      var recImg = buildCoverImage(recSample.posterUrl, "", "bento-recs-preview__img", {
        onError: function (el) {
          el.remove();
        }
      });
      if (recImg) {
        refs.bentoRecsPoster.appendChild(recImg);
      }
    }
  }

  function renderIdentifyShowcase(anime) {
    if (!anime) {
      return;
    }
    var mediaUrl = safeHttpUrl(anime.bannerImage) || safeHttpUrl(anime.posterUrl);
    if (refs.identifyDemoMedia && mediaUrl) {
      refs.identifyDemoMedia.textContent = "";
      var img = buildCoverImage(
        mediaUrl,
        (anime.title || "Anime") + " sample demonstration frame",
        "identify-viewfinder__img",
        {
          onError: function (el) {
            el.remove();
          }
        }
      );
      if (img) {
        refs.identifyDemoMedia.appendChild(img);
      }
    }

    if (refs.identifyDemoTitle && anime.title) {
      refs.identifyDemoTitle.textContent = anime.title;
    }
    if (refs.identifyDemoMeta) {
      var details = formatAnimeMeta(anime);
      refs.identifyDemoMeta.textContent = details
        ? details + " · Live scene lookup runs on trace.moe"
        : "Illustrative visual preview · Actual matching runs on trace.moe";
    }
  }

  function renderCharactersGallery(items) {
    if (!refs.charactersGallery) {
      return;
    }
    refs.charactersGallery.textContent = "";

    if (!Array.isArray(items) || !items.length) {
      var fallback = ui
        ? ui.createEmptyState({
            title: "Character previews unavailable",
            message: "Open the Character Database directly to search and browse AniList characters.",
            actionLabel: "Open Characters",
            onAction: function () {
              global.location.href = "characters.html";
            }
          })
        : createEl("p", "landing-inline-note", "Visit Characters to browse profiles.");
      refs.charactersGallery.appendChild(fallback);
      return;
    }

    var picks = items.slice(0, 8);
    var fragment = document.createDocumentFragment();

    for (var i = 0; i < picks.length; i += 1) {
      (function (ch) {
        var displayName = resolveVerifiedCharacterName(ch);
        var card = createEl("article", "character-portrait-card");
        var link = createEl("a", "character-portrait-card__link");
        link.href = "characters.html";
        link.setAttribute("aria-label", displayName + " — view in Character Database");

        var media = createEl("div", "character-portrait-card__media");
        var img = buildCoverImage(
          ch.imageUrl,
          displayName + " portrait",
          "character-portrait-card__img",
          {
            onError: function (el) {
              el.replaceWith(createFallbackTile("character-portrait-card__fallback", displayName));
            }
          }
        );
        if (img) {
          media.appendChild(img);
        } else {
          media.appendChild(createFallbackTile("character-portrait-card__fallback", displayName));
        }
        media.appendChild(createEl("div", "character-portrait-card__scrim"));

        var topAnime = Array.isArray(ch.topAnime) && ch.topAnime.length ? ch.topAnime[0] : null;
        if (topAnime && topAnime.role) {
          media.appendChild(createEl("span", "poster-card__tag character-portrait-card__role", topAnime.role));
        }

        var info = createEl("div", "character-portrait-card__info");
        info.appendChild(createEl("h3", "character-portrait-card__name", displayName));
        if (topAnime && typeof topAnime.title === "string" && topAnime.title.trim()) {
          info.appendChild(createEl("p", "character-portrait-card__anime", topAnime.title.trim()));
        } else if (typeof ch.nameNative === "string" && ch.nameNative.trim()) {
          info.appendChild(createEl("p", "character-portrait-card__anime", ch.nameNative.trim()));
        }

        media.appendChild(info);
        link.appendChild(media);
        card.appendChild(link);
        fragment.appendChild(card);
      })(picks[i]);
    }

    refs.charactersGallery.appendChild(fragment);
  }

  function renderFinaleBackdrop(items) {
    if (!refs.finaleBackdrop || !Array.isArray(items) || !items.length) {
      return;
    }
    refs.finaleBackdrop.textContent = "";
    var picks = items.slice(0, 6);
    for (var i = 0; i < picks.length; i += 1) {
      var img = buildCoverImage(picks[i].posterUrl, "", "finale-banner__tile", {
        onError: function (el) {
          el.remove();
        }
      });
      if (img) {
        refs.finaleBackdrop.appendChild(img);
      }
    }
  }

  function renderSpotlightOfflineFallback() {
    if (refs.spotlightTitle) {
      refs.spotlightTitle.textContent = "Live AniList preview offline";
    }
    if (refs.spotlightMeta) {
      refs.spotlightMeta.textContent = "Start the ANIMATRIX Flask backend to load trending artwork and synopsis.";
    }
    if (refs.spotlightDesc) {
      refs.spotlightDesc.textContent =
        "You can still open Explore, Identify a Scene, Character Database, or sign in to access your workspace.";
    }
    if (refs.spotlightPoster) {
      refs.spotlightPoster.textContent = "";
      refs.spotlightPoster.appendChild(createFallbackTile("spotlight-stage__poster-fallback", "ANIMATRIX"));
    }
    if (refs.heroSpotlightCard) {
      refs.heroSpotlightCard.textContent = "";
    }
  }

  function loadLandingShowcase() {
    if (!api) {
      renderSpotlightOfflineFallback();
      renderUniverseCarousel([]);
      renderCharactersGallery([]);
      return;
    }

    var signal = pageController ? pageController.signal : null;

    Promise.allSettled([
      api.getTrending({ page: 1, perPage: 6, signal: signal }),
      api.getPopular({ page: 1, perPage: 6, signal: signal }),
      api.getPopularCharacters({ page: 1, perPage: 12, signal: signal })
    ]).then(function (results) {
      var trendingItems =
        results[0].status === "fulfilled" &&
        results[0].value &&
        results[0].value.data &&
        Array.isArray(results[0].value.data.items)
          ? results[0].value.data.items
          : [];

      var popularItems =
        results[1].status === "fulfilled" &&
        results[1].value &&
        results[1].value.data &&
        Array.isArray(results[1].value.data.items)
          ? results[1].value.data.items
          : [];

      var charItems =
        results[2].status === "fulfilled" &&
        results[2].value &&
        results[2].value.data &&
        Array.isArray(results[2].value.data.items)
          ? results[2].value.data.items
          : [];

      cachedPool = deduplicateAnime(trendingItems, popularItems);

      if (cachedPool.length) {
        var heroItem = cachedPool[0];
        var spotlightPool = cachedPool.length > 1 ? cachedPool.slice(1, 5) : cachedPool.slice(0, 4);
        var defaultSpotlight = spotlightPool[0] || heroItem;
        var identifySample = cachedPool[2] || cachedPool[cachedPool.length - 1] || heroItem;

        renderHeroArtwork(heroItem, cachedPool);
        if (heroItem && heroItem.id && typeof api.getAnimeById === "function") {
          api
            .getAnimeById(heroItem.id, { signal: signal })
            .then(function (payload) {
              var fullHero = payload && payload.data ? payload.data.anime : null;
              if (fullHero && fullHero.id) {
                detailCache[fullHero.id] = fullHero;
                renderHeroArtwork(fullHero, cachedPool);
              }
            })
            .catch(function () {});
        }

        renderSpotlightSwitcher(spotlightPool);
        selectSpotlightAnime(defaultSpotlight);

        renderIdentifyShowcase(identifySample);
        if (identifySample && identifySample.id && typeof api.getAnimeById === "function") {
          api
            .getAnimeById(identifySample.id, { signal: signal })
            .then(function (payload) {
              var fullSample = payload && payload.data ? payload.data.anime : null;
              if (fullSample && fullSample.id) {
                detailCache[fullSample.id] = fullSample;
                renderIdentifyShowcase(fullSample);
              }
            })
            .catch(function () {});
        }

        renderFinaleBackdrop(cachedPool);
      } else {
        renderSpotlightOfflineFallback();
        renderUniverseCarousel([]);
      }

      renderBentoArtwork(cachedPool, charItems);
      renderCharactersGallery(charItems);
    });
  }

  global.addEventListener("pagehide", function () {
    if (pageController) {
      pageController.abort();
      pageController = null;
    }
    if (spotlightController) {
      spotlightController.abort();
      spotlightController = null;
    }
  });

  if (auth && typeof auth.onChange === "function") {
    auth.onChange(syncFinaleAuthCta);
    syncFinaleAuthCta();
  }

  initScrollReveals();
  initHeroParallax();
  initCarouselControls();
  loadLandingShowcase();
})(window);
