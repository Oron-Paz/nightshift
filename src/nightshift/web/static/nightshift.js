const EDITABLE = "input:not([type=hidden]), textarea, select";
const NEAR_BOTTOM = 40;

function isBusy(section) {
  if (section.querySelector("[data-unsaved]")) return true;
  const active = document.activeElement;
  if (section.contains(active) && active.matches(`${EDITABLE}, :focus-visible`)) return true;
  return [...section.querySelectorAll("textarea")].some((field) => field.value !== field.defaultValue);
}

function keepOpen(section, incoming) {
  for (const details of section.querySelectorAll("details[open][id]")) {
    incoming.querySelector(`#${CSS.escape(details.id)}`)?.setAttribute("open", "");
  }
}

function showLocalTimes(root) {
  for (const time of root.querySelectorAll("time[data-local]")) {
    const options = { hour: "numeric", minute: "2-digit" };
    const date = new Date(time.dateTime);
    if (time.dataset.local !== "time") {
      Object.assign(options, { month: "short", day: "numeric" });
      if (date.getFullYear() !== new Date().getFullYear()) options.year = "numeric";
    }
    time.title = time.textContent;
    time.textContent = date.toLocaleString(undefined, options);
    time.removeAttribute("data-local");
  }
}

function separateDays(list) {
  let current = "";
  for (const item of list.querySelectorAll("li[data-at]")) {
    const day = new Date(item.dataset.at).toLocaleDateString(undefined, {
      weekday: "long",
      month: "long",
      day: "numeric",
    });
    const above = item.previousElementSibling;
    let heading = above?.classList.contains("day") ? above : null;
    if (day === current) {
      heading?.remove();
      continue;
    }
    if (!heading) {
      heading = document.createElement("li");
      heading.className = "day";
      item.before(heading);
    }
    if (heading.textContent !== day) heading.textContent = day;
    current = day;
  }
}

function addMessages(list, incoming) {
  const messages = [...incoming.children].filter((message) => !document.getElementById(message.id));
  if (!messages.length) return;
  const scroller = list.closest(".chat-scroll");
  const height = scroller.scrollHeight;
  const wasReading = scroller.scrollTop < -NEAR_BOTTOM;
  showLocalTimes(incoming);
  list.append(...messages);
  messages.forEach((message) => htmx.process(message));
  separateDays(list);
  if (wasReading) scroller.scrollTop -= scroller.scrollHeight - height;
}

function keepDraft(field) {
  const key = `draft:${field.form.action}`;
  const here = new URL(location.href);
  if (here.searchParams.has("sent")) {
    sessionStorage.removeItem(key);
    here.searchParams.delete("sent");
    history.replaceState(null, "", here);
  }
  if (!field.value) field.value = sessionStorage.getItem(key) ?? "";
  field.addEventListener("input", () => sessionStorage.setItem(key, field.value));
}

function offerMentions(field) {
  const list = document.getElementById(field.dataset.mentions);
  const options = [...list.children];
  let start = -1;
  const shown = () => options.filter((option) => !option.hidden);
  const chosen = () => options.find((option) => option.ariaSelected === "true");
  const choose = (option) => {
    options.forEach((other) => (other.ariaSelected = String(other === option)));
    option.scrollIntoView({ block: "nearest" });
    field.setAttribute("aria-activedescendant", option.id);
  };
  const close = () => {
    list.hidden = true;
    field.removeAttribute("aria-activedescendant");
  };
  const update = () => {
    const typed = field.value.slice(0, field.selectionStart).match(/(?:^|[^\w@])@([^@\n]*)$/);
    const wanted = typed?.[1].toLowerCase();
    options.forEach((option) => (option.hidden = !option.dataset.name.toLowerCase().startsWith(wanted)));
    if (!typed || !shown().length) return close();
    start = field.selectionStart - wanted.length;
    list.hidden = false;
    choose(shown()[0]);
  };
  const insert = (option) => {
    field.setRangeText(`${option.dataset.name} `, start, field.selectionStart, "end");
    field.dispatchEvent(new Event("input"));
    close();
    field.focus();
  };
  field.setAttribute("aria-controls", list.id);
  field.setAttribute("aria-autocomplete", "list");
  field.addEventListener("input", update);
  field.addEventListener("click", update);
  field.addEventListener("blur", close);
  field.addEventListener("keydown", (event) => {
    if (list.hidden || event.isComposing) return;
    const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
    if (step) {
      const among = shown();
      choose(among[(among.indexOf(chosen()) + step + among.length) % among.length]);
    } else if (event.key === "Enter" || event.key === "Tab") insert(chosen());
    else if (event.key === "Escape") close();
    else return;
    event.preventDefault();
    event.stopPropagation();
  });
  list.addEventListener("pointerdown", (event) => {
    event.preventDefault();
    const option = event.target.closest("[role=option]");
    if (option) insert(option);
  });
}

