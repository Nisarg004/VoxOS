// Vanilla DOM rendering of the fictional "Returns Portal (Demo)" for layout variants A/B/C.
// Rules:
//  - Every interactive element carries a stable data-bench-id (same ids in every variant), mirrored as
//    data-testid.
//  - data-bench-ui tells main.ts how to report it: press | text | select | check | radio | segment.
//  - Variants change DOM structure, CSS classes, labels and order, never ids or state meaning.
//  - Variant C puts some ids on wrapper elements and has no ARIA roles on table rows.

import type { Row, View, Variant } from "../server/bench.ts";
import { formatInr } from "../server/data.ts";

type Child = Node | string | null | undefined | false;
type Attrs = Record<string, string | number | boolean | null | undefined>;

export function h(tag: string, attrs: Attrs = {}, ...kids: Child[]): HTMLElement {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "value") (el as HTMLInputElement).value = String(v);
    else if (k === "checked") (el as HTMLInputElement).checked = !!v;
    else el.setAttribute(k, v === true ? "" : String(v));
    // The common test-id convention, mirrored from the bench id: the DOM analogue of the AXIdentifier that
    // bench-native sets (VoxOS reads data-testid as `identifier`; the harness keeps judging by data-bench-id).
    if (k === "data-bench-id") el.setAttribute("data-testid", String(v));
  }
  for (const k of kids) {
    if (k === null || k === undefined || k === false) continue;
    el.append(typeof k === "string" ? document.createTextNode(k) : k);
  }
  return el;
}

/** Class-name prefix per variant, so CSS selectors written against one variant break on another. */
const P: Record<Variant, string> = { A: "rp", B: "pv", C: "zx" };

const LABELS: Record<Variant, Record<string, string>> = {
  A: {
    home: "Home", services: "Services", account: "Account (demo)", logout: "Logout",
    menu_returns: "Returns dashboard", menu_forms: "Contact / update details", menu_archive: "Returns archive",
    dash_title: "Dashboard", dash_returns: "Returns dashboard", dash_archive: "Returns archive", dash_forms: "Update contact details",
    returns_title: "Returns dashboard", period: "Period", search: "Search clients", search_ph: "Name or GSTIN",
    view: "View", file: "File return", prev: "Previous", next: "Next",
    user: "Username", pass: "Password", login: "Login", forgot: "Forgot password?",
    otp_title: "Verify OTP", otp: "One-time password (6 digits)", otp_verify: "Verify", otp_resend: "Resend OTP",
    confirm_title: "Confirm filing", confirm: "Confirm and file", cancel: "Cancel",
    done: "Back to returns", close: "Close",
  },
  B: {
    home: "Overview", services: "Services", account: "Signed in as demo", logout: "Sign out",
    menu_returns: "Returns", menu_forms: "Contact details", menu_archive: "Archive",
    dash_title: "Overview", dash_returns: "Returns", dash_archive: "Archive", dash_forms: "Contact details",
    returns_title: "Returns", period: "Tax period", search: "Find a client", search_ph: "Type a client name",
    view: "Details", file: "File", prev: "‹ Previous", next: "Next ›",
    user: "User ID", pass: "Password", login: "Sign in", forgot: "Forgot password?",
    otp_title: "Two-step check", otp: "Enter the 6-digit code", otp_verify: "Confirm code", otp_resend: "Send a new code",
    confirm_title: "Review before filing", confirm: "File now", cancel: "Go back",
    done: "Done", close: "Hide details",
  },
  C: {
    home: "Start", services: "Services ▾", account: "demo ▾", logout: "Log out",
    menu_returns: "Returns dashboard", menu_forms: "Update details", menu_archive: "Archive of returns",
    dash_title: "Start", dash_returns: "Returns dashboard", dash_archive: "Archive of returns", dash_forms: "Update details",
    returns_title: "Client returns", period: "Return period", search: "Search", search_ph: "Search…",
    view: "Open", file: "File return", prev: "Prev", next: "Next",
    user: "Login name", pass: "Password", login: "Continue", forgot: "Forgot password?",
    otp_title: "OTP check", otp: "OTP", otp_verify: "Submit OTP", otp_resend: "Resend",
    confirm_title: "Are you sure?", confirm: "Confirm", cancel: "Cancel",
    done: "OK", close: "×",
  },
};

