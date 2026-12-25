// The wiki's search over the text of every page, the mark on the heading being read and, on a phone, the button that
// opens the pages. The pages read whole without it.
(() => {
  const root = document.querySelector("[data-wiki]");
  if (!root) return;
  const $ = (s) => root.querySelector(s);
  const el = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  };

  // ---- the phone's "Pages" button
  const open = $(".wiki-open"), side = $(".wiki-side");
  function sheet(on) {
    side.classList.toggle("open", on);
    open.setAttribute("aria-expanded", String(on));
  }
  open.addEventListener("click", () => sheet(!side.classList.contains("open")));

  // ---- search: every word somewhere in a page; the part of it that holds them is what a result links to
  const input = $("#wiki-q"), results = $("#wiki-results"), none = $(".wiki-none"), nav = $(".wiki-nav");
  const data = document.getElementById("wiki-index");
  const index = data ? JSON.parse(data.textContent) : { pages: {}, sections: [] };
  const SNIPPET = 110, BEFORE = 40;

  function best(slug, terms) {
    const sections = index.sections.filter((s) => s[0] === slug);
    const hits = (s) => terms.filter((t) => `${s[2]} ${s[3]}`.toLowerCase().includes(t)).length;
    return sections.reduce((top, s) => (!top || hits(s) > hits(top) ? s : top), null);
  }

  // the words around the first match, each match marked; text only, never markup
  function snippet(text, terms) {
    const low = text.toLowerCase();
    const found = terms.map((t) => low.indexOf(t)).filter((i) => i >= 0);
    const from = Math.max(0, (found.length ? Math.min(...found) : 0) - BEFORE);
    const cut = `${from ? "…" : ""}${text.slice(from, from + SNIPPET)}${from + SNIPPET < text.length ? "…" : ""}`;
    const node = el("span", "snippet");
    const escaped = terms.map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
    cut.split(new RegExp(`(${escaped.join("|")})`, "i")).forEach((part, i) => {
      node.append(i % 2 ? el("mark", "", part) : part);
    });
    return node;
  }

  function result([slug, [title, group, href]], terms) {
    const section = best(slug, terms) || [slug, "", "", ""];
    const li = el("li"), a = el("a");
    a.href = section[1] ? `${href}#${section[1]}` : href;
    a.append(el("b", "", title), el("span", "where", section[2] || group), snippet(section[3], terms));
    a.addEventListener("click", () => sheet(false));
    li.append(a);
    return li;
  }

  function search() {
    const terms = input.value.toLowerCase().split(/\s+/).filter(Boolean);
    const found = !terms.length ? [] : Object.entries(index.pages).filter(([slug, [title]]) => {
      const text = index.sections.filter((s) => s[0] === slug).map((s) => `${s[2]} ${s[3]}`).join(" ");
      const all = `${title} ${text}`.toLowerCase();
      return terms.every((t) => all.includes(t));
    });
    // a page whose name holds the words comes first
    const named = ([, [title]]) => (terms.every((t) => title.toLowerCase().includes(t)) ? 0 : 1);
    results.replaceChildren(...found.sort((a, b) => named(a) - named(b)).map((page) => result(page, terms)));
    results.hidden = !found.length;
    none.hidden = !terms.length || found.length > 0;
    nav.hidden = terms.length > 0;
  }

  input.addEventListener("input", search);
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") results.querySelector("a")?.click();
    if (e.key === "Escape" && input.value) {
      e.stopPropagation();
      input.value = "";
      search();
    }
  });
  search(); // the browser may have kept the box's text across a reload or a step back
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape" || !side.classList.contains("open")) return;
    sheet(false);
    open.focus();
  });

  // ---- on this page: a column on a wide screen, folded above the article on a narrower one
  const toc = $(".wiki-toc");
  if (!toc) return;
  const wide = window.matchMedia("(min-width: 1200px)");
  const fold = () => { toc.open = wide.matches; };
  wide.addEventListener("change", fold);
  fold();

  const links = [...toc.querySelectorAll("a")];
  const headings = links.map((a) => {
    try { return document.getElementById(decodeURIComponent(a.hash.slice(1))); } catch { return null; }
  });
  const LINE = 120; // a heading this near the top, under the site's header, is the one being read
  function mark() {
    const bottom = window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - 2;
    let at = 0;
    headings.forEach((h, i) => { if (h && h.getBoundingClientRect().top <= LINE) at = i; });
    if (bottom && window.scrollY > 0) at = headings.length - 1;
    links.forEach((a, i) => {
      if (i === at) a.setAttribute("aria-current", "location");
      else a.removeAttribute("aria-current");
    });
    // a long list keeps the marked entry in view, without moving the page
    const link = links[at].getBoundingClientRect(), box = toc.getBoundingClientRect();
    if (link.top < box.top || link.bottom > box.bottom) toc.scrollTop += link.top - box.top - box.height / 2;
  }
  addEventListener("scroll", mark, { passive: true }); // at most once a frame, and a few headings to read
  mark();
})();
