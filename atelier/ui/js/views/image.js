// Image (R2 board I1): the composer with Generate pinned at the bottom and its why-line under it, Model / Shape / Images
// as segmented controls like Video's, and one "Start from a photo" well: Edit it (an instruction, the rest stays),
// Redraw it (image to image, "How much changes"), or Pose / Depth (a new picture that follows the photo's pose or layout). Refine in Image lands in that well, visible.
import { api, jobsOf, state, subscribe, teamOf } from "../store.js";
import { chooseLine, dropZone, h, slider, toast } from "../ui.js";
import { button, icon, makeRow, missingModel, openMenu, queueLine, rovingFocus, tooBig } from "../kit.js";
import { aspectOf, avatarPicker, fit, generate, plainPrompt, promptChips, makeOnKey, recentPanel, restore, reusable, studio, teamNames, withPeople, withStyle } from "./studio.js";
import { enhancer } from "./enhance.js";

const SIZES = { "1:1": [1024, 1024], "4:3": [1184, 880], "3:4": [880, 1184], "16:9": [1360, 768], "9:16": [768, 1360], "2K": [2048, 2048] };

// Kept across tab switches so the prompt is never lost.
const form = { model: null, prompt: "", negative_prompt: "", ratio: "1:1", width: 1024, height: 1024, steps: 40, guidance: 1, seed: "", count: 1, image: null, aspect: null, strength: 0.6, edit_image: null, control: null, control_image: null, control_strength: 0.8, avatars: [], face_lock: true, vary_expression: true, vary_hair: false, style: "", loras: [] };
// "Original": the start image's shape at the model's default ~1 MP, on Qwen-Image's grid (engines.GRID)
const PIXELS = 1024 * 1024, GRID = [16, 256, 2048];
const original = () => { form.ratio = "Original"; [form.width, form.height] = fit(form.aspect, PIXELS, GRID); };
const shaped = () => form.image || form.control_image; // the photo "Original" takes its shape from
const COUNTS = [1, 2, 3, 4, 8]; // images per run (8 at most, as before)
const MODEL_WORDS = { "qwen-image-2.1": ["Qwen-Image 2.1", "best"], "qwen-image-2.1-turbo": ["Turbo", "~4× faster"] }; // what the difference buys
let advanced = false; // the Advanced section stays open across rebuilds

// After a reuse: measure the start image, so Original can be offered for it.
const measure = (build) => {
  if (form.ratio !== "Original") form.aspect = null;
  const img = shaped();
  if (img && !form.aspect) aspectOf(img).then((a) => { if (shaped() === img) { form.aspect = a; build(); } }, () => {});
};

// ---- how long a run takes: the last runs of this model on this Mac, per image, megapixel and step --------------------
// shortcut: linear in images × pixels × steps and counts the model load into the first runs; fit a curve if it is off
const FIRST_GUESS = { "qwen-image-2.1-turbo": 10 }; // seconds for one 1 MP image at the model's own steps, before any run (else 40)
const mp = (p) => ((p.width || 1024) * (p.height || 1024)) / 1048576;
const lowMemory = () => !!state.models.find((m) => m.id === form.model)?.low_memory; // docs/LOW_MEMORY.md
function estimate() {
  const low = lowMemory(); // low-memory runs are slower: only runs in the same mode count
  const runs = jobsOf("image").filter((j) => j.kind === "image" && j.model === form.model && j.state === "done" && j.started && j.finished && j.outputs.length && j.params.steps && !!j.params.low_memory === low && !!j.params.control === !!form.control_image).slice(0, 5);
  const size = form.edit_image ? 1 : mp(form), n = form.count || 1;
  if (runs.length) return n * size * form.steps * runs.reduce((s, j) => s + (j.finished - j.started) / (j.outputs.length * mp(j.params) * j.params.steps), 0) / runs.length;
  const steps = state.models.find((m) => m.id === form.model)?.defaults?.steps || 40;
  return n * size * (state.models.find((m) => m.id === form.model)?.estimate_s ?? FIRST_GUESS[form.model] ?? 40) * (form.steps / steps);
}
const about = (s) => (s < 60 ? `about ${Math.max(5, Math.round(s / 5) * 5)} s` : `about ${Math.round(s / 60)} min`);

// a segmented control (as on Video): one tab stop, arrows move, ↩ / Space pick
function seg(name, options, value, pick) {
  const g = h("div", { class: "seg vseg", role: "radiogroup", "aria-label": name }, options.map(([v, label, small, title, off]) =>
    h("button", { type: "button", role: "radio", "aria-checked": String(v === value), class: v === value ? "on" : "", title: title || null, disabled: !!off, "data-k": `${name}:${v}`, onclick: () => pick(v) },
      label, small && h("small", {}, small))));
  rovingFocus(g, "button");
  g.querySelectorAll("button").forEach((b) => (b.tabIndex = b.classList.contains("on") || (!g.querySelector(".on") && b === g.firstChild) ? 0 : -1));
  return g;
}
// a label and its control on one line; `stack`: the control on its own full-width line (Shape with Original: 7 options)
const row = (name, stack, control) => h("div", { class: `clip-row${stack ? " stack" : ""}` }, h("span", { class: "clip-label" }, name), control);