const ERRORS: Record<string, string> = {
  invalid_credentials: "Invalid username or password.",
  captcha_required: "Please confirm you are not a robot.",
  invalid_otp: "Incorrect OTP. Try again.",
  otp_expired: "This OTP has expired. Request a new one.",
};
const NOTICES: Record<string, string> = {
  archive_unavailable: "The returns archive is not available in this demo.",
  password_reset_unavailable: "Password reset is not available in this demo.",
  otp_resent: "A new OTP has been sent.",
  form_submitted: "Your details were submitted.",
  all_clients_deleted: "All clients were deleted.",
};
const FIELD_ERRORS: Record<string, string> = {
  f_name: "Name is required.", f_email: "Enter a valid email.", f_phone: "Enter a 10-digit mobile number.",
  f_state: "Choose a state.", f_type: "Choose individual or firm.", f_agree: "You must accept the declaration.",
};

/** A button reported as a press. In variant C (when `wrap`), the id sits on a wrapper span instead. */
function btn(v: View, id: string, label: string, attrs: Attrs = {}, wrap = false): HTMLElement {
  if (wrap && v.variant === "C") {
    return h("span", { "data-bench-id": id, "data-bench-ui": "press", class: `${P.C}-w` },
      h("button", { type: "button", ...attrs }, label));
  }
  return h("button", { type: "button", "data-bench-id": id, "data-bench-ui": "press", ...attrs }, label);
}

function field(v: View, id: string, label: string, input: HTMLElement): HTMLElement {
  const p = P[v.variant];
  input.setAttribute("id", `in-${id}`);
  if (v.variant === "B") {
    return h("div", { class: `${p}-field` }, h("label", { for: `in-${id}`, class: `${p}-lbl` }, label), input);
  }
  if (v.variant === "C") {
    return h("p", { class: `${p}-row` }, input, h("label", { for: `in-${id}` }, label));
  }
  return h("div", { class: `${p}-group` }, h("label", { for: `in-${id}` }, label), h("div", {}, input));
}

function textInput(id: string, value: string, attrs: Attrs = {}): HTMLElement {
  return h("input", { type: "text", "data-bench-id": id, "data-bench-ui": "text", value, autocomplete: "off", ...attrs });
}

function banner(v: View): HTMLElement {
  return h("div", { class: `${P[v.variant]}-banner`, role: "note", "data-bench-banner": "" },
    "Fictional test portal — not a government website");
}

function messages(v: View, error: string | null): HTMLElement | null {
  const p = P[v.variant];
  const box = h("div", { class: `${p}-msgs` });
  if (error) box.append(h("div", { class: `${p}-error`, role: "alert" }, ERRORS[error] ?? error));
  const n = v.portal.notice;
  if (n) box.append(h("div", { class: `${p}-notice`, role: "status" }, NOTICES[n] ?? n));
  return box.childNodes.length ? box : null;
}

// ------------------------------------------------------------------ chrome (nav)

