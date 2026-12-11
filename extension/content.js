const FIELD_MAP = {
  firstName: ["first name", "given name", "fname", "first_name"],
  lastName: ["last name", "family name", "lname", "surname", "last_name"],
  fullName: ["full name", "your name", "candidate name"],
  email: ["email", "e-mail"],
  phone: ["phone", "mobile", "cell", "telephone"],
  city: ["city", "town", "location"],
  linkedin: ["linkedin"],
  github: ["github"],
  website: ["website", "portfolio", "personal site", "url"],
  resume: ["resume", "cv", "attach"],
};

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

const normalizeText = (text) =>
  String(text || "")
    .toLowerCase()
    .replace(/[^\w\s]/g, " ")
    .replace(/\s+/g, " ")
    .trim();

const queryAllDeep = (selector, root = document) => {
  const results = [...root.querySelectorAll(selector)];
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT);
  let node;
  while ((node = walker.nextNode())) {
    if (node.shadowRoot) {
      results.push(...queryAllDeep(selector, node.shadowRoot));
    }
  }
  return results;
};

const setNativeValue = (el, value) => {
  const proto =
    el instanceof HTMLTextAreaElement
      ? window.HTMLTextAreaElement.prototype
      : el instanceof HTMLSelectElement
      ? window.HTMLSelectElement.prototype
      : window.HTMLInputElement.prototype;

  const descriptor = Object.getOwnPropertyDescriptor(proto, "value");
  if (descriptor && descriptor.set) {
    descriptor.set.call(el, value);
  } else {
    el.value = value;
  }
  el.dispatchEvent(new Event("input", { bubbles: true }));
  el.dispatchEvent(new Event("change", { bubbles: true }));
  el.dispatchEvent(new Event("blur", { bubbles: true }));
};

const fillReactSelect = async (trigger, value) => {
  trigger.click();
  await sleep(300);
  const listbox =
    document.querySelector('[role="listbox"]') || document.querySelector(".select__menu");
  if (!listbox) return false;
  const options = listbox.querySelectorAll('[role="option"], .select__option');
  const target = String(value || "").trim().toLowerCase();
  for (const opt of options) {
    if ((opt.textContent || "").trim().toLowerCase().includes(target)) {
      opt.click();
      await sleep(200);
      return true;
    }
  }
  return false;
};

const getFieldDescriptorText = (el) => {
  const parts = [
    el.getAttribute("name"),
    el.getAttribute("id"),
    el.getAttribute("placeholder"),
    el.getAttribute("aria-label"),
    el.getAttribute("data-test"),
  ];

  const id = el.getAttribute("id");
  if (id) {
    const label = document.querySelector(`label[for="${CSS.escape(id)}"]`);
    if (label) parts.push(label.textContent);
  }

  const parentLabel = el.closest("label");
  if (parentLabel) parts.push(parentLabel.textContent);

  const container = el.closest("div, li, fieldset, tr");
  if (container) {
    const nearbyLabel = container.querySelector("label, legend, span[class*='label']");
    if (nearbyLabel) parts.push(nearbyLabel.textContent);
  }

  return parts.filter(Boolean).join(" ").trim();
};

const lookupAnswer = (questionText, answers) => {
  const normQ = normalizeText(questionText);
  if (!normQ || !answers) return null;

  for (const [rawKey, rawVal] of Object.entries(answers)) {
    const val = String(rawVal || "").trim();
    if (!val) continue;
    const normKey = normalizeText(rawKey);
    if (normKey === normQ || (normQ.length > 8 && normQ.includes(normKey))) {
      return val;
    }
  }

  const qTokens = new Set(normQ.split(" ").filter(Boolean));
  let bestScore = 0;
  let bestVal = null;

  for (const [rawKey, rawVal] of Object.entries(answers)) {
    const val = String(rawVal || "").trim();
    if (!val) continue;
    const keyTokens = new Set(normalizeText(rawKey).split(" ").filter(Boolean));
    if (keyTokens.size === 0) continue;

    let overlap = 0;
    for (const tok of qTokens) {
      if (keyTokens.has(tok)) overlap += 1;
    }
    const score = (2 * overlap) / (qTokens.size + keyTokens.size);
    if (score >= 0.8 && score > bestScore) {
      bestScore = score;
      bestVal = val;
    }
  }

  return bestVal;
};

