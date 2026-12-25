// Search, sort and category for the mod list. Every row is already in the page: this only hides and reorders them.
// Until something is asked for, only the most liked show; matches then come a step at a time.
// The choice is kept in the address (?q=, ?sort=, ?category=), so that it can be shared and survives "back".
(() => {
  const root = document.querySelector("[data-mods]");
  if (!root) return;
  const search = root.querySelector("[data-q]");
  const sort = root.querySelector("[data-sort]");
  const category = root.querySelector("[data-category]");
  const count = root.querySelector("[data-count]");
  const none = root.querySelector("[data-none]");
  const more = root.querySelector("[data-more]");
  const list = root.querySelector(".mod-rows");
  if (!search || !sort || !category || !count || !none || !more || !list) return;

  const cards = [...list.children];
  const featured = Number(root.dataset.featured) || cards.length;
  const step = Number(root.dataset.step) || cards.length;
  const number = (card, key) => Number(card.dataset[key]) || 0;
  // data-order is the newest-first order: it settles equal values
  const BY = {
    new: (a, b) => number(a, "order") - number(b, "order"),
    likes: (a, b) => number(b, "likes") - number(a, "likes") || BY.new(a, b),
    views: (a, b) => number(b, "views") - number(a, "views") || BY.new(a, b),
  };
  // accents do not decide whether a name matches
  const fold = (text) => text.normalize("NFD").replace(/\p{Mn}/gu, "").toLowerCase();
  const found = new Map(cards.map((card) => [card, fold(card.dataset.find || "")]));
  let added = 0; // how many cards "Show more" has asked for

  const asked = new URLSearchParams(location.search);
  const known = (select, value) => [...select.options].some((option) => option.value === value);
  search.value = asked.get("q") || "";
  if (known(sort, asked.get("sort"))) sort.value = asked.get("sort");
  if (known(category, asked.get("category"))) category.value = asked.get("category");

  function keep() {
    const url = new URL(location.href);
    const values = { q: search.value.trim(), sort: sort.value === "likes" ? "" : sort.value, category: category.value };
    for (const [key, value] of Object.entries(values)) {
      if (value) url.searchParams.set(key, value);
      else url.searchParams.delete(key);
    }
    try {
      history.replaceState(history.state, "", url);
    } catch {
      // a page opened from a file cannot rewrite its address: the list works without it
    }
  }

  function show() {
    const terms = fold(search.value).split(/\s+/).filter(Boolean);
    const browsing = terms.length > 0 || category.value !== "" || sort.value !== "likes";
    const limit = (browsing ? step : featured) + added;
    let matched = 0;
    for (const card of list.children) {
      const on = (!category.value || card.dataset.category === category.value)
        && terms.every((term) => found.get(card).includes(term));
      card.hidden = !on || matched >= limit;
      if (on) matched += 1;
    }
    const template = (browsing ? count.dataset.template : count.dataset.featuredTemplate) || "{n}";
    count.textContent = template
      .replace("{n}", String(browsing ? matched : Math.min(matched, limit)))
      .replace("{total}", String(cards.length));
    none.hidden = matched > 0;
    more.hidden = matched <= limit;
    root.dataset.ready = "";
  }

  function order() {
    list.append(...[...cards].sort(BY[sort.value] || BY.likes));
  }

  function restart() {
    added = 0;
    show();
    keep();
  }

  search.addEventListener("input", restart);
  category.addEventListener("change", restart);
  sort.addEventListener("change", () => { order(); restart(); });
  more.addEventListener("click", () => {
    const before = [...list.children].filter((card) => !card.hidden).length;
    added += step;
    show();
    // the keyboard goes on from the first new card, also when the button has just gone
    const next = [...list.children].filter((card) => !card.hidden)[before];
    next?.querySelector("a")?.focus({ preventScroll: true });
  });
  order();
  show();
})();