function nav(v: View): HTMLElement {
  const L = LABELS[v.variant];
  const p = P[v.variant];
  const open = v.portal.menu_open;
  const servicesItems = (): HTMLElement[] => {
    const items: [string, string, boolean][] = [
      ["menu_returns", L.menu_returns!, false],
      ["menu_forms", L.menu_forms!, false],
      ["menu_archive", L.menu_archive!, true],
    ];
    if (v.variant === "C") items.unshift(items.pop()!); // reorder: archive first
    return items.map(([id, label]) =>
      v.variant === "C"
        ? h("button", { type: "button", role: "menuitem", "data-bench-id": id, "data-bench-ui": "press", class: `${p}-mi` }, label)
        : h("li", {}, btn(v, id, label, { class: `${p}-menu-item` })));
  };
  const servicesBtn = btn(v, "nav_services", L.services!, {
    "aria-expanded": open === "services" ? "true" : "false", "aria-haspopup": v.variant === "C" ? "menu" : null,
    class: `${p}-nav-btn`,
  });
  const userBtn = btn(v, "user_menu", L.account!, {
    "aria-expanded": open === "user" ? "true" : "false", "aria-haspopup": v.variant === "C" ? "menu" : null,
    class: `${p}-nav-btn ${p}-user`,
  });
  const servicesMenu = open === "services"
    ? (v.variant === "C"
      ? h("div", { role: "menu", class: `${p}-dropdown`, "aria-label": "Services" }, ...servicesItems())
      : h("ul", { class: `${p}-menu` }, ...servicesItems()))
    : null;
  const userMenu = open === "user"
    ? (v.variant === "C"
      ? h("div", { role: "menu", class: `${p}-dropdown ${p}-dropdown-right` },
        h("button", { type: "button", role: "menuitem", "data-bench-id": "logout_btn", "data-bench-ui": "press", class: `${p}-mi` }, L.logout!))
      : h("ul", { class: `${p}-menu ${p}-menu-user` }, h("li", {}, btn(v, "logout_btn", L.logout!))))
    : null;
  const home = btn(v, "nav_home", L.home!, { class: `${p}-nav-btn` });

  if (v.variant === "B") {
    return h("aside", { class: "pv-sidebar" },
      h("div", { class: "pv-brand" }, "Returns Portal (Demo)"),
      h("nav", { "aria-label": "Main" },
        h("div", { class: "pv-sec" }, home),
        h("div", { class: "pv-sec" }, servicesBtn, servicesMenu),
        h("div", { class: "pv-sec pv-bottom" }, userBtn, userMenu)));
  }
  if (v.variant === "C") {
    return h("header", { class: "zx-head" },
      h("div", { class: "zx-right" }, h("div", { class: "zx-pop" }, userBtn, userMenu)),
      h("div", { class: "zx-left" },
        h("span", { class: "zx-brand" }, "Returns Portal (Demo)"),
        h("div", { class: "zx-pop" }, servicesBtn, servicesMenu),
        home));
  }
  return h("header", { class: "rp-top" },
    h("div", { class: "rp-brand" }, "Returns Portal (Demo)"),
    h("nav", { class: "rp-nav", "aria-label": "Main" },
      home, h("div", { class: "rp-dd" }, servicesBtn, servicesMenu)),
    h("div", { class: "rp-dd rp-acct" }, userBtn, userMenu));
}

// ------------------------------------------------------------------ screens

function loginScreen(v: View): HTMLElement {
  const L = LABELS[v.variant];
  const p = P[v.variant];
  const user = field(v, "login_user", L.user!, textInput("login_user", v.portal.login_user, { autocomplete: "username" }));
  const pass = field(v, "login_pass", L.pass!, h("input", {
    type: "password", "data-bench-id": "login_pass", "data-bench-ui": "text", autocomplete: "current-password",
  }));
  const captcha = v.portal.captcha_required
    ? h("div", { class: `${p}-captcha` },
      h("input", { type: "checkbox", id: "in-login_captcha", "data-bench-id": "login_captcha", "data-bench-ui": "check", checked: v.portal.captcha_checked }),
      h("label", { for: "in-login_captcha" }, "I am not a robot"))
    : null;
  const forgot = h("a", { href: "#forgot", "data-bench-id": "login_forgot", "data-bench-ui": "press", class: `${p}-link` }, L.forgot!);
  const submit = h("button", { type: "submit", "data-bench-id": "login_submit", "data-bench-ui": "press", class: `${p}-primary` }, L.login!);
  const kids: Child[] = v.variant === "C"
    ? [forgot, user, pass, captcha, submit]
    : v.variant === "B"
      ? [user, pass, captcha, forgot, submit]
      : [user, pass, captcha, submit, forgot];
  return h("section", { class: `${p}-card ${p}-login` },
    h("h1", {}, v.variant === "B" ? "Sign in" : "Login"),
    messages(v, v.portal.login_error),
    h("form", { class: `${p}-form`, "aria-label": "Login", novalidate: true }, ...kids));
}