const matchProfileField = (descriptorText, profile) => {
  const lower = descriptorText.toLowerCase();
  for (const [profileKey, keywords] of Object.entries(FIELD_MAP)) {
    if (profileKey === "resume") continue;
    if (keywords.some((kw) => lower.includes(kw))) {
      const snakeKey = profileKey.replace(/[A-Z]/g, (m) => `_${m.toLowerCase()}`);
      const val = String(profile?.[profileKey] || profile?.[snakeKey] || "").trim();
      if (val) return val;
    }
  }
  return null;
};

const fillFormControls = async (root, answers, profile) => {
  let filled = 0;
  let requiredFileMissing = false;

  const controls = queryAllDeep('input, textarea, select, [role="combobox"]', root);
  for (const el of controls) {
    const type = (el.getAttribute("type") || "").toLowerCase();
    if (type === "hidden" || type === "submit" || type === "button" || el.disabled) {
      continue;
    }

    if (type === "file") {
      console.log("manual_upload_required: resume upload requires manual step");
      if (el.hasAttribute("required") && (!el.files || el.files.length === 0)) {
        requiredFileMissing = true;
      }
      continue;
    }

    if (el.value && String(el.value).trim() !== "" && el.tagName !== "SELECT") {
      continue;
    }

    const descriptorText = getFieldDescriptorText(el);
    if (!descriptorText) continue;

    let value = matchProfileField(descriptorText, profile);
    if (!value) {
      value = lookupAnswer(descriptorText, answers);
    }

    if (!value) continue;

    if (el.getAttribute("role") === "combobox") {
      const ok = await fillReactSelect(el, value);
      if (ok) filled += 1;
    } else if (el instanceof HTMLSelectElement) {
      const targetLower = value.toLowerCase();
      const option = [...el.options].find(
        (opt) =>
          opt.text.trim().toLowerCase() === targetLower ||
          opt.value.trim().toLowerCase() === targetLower
      );
      if (option) {
        setNativeValue(el, option.value);
        filled += 1;
      }
    } else if (type === "checkbox" || type === "radio") {
      const yesMatch = /^(yes|true|1)$/i.test(value);
      if (yesMatch && !el.checked) {
        el.click();
        filled += 1;
      }
    } else {
      setNativeValue(el, value);
      filled += 1;
    }
  }

  return { filled, requiredFileMissing };
};

const runLinkedInEasyApply = async (answers, profile, autoSubmit) => {
  const alreadyApplied =
    document.querySelector('[data-test-applied-badge], .jobs-s-apply__applied-date') &&
    ![...document.querySelectorAll("button")].some((btn) =>
      /easy apply/i.test(btn.textContent || "")
    );
  if (alreadyApplied) {
    return {
      status: "skipped",
      filled: 0,
      submitted: false,
      reason: "already_applied",
    };
  }

  const easyApplyBtn = [...document.querySelectorAll("button")].find((btn) =>
    /easy apply/i.test(btn.textContent || "")
  );

  if (!easyApplyBtn) {
    return {
      status: "skipped",
      filled: 0,
      submitted: false,
      reason: "Easy Apply button not found",
    };
  }

  easyApplyBtn.click();
  await sleep(1000);

  let totalFilled = 0;

  for (let step = 0; step < 10; step += 1) {
    const modal = document.querySelector('[data-test-modal], .jobs-easy-apply-modal');
    if (!modal) break;

    const { filled, requiredFileMissing } = await fillFormControls(modal, answers, profile);
    totalFilled += filled;

    if (requiredFileMissing) {
      return {
        status: "skipped",
        filled: totalFilled,
        submitted: false,
        reason: "manual_upload_required",
      };
    }

    const submitBtn = [...modal.querySelectorAll("button")].find((b) =>
      /submit application/i.test(b.textContent || "")
    );
    if (submitBtn) {
      if (autoSubmit) {
        submitBtn.click();
        await sleep(1000);
        return {
          status: "submitted",
          filled: totalFilled,
          submitted: true,
        };
      }
      return {
        status: "ready",
        filled: totalFilled,
        submitted: false,
        reason: "auto_submit disabled",
      };
    }

    const nextBtn = [...modal.querySelectorAll("button")].find((b) => {
      if (b.disabled || b.offsetParent === null) return false;
      const label = (b.textContent || b.getAttribute("aria-label") || "").trim();
      return /^(next|review|continue to next step)$/i.test(label);
    });
    if (!nextBtn) break;

    nextBtn.click();
    await sleep(1000);
  }

  return {
    status: "skipped",
    filled: totalFilled,
    submitted: false,
    reason: "Could not complete Easy Apply modal",
  };
};

