(() => {
  if (window.top !== window) return;

  const KEYS = [" ", "PageDown", "PageUp", "ArrowRight", "ArrowLeft", "r", "к", "Escape"];
  window.addEventListener(
    "keydown",
    (event) => {
      if (!KEYS.includes(event.key)) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      if (!event.repeat && window.demoKey) window.demoKey(event.key);
    },
    true
  );

  const CSS = `
    #demo-layer { position: fixed; inset: 0; z-index: 2147483647; pointer-events: none;
      font-family: Inter, system-ui, sans-serif; color: #fff; }
    #demo-bar { position: absolute; left: 50%; bottom: 2.4vh; transform: translateX(-50%); display: flex;
      align-items: center; gap: 1.2vw; width: max-content; max-width: 94vw; padding: 1.5vh 1.6vw;
      background: rgba(11, 27, 51, .95); border-radius: 1vw; box-shadow: 0 .8vh 3vh rgba(0, 0, 0, .35); }
    #demo-chip { white-space: nowrap; padding: .7vh .9vw; border-radius: .6vw; background: #2458d6;
      font-size: 1.6vw; font-weight: 700; }
    #demo-text { font-size: 1.9vw; font-weight: 600; line-height: 1.25; }
    #demo-cursor { position: absolute; width: 3vw; height: 3vw; transition: left .8s cubic-bezier(.45, 0, .25, 1), top .8s cubic-bezier(.45, 0, .25, 1);
      filter: drop-shadow(0 .3vh .5vh rgba(0, 0, 0, .45)); }
    #demo-ring { position: absolute; width: 5vw; height: 5vw; margin: -2.5vw 0 0 -2.5vw; border-radius: 50%;
      border: .35vw solid #2458d6; opacity: 0; }
    #demo-ring.on { animation: demo-ring .5s ease-out; }
    @keyframes demo-ring { from { transform: scale(.2); opacity: 1; } to { transform: scale(1); opacity: 0; } }
    #demo-card { position: absolute; inset: 0; display: none; flex-direction: column; align-items: center;
      justify-content: center; gap: 2.4vh; padding: 4vh 5vw 14vh; background: #0b1b33; text-align: center; }
    #demo-card h1 { margin: 0; color: #fff; font-size: 4vw; line-height: 1.15; }
    #demo-card p { margin: 0; color: #c8d6f0; font-size: 1.8vw; line-height: 1.35; }
    #demo-card img { max-height: 76vh; max-width: 90vw; background: #fff; border-radius: .5vw; }
    #demo-card table { width: 90vw; border-collapse: collapse; text-align: left; table-layout: fixed; }
    #demo-card th, #demo-card td { padding: 1.4vh 1vw; border: 1px solid #33507f; vertical-align: top;
      font-size: 1.6vw; color: #fff; overflow-wrap: anywhere; }
    #demo-card th { width: 17vw; color: #c8d6f0; font-weight: 600; background: #13284a; }
    #demo-card td.cipher { font-family: Menlo, Consolas, monospace; font-size: 1.35vw; color: #ffd166; }
    #demo-pause { position: absolute; top: 2vh; left: 50%; transform: translateX(-50%); display: none;
      padding: 1vh 1.4vw; border-radius: .6vw; background: #b23b00; font-size: 1.8vw; font-weight: 700; }
    #demo-hint { position: absolute; top: 2vh; left: 50%; transform: translateX(-50%); display: none;
      white-space: nowrap; padding: .8vh 1.1vw; border-radius: .6vw; background: rgba(11, 27, 51, .9);
      font-size: 1.3vw; font-weight: 600; }
    .demo-tight .ledger th, .demo-tight .ledger td { padding-right: 6px !important; }
    .demo-tight .row-actions { flex-direction: column; align-items: stretch; }
  `;
  const CURSOR = '<svg viewBox="0 0 24 24" width="100%" height="100%"><path d="M4 2l16 11-7 1 4 7-3 1.500-4-7-6 5z" '
    + 'fill="#fff" stroke="#0b1b33" stroke-width="1.600" stroke-linejoin="round"/></svg>';

  const stored = () => JSON.parse(sessionStorage.getItem("demo") || "{}");
  const store = (patch) => sessionStorage.setItem("demo", JSON.stringify({ ...stored(), ...patch }));
  const el = (id) => document.getElementById(id);
  const node = (tag, text, cls) => {
    const item = document.createElement(tag);
    if (text !== undefined) item.textContent = text;
    if (cls) item.className = cls;
    return item;
  };

  function draw() {
    if (!el("demo-layer")) return;
    const state = stored();
    el("demo-bar").style.display = state.chip ? "flex" : "none";
    el("demo-chip").textContent = state.chip || "";
    el("demo-text").textContent = state.text || "";
    el("demo-pause").style.display = state.paused ? "block" : "none";
    el("demo-hint").style.display = state.hint ? "block" : "none";
    const cursor = el("demo-cursor");
    cursor.style.left = (state.x ?? innerWidth / 2) + "px";
    cursor.style.top = (state.y ?? innerHeight / 2) + "px";
    const card = el("demo-card");
    card.replaceChildren();
    card.style.display = state.card ? "flex" : "none";
    cursor.style.display = state.card ? "none" : "block";
    if (!state.card) return;
    const { title, lines, rows, image } = state.card;
    if (title) card.append(node("h1", title));
    if (image) {
      const img = node("img");
      img.src = image;
      card.append(img);
    }
    if (rows) {
      const table = node("table");
      for (const [name, value, cipher] of rows) {
        const tr = node("tr");
        tr.append(node("th", name), node("td", value, cipher ? "cipher" : ""));
        table.append(tr);
      }
      card.append(table);
    }
    for (const line of lines || []) card.append(node("p", line));
  }

  const overflows = () => document.documentElement.scrollWidth > innerWidth + 2
    || [...document.body.querySelectorAll("*")].some((item) => item.scrollWidth > item.clientWidth + 2
      && /auto|scroll/.test(getComputedStyle(item).overflowX));

  // The site lays a page out for the real window width, so enlarging it can push a table off the side:
  // such a page is packed tighter and, if that is not enough, enlarged less.
  function fit() {
    let zoom = Math.min(2, Math.max(1, innerWidth / 1150));
    document.body.classList.remove("demo-tight");
    document.body.style.zoom = zoom;
    if (!overflows()) return;
    document.body.classList.add("demo-tight");
    while (zoom > 1 && overflows()) {
      zoom = Math.max(1, zoom - 0.025);
      document.body.style.zoom = zoom;
    }
  }

  function boot() {
    if (el("demo-layer")) return;
    document.body.style.paddingBottom = "16vh"; // lets the last block scroll above the caption
    const style = node("style", CSS);
    const layer = node("div");
    layer.id = "demo-layer";
    layer.innerHTML = '<div id="demo-card"></div><div id="demo-bar"><span id="demo-chip"></span>'
      + '<span id="demo-text"></span></div><div id="demo-pause">Пауза</div>'
      + '<div id="demo-hint">Пробел: начать</div>'
      + '<div id="demo-ring"></div><div id="demo-cursor">' + CURSOR + "</div>";
    document.documentElement.append(style, layer);
    fit();
    draw();
    addEventListener("load", fit);
    addEventListener("resize", fit);
    document.addEventListener("htmx:afterSettle", fit);
  }

  window.demo = {
    set(patch) {
      store(patch);
      draw();
    },
    ring(x, y) {
      const ring = el("demo-ring");
      ring.style.left = x + "px";
      ring.style.top = y + "px";
      ring.classList.remove("on");
      void ring.offsetWidth;
      ring.classList.add("on");
    },
  };

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot);
  else boot();
})();