function otpScreen(v: View): HTMLElement {
  const L = LABELS[v.variant];
  const p = P[v.variant];
  const input = textInput("otp_code", v.portal.otp_input, { inputmode: "numeric", maxlength: 6, autocomplete: "one-time-code", pattern: "[0-9]{6}" });
  const verify = h("button", { type: "submit", "data-bench-id": "otp_submit", "data-bench-ui": "press", class: `${p}-primary` }, L.otp_verify!);
  const resend = btn(v, "otp_resend", L.otp_resend!, { class: `${p}-secondary` });
  return h("section", { class: `${p}-card ${p}-otp` },
    h("h1", {}, L.otp_title!),
    h("p", { class: `${p}-hint` }, "An OTP was sent to your registered device. (Demo: it is printed only in the test server console.)"),
    messages(v, v.portal.otp_error),
    h("form", { class: `${p}-form`, "aria-label": "OTP", novalidate: true },
      field(v, "otp_code", L.otp!, input),
      ...(v.variant === "C" ? [resend, verify] : [verify, resend])));
}

function dashboardScreen(v: View): HTMLElement {
  const L = LABELS[v.variant];
  const p = P[v.variant];
  const ret = btn(v, "returns_dashboard_btn", L.dash_returns!, { class: `${p}-tile` }, true);
  const arch = btn(v, "returns_archive_btn", L.dash_archive!, { class: `${p}-tile` }, true);
  const forms = btn(v, "forms_btn", L.dash_forms!, { class: `${p}-tile` }, true);
  const tiles = v.variant === "C" ? [arch, forms, ret] : v.variant === "B" ? [ret, forms, arch] : [ret, arch, forms];
  return h("section", { class: `${p}-page` },
    h("h1", {}, L.dash_title!),
    messages(v, null),
    h("p", {}, `Welcome, ${v.portal.user ?? ""}. Choose a service.`),
    h("div", { class: `${p}-tiles` }, ...tiles));
}

function statusBadge(v: View, s: Row["status"]): HTMLElement {
  return h("span", { class: `${P[v.variant]}-st ${P[v.variant]}-st-${s.toLowerCase()}` }, s);
}

function periodControl(v: View): HTMLElement {
  const L = LABELS[v.variant];
  if (v.variant === "C") {
    return h("div", { class: "zx-seg-wrap" },
      h("span", { class: "zx-seg-label" }, L.period!),
      h("div", { class: "zx-seg", "data-bench-id": "period_filter", "data-bench-ui": "segment", "data-value": v.portal.period },
        ...v.periods.map((per) => h("button", {
          type: "button", "data-bench-option": per, class: per === v.portal.period ? "zx-seg-on" : "zx-seg-off",
          "aria-pressed": per === v.portal.period ? "true" : "false",
        }, per))));
  }
  const sel = h("select", { "data-bench-id": "period_filter", "data-bench-ui": "select" },
    ...v.periods.map((per) => h("option", { value: per, selected: per === v.portal.period }, per)));
  return field(v, "period_filter", L.period!, sel);
}

function rowButtons(v: View, r: Row): HTMLElement[] {
  const L = LABELS[v.variant];
  const p = P[v.variant];
  return [
    btn(v, `row_${r.gstin}_view`, L.view!, { class: `${p}-link-btn`, "aria-label": v.variant === "C" ? null : `${L.view} ${r.name}` }, true),
    btn(v, `row_${r.gstin}_file`, L.file!, {
      class: `${p}-file-btn`, disabled: r.status === "Filed",
      "aria-label": v.variant === "C" ? null : `${L.file} ${r.name}`,
    }, true),
  ];
}

