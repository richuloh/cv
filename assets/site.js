(() => {
  const tabs = document.querySelectorAll("[data-pub-tab]");
  const panels = document.querySelectorAll("[data-pub-group]");
  tabs.forEach((tab) => {
    tab.addEventListener("click", () => {
      const target = tab.dataset.pubTab;
      tabs.forEach((button) => {
        const active = button.dataset.pubTab === target;
        button.classList.toggle("is-active", active);
        button.setAttribute("aria-pressed", String(active));
      });
      panels.forEach((panel) => {
        panel.hidden = panel.dataset.pubGroup !== target;
      });
    });
  });

  document.querySelectorAll("[data-disclosure]").forEach((trigger) => {
    trigger.addEventListener("click", () => {
      const body = trigger.nextElementSibling;
      const expanded = trigger.getAttribute("aria-expanded") === "true";
      trigger.setAttribute("aria-expanded", String(!expanded));
      if (body) body.hidden = expanded;
    });
  });

  document.querySelectorAll("[data-current-year]").forEach((node) => {
    node.textContent = String(new Date().getFullYear());
  });
})();

/* Publication charts: papers per year and impact-factor distribution.
   Data comes from the JSON block the build embeds; every label is inserted with textContent. */
(() => {
  const root = document.querySelector("[data-pub-charts]");
  const dataNode = document.getElementById("pub-data");
  if (!root || !dataNode) return;
  let works;
  try {
    works = JSON.parse(dataNode.textContent);
  } catch (error) {
    return;
  }
  if (!Array.isArray(works) || !works.length) return;

  const ko = document.documentElement.lang === "ko";
  const text = ko
    ? {
        lead: "주저자", co: "공저자", papers: (n) => `${n}편`, yearTitle: (y, n) => `${y}년 · ${n}편`,
        median: "중앙값", close: "닫기 ✕", noJif: (n) => `IF 미확인 ${n}편 제외`,
        summary: (n, m) => `IF 확인 ${n}편 · 중앙값 ${m}`, jifOf: (y) => `${y}년 JIF`, clickHint: "클릭하면 상세 정보",
      }
    : {
        lead: "First / corresponding", co: "Co-authored", papers: (n) => `${n} paper${n === 1 ? "" : "s"}`,
        yearTitle: (y, n) => `${y} · ${n} paper${n === 1 ? "" : "s"}`, median: "Median", close: "Close ✕",
        noJif: (n) => `${n} without a JIF not shown`, summary: (n, m) => `${n} papers with a JIF · median ${m}`,
        jifOf: (y) => `${y} JIF`, clickHint: "Click for details",
      };

  const NS = "http://www.w3.org/2000/svg";
  const svg = (name, attrs, parent, content) => {
    const node = document.createElementNS(NS, name);
    Object.entries(attrs || {}).forEach(([key, value]) => node.setAttribute(key, String(value)));
    if (content !== undefined) node.textContent = String(content);
    if (parent) parent.append(node);
    return node;
  };
  const el = (name, className, content) => {
    const node = document.createElement(name);
    if (className) node.className = className;
    if (content !== undefined) node.textContent = String(content);
    return node;
  };
  const seriesColor = (lead) => getComputedStyle(root).getPropertyValue(lead ? "--series-lead" : "--series-co").trim();

  /* ---- tooltip (one for both charts) ---- */
  const tip = el("div", "pub-chart-tip");
  tip.hidden = true;
  root.append(tip);
  const showTip = (heading, rows, anchor) => {
    tip.replaceChildren(el("strong", "", heading));
    rows.forEach((row) => {
      const line = el("div", "tip-row");
      if (row.color) {
        const key = el("span", "tip-key");
        key.style.background = row.color;
        line.append(key);
      }
      line.append(el("span", "", row.text));
      tip.append(line);
    });
    tip.hidden = false;
    const bounds = root.getBoundingClientRect();
    const box = anchor.getBoundingClientRect();
    const left = box.left + box.width / 2 - bounds.left - tip.offsetWidth / 2;
    tip.style.left = `${Math.max(0, Math.min(left, bounds.width - tip.offsetWidth))}px`;
    const above = box.top - bounds.top - tip.offsetHeight - 8;
    tip.style.top = `${above >= -60 ? above : box.bottom - bounds.top + 8}px`;
  };
  const hideTip = () => {
    tip.hidden = true;
  };

  /* ---- detail panel ---- */
  const detail = root.querySelector("[data-chart-detail]");
  let selected = null;
  const allMarks = [];
  const clearSelection = () => {
    if (selected) selected.classList.remove("is-selected");
    allMarks.forEach((mark) => mark.node.classList.remove("is-related"));
    selected = null;
    root.classList.remove("has-selection");
    detail.hidden = true;
    detail.replaceChildren();
  };
  const describe = (work) => {
    const parts = [work.journal, String(work.year)];
    if (work.jif !== null) parts.push(`IF ${work.jifText} (${text.jifOf(work.jifYear)})`);
    parts.push(work.lead ? (work.label ? `${text.lead} · ${work.label}` : text.lead) : text.co);
    return parts.filter(Boolean).join(" · ");
  };
  const select = (mark, heading, items) => {
    if (selected === mark) {
      clearSelection();
      return;
    }
    clearSelection();
    selected = mark;
    mark.classList.add("is-selected");
    /* the same papers stay lit in the other chart */
    allMarks.forEach((other) => other.node.classList.toggle("is-related", other.items.some((work) => items.includes(work))));
    root.classList.add("has-selection");
    const head = el("div", "pub-chart-detail-head");
    const close = el("button", "", text.close);
    close.type = "button";
    close.addEventListener("click", clearSelection);
    head.append(el("h3", "", heading), close);
    const list = el("ol");
    items.forEach((work) => {
      const item = el("li");
      const title = el("div", "detail-title");
      const dot = el("i");
      dot.style.background = seriesColor(work.lead);
      const label = work.url ? el("a", "", work.title) : el("span", "", work.title);
      if (work.url) {
        label.href = work.url;
        label.target = "_blank";
        label.rel = "noopener";
      }
      title.append(dot, label);
      item.append(title);
      if (items.length === 1 && work.authors) item.append(el("p", "detail-meta", work.authors));
      item.append(el("p", "detail-meta", describe(work)));
      list.append(item);
    });
    detail.replaceChildren(head, list);
    detail.hidden = false;
  };

  /* ---- shared mark behaviour: hover, focus, arrow keys, click ---- */
  const wireMarks = (marks) => {
    allMarks.push(...marks);
    marks.forEach((mark, index) => {
      const node = mark.node;
      node.setAttribute("tabindex", index === 0 ? "0" : "-1");
      node.setAttribute("role", "button");
      node.setAttribute("aria-label", `${mark.heading}. ${mark.rows.map((row) => row.text).join(", ")}`);
      const enter = () => {
        node.classList.add("is-hover");
        showTip(mark.heading, mark.rows, mark.anchor || node);
      };
      const leave = () => {
        node.classList.remove("is-hover");
        hideTip();
      };
      node.addEventListener("pointerenter", enter);
      node.addEventListener("pointerleave", leave);
      node.addEventListener("focus", enter);
      node.addEventListener("blur", leave);
      node.addEventListener("click", () => select(node, mark.detailHeading, mark.items));
      node.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          select(node, mark.detailHeading, mark.items);
        } else if (event.key === "ArrowRight" || event.key === "ArrowLeft") {
          event.preventDefault();
          const next = marks[(index + (event.key === "ArrowRight" ? 1 : marks.length - 1)) % marks.length].node;
          marks.forEach((other) => other.node.setAttribute("tabindex", "-1"));
          next.setAttribute("tabindex", "0");
          next.focus();
        } else if (event.key === "Escape") {
          clearSelection();
        }
      });
    });
  };

  /* ---- chart 1: stacked columns per year ---- */
  const drawYears = (host) => {
    const W = Math.max(260, Math.round(host.clientWidth)), H = 214, left = 26, right = 6, top = 20, bottom = 24;
    const years = works.map((work) => work.year);
    const first = Math.min(...years), last = Math.max(...years);
    const groups = [];
    for (let year = first; year <= last; year += 1) {
      const items = works.filter((work) => work.year === year);
      groups.push({ year, items, lead: items.filter((work) => work.lead).length, co: items.filter((work) => !work.lead).length });
    }
    const peak = Math.max(...groups.map((group) => group.items.length));
    const step = peak > 10 ? 5 : 2;
    const yMax = Math.ceil(peak / step) * step;
    const plotH = H - top - bottom, slot = (W - left - right) / groups.length, barW = Math.min(24, slot * 0.5);
    const y = (value) => top + plotH - (value / yMax) * plotH;
    const chart = svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "group", "aria-label": host.closest("figure").querySelector("strong").textContent });
    for (let tick = 0; tick <= yMax; tick += step) {
      svg("line", { class: "gridline", x1: left, x2: W - right, y1: y(tick), y2: y(tick) }, chart);
      svg("text", { x: left - 6, y: y(tick) + 4, "text-anchor": "end" }, chart, tick);
    }
    const column = (x, yTop, height, rounded, className, parent) => {
      const r = rounded ? Math.min(4, height) : 0;
      const d = `M${x},${yTop + height} V${yTop + r} Q${x},${yTop} ${x + r},${yTop} H${x + barW - r} Q${x + barW},${yTop} ${x + barW},${yTop + r} V${yTop + height} Z`;
      return svg("path", { d, class: className }, parent);
    };
    const marks = groups.map((group, index) => {
      const cx = left + slot * index + slot / 2, x = cx - barW / 2;
      const node = svg("g", { class: "mark" }, chart);
      svg("rect", { x: cx - slot / 2, y: top - 14, width: slot, height: plotH + 14 + bottom, fill: "transparent" }, node);
      const leadH = (group.lead / yMax) * plotH, coH = (group.co / yMax) * plotH;
      const gap = group.lead && group.co ? 2 : 0;
      let anchor = null;
      if (group.lead) anchor = column(x, y(group.lead), leadH, !group.co, "seg-lead", node);
      if (group.co) anchor = column(x, y(group.lead + group.co), Math.max(coH - gap, 1), true, "seg-co", node);
      const total = group.items.length;
      if (total) svg("text", { class: "value-label", x: cx, y: y(total) - 6, "text-anchor": "middle" }, node, total);
      svg("text", { x: cx, y: H - 6, "text-anchor": "middle" }, node, group.year);
      if (total) svg("rect", { class: "focus-ring", x: x - 4, y: y(total) - 4, width: barW + 8, height: (total / yMax) * plotH + 4, rx: 5 }, node);
      return {
        node, anchor, items: group.items,
        heading: text.yearTitle(group.year, total),
        detailHeading: text.yearTitle(group.year, total),
        rows: [
          { color: seriesColor(true), text: `${text.lead} ${group.lead}` },
          { color: seriesColor(false), text: `${text.co} ${group.co}` },
        ].concat(total ? [{ text: text.clickHint }] : []),
      };
    }).filter((mark) => mark.items.length);
    host.replaceChildren(chart);
    wireMarks(marks);
  };

  /* ---- chart 2: dot histogram of impact factors (bin width 1) ---- */
  const drawJif = (host) => {
    const rated = works.filter((work) => work.jif !== null).sort((a, b) => a.jif - b.jif);
    const summary = root.querySelector("[data-jif-summary]");
    if (!rated.length) {
      host.closest("figure").hidden = true;
      return;
    }
    const middle = rated.length / 2;
    const median = rated.length % 2 ? rated[Math.floor(middle)].jif : (rated[middle - 1].jif + rated[middle].jif) / 2;
    const missing = works.length - rated.length;
    if (summary) summary.textContent = text.summary(rated.length, median.toFixed(1)) + (missing ? ` · ${text.noJif(missing)}` : "");

    const bins = new Map();
    rated.forEach((work) => {
      const bin = Math.floor(work.jif);
      bins.set(bin, (bins.get(bin) || []).concat(work));
    });
    const xMax = Math.max(...bins.keys()) + 1;
    const tallest = Math.max(...[...bins.values()].map((items) => items.length));
    const W = Math.max(260, Math.round(host.clientWidth)), left = 10, right = 10, top = 22, bottom = 24, pitch = 14, radius = 5.5;
    const H = top + tallest * pitch + 6 + bottom, base = H - bottom;
    const x = (value) => left + (value / xMax) * (W - left - right);
    const chart = svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "group", "aria-label": host.closest("figure").querySelector("strong").textContent });
    svg("line", { class: "gridline", x1: left, x2: W - right, y1: base, y2: base }, chart);
    const tickStep = xMax > 10 ? 2 : 1;
    for (let tick = 0; tick <= xMax; tick += tickStep) {
      svg("line", { class: "gridline", x1: x(tick), x2: x(tick), y1: base, y2: base + 4 }, chart);
      svg("text", { x: x(tick), y: H - 6, "text-anchor": "middle" }, chart, tick);
    }
    svg("line", { class: "reference", x1: x(median), x2: x(median), y1: top - 6, y2: base }, chart);
    svg("text", { x: x(median) + 5, y: top - 9, "text-anchor": "start" }, chart, `${text.median} ${median.toFixed(1)}`);
    const marks = [];
    [...bins.keys()].sort((a, b) => a - b).forEach((bin) => {
      bins.get(bin).forEach((work, level) => {
        const cx = x(bin + 0.5), cy = base - 4 - radius - level * pitch;
        const node = svg("g", { class: "mark" }, chart);
        svg("circle", { cx, cy, r: 8, fill: "transparent" }, node);
        const dot = svg("circle", { class: `dot ${work.lead ? "seg-lead" : "seg-co"}`, cx, cy, r: radius }, node);
        svg("circle", { class: "focus-ring", cx, cy, r: radius + 2.5 }, node);
        marks.push({
          node, anchor: dot, items: [work],
          heading: `IF ${work.jifText}`,
          detailHeading: `${work.journal} · IF ${work.jifText}`,
          rows: [
            { color: seriesColor(work.lead), text: `${work.journal} · ${work.year}` },
            { text: work.title.length > 70 ? `${work.title.slice(0, 68)}…` : work.title },
          ],
        });
      });
    });
    host.replaceChildren(chart);
    wireMarks(marks);
  };

  /* Charts are drawn at the container's real pixel width so text stays 11px on any screen. */
  const draw = () => {
    clearSelection();
    hideTip();
    allMarks.length = 0;
    root.querySelectorAll("[data-chart]").forEach((host) => (host.dataset.chart === "years" ? drawYears(host) : drawJif(host)));
  };
  root.hidden = false;
  draw();
  if ("ResizeObserver" in window) {
    let width = root.clientWidth;
    let timer = 0;
    new ResizeObserver(() => {
      if (Math.abs(root.clientWidth - width) < 8) return;
      width = root.clientWidth;
      clearTimeout(timer);
      timer = setTimeout(draw, 120);
    }).observe(root);
  }
})();