const installed = () => state.models.filter((m) => m.kind === "image" && m.status.state === "installed");

// ---- what the chosen model can do (Model.features from /api/models): the rest is not offered, with its reason -------
const can = (f, id = form.model) => !!state.models.find((m) => m.id === id)?.features?.includes(f);
const WHAT = { edit: "Editing photos needs", image_to_image: "Redrawing a photo needs", avatars: "Avatars need", negative_prompt: "Things to avoid needs", guidance: "Guidance needs", control: "Pose and depth need" };
const CANT = { edit: "edit photos", image_to_image: "start from a photo", avatars: "draw avatars", control: "follow a pose or depth" }; // as models.unsupported says it
// "Editing photos needs Qwen-Image 2.1 or Qwen-Image 2.1 Turbo": the models that can, named from the models list
const lacks = (f) => {
  const names = state.models.filter((m) => m.kind === "image" && m.features?.includes(f)).map((m) => m.name);
  return names.length ? `${WHAT[f]} ${names.slice(0, -2).concat(names.slice(-2).join(" or ")).join(", ")}` : `${WHAT[f]} another model`;
};
const reason = (f) => h("small", { class: "menu-why" }, lacks(f)); // a disabled reason in words (R2)
// ---- LoRAs: the files in the data folder's loras/ (GET /api/loras), refreshed when the screen opens and the window regains focus
const lib = { loaded: false, max: 3, scale: [-2, 2], folder: null, loras: [] };
let libKey = "";
const entry = (name) => lib.loras.find((x) => x.name === name);
const loraFits = (x, id = form.model) => !!x && !x.error && (x.fits == null || x.fits.includes(id));
const loraUse = (id = form.model) => (can("lora", id) && !form.avatars?.length ? form.loras.filter((l) => loraFits(entry(l.name), id)) : []); // what a job carries
// a stored strength as it was sent: 0 stays 0, within the server's limits (lib.scale, -2 to 2), 1 when it is not a number
const loraScale = (v, [lo, hi] = [-2, 2]) => (typeof v === "number" || (typeof v === "string" && v.trim() !== "")) && Number.isFinite(Number(v)) ? Math.max(lo, Math.min(hi, Number(v))) : 1;
// picked LoRAs whose file left the folder (or can no longer be read) go, and their names come back for a toast: the next picture would differ without a word
const tidyLoras = () => {
  if (!lib.loaded) return [];
  const here = (l) => { const x = entry(l.name); return x && !x.error; }, out = form.loras.filter((l) => !here(l));
  form.loras = form.loras.filter(here);
  return out.map((l) => String(l.name).replace(/\.safetensors$/i, ""));
};
const leftOut = (names) => (names.length ? `Left out, no longer in the LoRA folder: ${names.join(", ")}` : "");
const clearedLoras = (names) => (names.length === 1 ? `the LoRA that doesn't fit (${names[0]})` : names.length ? `the LoRAs that don't fit (${names.join(", ")})` : "the LoRAs that don't fit");
let droppedLoras = []; // the names the last model switch cleared, for its toast
// a LoRA's trigger words (GET /api/loras: triggers): in the prompt already (any case), and the prompt with one put first, as LoRAs are trained
// whole words only ("art" is not in "party"), its closing punctuation aside ("Pixel art style." is in "pixel art style, a fox")
const hasTrigger = (prompt, t) => { const w = String(t).trim().replace(/[.,;:!?]+$/, ""); return !!w && new RegExp(`(^|[^\\p{L}\\p{N}])${w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}(?![\\p{L}\\p{N}])`, "iu").test(String(prompt || "")); };
const withTrigger = (prompt, t) => (hasTrigger(prompt, t) ? prompt : !String(prompt || "").trim() ? t : `${t}${/[.,;:!?]$/.test(t) ? " " : ", "}${String(prompt).trimStart()}`);
// what the form asks of the model, as the server reads it (models.unsupported): people, else an edit, else a redraw
const asks = () => (form.avatars?.length ? "avatars" : form.edit_image ? "edit" : form.control_image ? "control" : form.image ? "image_to_image" : null);
// Pose and Depth need their own files beside the image model (the add-on of kind "control" on Models)
const controlModel = () => state.models.find((m) => m.kind === "control"), controlReady = () => controlModel()?.status.state === "installed";
const CLEARED = { loras: "the LoRAs that don't fit", avatars: "the avatars", edit: "the photo to edit", image_to_image: "the photo to redraw", control: "the photo to follow" };
const MOVED = "the photo to edit is now the photo to redraw";
// clear what model `id` can't use; returns what went (and "moved": an edit's photo became a redraw's), for one toast.
// Things to avoid and Guidance stay in the form: a model without them only hides the field and is not sent them (go)
function drop(id, rebuild) {
  const gone = [];
  if (lib.loaded && form.loras.some((l) => !(can("lora", id) && loraFits(entry(l.name), id)))) { // kept only when the model takes it and the file is for it
    const fits = (l) => can("lora", id) && loraFits(entry(l.name), id);
    droppedLoras = form.loras.filter((l) => !fits(l)).map((l) => entry(l.name)?.label || l.name);
    form.loras = form.loras.filter(fits); gone.push("loras");
  }
  if (form.avatars?.length && !can("avatars", id)) { form.avatars = []; gone.push("avatars"); }
  if (form.edit_image && !form.avatars?.length && !can("edit", id)) {
    if (can("image_to_image", id)) { // the photo stays: redrawn instead of edited, in its own shape
      const n = form.edit_image;
      Object.assign(form, { image: n, edit_image: null });
      if (form.aspect) original(); // the shape it had, at once; measured again below (an edit's photo may be a newer one)
      aspectOf(n).then((a) => { if (form.image === n && a !== form.aspect) { form.aspect = a; original(); rebuild?.(); } }, () => {});
      gone.push("moved");
    } else { form.edit_image = null; gone.push("edit"); }
  }
  if (form.image && !form.avatars?.length && !can("image_to_image", id)) {
    Object.assign(form, { image: null, aspect: null });
    if (form.ratio === "Original") { form.ratio = "1:1"; [form.width, form.height] = SIZES["1:1"]; }
    gone.push("image_to_image");
  }
  if (form.control_image && !can("control", id)) {
    Object.assign(form, { control: null, control_image: null, aspect: null });
    if (form.ratio === "Original") { form.ratio = "1:1"; [form.width, form.height] = SIZES["1:1"]; }
    gone.push("control");
  }
  return gone;
}
const clearedNote = (id, gone) => {
  const name = state.models.find((m) => m.id === id)?.name || id, cleared = gone.filter((g) => g !== "moved");
  const parts = [cleared.length && `Cleared for ${name}: ${cleared.map((g) => (g === "loras" ? clearedLoras(droppedLoras) : CLEARED[g])).join(", ")}`, gone.includes("moved") && (cleared.length ? `Moved: ${MOVED}` : `Moved for ${name}: ${MOVED}`)];
  if (gone.length) toast(parts.filter(Boolean).join(" · "));
};
const guidanceOf = {}; // the guidance last used on each model, so a model you come back to keeps yours
const useModel = (id) => { // a model's own steps come with it, and its own guidance (or the one you gave it); the shape stays yours
  const d = state.models.find((x) => x.id === id)?.defaults || {};
  if (form.model && can("guidance")) guidanceOf[form.model] = form.guidance;
  // from a model without guidance, the form's value is no one's: the new model's own (Z-Image 4, never "off" by accident)
  const guide = can("guidance", id) && (guidanceOf[id] ?? d.guidance);
  Object.assign(form, { model: id }, d.steps && { steps: d.steps }, guide != null && guide !== false && { guidance: guide });
};