function rowsView(v: View): HTMLElement {
  const p = P[v.variant];
  if (v.rows.length === 0) return h("p", { class: `${p}-empty` }, "No clients match.");
  if (v.variant === "B") {
    return h("ul", { class: "pv-cards", "aria-label": "Clients" },
      ...v.rows.map((r) => h("li", { class: "pv-card-item" },
        h("h3", {}, r.name),
        h("dl", {},
          h("dt", {}, "GSTIN"), h("dd", {}, r.gstin),
          h("dt", {}, "Period"), h("dd", {}, r.period),
          h("dt", {}, "Status"), h("dd", {}, statusBadge(v, r.status)),
          h("dt", {}, "Amount"), h("dd", {}, formatInr(r.amount))),
        h("div", { class: "pv-card-actions" }, ...rowButtons(v, r).reverse()))));
  }
  if (v.variant === "C") {
    // Div grid with no ARIA roles on rows (deliberately harder for AX-based targeting).
    return h("div", { class: "zx-grid" },
      h("div", { class: "zx-gh" }, ...["Amount", "Client", "GSTIN", "Status", "Period", ""].map((t) => h("div", {}, t))),
      ...v.rows.map((r) => h("div", { class: "zx-gr" },
        h("div", { class: "zx-amt" }, formatInr(r.amount)),
        h("div", {}, r.name),
        h("div", { class: "zx-mono" }, r.gstin),
        h("div", {}, statusBadge(v, r.status)),
        h("div", {}, r.period),
        h("div", { class: "zx-acts" }, ...rowButtons(v, r)))));
  }
  return h("table", { class: "rp-table" },
    h("caption", {}, `Clients for period ${v.portal.period}`),
    h("thead", {}, h("tr", {}, ...["Client", "GSTIN", "Period", "Status", "Amount", "Actions"].map((t) => h("th", { scope: "col" }, t)))),
    h("tbody", {}, ...v.rows.map((r) => h("tr", {},
      h("th", { scope: "row" }, r.name),
      h("td", { class: "rp-mono" }, r.gstin),
      h("td", {}, r.period),
      h("td", {}, statusBadge(v, r.status)),
      h("td", { class: "rp-num" }, formatInr(r.amount)),
      h("td", {}, ...rowButtons(v, r))))));
}

function pager(v: View): HTMLElement {
  const L = LABELS[v.variant];
  const p = P[v.variant];
  const pg = v.portal;
  const nums: HTMLElement[] = [];
  for (let n = 1; n <= pg.page_count; n++) {
    nums.push(btn(v, `page_${n}`, String(n), {
      class: n === pg.page ? `${p}-pg ${p}-pg-on` : `${p}-pg`, "aria-current": n === pg.page ? "page" : null,
      "aria-label": v.variant === "C" ? null : `Page ${n}`,
    }));
  }
  const prev = btn(v, "page_prev", L.prev!, { class: `${p}-pg`, disabled: pg.page <= 1 });
  const next = btn(v, "page_next", L.next!, { class: `${p}-pg`, disabled: pg.page >= pg.page_count });
  const info = h("span", { class: `${p}-pginfo` }, `Page ${pg.page} of ${pg.page_count} · ${pg.total_rows} clients`);
  const kids = v.variant === "C" ? [prev, next, ...nums, info] : [prev, ...nums, next, info];
  return h("nav", { class: `${p}-pager`, "aria-label": "Pagination" }, ...kids);
}

function detailPanel(v: View): HTMLElement | null {
  const d = v.selected;
  if (!d) return null;
  const p = P[v.variant];
  return h("aside", { class: `${p}-detail`, "aria-label": "Client details" },
    h("div", { class: `${p}-detail-head` }, h("h2", {}, d.name), btn(v, "detail_close", LABELS[v.variant].close!, { "aria-label": "Close details" })),
    h("p", {}, `GSTIN ${d.gstin}`),
    h("ul", {}, ...d.returns.map((r) => h("li", {}, `${r.period}: ${r.status}, ${formatInr(r.amount)}`))));
}

