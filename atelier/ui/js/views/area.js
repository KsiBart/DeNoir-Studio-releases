// "Edit area…" on an image result: mark a part of the picture and say what it should become, or remove what is there.
// Everything outside the mark stays the original's, pixel for pixel (engines/area.py). Like Extend, the panel takes the
// result toolbar's place under the picture while the composer waits; the picture above becomes the thing you paint on.
//
// Marking: Brush, Lasso, Box, and Object (a click finds the whole thing; needs the Select objects model). ⌥ takes away
// instead of adding. Background marks everything but the subject at once (the background remover's model). [ ] brush size, ⌘Z / ⇧⌘Z, pinch or ⌘-scroll zooms at the pointer, two fingers (or space-drag) move.
// The text field keeps the focus while you paint, so you can mark, type and press ↩ without going back to it.

import { api, jobsOf, state, subscribe } from "../store.js";
import { button, modelName, queueLine, rovingFocus } from "../kit.js";
import { h, mediaUrl, toast, wholeUrl } from "../ui.js";

const LONGEST = 2048; // the mask's longer side: enough for a soft edge on any picture, quick to paint on
const FIRST_GUESS = 8; // seconds for one edit before any ran here
const TOOLS = [["object", "Object", "Click a thing to mark it, click it again to mark more of it"], ["brush", "Brush", "Paint over it"], ["lasso", "Lasso", "Draw around it"], ["box", "Box", "Drag a box over it"]];

// the image models that can edit an area, the quickest first: it is also the one whose edges blend best (STATUS.md, 2026-12-31)
const painters = () => state.models.filter((m) => m.kind === "image" && m.features?.includes("area")).sort((a, b) => (a.seconds?.full ?? 99) - (b.seconds?.full ?? 99));
// what does a removal: a model that needs no name for what is marked, else any (then the text field has to name it)
const painter = (remove) => { const l = painters().filter((m) => m.status.state === "installed"); return (remove && l.find((m) => m.features.includes("area_remove"))) || l[0]; };
const named = (m) => m && !m.features.includes("area_remove"); // it has to be told what to remove
const finder = () => state.models.find((m) => m.kind === "select");
const remover = () => state.models.find((m) => m.kind === "remove_background");

function about(count, model) { // this model's own changes: a removal runs on another, slower one
  const runs = jobsOf("image").filter((j) => j.params.area && !j.params.area.remove && j.model === model && j.state === "done" && j.started && j.finished).slice(0, 5);
  const s = count * (runs.length ? runs.reduce((t, j) => t + (j.finished - j.started) / Math.max(1, j.outputs.length), 0) / runs.length : FIRST_GUESS);
  return s < 60 ? `about ${Math.max(5, Math.round(s / 5) * 5)} s` : `about ${Math.round(s / 60)} min`;
}

let current = null; // the open editor, one at a time: {close}
let last = { tool: null, size: 0.06, count: 1 }; // kept for the next picture, in this window

export function areaButton(job, index = 0) {
  const btn = button("secondary", "Edit area…", { icon: "area", title: "Mark a part of the picture and change or remove it: the rest stays as it is",
    attrs: { "aria-haspopup": "dialog", "aria-expanded": "false", "data-act": "area" } });
  btn.addEventListener("click", (e) => { e.stopPropagation(); current?.btn === btn ? current.close(true) : open(job, index, btn); });
  btn.openFrom = (from) => open(job, index, from); // from a ⋯ item
  return btn;
}

