// Help shows one topic at a time, the changelog a few releases at a time. Without this file everything is visible.
(() => {
  const $ = (s, root = document) => root.querySelector(s);
  const $$ = (s, root = document) => [...root.querySelectorAll(s)];
  const target = () => location.hash && document.getElementById(location.hash.slice(1));
  const reveals = [];

  // ---- help: a link (a select on a phone) picks a topic, the search looks through all of them
  const q = $("#q"), topics = $$(".topic"), links = $$(".topic-link"), picker = $("#topic-select");
  if (q && topics.length) {
    let current = topics[0];
    const count = $("#q-count"), none = $("#q-none");

    const draw = () => {
      const words = q.value.toLowerCase().split(/\s+/).filter(Boolean);
      let shown = 0;
      for (const topic of topics) {
        for (const d of $$("details", topic)) {
          const text = d.textContent.toLowerCase();
          d.hidden = !words.every((w) => text.includes(w));
          if (!d.hidden) shown++;
          d.open = words.length > 0 ? !d.hidden && q.value.length > 3 && shown <= 3 : d.open;
        }
        topic.hidden = words.length ? !$("details:not([hidden])", topic) : topic !== current;
      }
      for (const link of links) {
        if (!words.length && link.hash === `#${current.id}`) link.setAttribute("aria-current", "true");
        else link.removeAttribute("aria-current");
      }
      picker.value = current.id;
      count.textContent = words.length && shown ? count.dataset.template.replace("{n}", shown) : "";
      none.hidden = !words.length || shown > 0;
    };

    const choose = (topic) => {
      current = topic;
      q.value = "";
      draw();
    };
    const pick = (id) => {
      history.replaceState(null, "", `#${id}`);
      choose(document.getElementById(id));
    };

    q.addEventListener("input", () => {
      if (!q.value) for (const d of $$(".topic details")) d.open = false;
      draw();
    });
    for (const link of links) {
      link.addEventListener("click", (e) => {
        e.preventDefault();
        pick(link.hash.slice(1));
      });
    }
    picker.addEventListener("change", () => pick(picker.value));
    reveals.push((el) => { const topic = el.closest(".topic"); if (topic) choose(topic); });
    draw();
  }

  // ---- changelog: older releases a few at a time
  const older = $$(".timeline > li"), button = $("#log-more");
  if (button) {
    const FIRST = 4, STEP = 6;
    let limit = FIRST;
    const draw = () => {
      older.forEach((li, i) => { li.hidden = i >= limit; });
      button.hidden = limit >= older.length;
    };
    button.addEventListener("click", () => {
      const first = limit;
      limit += STEP;
      draw();
      $("summary", older[first])?.focus();
    });
    reveals.push((el) => {
      const index = older.indexOf(el.closest(".timeline > li"));
      if (index >= limit) { limit = index + 1; draw(); }
    });
    draw();
  }

  // an address with #id brings what it names into view; site.js has already opened it
  function reveal() {
    const el = target();
    if (!el) return;
    for (const bring of reveals) bring(el);
    el.scrollIntoView();
  }
  addEventListener("hashchange", reveal);
  reveal();
})();