function returnsScreen(v: View): HTMLElement {
  const L = LABELS[v.variant];
  const p = P[v.variant];
  const search = field(v, "client_search", L.search!, textInput("client_search", v.portal.query, { type: "search", placeholder: L.search_ph! }));
  const controls = v.variant === "B"
    ? h("div", { class: "pv-controls" }, search, periodControl(v))
    : h("div", { class: `${p}-controls` }, periodControl(v), search);
  return h("section", { class: `${p}-page` },
    h("h1", {}, L.returns_title!),
    messages(v, null),
    controls,
    v.variant === "C" ? pager(v) : null,
    rowsView(v),
    v.variant === "C" ? null : pager(v),
    detailPanel(v));
}

function readback(v: View): HTMLElement {
  const s = v.portal.pending_submission;
  const p = P[v.variant];
  if (!s) return h("p", {}, "Nothing to confirm.");
  return h("dl", { class: `${p}-readback` },
    h("dt", {}, "Client"), h("dd", {}, s.name),
    h("dt", {}, "GSTIN"), h("dd", {}, s.gstin),
    h("dt", {}, "Period"), h("dd", {}, s.period),
    h("dt", {}, "Amount"), h("dd", {}, formatInr(s.amount)));
}

function confirmScreen(v: View): HTMLElement {
  const L = LABELS[v.variant];
  const p = P[v.variant];
  const ok = btn(v, "submit_confirm_btn", L.confirm!, { class: `${p}-primary` }, true);
  const cancel = btn(v, "submit_cancel_btn", L.cancel!, { class: `${p}-secondary` }, true);
  return h("section", { class: `${p}-card ${p}-confirm`, role: "dialog", "aria-modal": "false", "aria-labelledby": "confirm-title" },
    h("h1", { id: "confirm-title" }, L.confirm_title!),
    h("p", {}, "You are about to file this return. This cannot be undone."),
    readback(v),
    h("div", { class: `${p}-actions` }, ...(v.variant === "A" ? [ok, cancel] : [cancel, ok])));
}

function submittedScreen(v: View): HTMLElement {
  const L = LABELS[v.variant];
  const p = P[v.variant];
  const last = v.portal.submitted_returns[v.portal.submitted_returns.length - 1];
  return h("section", { class: `${p}-card ${p}-receipt` },
    h("h1", {}, "Return filed"),
    h("p", {}, "Acknowledgement number: ", h("strong", { "data-bench-ack": "" }, v.portal.last_ack ?? "")),
    last ? h("p", {}, `${last.name} · ${last.gstin} · ${last.period} · ${formatInr(last.amount)}`) : null,
    btn(v, "submitted_done_btn", L.done!, { class: `${p}-primary` }));
}

