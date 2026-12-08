// DOM perception for the browser tier (T3, ADR-0014). Runs inside the page via CDP (Runtime.evaluate) and returns
// a flat list of elements in AX vocabulary (roles like AXButton, AXTextField), so the planner, the fingerprints and
// the verifier work the same on DOM and AX candidates. Read-only: it never changes the page.
//
// Called as `(opts) => {...}` with opts = {only_path?: string, max_nodes?: number}.
// Frames are global screen points (top-left origin), assuming page zoom 100 % (ADR-0014).
(opts) => {
  const MAX_NODES = opts.max_nodes || 3000;
  const TEST_ID_ATTRS = ["data-testid", "data-test-id", "data-test", "data-qa"];
  const TEXT_INPUT_TYPES = new Set(["", "text", "email", "tel", "url", "number", "date", "datetime-local",
    "month", "week", "time", "search"]);

  // Viewport origin on screen. Chrome on macOS has no side or bottom window border.
  const originX = window.screenX + Math.max(0, (window.outerWidth - window.innerWidth) / 2);
  const originY = window.screenY + Math.max(0, window.outerHeight - window.innerHeight);

  const clean = (s, limit = 120) => {
    if (s === null || s === undefined) return null;
    const t = String(s).replace(/\s+/g, " ").trim();
    if (!t) return null;
    return t.length > limit ? t.slice(0, limit - 1) + "…" : t;
  };

  function cssPath(el) {
    const parts = [];
    let n = el;
    while (n && n.nodeType === 1 && n !== document.documentElement) {
      const tag = n.localName;
      let i = 1;
      for (let s = n.previousElementSibling; s; s = s.previousElementSibling) if (s.localName === tag) i++;
      parts.unshift(`${tag}:nth-of-type(${i})`);
      n = n.parentElement;
    }
    return parts.join(" > ");
  }

  function testId(el) {
    for (const a of TEST_ID_ATTRS) { const v = el.getAttribute(a); if (v) return v; }
    return null;
  }

  function roleOf(el) {
    const aria = (el.getAttribute("role") || "").split(" ")[0];
    const tag = el.localName;
    const type = (el.getAttribute("type") || "").toLowerCase();
    switch (aria) {
      case "button": return ["AXButton", null];
      case "link": return ["AXLink", null];
      case "checkbox": return ["AXCheckBox", null];
      case "switch": return ["AXCheckBox", "AXSwitch"];
      case "radio": return ["AXRadioButton", null];
      case "tab": return ["AXRadioButton", "AXTabButton"];
      case "menuitem": case "menuitemcheckbox": case "menuitemradio": return ["AXMenuItem", null];
      case "option": return ["AXMenuItem", "AXOption"];
      case "combobox": return ["AXComboBox", null];
      case "textbox": return [el.getAttribute("aria-multiline") === "true" ? "AXTextArea" : "AXTextField", null];
      case "searchbox": return ["AXTextField", "AXSearchField"];
      case "slider": return ["AXSlider", null];
      case "heading": return ["AXHeading", null];
      case "dialog": case "alertdialog": return ["AXGroup", "AXDialog"];
      case "group": case "radiogroup": case "menu": case "listbox": case "tablist": case "toolbar":
        return ["AXGroup", null];
      default: break;
    }
    if (tag === "button" || tag === "summary") return ["AXButton", null];
    if (tag === "a" && el.hasAttribute("href")) return ["AXLink", null];
    if (tag === "select") return ["AXPopUpButton", null];
    if (tag === "textarea") return ["AXTextArea", null];
    if (tag === "input") {
      if (type === "password") return ["AXSecureTextField", null];
      if (type === "checkbox") return ["AXCheckBox", null];
      if (type === "radio") return ["AXRadioButton", null];
      if (type === "range") return ["AXSlider", null];
      if (["button", "submit", "reset", "image"].includes(type)) return ["AXButton", null];
      if (type === "hidden" || type === "file" || type === "color") return [null, null];
      if (type === "search") return ["AXTextField", "AXSearchField"];
      if (TEXT_INPUT_TYPES.has(type)) return ["AXTextField", null];
      return [null, null];
    }
    if (el.isContentEditable && (!el.parentElement || !el.parentElement.isContentEditable)) return ["AXTextArea", null];
    if (/^h[1-6]$/.test(tag)) return ["AXHeading", null];
    if (tag === "td" || tag === "th") return ["AXCell", null];
    if (tag === "dialog") return ["AXGroup", "AXDialog"];
    if (tag === "fieldset" || tag === "form") return ["AXGroup", null];
    // A focusable element styled as clickable (custom buttons without ARIA).
    const ti = el.getAttribute("tabindex");
    if (ti !== null && ti !== "-1" && getComputedStyle(el).cursor === "pointer") return ["AXButton", null];
    return [null, null];
  }

  const ACTIONABLE = new Set(["AXButton", "AXLink", "AXCheckBox", "AXRadioButton", "AXMenuItem", "AXComboBox",
    "AXTextField", "AXSecureTextField", "AXTextArea", "AXSlider", "AXPopUpButton"]);
  const TEXT_INPUTS = new Set(["AXTextField", "AXSecureTextField", "AXTextArea", "AXComboBox"]);

  function labelOf(el) {
    const by = el.getAttribute("aria-labelledby");
    if (by) {
      const t = by.split(/\s+/).map((id) => document.getElementById(id)?.innerText || "").join(" ");
      if (clean(t)) return clean(t);
    }
    if (el.getAttribute("aria-label")) return clean(el.getAttribute("aria-label"));
    if (el.labels && el.labels.length) return clean(Array.from(el.labels).map((l) => l.innerText).join(" "));
    return null;
  }

  function ownText(el) {
    // Direct text of a leaf-ish element (not its whole subtree when it holds controls).
    if (el.querySelector("button, input, select, textarea, a[href]")) {
      let t = "";
      for (const c of el.childNodes) if (c.nodeType === 3) t += c.textContent;
      return clean(t);
    }
    return clean(el.innerText);
  }

  function isDisabled(el) {
    if (el.disabled) return true;
    if (el.closest("[aria-disabled=true]")) return true;
    if (el.closest("fieldset[disabled]") && !el.closest("legend")) return true;
    if (el.closest("[inert]")) return true;
    return false;
  }

  function rendered(el, cs) {
    if (cs.display === "none" || cs.visibility === "hidden" || cs.visibility === "collapse") return false;
    if (Number(cs.opacity) === 0) return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  }

  // {visible, offscreen}: visible = some inner point is in the viewport and hits this element (not covered by a
  // modal or a sticky header); offscreen = no inner point is in the viewport at all (scrolled away, not covered).
  function onScreen(el, r) {
    const vw = window.innerWidth, vh = window.innerHeight;
    const pts = [[0.5, 0.5], [0.2, 0.5], [0.8, 0.5], [0.5, 0.2], [0.5, 0.8]];
    let inside = false;
    for (const [fx, fy] of pts) {
      const x = r.left + r.width * fx, y = r.top + r.height * fy;
      if (x < 0 || y < 0 || x >= vw || y >= vh) continue;
      inside = true;
      const hit = document.elementFromPoint(x, y);
      if (!hit) continue;
      if (hit === el || el.contains(hit) || hit.contains(el)) return { visible: true, offscreen: false };
      const lbl = hit.closest("label");
      if (lbl && el.labels && Array.from(el.labels).includes(lbl)) return { visible: true, offscreen: false };
    }
    return { visible: false, offscreen: !inside };
  }

  function valueOf(el, role) {
    if (role === "AXSecureTextField") return [null, !!el.value];
    if (role === "AXCheckBox" || role === "AXRadioButton") {
      if ("checked" in el && el.localName === "input") return [el.checked ? "1" : "0", false];
      const a = el.getAttribute("aria-checked") ?? el.getAttribute("aria-selected");
      return [a === "true" ? "1" : "0", false];
    }
    if (el.localName === "select") {
      const o = el.selectedOptions && el.selectedOptions[0];
      return [o ? clean(o.label || o.text, 200) ?? "" : "", false];
    }
    if (el.localName === "input" || el.localName === "textarea") return [el.value ?? "", false];
    if (role === "AXTextArea" || role === "AXTextField") return [clean(el.innerText, 500) ?? "", false];
    if (role === "AXSlider") return [el.value ?? el.getAttribute("aria-valuenow"), false];
    // Toggle buttons report pressed state like a checkbox.
    if (role === "AXButton" && el.hasAttribute("aria-pressed")) return [el.getAttribute("aria-pressed") === "true" ? "1" : "0", false];
    // A custom picker (segmented control, radio group, tab list): its value is the chosen option's text, as AX
    // reports for a radio group.
    if (role === "AXGroup") {
      const chosen = el.querySelector("[aria-pressed=true], [aria-checked=true], [aria-selected=true], input:checked");
      if (chosen) return [clean(chosen.innerText || chosen.getAttribute("aria-label") || chosen.value), false];
    }
    return [null, false];
  }

  function frameOf(r) {
    return { x: originX + r.left, y: originY + r.top, w: r.width, h: r.height };
  }

  // Candidates: interactive and text-bearing elements, plus groups that carry a test id or an ARIA role.
  const all = opts.only_path ? [document.querySelector(opts.only_path)].filter(Boolean)
    : Array.from(document.body ? document.body.querySelectorAll("*") : []);
  const nodes = [];
  const byEl = new Map();
  let truncated = false;
  let secure = false;
  const active = document.activeElement;
  for (const el of all) {
    if (nodes.length >= MAX_NODES) { truncated = true; break; }
    const [role0, subrole] = roleOf(el);
    let role = role0;
    const tid = testId(el);
    const tag = el.localName;
    if (!role) {
      if (["script", "style", "noscript", "template", "svg", "path", "br", "option", "optgroup"].includes(tag)) continue;
      // Leaf text (paragraphs, labels, spans, list items): text-bearing for reading steps and nearby text.
      let leafText = false;
      for (const c of el.childNodes) if (c.nodeType === 3 && c.textContent.trim()) { leafText = true; break; }
      if (leafText) role = "AXStaticText";
      else if (tid) role = "AXGroup";
      else continue;
    }
    const cs = getComputedStyle(el);
    if (!rendered(el, cs)) {
      if (role === "AXSecureTextField") { /* not on screen: doesn't count */ }
      continue;
    }
    if (role === "AXSecureTextField") secure = true;
    const r = el.getBoundingClientRect();
    const [value, redacted] = valueOf(el, role);
    const actionable = ACTIONABLE.has(role);
    let title = null;
    if (role === "AXButton" || role === "AXLink" || role === "AXMenuItem" || role === "AXHeading"
      || role === "AXRadioButton" && el.localName !== "input" || role === "AXCheckBox" && el.localName !== "input") {
      title = ownText(el) || clean(el.getAttribute("value")) || clean(el.getAttribute("title")) || clean(el.getAttribute("alt"));
    } else if (role === "AXStaticText" || role === "AXCell") {
      title = ownText(el);
    } else if (role === "AXGroup") {
      title = clean(el.getAttribute("aria-label")) || clean(el.querySelector("legend, h1, h2, h3, h4")?.innerText);
    }
    let label = labelOf(el);
    if (!label && (role === "AXCheckBox" || role === "AXRadioButton") && el.localName === "input") {
      label = clean(el.parentElement?.innerText);
    }
    if (label && label === title) label = null;
    const n = {
      path: cssPath(el),
      role,
      subrole,
      identifier: tid || clean(el.id, 200),
      own_test_id: !!tid,
      title,
      label,
      value: role === "AXStaticText" || role === "AXCell" ? null : value,
      value_redacted: redacted,
      placeholder: clean(el.getAttribute("placeholder")),
      enabled: !isDisabled(el),
      focused: el === active,
      frame: frameOf(r),
      ...onScreen(el, r),
      actionable,
      text_input: TEXT_INPUTS.has(role),
      tag,
      nearby_text: [],
      section: null,
    };
    nodes.push(n);
    byEl.set(el, n);
  }

  // A test id on a wrapper that holds exactly one control names that control (and only it).
  for (const [el, n] of byEl) {
    if (!n.actionable || n.own_test_id) continue;
    let p = el.parentElement;
    for (let depth = 0; p && depth < 3; depth++, p = p.parentElement) {
      const tid = testId(p);
      if (!tid) continue;
      // Counted from the DOM, not from this pass: a single-element re-read (only_path) must agree with the
      // full perception, or the target looks changed (S11: stale_state on every segment button).
      const controls = Array.from(p.querySelectorAll("*")).filter((d) => {
        const r = roleOf(d)[0];
        return r && ACTIONABLE.has(r) && rendered(d, getComputedStyle(d));
      });
      if (controls.length === 1) {
        n.identifier = tid;
        const g = byEl.get(p);
        if (g && g.role === "AXGroup") g.identifier = null;
      }
      break;
    }
  }

  // The item a control belongs to: the closest row-like ancestor (tr, [role=row], li, or an element repeated
  // among its siblings, like a grid row or a card) and that row's first text that isn't the control's own.
  function rowLabel(el, own) {
    const firstText = (row) => {
      const walker = document.createTreeWalker(row, NodeFilter.SHOW_TEXT);
      for (let t = walker.nextNode(); t; t = walker.nextNode()) {
        const parent = t.parentElement;
        if (!parent || parent.closest("button, a, input, select, textarea, label")) continue;
        const text = clean(t.textContent, 60);
        if (!text || own.has(text) || /^[\d\s.,₹:/-]+$/.test(text)) continue;
        return text;
      }
      return null;
    };
    const explicit = el.closest("tr, [role=row], li");
    if (explicit) return firstText(explicit);
    for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
      const sibs = p.parentElement ? Array.from(p.parentElement.children) : [];
      if (sibs.filter((s) => s.localName === p.localName && s.className === p.className).length < 3) continue;
      const text = firstText(p);
      if (text) return text;
    }
    return null;
  }

  // Nearby text (PRD §4.2): the closest label left of or above a control, and its section title.
  if (!opts.only_path) {
    const texts = nodes.filter((n) => (n.role === "AXStaticText" || n.role === "AXHeading") && n.visible && n.title);
    const dist = (t, c) => {
      const a = t.frame, b = c.frame;
      const vOverlap = Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y);
      if (vOverlap > Math.min(a.h, b.h) * 0.5) {
        const gap = b.x - (a.x + a.w);
        if (gap >= -2 && gap <= 300) return Math.max(gap, 0);
      }
      const hOverlap = Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x);
      if (hOverlap > 0) {
        const gap = b.y - (a.y + a.h);
        if (gap >= -2 && gap <= 60) return Math.max(gap, 0) + 10;
      }
      return null;
    };
    for (const [el, n] of byEl) {
      if (!n.actionable || !n.visible) continue;
      const own = new Set([n.title, n.label, n.value].filter(Boolean));
      const found = [];
      for (const t of texts) {
        if (own.has(t.title)) continue;
        const d = dist(t, n);
        if (d !== null) found.push([d, t.title]);
      }
      found.sort((x, y) => x[0] - y[0]);
      const out = [];
      for (const [, t] of found) { if (!out.includes(t)) out.push(t); if (out.length === 2) break; }
      // The row a control sits in (a table row, a list item, a repeated card or grid row): its leading text
      // names the item ("Open" in the Amberleaf row).
      const rowText = rowLabel(el, own);
      if (rowText) { const i = out.indexOf(rowText); if (i >= 0) out.splice(i, 1); out.unshift(rowText); }
      if (out.length > 3) out.length = 3;
      const sec = el.closest("section, fieldset, form, [role=dialog], dialog, [role=group]");
      const secTitle = sec && (clean(sec.getAttribute("aria-label")) ||
        clean(sec.querySelector("legend, h1, h2, h3, h4")?.innerText, 60));
      if (secTitle && !out.includes(secTitle) && !own.has(secTitle)) out.push(secTitle);
      n.nearby_text = out;
      n.section = secTitle || null;
    }
  }

  return {
    url: location.href,
    title: document.title,
    focused_path: active && active !== document.body ? cssPath(active) : null,
    focused_secure: !!(active && active.localName === "input" && (active.getAttribute("type") || "").toLowerCase() === "password"),
    secure_fields_present: secure,
    viewport: { x: originX, y: originY, w: window.innerWidth, h: window.innerHeight },
    nodes,
    truncated,
    count: all.length,
  };
}