export function imageView() {
  const go = button("make", "Generate", { kbd: "⌘↩", cls: "go" }); // its label never changes (R2 Make button)
  const foot = makeRow(go);
  const why = foot.querySelector(".make-why");
  const body = h("div", { class: "composer-body" });
  const controls = h("div", { class: "controls pinned icomposer" }, body, h("div", { class: "composer-foot" }, foot));
  let missing = null; // the stage's missing-model card, kept so download progress and focus survive redraws
  const reuse = (job) => { if (job.kind !== "image" || job.params.extend || job.params.area) return; // a derived result leaves the prompt box alone (R4 #84)
    if (form.model && can("guidance")) guidanceOf[form.model] = form.guidance; // the one you gave the model you leave stays
    const d = state.models.find((x) => x.id === job.model)?.defaults || {}; // a job without them (MCP sends neither) ran at its model's own
    restore(form, { edit_image: null, control: null, control_image: null, style: "", loras: [], ...(d.steps && { steps: d.steps }), ...(d.guidance != null && { guidance: d.guidance }), ...reusable(job.params), prompt: plainPrompt(job.params), ...((job.params.extend || job.params.area || job.kind !== "image") && { image: null }), avatars: teamOf(job.params), model: job.model }, SIZES); form.loras = (Array.isArray(form.loras) ? form.loras : []).map((l) => ({ name: l.name, scale: loraScale(l.scale, lib.scale) })); const out = leftOut(tidyLoras()); if (out) toast(out); measure(build); build(); }; // an extend's, upscale's or cut-out's input is not a photo to redraw
  const recent = recentPanel("image", form, SIZES, { reuse, rebuild: () => build(),
    settings: () => ({ width: form.width, height: form.height, count: form.count, steps: form.steps, guidance: form.guidance, style: form.style || null }) });
  const ready = () => installed().length > 0;
  const enh = enhancer("image", { get: () => form.prompt, model: () => form.model, hidden: () => !ready(),
    off: () => (form.edit_image ? "Works on new pictures, not edits" : ""), // shown with its reason, never gone without a word (R4 #81)
    set: (text) => { form.prompt = text; build(); controls.querySelector("textarea")?.focus(); } });

  // the line under Generate: what a click makes and about how long, its place in the queue, or why it is off
  const showFoot = () => {
    if (!ready()) { go.disabled = true; why.replaceChildren("Install an image model first · ", h("a", { href: "#models", class: "link-btn" }, "Open Models")); return; }
    if (go.hasAttribute("aria-busy")) return; // generate() gives it back
    const big = state.models.find((m) => m.id === form.model);
    if (tooBig(big)) { go.disabled = true; why.replaceChildren(`${big.name} ${tooBig(big).replace(/^N/, "n")}`); return; } // only when no installed model fits
    const edit = !!form.edit_image, av = form.avatars?.length > 0;
    if (!form.prompt.trim() && !av) { go.disabled = true; why.textContent = edit ? "Say what to change in the photo" : "Write a prompt, or pick one under Try"; return; }
    if (form.control_image && !controlReady()) { go.disabled = true; why.replaceChildren(`Install ${controlModel()?.name || "its files"} first · `, h("a", { href: "#models", class: "link-btn" }, "Open Models")); return; }
    go.disabled = false;
    const n = form.count || 1, queued = queueLine();
    const size = `${form.width}×${form.height}`, shape = edit ? "the photo's shape" : form.ratio || size; // a reused size with no preset has no ratio: the size is the shape, said once
    why.replaceChildren(h("b", {}, `${n} ${n === 1 ? "image" : "images"}`), ` · ${shape} · `,
      ...(queued ? [queued] : [edit || shape === size ? "" : `${size} · `, h("b", {}, about(estimate())), lowMemory() && [" · ", h("span", { class: "nowrap" }, "Low-memory mode")]].filter(Boolean).flat()));
  };
  go.addEventListener("make-ready", showFoot);

  // one photo: Edit it (params.edit_image) or Redraw it (params.image, image to image); with people it is the photo they go into
  const setPhoto = async (n) => {
    if (n && form.control_image) return follow(n, form.control);
    const redraw = (!!form.image && !form.edit_image || !can("edit")) && !form.avatars?.length; // a model that can't edit redraws
    if (!n) {
      Object.assign(form, { image: null, edit_image: null, control: null, control_image: null });
      if (form.ratio === "Original") { form.ratio = "1:1"; [form.width, form.height] = SIZES["1:1"]; }
      return build();
    }
    if (!redraw) { Object.assign(form, { edit_image: n, image: null }); return build(); }
    form.image = n;
    try { form.aspect = await aspectOf(n); original(); } catch { form.aspect = null; } // a new start image keeps its own shape (no squashing)
    if (form.image === n) build();
  };
  // Pose / Depth: the photo only guides; the picture takes its shape, so the pose is not cropped
  const follow = async (n, control) => {
    const same = n === form.control_image;
    Object.assign(form, { control, control_image: n, image: null, edit_image: null });
    if (!same) try { form.aspect = await aspectOf(n); original(); } catch { form.aspect = null; }
    if (form.control_image === n) build();
  };
  const setMode = async (mode) => {
    const n = form.edit_image || form.image || form.control_image;
    if (mode === "pose" || mode === "depth") return follow(n, mode);
    Object.assign(form, { control: null, control_image: null });
    if (mode === "edit") { Object.assign(form, { edit_image: n, image: null }); if (form.ratio === "Original") { form.ratio = "1:1"; [form.width, form.height] = SIZES["1:1"]; } return build(); }
    Object.assign(form, { image: n, edit_image: null });
    try { form.aspect = await aspectOf(n); original(); } catch { form.aspect = null; }
    build();
  };
  const photoWell = (av) => {
    if (!av && !can("edit") && !can("image_to_image")) return reason("image_to_image");
    const name = form.edit_image || form.image || form.control_image, redraw = !form.edit_image && !!form.image, edits = can("edit"), redraws = can("image_to_image");
    const controls_ = can("control"), noControl = controls_ ? null : lacks("control"), mode = form.edit_image ? "edit" : form.image ? "redraw" : form.control;
    const zone = dropZone({ label: icon("plus"), value: name, onChange: setPhoto });
    zone.setAttribute("aria-label", name ? "Photo: click to replace" : "Photo: drop one or click to choose");
    zone.setAttribute("role", "button");
    zone.dataset.k = "photo";
    zone.onkeydown = (e) => { if ((e.key === "Enter" || e.key === " ") && e.target === zone) { e.preventDefault(); zone.click(); } };
    let side;
    if (!name) {
      const examples = h("div", { class: "start-examples" });
      if (!av) fetch("assets/samples/index.json").then((r) => (r.ok ? r.json() : [])).catch(() => []).then((list) =>
        examples.replaceChildren(...list.filter((x) => x.use.includes("start")).slice(0, 4).map((x) =>
          h("button", { type: "button", title: x.label, "aria-label": `Use the example ${x.label}`, onclick: async () => {
            try { setPhoto((await api.useSample(x.file)).name); } catch (e) { toast(e.message, true); }
          } }, h("img", { src: `assets/samples/${x.file}`, alt: "", loading: "lazy" })))));
      side = [chooseLine("Drop", () => zone.click(), ([n]) => setPhoto(n)),
        h("small", {}, av ? `${teamNames(form.avatars)} go into it; the place and anyone in it stay` : edits && redraws ? "Edit it, or redraw it in your prompt's style" : controls_ ? "Redraw it, or follow its pose or depth"
          : edits ? "Say what to change; the rest stays" : "Redraw it in your prompt's style"), !av && !edits && reason("edit"), !av && !redraws && reason("image_to_image"), examples];
    } else if (av) side = [h("small", {}, `Puts ${teamNames(form.avatars)} into this photo; the place and anyone in it stay.`)];
    else side = [seg("Photo", [["edit", "Edit it", null, edits ? null : lacks("edit"), !edits], ["redraw", "Redraw it", null, redraws ? null : lacks("image_to_image"), !redraws],
      ["pose", "Pose", null, noControl || "The people take this photo's pose", !controls_], ["depth", "Depth", null, noControl || "The picture takes this photo's layout", !controls_]], mode, setMode),
      redraw ? slider("How much changes", form, "strength", { min: 0.1, max: 1, step: 0.05, fmt: (v) => `${Math.round(v * 100)}%` })
        : form.control_image ? [slider("How closely to follow", form, "control_strength", { min: 0.5, max: 1, step: 0.05, fmt: (v) => `${Math.round(v * 100)}%` }),
          h("small", {}, form.control === "pose" ? "People take this pose. Your prompt decides the rest." : "Objects keep their place and distance. Your prompt decides the rest."),
          !controlReady() && h("small", { class: "menu-why" }, `Needs ${controlModel()?.name || "its files"} (${controlModel()?.size_gb ?? 7} GB) from Models`)]
        : h("small", {}, "Say what to change; the person, pose and background stay."), !edits && reason("edit"), !redraws && reason("image_to_image"), !controls_ && reason("control")].flat();
    return h("div", { class: `start-slot photo-well${name ? " has" : ""}` }, zone, h("div", { class: "start-side" }, ...side));
  };

  // LoRA: up to lib.max files, each with a strength; only where the model has the feature. With people they are kept, not sent
  const loraPicker = (av) => {
    const picked = form.loras, full = picked.length >= lib.max;
    const rank = (x) => (!loraFits(x) ? 2 : x.base ? 0 : 1); // made for this model first, then the ones that don't say, then what can't be picked
    const items = () => lib.loras.filter((x) => !picked.some((l) => l.name === x.name)).sort((a, b) => rank(a) - rank(b)).map((x) => {
      const ok = loraFits(x);
      return { label: ok && !x.base ? [x.label, h("small", { class: "menu-why" }, "base model not stated")] : x.label, disabled: !ok,
        title: x.error ? x.error : ok ? null : `For ${x.base || "another model"}`, run: () => { picked.push({ name: x.name, scale: 1 }); build(); } };
    });
    const add = h("button", { type: "button", class: "link-btn", "data-k": "lora-add", "aria-haspopup": "menu", "aria-expanded": "false", disabled: full || !items().length, title: full ? `Up to ${lib.max}` : null }, "Add…");
    add.onclick = () => { add.setAttribute("aria-expanded", "true"); openMenu(add, items()); };
    const head = h("div", { class: "label-row" }, h("label", {}, "LoRA", !picked.length && h("span", { class: "opt" }, "optional")),
      !av && lib.loras.length > 0 && h("span", { class: "lora-add" }, full && h("small", { class: "menu-why" }, `Up to ${lib.max}`), add));
    if (av) return h("div", { class: "field lora-pick" }, head, h("small", { class: "menu-why" }, "Not with people yet"));
    if (!lib.loras.length) return h("div", { class: "field lora-pick" }, head, h("small", { class: "menu-why" }, "No LoRAs yet. Put .safetensors files in the LoRA folder. ",
      lib.folder && h("button", { type: "button", class: "link-btn", onclick: () => api.open("loras").catch((e) => toast(e.message, true)) }, "Show in Finder")));
    return h("div", { class: "field lora-pick" }, head, picked.map((l) => {
      const x = entry(l.name), f = slider(x?.label || l.name, l, "scale", { min: Math.min(0, l.scale), max: Math.max(1.5, l.scale), step: 0.05, fmt: (v) => v.toFixed(2) });
      f.querySelector("label").firstChild.replaceWith(h("span", { class: "lora-name", title: l.name }, x?.label || l.name));
      const said = x?.triggers || [];
      // its trigger words as chips: a click puts one in the prompt (once); a line says so while none is there
      const words = said.length > 0 && h("div", { class: "chip-row lora-trig", "data-lora": l.name }, h("span", { class: "chip-row-label" }, "Trigger words"),
        said.map((t, i) => h("button", { type: "button", class: "chip sm", "data-k": `lora-trig:${l.name}:${i}`, "data-t": t, title: `Add “${t}” to the prompt`,
          onclick: () => { if (hasTrigger(form.prompt, t)) return; form.prompt = withTrigger(form.prompt, t); build(); } }, t)),
        h("small", { class: "menu-why lora-hint" }, "Add its trigger words for the full effect"));
      return h("div", { class: "lora-row" }, f, button("quiet", "", { icon: "close", title: `Remove ${x?.label || l.name}`, compact: true, attrs: { "data-k": `lora-rm:${l.name}` },
        onClick: () => { const next = picked[picked.indexOf(l) + 1] || picked[picked.indexOf(l) - 1]; form.loras = picked.filter((y) => y !== l); build(); // the focus goes on to a neighbour's Remove, else to Add
          (controls.querySelector(`[data-k="lora-rm:${CSS.escape(next?.name ?? "")}"]`) || controls.querySelector('[data-k="lora-add"]'))?.focus(); } }), words);
    }), picked.length > 0 && h("small", { class: "menu-why" }, "A different LoRA or strength loads the model again before the run."),
      form.control_image && picked.some((l) => l.scale > 0.6) && h("small", { class: "menu-why" }, "With Pose or Depth, a LoRA at 1.00 can look muddy: try 0.60."));
  };
  // the chips and the hint follow the prompt as it is typed, without a rebuild
  const syncTriggers = () => controls.querySelectorAll(".lora-trig").forEach((row) => {
    let any = false;
    row.querySelectorAll("[data-t]").forEach((b) => { const on = hasTrigger(form.prompt, b.dataset.t); any ||= on; b.classList.toggle("on", on); b.setAttribute("aria-pressed", String(on)); });
    row.querySelector(".lora-hint").hidden = any;
  });
  const loadLib = () => api.loras().then((r) => {
    const k = JSON.stringify(r); if (k === libKey) return;
    libKey = k; Object.assign(lib, { loaded: true, folder: null }, r); const out = leftOut(tidyLoras()); if (out) toast(out); build();
  }).catch(() => {});
  const onFocus = () => loadLib();
  window.addEventListener("focus", onFocus);

  const build = () => {
    const focusKey = controls.contains(document.activeElement) ? document.activeElement.dataset.k : null;
    form.loras ||= [];
    const models = installed();
    const fits = models.filter((m) => !tooBig(m)); // a model this Mac cannot hold is never the default (fits on /api/models)
    if (!fits.some((m) => m.id === form.model)) { // the first pick (or a model gone) brings that model's own steps and guidance
      const id = (fits[0] || models.find((m) => m.id === form.model) || models[0])?.id ?? null;
      if (id && id !== form.model) useModel(id); else form.model = id;
    }
    // a photo, people or settings from elsewhere (Edit / Refine in Image, Use in Image, a reuse) that this model can't
    // use: an installed model that can takes over, else they are cleared; either way a toast says so, never a failed Generate
    const need = asks(), was = state.models.find((x) => x.id === form.model);
    const other = need && form.model && !can(need) && fits.find((x) => x.features?.includes(need));
    if (other) { useModel(other.id); toast(`Using ${other.name}: ${was?.name || "this model"} can't ${CANT[need]}`); }
    if (form.model) clearedNote(form.model, drop(form.model, build));
    const m = state.models.find((x) => x.id === form.model);
    if (form.avatars?.length && form.image && !form.edit_image) Object.assign(form, { edit_image: form.image, image: null }); // people go into a photo; they are not redrawn
    // avatars: the prompt is the scene (or, with a photo, what to do in it); the people come from the avatars
    const av = form.avatars?.length ? teamNames(form.avatars) : "";
    const edit = !!form.edit_image; // with a photo to edit the prompt is an instruction and the job edits that photo
    const many = form.avatars?.length > 1;
    const prompt = h("textarea", { "data-k": "prompt", "aria-label": edit ? "What to change" : av ? "Scene" : "Prompt", placeholder: edit && av ? `Put ${av} into the photo: "${many ? "they sit on the bench, talking" : "sitting on the bench, reading"}"…`
      : edit ? "Say what to change, e.g. make it dusk…" : many ? `${av} play chess in a café, autumn light…` : av ? "On a beach at sunset, white linen shirt, waist-up…" : "A cinematic portrait of…" }, form.prompt);
    prompt.oninput = () => { form.prompt = prompt.value; showFoot(); enh.refresh(); syncTriggers(); };
    const negOk = can("negative_prompt"), guideOk = can("guidance"); // without them the fields hide; what you typed stays for a model with them
    const advLine = () => [`${form.steps} steps`, guideOk && form.guidance > 1 && `guidance ${form.guidance}`, form.seed === "" ? "random seed" : `seed ${form.seed}`, negOk && form.negative_prompt && "avoids some things"].filter(Boolean).join(" · ");
    const neg = h("input", { type: "text", placeholder: "Things to avoid (optional)", value: form.negative_prompt, "aria-label": "Things to avoid" });
    neg.oninput = () => (form.negative_prompt = neg.value);
    const seed = h("input", { type: "number", placeholder: "Random", value: form.seed, "aria-label": "Seed" });
    seed.oninput = () => (form.seed = seed.value);
    const shapes = [shaped() && form.aspect && "Original", ...Object.keys(SIZES)].filter(Boolean);
    const counts = COUNTS.includes(form.count) ? COUNTS : [...COUNTS, form.count].sort((a, b) => a - b); // a reused 6 keeps its count
    const adv = h("details", { class: "adv", open: advanced },
      h("summary", { "data-k": "adv" }, h("span", {}, "Advanced"),
        h("small", {}, advLine())),
      h("div", { class: "advanced" },
        h("div", { class: "field" }, h("label", {}, "Things to avoid"), negOk ? neg : reason("negative_prompt")),
        slider("Steps", form, "steps", { min: 4, max: 80 }),
        guideOk ? slider("Guidance", form, "guidance", { min: 1, max: 8, step: 0.5, fmt: (v) => (v === 1 ? "off" : v) })
          : h("div", { class: "field" }, h("label", {}, "Guidance"), reason("guidance")),
        h("div", { class: "field" }, h("label", {}, "Seed"), seed)));
    adv.ontoggle = () => { advanced = adv.open; };
    adv.querySelector(".advanced").addEventListener("input", () => { adv.querySelector("summary small").textContent = advLine(); showFoot(); });
    body.replaceChildren(...[
      h("header", {}, h("h1", {}, "Image"),
        h("p", { class: "sub" }, edit && av ? `Puts ${av} into your photo; the place and anyone in it stay.` : edit ? "Edits your photo: the person, pose and background stay as they are."
          : av ? `${av} in any scene: describe where, what they wear and do.` : m ? m.description : "Text to image")),
      models.length > 1 && h("div", { class: "field model-pick" }, h("label", {}, "Model"),
        seg("Model", models.map((x) => { const [label, small] = MODEL_WORDS[x.id] || [x.name]; return [x.id, label, small, tooBig(x) || null, !!tooBig(x)]; }), form.model, (id) => {
          const gone = drop(id, build); // what the new model can't use goes now (an edit's photo moves to redraw), with a toast, not as a refused Generate
          useModel(id);
          clearedNote(id, gone);
          build();
        }), models.filter((x) => tooBig(x)).map((x) => h("small", { class: "menu-why" }, `${x.name} ${tooBig(x).replace(/^N/, "n")}`))),
      h("div", { class: "field" }, h("div", { class: "label-row" }, h("label", {}, edit ? "What to change" : av ? "Scene" : "Prompt"), enh.button), withPeople(form, prompt),
        enh.note, enh.card, // the helper's card opens here, under the prompt it changes, never over the picture (R4 #31)
        !edit && promptChips("image", form, SIZES, build, { tries: !av })),
      h("div", { class: "field" }, h("label", {}, "Start from a photo", !(form.edit_image || shaped()) && h("span", { class: "opt" }, "optional")), photoWell(av)),
      can("avatars") ? avatarPicker(form, build) : h("div", { class: "avatar-pick" }, h("div", { class: "av-lbl" }, h("span", {}, "People")), reason("avatars")), // after the photo, as on Video
      can("lora") && loraPicker(!!form.avatars?.length),
      h("div", { class: "field clip" },
        !edit && row("Shape", shapes.length > 6, seg("Shape", shapes.map((r) => [r, r, null, r === "Original" ? "The photo's own shape" : null]), form.ratio, (r) => {
          if (r === "Original") original(); else { form.ratio = r; [form.width, form.height] = SIZES[r]; }
          build();
        })),
        row("Images", false, seg("Images", counts.map((n) => [n, String(n)]), form.count, (n) => { form.count = n; build(); })),
        adv),
      recent,
    ].filter(Boolean));
    showFoot();
    enh.refresh();
    syncTriggers();
    if (focusKey) controls.querySelector(`[data-k="${CSS.escape(focusKey)}"]`)?.focus();
  };
  go.onclick = () => {
    if (go.disabled) return;
    const { negative_prompt, width, height, steps, guidance, seed, count, strength, edit_image, control, control_strength } = form;
    const style = !edit_image && form.style ? form.style : null; // an edit is an instruction: no style suffix
    const prompt = style ? withStyle(form.prompt, style) : form.prompt;
    const avatars = form.avatars?.length ? form.avatars : null;
    const image = edit_image || avatars ? null : form.image; // an edit starts from the photo alone
    const control_image = edit_image || avatars || image ? null : form.control_image;
    const shape = (image || control_image) && form.ratio === "Original" ? "original" : null; // the server sizes it from the image
    const kept = { ...(can("negative_prompt") && { negative_prompt }), ...(can("guidance") && { guidance }) }; // hidden for this model: not sent
    generate("image", form, { prompt, style, ...kept, width, height, shape, steps, seed: seed === "" ? null : Number(seed), count, image, strength: image ? strength : null, ...(control_image && { control, control_image, control_strength }), edit_image, avatars, face_lock: avatars ? form.face_lock : null, ...(loraUse().length && { loras: loraUse().map(({ name, scale }) => ({ name, scale })) }), ...(avatars?.length === 1 && { vary_expression: form.vary_expression !== false, vary_hair: !!form.vary_hair }) }, go);
  };
  build();
  loadLib();
  // 1280×800: the one-line Try row shows only chips that fit whole before More… (no sliver, and no hidden chip in the Tab order)
  const short = matchMedia("(max-height: 860px)");
  const fitTry = () => {
    const row = body.querySelector(".chip-row:has(> .link-btn[aria-expanded=false])");
    if (!row) return;
    const chips = [...row.querySelectorAll(":scope > .chip")];
    chips.forEach((c) => (c.style.display = ""));
    if (!short.matches || !row.offsetWidth) return; // not on screen yet: the ResizeObserver comes back
    const end = row.getBoundingClientRect().right - row.querySelector(":scope > .link-btn").offsetWidth - 8;
    const cut = chips.findIndex((c) => c.getBoundingClientRect().right > end);
    if (cut >= 0) chips.slice(cut).forEach((c) => (c.style.display = "none"));
  };
  const watch = new MutationObserver(fitTry); // the chips arrive after build (api.prompts)
  watch.observe(body, { childList: true, subtree: true });
  const sized = new ResizeObserver(fitTry); // on screen, and a window resized across 860 px high
  sized.observe(body);
  // a model installed or removed here or in Models, avatars loaded after the screen opened; the queue moves the foot
  let had = installed().length, hadControl = controlReady();
  const off = subscribe((w) => {
    if (w === "models" && (installed().length !== had || controlReady() !== hadControl)) { had = installed().length; hadControl = controlReady(); build(); }
    else if (w === "avatars") build();
    else if (w === "jobs" || w?.finished) showFoot();
  });
  const unkey = makeOnKey(go); // ⌘↩ from anywhere on the screen, not only the prompt box
  const root = studio("image", controls, {
    onReuse: reuse,
    cleanup: () => { off(); unkey(); window.removeEventListener("focus", onFocus); watch.disconnect(); sized.disconnect(); recent.cleanup(); enh.cleanup(); },
    onInput: (p) => { // Refine in Image (the photo well in Redraw it) or Edit in Image (the result as the photo to edit)
      restore(form, { edit_image: null, control: null, control_image: null, avatars: [], ...p }, SIZES); measure(build); build();
      if (p.edit_image) setTimeout(() => controls.querySelector("textarea")?.focus()); // once on screen: type what to change
    },
    look: {
      stripEmpty: "Your pictures will line up here.",
      empty: () => { // no image model: the stage says so instead of "press Generate"
        if (ready()) return null;
        const mdl = state.models.find((x) => x.id === "qwen-image-2.1") || state.models.find((x) => x.kind === "image");
        return mdl && (missing ??= h("div", { class: "vmissing" }, missingModel({ screen: "Image", model: mdl, text: "It runs on this Mac. Install it once, then make pictures offline." })));
      },
    },
  });
  return root;
}

// Avatars → "Use in Image": a new picture of that person
export function useAvatarInImage(id) {
  Object.assign(form, { avatars: [id], edit_image: null, control: null, control_image: null, image: null, prompt: "" });
  if (form.ratio === "Original") { form.ratio = "3:4"; [form.width, form.height] = SIZES["3:4"]; }
  location.hash = "image";
}