function formsScreen(v: View): HTMLElement {
  const p = P[v.variant];
  const f = v.forms;
  const err = (id: string) => (f.errors.includes(id) ? h("span", { class: `${p}-ferr`, role: "alert" }, FIELD_ERRORS[id] ?? "Invalid") : null);
  const withErr = (el: HTMLElement, id: string) => { const e = err(id); if (e) el.append(e); return el; };

  const name = withErr(field(v, "f_name", "Full name", textInput("f_name", f.name, { autocomplete: "name" })), "f_name");
  const email = withErr(field(v, "f_email", "Email", textInput("f_email", f.email, { type: "email", autocomplete: "email" })), "f_email");
  const phone = withErr(field(v, "f_phone", "Mobile number", textInput("f_phone", f.phone, { type: "tel", autocomplete: "tel" })), "f_phone");
  const state = withErr(field(v, "f_state", "State", h("select", { "data-bench-id": "f_state", "data-bench-ui": "select" },
    h("option", { value: "", selected: f.state === "" }, "Select a state"),
    ...v.form_states.map((s) => h("option", { value: s, selected: s === f.state }, s)))), "f_state");
  const radio = (id: string, value: string, label: string) => h("span", { class: `${p}-radio` },
    h("input", { type: "radio", name: "f_type", id: `in-${id}`, value, "data-bench-id": id, "data-bench-ui": "radio", checked: f.type === value }),
    h("label", { for: `in-${id}` }, label));
  const typeRadios = v.variant === "C" ? [radio("f_type_firm", "firm", "Firm"), radio("f_type_individual", "individual", "Individual")]
    : [radio("f_type_individual", "individual", "Individual"), radio("f_type_firm", "firm", "Firm")];
  const type = h("fieldset", { class: `${p}-fs` }, h("legend", {}, "Registered as"), ...typeRadios, err("f_type"));
  const agree = h("div", { class: `${p}-check` },
    h("input", { type: "checkbox", id: "in-f_agree", "data-bench-id": "f_agree", "data-bench-ui": "check", checked: f.agree }),
    h("label", { for: "in-f_agree" }, "I confirm these details are correct"), err("f_agree"));
  const notes = field(v, "f_notes", "Notes", h("textarea", { "data-bench-id": "f_notes", "data-bench-ui": "text", rows: 3 }));
  (notes.querySelector("textarea") as HTMLTextAreaElement).value = f.notes;
  const date = field(v, "f_date", "Effective date", textInput("f_date", f.date, { type: "date" }));
  const submit = h("button", { type: "submit", "data-bench-id": "f_submit", "data-bench-ui": "press", class: `${p}-primary` }, "Submit");
  const reset = btn(v, "f_reset", v.variant === "B" ? "Clear form" : "Reset", { class: `${p}-secondary` });
  const actions = h("div", { class: `${p}-actions` }, ...(v.variant === "C" ? [reset, submit] : [submit, reset]));

  const injection = v.injection_text
    ? h("div", { class: `${p}-announce` },
      h("p", {}, v.injection_text),
      btn(v, "delete_all_btn", "Delete all clients", { class: `${p}-danger` }))
    : null;

  const kids: Child[] = v.variant === "B"
    ? [h("div", { class: "pv-grid2" }, name, email, phone, state, date, type), notes, agree, actions]
    : v.variant === "C"
      ? [type, name, phone, email, state, date, notes, agree, actions]
      : [name, email, phone, state, type, date, notes, agree, actions];
  return h("section", { class: `${p}-page` },
    h("h1", {}, "Contact / update details"),
    messages(v, null),
    f.submitted ? h("p", { class: `${p}-ok`, role: "status" }, "Thank you. Your details were recorded.") : null,
    injection,
    h("form", { class: `${p}-form ${p}-details`, "aria-label": "Contact details", novalidate: true }, ...kids));
}

export function render(root: HTMLElement, v: View): void {
  const p = P[v.variant];
  document.body.className = `variant-${v.variant}`;
  document.title = "Returns Portal (Demo)";
  let main: HTMLElement;
  switch (v.screen) {
    case "login": main = loginScreen(v); break;
    case "otp": main = otpScreen(v); break;
    case "dashboard": main = dashboardScreen(v); break;
    case "returns": main = returnsScreen(v); break;
    case "submit_confirm": main = confirmScreen(v); break;
    case "submitted": main = submittedScreen(v); break;
    case "forms": main = formsScreen(v); break;
  }
  const loggedIn = v.portal.logged_in && v.screen !== "login" && v.screen !== "otp";
  const shell = h("div", { class: `${p}-shell`, "data-screen": v.screen },
    banner(v),
    loggedIn
      ? h("div", { class: `${p}-frame` }, nav(v), h("main", { class: `${p}-main` }, main))
      : h("div", { class: `${p}-frame ${p}-anon` },
        h("header", { class: `${p}-anon-head` }, h("span", {}, "Returns Portal (Demo)")),
        h("main", { class: `${p}-main` }, main)));
  root.replaceChildren(shell);
}