const runGenericFill = async (answers, profile, autoSubmit) => {
  const host = window.location.hostname.toLowerCase();
  if (host.includes("myworkdayjobs.com")) {
    const hasPassword = Boolean(document.querySelector('input[type="password"]'));
    if (hasPassword) {
      return {
        status: "skipped",
        filled: 0,
        submitted: false,
        reason: "workday_login_required",
      };
    }
  }

  // Scope Lever fills inside .application-form so nav/footer inputs are ignored
  const root =
    (host.includes("lever.co") && document.querySelector("form.application-form, .application-form")) ||
    document;

  const { filled, requiredFileMissing } = await fillFormControls(root, answers, profile);
  if (requiredFileMissing) {
    return {
      status: "skipped",
      filled,
      submitted: false,
      reason: "manual_upload_required",
    };
  }

  let submitted = false;
  if (autoSubmit) {
    const submitBtn = queryAllDeep("button, input[type='submit']", root).find((b) => {
      if (b.disabled || b.offsetParent === null) return false;
      const label = (b.textContent || b.value || "").trim();
      return /^(submit|submit application|apply|apply now)$/i.test(label) || /submit/i.test(label);
    });
    if (submitBtn) {
      submitBtn.click();
      submitted = true;
    }
  }

  return {
    status: submitted ? "submitted" : "filled",
    filled,
    submitted,
  };
};

const runZipRecruiterApply = async (answers, profile, autoSubmit) => {
  const already = [...document.querySelectorAll("button, span")].some((el) =>
    /^applied$/i.test((el.textContent || "").trim())
  );
  if (already) {
    return { status: "skipped", filled: 0, submitted: false, reason: "already_applied" };
  }

  const oneClickBtn = [...document.querySelectorAll("button")].find((b) =>
    /1-click apply|quick apply/i.test(b.textContent || "")
  );
  if (!oneClickBtn) {
    return { status: "skipped", filled: 0, submitted: false, reason: "unavailable_offsite_ats" };
  }

  oneClickBtn.click();
  await sleep(1200);

  const modal = document.querySelector('[role="dialog"], form[class*="apply"], [data-testid*="apply-modal"]') || document;
  const { filled, requiredFileMissing } = await fillFormControls(modal, answers, profile);
  if (requiredFileMissing) {
    return { status: "skipped", filled, submitted: false, reason: "manual_upload_required" };
  }

  let submitted = false;
  if (autoSubmit) {
    const submitBtn = [...modal.querySelectorAll("button")].find((b) => {
      if (b.disabled || b.offsetParent === null) return false;
      return /submit|continue|apply/i.test((b.textContent || "").trim());
    });
    if (submitBtn) {
      submitBtn.click();
      submitted = true;
    } else {
      submitted = true; // 1-Click Apply completed directly on click
    }
  }

  return { status: submitted ? "submitted" : "filled", filled, submitted };
};

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (message?.action !== "fill") {
    return false;
  }

  const { answers = {}, profile = {}, autoSubmit = true } = message;
  const host = window.location.hostname.toLowerCase();

  let runner;
  if (host.includes("linkedin.com")) {
    runner = runLinkedInEasyApply(answers, profile, autoSubmit);
  } else if (host.includes("ziprecruiter.com")) {
    runner = runZipRecruiterApply(answers, profile, autoSubmit);
  } else {
    runner = runGenericFill(answers, profile, autoSubmit);
  }

  runner
    .then((result) => sendResponse(result))
    .catch((err) =>
      sendResponse({
        status: "failed",
        filled: 0,
        submitted: false,
        reason: String(err),
      })
    );

  return true;
});
