// The performance page: average and 1% low per part of the machine and release (one axis, frames per second), and the
// single runs.
(() => {
  const json = (id) => JSON.parse(document.getElementById(id).textContent);
  const parts = json("parts"), recent = json("recent"), runs = json("run-data");
  const locale = `${document.documentElement.lang}-u-nu-latn`;
  const num = (v) => (v == null ? "–" : v.toLocaleString(locale));
  const times = (v) => (v == null ? "–" : `${v.toLocaleString(locale, { minimumFractionDigits: 2 })}x`);
  const el = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  };
  const share = (v) => (v == null ? "–" : `${num(v)}%`);
  const chart = document.getElementById("chart"), tableBox = document.getElementById("card-table");
  const filter = document.getElementById("card-filter"), sort = document.getElementById("card-sort");
  const view = document.getElementById("card-view");
  const by = document.getElementById("card-by"), release = document.getElementById("card-release");
  const names = chart.dataset;
  const top = Math.max(60, ...Object.values(parts).flatMap((p) => Object.values(p).flat()).map((c) => Math.max(c.fps || 0, c.low || 0)));
  const at = (v) => `${(100 * v) / top}%`;
  const tip = el("div", "tip");
  tip.hidden = true;
  document.body.append(tip);

  function show(row, card, x, y) {
    tip.textContent = `${card.name}${card.from ? ` (${card.from})` : ""}\n${names.avg}: ${num(card.fps)} fps\n${names.low}: ${num(card.low)} fps\n${names.speed}: ${times(card.speed)}\n${names.logs}: ${card.logs}\n${names.reviews}: ${num(card.reviews)}\n${names.problems}: ${share(card.problems)}`;
    tip.hidden = false;
    tip.style.left = `${Math.min(x + 14, innerWidth - tip.offsetWidth - 8)}px`;
    tip.style.top = `${Math.min(y + 14, innerHeight - tip.offsetHeight - 8)}px`;
  }

  function picked() {
    const words = filter.value.toLowerCase().trim();
    const key = sort.value;
    return (parts[by.value][release.value] || [])
      .filter((c) => c.name.toLowerCase().includes(words))
      .sort((a, b) => (key === "name" ? a.name.localeCompare(b.name, undefined, { numeric: true })
        : (b[key] ?? -1) - (a[key] ?? -1) || a.name.localeCompare(b.name)));
  }

  // a release none of the parts has enough logs in cannot be chosen
  function offer() {
    for (const o of release.options) {
      o.disabled = !parts[by.value][o.value];
      o.dataset.name ||= o.textContent;
      o.textContent = o.disabled ? `${o.dataset.name} (${release.dataset.few})` : o.dataset.name;
    }
    if (release.selectedOptions[0]?.disabled) release.value = "recent";
  }

  function drawCards() {
    const list = picked();
    chart.replaceChildren();
    for (const card of list) {
      const row = el("div", "chart-row");
      row.tabIndex = 0;
      row.setAttribute("role", "img");
      row.setAttribute("aria-label", `${card.name}${card.from ? ` (${card.from})` : ""}: ${names.avg} ${card.fps} fps, ${names.low} ${card.low} fps`);
      const track = el("div", "track");
      for (const line of [30, 60]) {
        const grid = el("span", "grid");
        grid.style.left = at(line);
        track.append(grid);
      }
      if (card.fps != null) {
        const bar = el("span", "bar");
        bar.style.width = at(card.fps);
        track.append(bar);
      }
      if (card.low != null) {
        const mark = el("span", "mark");
        mark.style.left = at(card.low);
        track.append(mark);
      }
      const name = el("span", "name", card.name);
      const logs = names.count.replace("{n}", num(card.logs));
      name.append(el("small", "", card.from ? `${card.from} · ${logs}` : logs));
      row.append(name, track, el("span", "value", num(card.fps)));
      row.addEventListener("pointermove", (e) => show(row, card, e.clientX, e.clientY));
      row.addEventListener("focus", () => { const r = row.getBoundingClientRect(); show(row, card, r.left + 200, r.bottom); });
      row.addEventListener("pointerleave", () => { tip.hidden = true; });
      row.addEventListener("blur", () => { tip.hidden = true; });
      chart.append(row);
    }
    if (list.length) {
      const axis = el("div", "axis"), ticks = el("div");
      for (const v of [0, 30, 60]) {
        const t = el("span", "", `${v} fps`);
        t.style.left = at(v);
        ticks.append(t);
      }
      axis.append(ticks);
      chart.append(axis);
    }
    const table = el("table"), head = el("tr"), body = el("tbody");
    for (const h of [by.selectedOptions[0].textContent, names.avg, names.low, names.speed, names.logs, names.reviews, names.problems, names.releases]) head.append(el("th", "", h));
    for (const c of list) {
      const tr = el("tr");
      for (const v of [c.name, num(c.fps), num(c.low), times(c.speed), c.logs, num(c.reviews), share(c.problems), c.from || release.selectedOptions[0].textContent]) tr.append(el("td", "", v));
      body.append(tr);
    }
    const thead = el("thead");
    thead.append(head);
    table.append(thead, body);
    tableBox.replaceChildren(table);
  }

  view.addEventListener("click", () => {
    const table = view.getAttribute("aria-pressed") !== "true";
    view.setAttribute("aria-pressed", String(table));
    view.textContent = table ? view.dataset.chart : view.dataset.table;
    chart.hidden = table;
    document.querySelector(".legend").hidden = table;
    tableBox.hidden = !table;
  });
  filter.addEventListener("input", drawCards);
  sort.addEventListener("change", drawCards);
  release.addEventListener("change", drawCards);
  by.addEventListener("change", () => { filter.value = ""; offer(); drawCards(); });
  addEventListener("scroll", () => { tip.hidden = true; }, { passive: true });
  offer();
  drawCards();

  // ---- the players' reports, release by release; the bar is the share that reported a problem
  document.querySelector("#releases tbody").replaceChildren(...json("release-data").map((r) => {
    const tr = el("tr");
    const problems = el("td", "meter", share(r.problems));
    problems.style.setProperty("--share", `${r.problems ?? 0}%`);
    tr.append(el("td", "", r.version), el("td", "", num(r.reviews)), problems,
      ...[num(r.logs), times(r.speed), num(r.fps), num(r.low)].map((c) => el("td", "", c)));
    return tr;
  }));

  // ---- the single runs
  const selects = { version: document.getElementById("f-version"), gpu: document.getElementById("f-gpu"), os: document.getElementById("f-os"), lines: document.getElementById("f-lines") };
  const body = document.querySelector("#runs tbody"), count = document.getElementById("run-count");
  const systems = Object.fromEntries([...selects.os.options].map((o) => [o.value, o.value ? o.textContent : ""]));

  function drawRuns() {
    const list = runs.filter((r) => Object.entries(selects).every(([k, s]) => !s.value || String(r[k]) === s.value
      || (s.value === "recent" && recent.includes(r.version))));
    body.replaceChildren(...list.map((r) => {
      const tr = el("tr");
      const cells = [r.gpu, r.cpu || "–", r.ram == null ? "–" : `${num(r.ram)} GB`, systems[r.os] || r.os || "–",
        r.lines || "–", r.version, times(r.speed), num(r.fps), num(r.low)];
      tr.append(...cells.map((c) => el("td", "", c)));
      return tr;
    }));
    count.textContent = list.length ? count.dataset.template.replace("{n}", list.length) : count.dataset.none;
  }
  Object.values(selects).forEach((s) => s.addEventListener("change", drawRuns));
  drawRuns();
})();
