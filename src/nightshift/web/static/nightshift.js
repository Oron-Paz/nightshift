const EDITABLE = "input:not([type=hidden]), textarea, select";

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
    const options = { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" };
    const date = new Date(time.dateTime);
    if (date.getFullYear() !== new Date().getFullYear()) options.year = "numeric";
    time.title = time.textContent;
    time.textContent = date.toLocaleString(undefined, options);
    time.removeAttribute("data-local");
  }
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

document.addEventListener("htmx:oobBeforeSwap", (event) => {
  const { target, fragment } = event.detail;
  const unchanged = target.id === "announcer" && target.textContent.trim() === fragment.textContent.trim();
  if (unchanged || isBusy(target)) {
    event.detail.shouldSwap = false;
    return;
  }
  keepOpen(target, fragment);
  showLocalTimes(fragment);
});

document.addEventListener("click", (event) => {
  const button = event.target.closest("[data-copy]");
  if (button) copy(button);
});

showLocalTimes(document);
showCopyButtons(document);
useLocalDeadline();