function open(job, index, btn) {
  current?.close(false);
  const preview = btn.closest(".g-info")?.querySelector(".g-pv"); // Gallery's Info has no room to paint: the same picture opened large has
  if (preview) { preview.click(); return document.querySelector(".lightbox [data-act='area']")?.click(); }
  const url = wholeUrl(mediaUrl(job.outputs[index]));
  const bar = btn.closest(".canvas .result-bar"), box = btn.closest(".lightbox");
  const target = box?.querySelector(".media") || btn.closest(".canvas")?.querySelector(".stage");
  if (!target) return;

  // ---- the mark: a list of steps, drawn again after an undo --------------------------------------------------------
  let steps = [], undone = [], draft = null; // draft: the stroke, loop or box being drawn
  let tool = last.tool || (finder()?.status.state === "installed" ? "object" : "brush"), size = last.size, count = last.count;
  let view = { k: 1, x: 0, y: 0 }, spaceDown = false, finding = 0, asked = 0, looking = Promise.resolve(), upload = null, natural = null;
  const mask = document.createElement("canvas"), mx = mask.getContext("2d", { willReadFrequently: true });
  const paint = h("canvas", { class: "area-paint", "aria-hidden": "true" }), px = paint.getContext("2d");
  const ring = h("i", { class: "area-ring", hidden: true });
  const pic = h("img", { src: url, alt: "", draggable: false });
  const frame = h("div", { class: "frame" }, pic, paint);
  const board = h("div", { class: "area-board", role: "application", "aria-label": "Picture to mark. Drag to mark the part to change." }, frame, ring);

  const shape = (c, s) => {
    c.globalCompositeOperation = s.off ? "destination-out" : "source-over";
    c.fillStyle = c.strokeStyle = "#fff";
    if (s.kind === "brush") {
      c.lineWidth = s.size; c.lineCap = c.lineJoin = "round";
      c.beginPath();
      s.at.forEach(([x, y], i) => (i ? c.lineTo(x, y) : c.moveTo(x, y)));
      if (s.at.length === 1) c.lineTo(s.at[0][0] + 0.01, s.at[0][1]);
      c.stroke();
    } else if (s.kind === "lasso") {
      c.beginPath();
      s.at.forEach(([x, y], i) => (i ? c.lineTo(x, y) : c.moveTo(x, y)));
      c.closePath();
      c.fill();
    } else if (s.kind === "box") {
      const [[a, b], [x, y]] = [s.at[0], s.at.at(-1)];
      c.fillRect(Math.min(a, x), Math.min(b, y), Math.abs(x - a), Math.abs(y - b));
    } else if (s.kind === "background") { // takes the place of what was marked
      c.clearRect(0, 0, mask.width, mask.height);
      c.drawImage(s.mask, 0, 0, mask.width, mask.height);
    } else if (s.kind === "object") c.drawImage(s.mask, 0, 0, mask.width, mask.height);
    else if (s.kind === "invert") {
      c.globalCompositeOperation = "source-out"; // white everywhere the mark is not
      c.fillRect(0, 0, mask.width, mask.height);
    } else if (s.kind === "clear") c.clearRect(0, 0, mask.width, mask.height);
    c.globalCompositeOperation = "source-over";
  };
  const show = () => { // the mark so far plus the draft, tinted
    px.clearRect(0, 0, paint.width, paint.height);
    px.drawImage(mask, 0, 0);
    if (draft) shape(px, draft);
    px.globalCompositeOperation = "source-in";
    px.fillStyle = "#ec4899"; // --keep-ring: seen on dark and light pictures; the CSS adds a white edge
    px.fillRect(0, 0, paint.width, paint.height);
    px.globalCompositeOperation = "source-over";
  };
  const replay = () => { mx.clearRect(0, 0, mask.width, mask.height); steps.forEach((s) => shape(mx, s)); };
  const marked = () => { // anything left? looked up on a small copy
    if (!steps.length) return false;
    const c = document.createElement("canvas");
    c.width = c.height = 64;
    const x = c.getContext("2d");
    x.drawImage(mask, 0, 0, 64, 64);
    return x.getImageData(0, 0, 64, 64).data.some((v, i) => i % 4 === 3 && v > 8);
  };
  const add = (s) => { steps.push(s); undone = []; shape(mx, s); show(); render(); };
  const unask = () => { asked++; finding = 0; board.classList.remove("finding"); }; // what is still being looked up is no longer wanted
  const undo = () => { if (finding) { unask(); render(); } else if (steps.length) { undone.push(steps.pop()); replay(); show(); render(); } };
  const redo = () => { if (undone.length) { const s = undone.pop(); steps.push(s); shape(mx, s); show(); render(); } };

  // ---- pointer: draw, move, zoom ------------------------------------------------------------------------------------
  const spot = (e) => { const r = paint.getBoundingClientRect(); return [((e.clientX - r.left) / r.width) * mask.width, ((e.clientY - r.top) / r.height) * mask.height]; };
  const brush = () => size * Math.max(mask.width, mask.height);
  const cursor = (e) => {
    const on = tool === "brush" && !spaceDown && natural;
    ring.hidden = !on;
    if (!on) return;
    const d = brush() * (paint.getBoundingClientRect().width / mask.width), b = board.getBoundingClientRect();
    Object.assign(ring.style, { width: `${d}px`, height: `${d}px`, left: `${e.clientX - b.left - d / 2}px`, top: `${e.clientY - b.top - d / 2}px` });
    ring.classList.toggle("off", e.altKey);
  };
  const move = (dx, dy) => { view.x += dx; view.y += dy; place(); };
  const zoom = (k, cx, cy) => { // the point under the pointer stays under it
    const b = board.getBoundingClientRect(), x = cx - b.left - b.width / 2, y = cy - b.top - b.height / 2, to = Math.min(8, Math.max(1, view.k * k)), f = to / view.k;
    view = to === 1 ? { k: 1, x: 0, y: 0 } : { k: to, x: x - (x - view.x) * f, y: y - (y - view.y) * f };
    place();
  };
  let hold = null; // the pointer that draws or moves
  board.addEventListener("pointerdown", (e) => {
    e.preventDefault(); // the text field keeps the focus
    if (e.button || !natural || hold) return;
    board.setPointerCapture(e.pointerId);
    hold = { id: e.pointerId, pan: spaceDown, x: e.clientX, y: e.clientY };
    if (hold.pan) return board.classList.add("moving");
    if (tool === "object") return;
    draft = { kind: tool, off: e.altKey, size: brush(), at: [spot(e)] };
    show();
  });
  board.addEventListener("pointermove", (e) => {
    cursor(e);
    if (hold?.id !== e.pointerId) return;
    if (hold.pan) { move(e.clientX - hold.x, e.clientY - hold.y); hold.x = e.clientX; hold.y = e.clientY; return; }
    if (!draft) return;
    draft.at.push(...(e.getCoalescedEvents?.() || []).map(spot), spot(e));
    show();
  });
  const release = (e) => {
    if (hold?.id !== e.pointerId) return;
    const { pan } = hold, s = draft;
    hold = draft = null;
    board.classList.remove("moving");
    if (pan) return;
    if (e.type === "pointercancel") return show();
    if (tool === "object") return pick(spot(e), e.altKey);
    if (s && (s.kind === "brush" || s.at.length > 2)) add(s); else show();
  };
  board.addEventListener("pointerup", release);
  board.addEventListener("pointercancel", release);
  board.addEventListener("pointerleave", () => (ring.hidden = true));
  let pinch = 1;
  board.addEventListener("wheel", (e) => {
    e.preventDefault();
    if (e.ctrlKey || e.metaKey) zoom(Math.exp(-e.deltaY * 0.01), e.clientX, e.clientY); // a trackpad pinch arrives as ctrl + wheel
    else if (view.k > 1) move(-e.deltaX, -e.deltaY);
  }, { passive: false });
  // WebKit (the app's own window) sends a pinch as gestures and no wheel, as long as they are taken here (seen 2026-12-31)
  board.addEventListener("gesturestart", (e) => { e.preventDefault(); pinch = 1; });
  board.addEventListener("gesturechange", (e) => { e.preventDefault(); zoom(e.scale / pinch, e.clientX, e.clientY); pinch = e.scale; });

  const uploaded = () => (upload ||= api.useResult(job.id, index).then((r) => r.name, (e) => { upload = null; throw e; }));
  const pick = async ([x, y], off) => { // a click on a thing: its outline comes back as a mask
    if (x < 0 || y < 0 || x >= mask.width || y >= mask.height) return;
    await found("object", off, { x: x / mask.width, y: y / mask.height });
  };
  const behind = () => { if (offer(remover(), "Brush over it meanwhile.")) return found("background", false, { background: true }); };
  const found = (kind, off, at) => { // one after the other, in the order clicked: a second click doesn't lose the first
    const n = asked;
    finding++;
    board.classList.add("finding");
    render();
    return (looking = looking.then(() => n === asked && box0.isConnected && outline(kind, off, at, n)).then(() => {
      if (n !== asked || --finding) return; // cancelled: no longer counted
      board.classList.remove("finding");
      render();
    }));
  };
  const at1 = document.createElement("canvas").getContext("2d", { willReadFrequently: true });
  const covers = (s, { x, y }) => { at1.canvas.width = at1.canvas.height = 1; at1.drawImage(s.mask, -Math.floor(x * s.mask.naturalWidth), -Math.floor(y * s.mask.naturalHeight)); return at1.getImageData(0, 0, 1, 1).data[3] > 127; };
  const grows = (im, was) => { // does it mark clearly more than there is already, measured by the thing clicked (`was`)? on a small copy, as marked()
    const x = document.createElement("canvas").getContext("2d", { willReadFrequently: true }), n = 256, sum = () => x.getImageData(0, 0, n, n).data.reduce((a, v, i) => (i % 4 === 3 ? a + v : a), 0);
    x.canvas.width = x.canvas.height = n;
    x.drawImage(was, 0, 0, n, n);
    const thing = sum();
    x.clearRect(0, 0, n, n);
    x.drawImage(mask, 0, 0, n, n);
    const had = sum();
    x.drawImage(im, 0, 0, n, n);
    return sum() - had > thing * 0.05;
  };
  const outline = async (kind, off, at, n) => {
    const s = steps.at(-1); // a click on what the last click marked: the larger thing it belongs to (the seat, then the armchair)
    if (kind === "object" && !off && s?.kind === "object" && !s.off && covers(s, at)) {
      if (s.at.wider === 2) return;
      at = { ...s.at, wider: (s.at.wider || 0) + 1 };
    }
    try {
      const { mask: name } = await api.findObject(await uploaded(), at);
      localStorage.setItem(`used-${(at.background ? remover() : finder())?.id}`, Date.now() / 1000); // no job says so: Models' "used 5 min ago"
      const im = await load(`/uploads/${encodeURIComponent(name)}`);
      if (n !== asked || !box0.isConnected) return; // Clear or an undo since: no longer wanted
      if (at.wider && !grows(im, s.mask)) return toast("That is all of it. Click beside it to add more, or use the brush.");
      add({ kind, off, at, mask: im });
    } catch (e) { toast(e.message, true); }
  };

  // ---- the panel ----------------------------------------------------------------------------------------------------
  const prompt = h("input", { type: "text", placeholder: "What should be there: a red scarf…", "aria-label": "What the marked area should show", autocomplete: "off", value: "", oninput: () => render() });
  const note = h("p", { class: "make-why pop-note", "aria-live": "polite" });
  const go = button("primary", "Change", { kbd: "↩", onClick: () => start(false) });
  const erase = button("secondary", "Remove it", { icon: "erase", title: "Remove what is marked and show the background behind it. Mark its shadow too, or it stays", onClick: () => start(true) });
  const cancel = button("quiet", "Cancel", { kbd: "esc", onClick: () => close(true) });
  const tools = h("div", { class: "seg area-tools", role: "radiogroup", "aria-label": "Mark with" });
  const range = h("input", { type: "range", min: 1, max: 25, step: 0.5, value: size * 100, "aria-label": "Brush size", title: "Brush size ([ and ])", oninput: () => { last.size = size = range.value / 100; } });
  const sizer = h("label", { class: "area-size" }, h("i", { class: "dot small" }), range, h("i", { class: "dot" }));
  const bt = (ic, title, run, kbd) => button("quiet", "", { icon: ic, title, compact: true, onClick: () => { run(); prompt.focus(); }, attrs: kbd ? { "aria-keyshortcuts": kbd } : {} });
  const undoB = bt("undo", "Undo (⌘Z)", undo, "Meta+Z"), redoB = bt("redo", "Redo (⇧⌘Z)", redo, "Shift+Meta+Z");
  const invB = button("quiet", "Invert", { compact: true, title: "Mark everything else instead", onClick: () => { add({ kind: "invert" }); prompt.focus(); } });
  const clrB = button("quiet", "Clear", { compact: true, title: "Start the mark again (⌘Z brings it back)", onClick: () => { unask(); add({ kind: "clear" }); prompt.focus(); } });
  const bgB = button("quiet", "Background", { compact: true, onClick: () => { behind(); prompt.focus(); } });
  const versions = h("div", { class: "seg area-count", role: "radiogroup", "aria-label": "Versions" });
  const box0 = h("div", { class: `extend-pop area-pop${bar ? " docked" : ""}`, role: "dialog", "aria-label": "Edit area" },
    h("div", { class: "pop-head" }, h("b", {}, "Edit area"), h("span", {}, "Mark what should change · the rest of the picture stays exactly as it is"),
      button("quiet", "", { icon: "close", title: "Close (esc)", compact: true, onClick: () => close(true), cls: "pop-x" })),
    h("div", { class: "area-row" }, tools, sizer, bgB, h("span", { class: "grow" }), undoB, redoB, invB, clrB),
    h("div", { class: "pop-row" }, prompt, erase, go),
    h("div", { class: "area-foot" }, note, h("span", { class: "grow" }), h("span", { class: "area-versions" }, h("span", { class: "area-count-label" }, "Versions"), versions), cancel));

  const radio = (row, list, value, set) => {
    row.replaceChildren(...list.map(([v, label, title, off]) => h("button", { type: "button", role: "radio", class: v === value ? "on" : "", "aria-checked": String(v === value), disabled: !!off, title,
      onclick: () => { set(v); render(); prompt.focus(); } }, label)));
    rovingFocus(row, "button:not(:disabled)");
    row.querySelectorAll("button").forEach((b) => (b.tabIndex = b.classList.contains("on") ? 0 : -1));
  };
  const offer = (m, meanwhile) => { // true when the model is here; else it is offered here, where it is wanted, not only in Models
    if (m?.status.state === "installed") return true;
    if (m && m.status.state !== "downloading") api.install(m.id).then(() => toast(`Downloading ${m.name}, ${Math.round(m.size_gb * 1000)} MB. ${meanwhile}`), (e) => toast(e.message, true));
    return false;
  };
  const setTool = (v) => {
    if (v === "object" && !offer(finder(), "Use the brush meanwhile.")) return;
    last.tool = tool = v;
  };
  const render = () => {
    const m = painter(false), r = painter(true), any = natural && marked(), text = prompt.value.trim(), f = finder(), busy = f?.status.state === "downloading";
    radio(tools, TOOLS.filter(([v]) => v !== "object" || f).map(([v, l, t]) => v !== "object" || f.status.state === "installed" ? [v, l, t]
      : [v, busy ? `Object ${Math.round((f.status.progress || 0) * 100)}%` : "Object ↓", busy ? "Downloading" : `Click a thing to mark it: downloads ${f.name} (${Math.round(f.size_gb * 1000)} MB)`]), tool, setTool);
    radio(versions, [1, 2, 4].map((n) => [n, String(n), n === 1 ? "One version" : `${n} versions with other seeds, to pick from`]), count, (n) => { last.count = count = n; });
    sizer.hidden = tool !== "brush"; // Background stands in its place
    const rm = remover(), here = rm?.status.state === "installed", all = steps.at(-1)?.kind === "background";
    bgB.hidden = tool === "brush" || !rm;
    bgB.querySelector("span").textContent = here ? "Background" : rm?.status.state === "downloading" ? `Background ${Math.round((rm.status.progress || 0) * 100)}%` : "Background ↓";
    bgB.title = here ? "Mark everything behind the subject" : `Mark everything behind the subject: downloads ${rm?.name} (${Math.round((rm?.size_gb || 0) * 1000)} MB)`;
    prompt.placeholder = all ? "What should be behind: a beach at sunset…" : "What should be there: a red scarf…";
    board.dataset.tool = tool;
    undoB.disabled = !steps.length && !finding;
    redoB.disabled = !undone.length;
    invB.disabled = clrB.disabled = !any;
    go.disabled = !m || !any || !text || finding > 0;
    erase.disabled = !m || !any || all || finding > 0 || (named(r) && !text);
    note.replaceChildren(...(!m ? [`Install ${painters()[0]?.name || "an image model that edits areas"} in Models to edit areas`]
      : board.classList.contains("finding") ? ["Finding the outline…"] // a second or three the first time, then at once
      : !any ? [tool === "object" ? "Click what should change · ⌥ takes away" : tool === "brush" ? "Paint over what should change · ⌥ takes away · [ ] brush size" : "Drag around what should change · ⌥ takes away"]
        : !text && steps.at(-1).kind === "object" && !steps.at(-1).off && !steps.at(-1).at.wider ? ["Click it again to mark more of it · then say what it should become"]
        : !text ? [all ? "Say what should be behind the subject" : named(r) ? "Say what it should become. To remove something, name it (“the mug”) and press Remove it" : "Say what it should become, or press Remove it"] : [`${modelName(m.id)} · `, queueLine() || h("b", {}, about(count, m.id))]));
  };

  // ---- open, place, close -------------------------------------------------------------------------------------------
  const place = () => {
    const t = target.getBoundingClientRect(), under = bar ? 0 : box0.offsetHeight + 16; // in the lightbox the panel stands under the picture, not on it
    Object.assign(board.style, { left: `${t.left}px`, top: `${t.top}px`, width: `${t.width}px`, height: `${t.height}px`, paddingBottom: `${20 + under}px` });
    if (natural) frame.style.cssText = `aspect-ratio:${natural[0]}/${natural[1]}; width:min(100cqw, calc(100cqh * ${natural[0] / natural[1]})); transform:translate(${view.x}px, ${view.y}px) scale(${view.k})`;
    if (bar) return;
    box0.style.maxWidth = `${Math.max(360, t.width - 16)}px`; // beside the facts, not over them
    const b = btn.getBoundingClientRect(), p = box0.getBoundingClientRect(); // in the lightbox: along the picture's foot
    box0.style.left = `${Math.max(8, Math.min(t.left + (t.width - p.width) / 2, innerWidth - p.width - 8))}px`;
    box0.style.top = `${Math.max(8, Math.min(t.bottom, b.bottom + innerHeight) - p.height - 16)}px`;
  };
  const watch = new ResizeObserver(() => place());
  const keys = (e) => {
    if (e.key === "Escape") close(true);
    else if (e.metaKey && e.key.toLowerCase() === "z") { if (!prompt.value || steps.length || undone.length) e.shiftKey ? redo() : undo(); else return; }
    else if ((e.key === "[" || e.key === "]") && tool === "brush" && (e.target !== prompt || !prompt.value || board.matches(":hover"))) { last.size = size = Math.min(0.25, Math.max(0.01, size * (e.key === "[" ? 1 / 1.2 : 1.2))); range.value = size * 100; }
    else if (e.key === " " && !(e.target === prompt && prompt.value) && !e.target.closest?.("button")) { spaceDown = true; board.classList.add("pan"); }
    else if (e.key === "Enter" && !e.metaKey && e.target === prompt) { if (!go.disabled) start(false); }
    else if (e.key === "Alt") return ring.classList.add("off");
    else if (e.key === "Tab" && !bar) {
      const f = [...box0.querySelectorAll("button:not(:disabled), input:not(:disabled)")].filter((x) => x.tabIndex >= 0), at = document.activeElement;
      if (box0.contains(at) && at !== (e.shiftKey ? f[0] : f.at(-1))) return e.stopPropagation();
      (e.shiftKey ? f.at(-1) : f[0]).focus();
    } else return; // typing and the arrows: box0 keeps them, once its own controls have had them
    e.preventDefault();
    e.stopPropagation();
  };
  box0.addEventListener("keydown", (e) => e.stopPropagation()); // they must not flip the canvas or the lightbox underneath
  const keyup = (e) => { if (e.key === " ") { spaceDown = false; board.classList.remove("pan"); } if (e.key === "Alt") ring.classList.remove("off"); };
  const gone = new MutationObserver(() => { if (!btn.isConnected) close(false); });
  const off = () => subscribeOff?.();
  let subscribeOff = null, composer = null, had = finder()?.status.state;
  const close = (refocus) => {
    if (current?.box !== box0) return;
    current = null;
    off();
    gone.disconnect();
    watch.disconnect();
    document.removeEventListener("keydown", keys, true);
    document.removeEventListener("keyup", keyup, true);
    window.removeEventListener("resize", place);
    box0.remove();
    board.remove();
    bar?.classList.remove("extending");
    bar?.dispatchEvent(new Event("undocked", { bubbles: true }));
    if (composer) { composer.inert = false; composer.classList.remove("dimmed"); }
    btn.setAttribute("aria-expanded", "false");
    if (refocus && btn.isConnected) btn.focus();
  };
  const start = async (remove) => {
    const m = painter(remove), text = remove && !named(m) ? "" : prompt.value.trim(); // the mark alone removes more surely than "the plant", which left the pot (2026-12-31)
    if (!m || !marked()) return;
    go.disabled = erase.disabled = true;
    try {
      const file = await new Promise((ok) => { // white on black, as the server reads it
        const c = document.createElement("canvas");
        c.width = mask.width; c.height = mask.height;
        const x = c.getContext("2d");
        x.fillRect(0, 0, c.width, c.height);
        x.drawImage(mask, 0, 0);
        c.toBlob(ok, "image/png");
      });
      const [image, area] = await Promise.all([uploaded(), api.upload(new File([file], "area.png", { type: "image/png" }))]);
      await api.submit("image", m.id, { image, area: { mask: area.name, ...(remove && { remove: true }) }, prompt: text, count, source_prompt: job.params.source_prompt || job.params.prompt || null });
      toast(remove ? "Removing what is marked…" : "Changing the marked area…");
      close(true);
    } catch (e) { toast(e.message, true); render(); }
  };

  current = { btn, box: box0, close };
  btn.setAttribute("aria-expanded", "true");
  document.body.append(board);
  if (bar) { // in the toolbar's place, under the picture; the composer waits
    bar.classList.add("extending");
    bar.append(box0);
    composer = bar.closest(".studio")?.querySelector(".controls");
    if (composer) { composer.inert = true; composer.classList.add("dimmed"); }
  } else document.body.append(box0);
  document.addEventListener("keydown", keys, true);
  document.addEventListener("keyup", keyup, true);
  window.addEventListener("resize", place);
  gone.observe(document.body, { childList: true, subtree: true });
  watch.observe(target);
  subscribeOff = subscribe((what) => { // the Object tool is ready: use it, as it was just asked for
    if (what !== "models") return;
    const now = finder()?.status.state;
    if (now === "installed" && had === "downloading") last.tool = tool = "object";
    had = now;
    render();
  });
  render();
  place();
  prompt.focus();
  load(url).then((im) => {
    natural = [im.naturalWidth, im.naturalHeight];
    const k = Math.min(1, LONGEST / Math.max(...natural));
    mask.width = paint.width = Math.round(natural[0] * k);
    mask.height = paint.height = Math.round(natural[1] * k);
    render();
    place();
  }, () => { toast("This picture can't be opened", true); close(true); });
}

const load = (src) => new Promise((ok, fail) => { const i = new Image(); i.onload = () => ok(i); i.onerror = () => fail(new Error("The picture didn't load")); i.src = src; });