function showCopyButtons(root) {
  for (const button of root.querySelectorAll("[data-copy]")) button.hidden = false;
}

function useLocalDeadline() {
  const due = document.getElementById("due");
  const offset = document.getElementById("due_offset");
  if (!due || !offset) return;
  const updateOffset = () => {
    offset.value = String((due.value ? new Date(due.value) : new Date()).getTimezoneOffset());
  };
  if (due.value && !offset.value) {
    const date = new Date(`${due.value}Z`);
    date.setMinutes(date.getMinutes() - date.getTimezoneOffset());
    due.value = date.toISOString().slice(0, 16);
  }
  updateOffset();
  due.addEventListener("input", updateOffset);
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  document.getElementById("due-hint").textContent = `In your time zone, ${zone}.`;
}

async function copy(button) {
  const source = document.getElementById(button.dataset.copy);
  const announcer = document.getElementById("announcer");
  try {
    await navigator.clipboard.writeText(source.textContent);
    button.textContent = "Copied";
    announcer.textContent = "Copied";
    setTimeout(() => (button.textContent = "Copy"), 2000);
  } catch {
    getSelection().selectAllChildren(source);
    button.textContent = "Selected, now copy it";
    announcer.textContent = "Text selected. Use your device's copy command.";
  }
}

async function useTheme(choice) {
  if (choice.value === "system") delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = choice.value;
  if (!choice.form.reportValidity()) return;
  const saved = await fetch(choice.form.action, { method: "POST", body: new FormData(choice.form) }).catch(() => null);
  if (saved?.ok) document.getElementById("announcer").textContent = "Settings saved.";
  else choice.form.requestSubmit();
}

document.addEventListener("change", (event) => {
  if (event.target.matches("[name=theme]")) useTheme(event.target);
});

document.addEventListener("htmx:oobBeforeSwap", (event) => {
  const { target, fragment } = event.detail;
  if (target.id === "messages") {
    event.detail.shouldSwap = false;
    addMessages(target, fragment);
    return;
  }
  const said = target.id === "announcer" && target.textContent.trim() === fragment.textContent.trim();
  if (said || isBusy(target)) {
    event.detail.shouldSwap = false;
    return;
  }
  keepOpen(target, fragment);
  showLocalTimes(fragment);
  if (target.isEqualNode(fragment.firstElementChild)) event.detail.shouldSwap = false;
});

let heightBefore = 0;

function movesReading(cards) {
  const scroller = document.querySelector(".chat-scroll");
  if (!scroller || scroller.scrollTop >= -NEAR_BOTTOM) return null;
  return cards.getBoundingClientRect().bottom > scroller.getBoundingClientRect().top ? scroller : null;
}

document.addEventListener("htmx:beforeSwap", (event) => {
  const { target } = event.detail;
  if (!target.matches(".link-cards")) return;
  if (target.contains(document.activeElement)) event.detail.shouldSwap = false;
  heightBefore = movesReading(target)?.scrollHeight ?? 0;
});

document.addEventListener("htmx:afterSwap", () => {
  const scroller = document.querySelector(".chat-scroll");
  if (heightBefore) scroller.scrollTop -= scroller.scrollHeight - heightBefore;
  heightBefore = 0;
});

document.addEventListener("htmx:load", (event) => {
  if (event.detail.elt.querySelectorAll) showCopyButtons(event.detail.elt);
  const list = event.detail.elt.closest?.("#messages");
  if (!list) return;
  showLocalTimes(list);
  separateDays(list);
});

function closePopovers(target) {
  for (const details of document.querySelectorAll(".confirm[open], .menu[open]")) {
    if (!details.contains(target ?? null)) details.open = false;
  }
}

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") {
    const open = document.activeElement.closest(".confirm[open], .menu[open]");
    if (open) {
      open.open = false;
      open.querySelector("summary").focus();
    } else {
      closePopovers();
    }
  }
  if (event.key !== "Enter" || event.isComposing || !event.target.matches(".composer textarea")) return;
  const hasKeyboard = matchMedia("(hover: hover)").matches;
  if (event.metaKey || event.ctrlKey || (hasKeyboard && !event.shiftKey)) {
    event.preventDefault();
    if (!event.repeat) event.target.form.requestSubmit();
  }
});

document.addEventListener("click", (event) => {
  closePopovers(event.target);
  const button = event.target.closest("[data-copy]");
  if (button) copy(button);
});

showLocalTimes(document);
document.querySelectorAll("#messages").forEach(separateDays);
document.querySelectorAll("[data-draft]").forEach(keepDraft);
document.querySelectorAll("[data-mentions]").forEach(offerMentions);
showCopyButtons(document);
useLocalDeadline();
