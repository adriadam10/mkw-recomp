// The open issues, asked from GitHub by the reader's browser. Titles and labels are written by anyone: text only.
(() => {
  const $ = (id) => document.getElementById(id);
  const list = $("issue-list"), state = $("issue-state"), tools = $("issue-tools"), fallback = $("issue-fallback");
  const q = $("issue-q"), labels = $("issue-labels"), more = $("issue-more");
  const API = "https://api.github.com/repos/adriadam10/mkw-recomp/issues?state=open&per_page=100&page=";
  const PAGE = 10, PAGES = 4, DAY = 86400000;
  let issues = [], limit = PAGE;

  const el = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  };

  // "3 days ago" in the page's language, without a string of our own per unit
  function age(date) {
    const days = Math.round((Date.parse(date) - Date.now()) / DAY);
    if (!Number.isFinite(days)) return date;
    const format = new Intl.RelativeTimeFormat(document.documentElement.lang || "en", { numeric: "auto" });
    if (Math.abs(days) < 30) return format.format(days, "day");
    if (Math.abs(days) < 365) return format.format(Math.round(days / 30), "month");
    return format.format(Math.round(days / 365), "year");
  }

  // one row: the title with its labels, then number, age and comments in small grey
  function row(issue) {
    const li = el("li", "issue"), title = el("p", "issue-title"), a = el("a", "", issue.title), meta = el("p", "issue-meta");
    a.href = `https://github.com/adriadam10/mkw-recomp/issues/${Number(issue.number)}`;
    a.dir = "auto";
    title.append(a, ...issue.labels.map((label) => el("span", "tag", label)));
    const time = el("time", "", age(issue.date));
    time.dateTime = issue.date;
    time.title = state.dataset.opened.replace("{d}", issue.date);
    meta.append(el("bdi", "", `#${issue.number}`), time);
    if (issue.comments > 0) meta.append(el("span", "", state.dataset.comments.replace("{n}", issue.comments)));
    li.append(title, meta);
    return li;
  }

  function draw() {
    const words = q.value.toLowerCase().split(/\s+/).filter(Boolean);
    const chosen = labels.value;
    const found = issues.filter((i) => (!chosen || i.labels.includes(chosen)) && words.every((w) => i.search.includes(w)));
    const shown = found.slice(0, limit);
    list.replaceChildren(...shown.map(row));
    more.hidden = found.length <= limit;
    state.textContent = found.length
      ? state.dataset.count.replace("{shown}", shown.length).replace("{total}", found.length)
      : state.dataset.empty;
  }

  // the labels as a select, the commonest first; a label per release would bury them (the search box finds those)
  function drawLabels() {
    const counts = new Map();
    for (const issue of issues) for (const name of issue.labels) counts.set(name, (counts.get(name) || 0) + 1);
    const sorted = [...counts].filter(([name]) => !/^v\d/.test(name))
      .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
    labels.replaceChildren(
      new Option(`${labels.dataset.all} (${issues.length})`, ""),
      ...sorted.map(([name, n]) => new Option(`${name} (${n})`, name)),
    );
    labels.hidden = !sorted.length;
  }

  async function load() {
    try {
      const cached = JSON.parse(sessionStorage.getItem("issues") || "null");
      if (Array.isArray(cached)) return cached;
    } catch { /* storage not available */ }
    const all = [];
    for (let page = 1; page <= PAGES; page++) {
      const reply = await fetch(API + page);
      if (!reply.ok) throw new Error(String(reply.status));
      const rows = await reply.json();
      all.push(...rows.filter((r) => !r.pull_request).map((r) => ({
        number: Number(r.number), title: String(r.title), comments: Number(r.comments),
        date: String(r.created_at).slice(0, 10), labels: r.labels.map((l) => String(l.name)),
      })));
      if (rows.length < 100) break;
    }
    try { sessionStorage.setItem("issues", JSON.stringify(all)); } catch { /* storage not available */ }
    return all;
  }

  state.classList.add("loading");
  load().then((rows) => {
    issues = rows.map((r) => ({ ...r, search: `#${r.number} ${r.title} ${r.labels.join(" ")}`.toLowerCase() }));
    state.classList.remove("loading");
    tools.hidden = false;
    q.addEventListener("input", () => { limit = PAGE; draw(); });
    labels.addEventListener("change", () => { limit = PAGE; draw(); });
    more.addEventListener("click", () => {
      const first = limit;
      limit += PAGE;
      draw();
      list.children[first]?.querySelector("a").focus();
    });
    drawLabels();
    draw();
  }, () => {
    state.classList.remove("loading");
    state.textContent = state.dataset.failed;
    fallback.hidden = false;
  });
})();
