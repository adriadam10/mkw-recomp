// The home page: the launcher's screens, the chart's makers and cards, and the sections that fill in when reached.
(() => {
  const $ = (s, root = document) => root.querySelector(s);
  const $$ = (s, root = document) => [...root.querySelectorAll(s)];
  const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const locale = `${document.documentElement.lang}-u-nu-latn`;

  // only what this script will reveal again is ever hidden
  if (!still && "IntersectionObserver" in window) {
    document.documentElement.classList.add("anim");
    const seen = new IntersectionObserver((entries) => {
      for (const e of entries) {
        if (!e.isIntersecting) continue;
        e.target.classList.add("in");
        seen.unobserve(e.target);
      }
    }, { threshold: 0.12 });
    $$("[data-rise]").forEach((el) => seen.observe(el));
  }

  // a left or right arrow moves through a row of tabs
  function tablist(tabs, choose) {
    tabs.forEach((tab, i) => {
      tab.tabIndex = i === 0 ? 0 : -1;
      tab.addEventListener("click", () => choose(tab, true));
      tab.addEventListener("keydown", (e) => {
        const rtl = document.documentElement.dir === "rtl";
        const step = { ArrowRight: rtl ? -1 : 1, ArrowLeft: rtl ? 1 : -1 }[e.key];
        if (!step) return;
        e.preventDefault();
        const next = tabs[(i + step + tabs.length) % tabs.length];
        choose(next, true);
        next.focus();
      });
    });
  }
  function select(tabs, tab) {
    for (const t of tabs) {
      t.setAttribute("aria-selected", String(t === tab));
      t.tabIndex = t === tab ? 0 : -1;
    }
  }

  // ---- the launcher's screens
  const tabs = $$('.tabs [role="tab"]');
  const screen = (tab) => document.getElementById(tab.getAttribute("aria-controls"));
  function show(tab) {
    select(tabs, tab);
    for (const t of tabs) screen(t).classList.toggle("on", t === tab);
    $("#about").textContent = screen(tab).dataset.about;
  }
  if (tabs.length) {
    show(tabs[0]);
    tablist(tabs, show);
    const zoom = $("#zoom");
    if (zoom && zoom.showModal) {
      for (const link of $$("[data-zoom]")) {
        link.addEventListener("click", (e) => {
          if (e.ctrlKey || e.metaKey || e.shiftKey) return;
          e.preventDefault();
          const img = $("img", zoom);
          img.src = link.href;
          img.alt = $("img", link).alt;
          zoom.showModal();
        });
      }
      $("button", zoom).addEventListener("click", () => zoom.close());
      zoom.addEventListener("click", (e) => { if (e.target === zoom) zoom.close(); });
    }
  }

  // ---- frame generation: how many frames are shown for each of the game's own
  let tweening = 0, landing = 0;
  function tween(el, to) {
    cancelAnimationFrame(tweening);
    clearTimeout(landing);
    const from = Number(el.textContent) || 60, start = performance.now();
    const land = () => { el.textContent = to.toLocaleString(locale); };
    if (still) return land();
    landing = setTimeout(land, 600);   // a page in the background gets no frames
    const tick = (now) => {
      const t = Math.min(1, (now - start) / 400);
      el.textContent = Math.round(from + (to - from) * (1 - (1 - t) ** 3)).toLocaleString(locale);
      if (t < 1) tweening = requestAnimationFrame(tick);
    };
    tweening = requestAnimationFrame(tick);
  }
  const strip = $(".fg-strip"), picks = $$("[data-times]");
  function frames(times) {
    for (const b of picks) b.setAttribute("aria-pressed", String(Number(b.dataset.times) === times));
    tween($(".fg-number output"), 60 * times);
    // a few of the game's frames, each followed by the ones made after it: more pieces, same stretch of time
    const real = matchMedia("(max-width: 800px)").matches ? 3 : 6;
    strip.style.gridTemplateColumns = `repeat(${real * times}, minmax(0, 1fr))`;
    strip.replaceChildren(...Array.from({ length: real * times }, (_, i) => {
      const cell = document.createElement("i");
      cell.className = i % times ? "made" : "";
      cell.style.animationDelay = `${i * 12}ms`;
      return cell;
    }));
  }
  if (strip && picks.length) {
    for (const b of picks) b.addEventListener("click", () => frames(Number(b.dataset.times)));
    frames(2);
  }

  // ---- speed: the maker's cards, and the figures of the one chosen
  const makers = $$('.vendors [role="tab"]'), detail = $(".detail");
  let counting = 0, settling = 0;
  function count(el, to) {
    cancelAnimationFrame(counting);
    if (still) { el.textContent = to.toLocaleString(locale); return; }
    const from = Number(el.dataset.value || 0), start = performance.now();
    el.dataset.value = String(to);
    // a page in the background gets no frames: show the figure anyway
    clearTimeout(settling);
    settling = setTimeout(() => { el.textContent = to.toLocaleString(locale); }, 600);
    const tick = (now) => {
      const t = Math.min(1, (now - start) / 450);
      const value = from + (to - from) * (1 - (1 - t) ** 3);
      el.textContent = (t === 1 ? to : Math.round(value)).toLocaleString(locale);
      if (t < 1) counting = requestAnimationFrame(tick);
    };
    counting = requestAnimationFrame(tick);
  }
  function pick(row) {
    const d = row.dataset;
    $$(".row").forEach((r) => r.setAttribute("aria-pressed", String(r === row)));
    $("h3", detail).textContent = d.name;
    count($("output.fps", detail), Number(d.fps));
    const number = (v, digits) => Number(v).toLocaleString(locale, { minimumFractionDigits: digits, maximumFractionDigits: 2 });
    $("output.low", detail).textContent = d.low ? number(d.low, 0) : "–";
    const facts = {
      speed: d.speed && `${number(d.speed, 2)}x`,
      version: d.runVersion,
      res: d.res && `${d.res}p`,
    };
    for (const box of $$("[data-fact]", detail)) {
      const value = facts[box.dataset.fact];
      box.hidden = !value;
      $("dd", box).textContent = value || "";
    }
  }
  function maker(tab) {
    select(makers, tab);
    for (const t of makers) document.getElementById(t.getAttribute("aria-controls")).hidden = t !== tab;
    const rows = document.getElementById(tab.getAttribute("aria-controls"));
    rows.scrollTop = 0;
    const first = $(".row", rows);
    if (first) pick(first);
  }
  if (makers.length && detail) {
    detail.hidden = false;
    maker(makers[0]);
    tablist(makers, maker);
    $(".chart").addEventListener("click", (e) => {
      const row = e.target.closest(".row");
      if (row) pick(row);
    });
  }
})();
