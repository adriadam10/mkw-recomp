// Menus, the download for this system, the newest release and the small page helpers.
(() => {
  const $ = (s, root = document) => root.querySelector(s);
  const $$ = (s, root = document) => [...root.querySelectorAll(s)];
  const json = (id) => { const el = document.getElementById(id); return el ? JSON.parse(el.textContent) : null; };

  const burger = $(".burger"), nav = $("#nav");
  // on a narrow screen the menus are one sheet: all of them open together
  function sheet(open) {
    nav.classList.toggle("open", open);
    burger.setAttribute("aria-expanded", String(open));
    for (const m of $$(".menu", nav)) {
      m.open = open;
      $("summary", m).tabIndex = open ? -1 : 0;   // on the sheet they are only headings
    }
  }
  // a tablet turned on its side leaves the sheet behind
  matchMedia("(max-width: 1080px)").addEventListener("change", () => sheet(false));
  burger.addEventListener("click", () => sheet(!nav.classList.contains("open")));
  // the header's menus: one open at a time, closed by a click elsewhere or Escape
  const menus = $$(".top details");
  const inSheet = (m) => nav.classList.contains("open") && m.classList.contains("menu");
  // one menu at a time is this script's job from here: the sheet needs them all open together
  for (const m of menus) m.removeAttribute("name");
  document.addEventListener("click", (e) => {
    if (nav.classList.contains("open") && !e.target.closest(".top")) sheet(false);
    for (const m of menus) if (!inSheet(m) && !m.contains(e.target)) m.open = false;
  });
  // a link to a part of this very page loads nothing, so the menus have to close themselves
  nav.addEventListener("click", (e) => {
    if (!e.target.closest("a")) return;
    sheet(false);
  });
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    if (nav.classList.contains("open")) {
      sheet(false);
      burger.focus();
      return;
    }
    for (const m of menus) {
      if (!m.open) continue;
      m.open = false;
      $("summary", m).focus();
    }
  });

  // ---- which system is this: only Windows and Linux have a build
  const ua = navigator.userAgent;
  const arm = /aarch64|arm64/i.test(ua);
  const os = /Android|iPhone|iPad|Mac OS/.test(ua) ? "" : /Windows/.test(ua) ? "windows" : /Linux|X11/.test(ua) ? (arm ? "arm" : "linux") : "";
  const SUFFIX = { windows: "windows-x64.zip", linux: "x86_64.AppImage", arm: "aarch64.AppImage" };
  const packages = json("packages");

  // the home page has a button for each system: the reader's own comes forward
  function offer(files) {
    if (!packages) return;
    for (const box of $$("[data-get]")) {
      const key = box.dataset.get === "linux" && os === "arm" ? "arm" : box.dataset.get;
      const file = files[SUFFIX[key]];
      if (!file) continue;
      const button = $("a", box);
      button.href = file.url;
      $("span", button).textContent = packages.labels[key];
      $(".size", box).textContent = `${Math.round(file.size / 1048576)} MB`;
      if (os) button.classList.toggle("ghost", key !== os);
    }
  }
  if (packages) offer(packages.files);

  // ---- a release newer than the one the site was built with
  async function latest() {
    const shown = $("[data-version]");
    if (!shown) return;
    let release;
    try {
      release = JSON.parse(sessionStorage.getItem("release") || "null");
    } catch { release = null; }
    if (!release) {
      try {
        const reply = await fetch("https://api.github.com/repos/adriadam10/mkw-recomp/releases/latest");
        if (!reply.ok) return;
        release = await reply.json();
        try { sessionStorage.setItem("release", JSON.stringify(release)); } catch { /* private window */ }
      } catch { return; }
    }
    const version = String(release.tag_name || "").replace(/^v/, "");
    const old = shown.textContent;
    if (!/^\d+(\.\d+)+$/.test(version) || version === old) return;
    const newer = version.localeCompare(old, undefined, { numeric: true }) > 0;
    if (!newer) return;
    const files = {};
    for (const a of release.assets || []) {
      if (!a.browser_download_url.startsWith("https://github.com/adriadam10/mkw-recomp/")) continue;
      files[a.name.replace(`mkw-recomp-${version}-`, "")] = { url: a.browser_download_url, size: a.size, name: a.name, digest: (a.digest || "").replace("sha256:", "") };
    }
    if (!files[SUFFIX.windows] || !files[SUFFIX.linux]) return;   // still uploading
    $$("[data-version]").forEach((el) => { el.textContent = version; });
    $$("[data-released]").forEach((el) => { el.textContent = el.dateTime = release.published_at.slice(0, 10); });
    // the download page: each package has a row with its link and size, and one with its file name and checksum
    for (const row of $$("[data-suffix]")) {
      const file = files[row.dataset.suffix];
      if (!file) { row.hidden = true; continue; }
      const name = $(".file", row), size = $(".size", row), link = $("a.get", row), sha = $(".sha", row);
      if (name) name.textContent = file.name;
      if (size) size.textContent = `${Math.round(file.size / 1048576)} MB`;
      if (link) link.href = file.url;
      if (sha) {
        sha.hidden = !file.digest;
        $("code", sha).textContent = $("button", sha).dataset.copy = file.digest;
      }
    }
    offer(files);
  }
  latest();

  for (const b of $$("[data-copy]")) {
    b.addEventListener("click", async () => {
      const label = b.textContent;
      try { await navigator.clipboard.writeText(b.dataset.copy); } catch { return; }
      b.textContent = b.dataset.done;
      setTimeout(() => { b.textContent = label; }, 1500);
    });
  }

  // a link to one entry or one version opens it (the newest release is a card with its notes inside)
  function openTarget() {
    let id;
    try { id = decodeURIComponent(location.hash.slice(1)); } catch { return; }
    const el = id && document.getElementById(id);
    const notes = el && (el.matches(".release") ? el.querySelector(":scope > details") : el);
    if (notes && notes.tagName === "DETAILS") { notes.open = true; el.scrollIntoView(); }
  }
  addEventListener("hashchange", openTarget);
  openTarget();
})();
