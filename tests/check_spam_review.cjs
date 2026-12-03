const fs = require("node:fs");
const path = require("node:path");
const assert = require("node:assert/strict");
const { JSDOM } = require("jsdom");
const ts = require("typescript");
const { parse, compileScript } = require("@vue/compiler-sfc");
const dom = new JSDOM('<div id="app"></div>', {
  url: "https://example.invalid/helpdesk/spam-review",
});
for (const k of [
  "window",
  "document",
  "Element",
  "HTMLElement",
  "SVGElement",
  "Node",
  "Event",
])
  global[k] = dom.window[k];
dom.window.HTMLDialogElement.prototype.showModal = function () {
  this.open = true;
};
dom.window.HTMLDialogElement.prototype.close = function () {
  this.open = false;
  this.dispatchEvent(new Event("close"));
};
const vue = require("vue");
const source = fs.readFileSync(
  path.join(__dirname, "../desk/src/pages/SpamReview.vue"),
  "utf8"
);
const { descriptor } = parse(source);
const compiled = compileScript(descriptor, {
  id: "spam-review-test",
  inlineTemplate: true,
});
const js = ts.transpileModule(compiled.content, {
  compilerOptions: {
    module: ts.ModuleKind.CommonJS,
    target: ts.ScriptTarget.ES2022,
  },
}).outputText;
const fixture = {
  name: "spam-one",
  subject: "Rates <img src=x onerror=alert(1)>",
  sender: "supplier@example.invalid",
  email_account: "Contracts",
  email_date: "2026-12-01 08:30:00",
  imported_at: "2026-12-03 12:00:00",
  status: "Under review",
  preview_text: "<script>untrusted email</script>",
  raw_email: "/private/files/one.eml",
  attachments: [{ index: 0, filename: "rates.pdf", size: 1024 }],
};
const calls = [];
let failList = false,
  failDecision = false,
  released = false;
const auth = vue.reactive({ canReviewSpam: true, reloadUser: async () => {} });
const createResource = ({ url }) => {
  const value = vue.reactive({ data: null, loading: false });
  value.fetch = async (args) => {
    calls.push({ url, args });
    if (failList && url.endsWith("list_emails")) throw Error("offline");
    value.data = url.endsWith("list_emails")
      ? released
        ? []
        : [{ ...fixture }]
      : { ...fixture };
    return value.data;
  };
  value.submit = async (args) => {
    calls.push({ url, args });
    if (failDecision) throw Error("unknown outcome");
    released = true;
    return { status: "Released", communication: "communication-one" };
  };
  return value;
};
const Button = {
  props: ["disabled", "loading"],
  emits: ["click"],
  setup(props, { emit, slots }) {
    return () =>
      vue.h(
        "button",
        {
          disabled: props.disabled || props.loading,
          onClick: (e) => emit("click", e),
        },
        slots.default?.()
      );
  },
};
const moduleObject = { exports: {} };
new Function("require", "module", "exports", js)(
  (id) => {
    if (id === "vue") return vue;
    if (id === "frappe-ui") return { Button, createResource };
    if (id === "@/stores/auth") return { useAuthStore: () => auth };
    if (id === "@/translation") return { __: (s) => s };
    throw Error("Unexpected dependency " + id);
  },
  moduleObject,
  moduleObject.exports
);
(async () => {
  const app = vue.createApp(moduleObject.exports.default);
  app.mount("#app");
  const settle = async () => {
    await new Promise((r) => setImmediate(r));
    await vue.nextTick();
  };
  const click = async (label) => {
    const matches = [...document.querySelectorAll("button")].filter(
      (b) => b.textContent.trim() === label
    );
    assert.equal(matches.length, 1, "unique button " + label);
    matches[0].click();
    await settle();
  };
  await settle();
  assert.doesNotMatch(document.body.textContent, /Waiting here uses no AI tokens/);
  assert.match(document.body.textContent, /Release genuine emails for normal processing/);
  assert.match(document.body.textContent, /Discard junk without creating a ticket/);
  assert.match(document.body.textContent, /01\/12\/2026 08:30/);
  assert.equal(document.querySelectorAll("img").length, 0);
  assert.equal(calls.filter((c) => c.url.endsWith("decide")).length, 0);
  await click("Review");
  assert.equal(document.querySelector("dialog").open, true);
  assert.match(
    document.querySelector("pre").textContent,
    /<script>untrusted email<\/script>/
  );
  assert.equal(
    document.querySelectorAll("script,img,iframe").length,
    0,
    "email content stays text"
  );
  assert.match(
    document
      .querySelector('a[href*="download_attachment"]')
      .getAttribute("href"),
    /name=spam-one&index=0/
  );
  await click("Release for processing");
  assert.equal(
    calls.filter((c) => c.url.endsWith("decide")).length,
    0,
    "release needs confirmation"
  );
  await click("Cancel");
  assert.equal(calls.filter((c) => c.url.endsWith("decide")).length, 0);
  await click("Release for processing");
  failDecision = true;
  await click("Confirm");
  assert.match(document.body.textContent, /it may already have completed/);
  assert.equal(
    calls.filter((c) => c.url.endsWith("decide")).length,
    1,
    "no automatic retry"
  );
  failDecision = false;
  await click("Confirm");
  assert.equal(document.querySelector("dialog").open, false);
  assert.equal(calls.at(-2).args.action, "release");
  assert.match(document.body.textContent, /No emails in this view/);
  failList = true;
  await click("Refresh");
  assert.match(document.body.textContent, /Could not load Spam review/);
  app.unmount();
  auth.canReviewSpam = false;
  calls.length = 0;
  const denied = vue.createApp(moduleObject.exports.default);
  denied.mount("#app");
  await settle();
  assert.match(document.body.textContent, /restricted to authorised reviewers/);
  assert.equal(calls.length, 0, "unauthorised page does not fetch mail");
  denied.unmount();
  console.log(
    "Spam review UI: escaped email, dates, attachments, confirmation, release, unknown outcome and denied access passed."
  );
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
