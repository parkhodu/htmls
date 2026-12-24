const fullDate = new Intl.DateTimeFormat("ko-KR", {dateStyle:"medium", timeStyle:"short"});
function localDates(root) {
  for (const time of root.querySelectorAll("time[data-utc]")) {
    const date = new Date(time.dateTime.replace(" ", "T"));
    if (Number.isNaN(date.valueOf())) continue;
    const pad = n => String(n).padStart(2,"0");
    time.title = fullDate.format(date);
    const stamp = pad(date.getMonth()+1)+"."+pad(date.getDate())+" "+pad(date.getHours())+":"+pad(date.getMinutes());
    if (time.closest(".date")) time.textContent = stamp;
    else if (time.closest("section[data-panel],.job")) time.textContent = date.getFullYear()+"."+stamp;
    else time.textContent = time.title;
  }
}
localDates(document);
const androidApp = navigator.userAgent.includes(" DevArchiveAndroid/");
if (androidApp) {
  document.documentElement.classList.add("android-app");
  // Touch-triggered file controls do not always keep focus while the picker opens.
  let pickAt = 0;
  document.addEventListener("click", event => {
    if (event.isTrusted && event.target.matches('input[type=file]')) pickAt = Date.now();
  }, true);
  window.archivePick = () => {
    const allowed = Date.now() - pickAt < 3000 && !document.activeElement?.matches("iframe");
    pickAt = 0;
    return allowed;
  };
  // The host resizes the WebView for the IME. Only reveal an obscured control.
  window.addEventListener("resize", () => requestAnimationFrame(() => {
    const field = document.activeElement;
    if (!field?.matches("input,textarea,select")) return;
    const rect = field.getBoundingClientRect();
    if (rect.bottom > innerHeight || rect.top < 0) field.scrollIntoView({block:"nearest"});
  }));
  for (const link of document.querySelectorAll(".android-download")) link.remove();
}

const byId = id => document.getElementById(id);
const drawer = byId("drawer");
function preference(key, value) {
  try {
    const name = "archive:" + drawer.dataset.user + ":" + key;
    if (value === undefined) return localStorage.getItem(name);
    localStorage.setItem(name, value);
  } catch { return null; }
}
let folderOptions;
async function loadFolders(dialog) {
  const select = dialog.querySelector("select[data-options]");
  if (!select || select.hasAttribute("aria-busy")) return;
  const mode = select.dataset.options;
  select.setAttribute("aria-busy","true");
  const status = document.createElement("small");
  status.setAttribute("role","status");
  status.textContent = "폴더 목록을 불러오는 중…";
  select.after(status);
  try {
    folderOptions ??= fetch("/folder-options",{redirect:"error"}).then(res => {
      if (!res.ok) throw Error();
      return res.json();
    });
    const rows = await folderOptions;
    const current = select.value;
    const options = document.createDocumentFragment();
    if (["parent","link","grant"].includes(mode)) options.append(select.options[0].cloneNode(true));
    const granted = mode === "grant" ? new Set(Array.from(
      byId("reader-"+select.form.elements.user.value).querySelectorAll("input[name=folder]"), el=>el.value)) : new Set();
    for (const [id,pid,project,path] of rows) {
      if (select.dataset.project && select.dataset.project !== String(pid)) continue;
      if (!path && ["parent","link","grant"].includes(mode)) continue;
      const name = (select.dataset.project ? "" : project+" / ") + (path || "최상위");
      const option = new Option(name, mode === "link" ? path : id);
      if (granted.has(option.value)) {
        option.disabled = true;
        option.label = name+" (허용됨)";
      }
      options.append(option);
    }
    if (current && !Array.from(options.children).some(o=>o.value===current)) throw Error();
    select.replaceChildren(options);
    select.value = current;
    delete select.dataset.options;
    status.remove();
  } catch {
    folderOptions = null;
    status.textContent = "폴더 목록을 가져오지 못했습니다. 창을 다시 열어 주세요.";
    dialog.addEventListener("close",()=>status.remove(),{once:true});
  } finally { select.removeAttribute("aria-busy"); }
}
if (drawer) {
  const small = matchMedia("(max-width: 1000px)");
  const menu = byId("menu");
  const close = drawer.querySelector(".close-menu");
  function showMenu(open) {
    drawer.hidden = !open;
    menu.setAttribute("aria-expanded", open);
    const modal = small.matches && open;
    const fullscreen = document.documentElement.classList.contains("reading");
    byId("shade").hidden = !modal;
    document.querySelector("main").inert = modal;
    document.querySelector(".top").inert = modal || fullscreen;
    if (modal) close.focus();
  }
  const reset = () => showMenu(!small.matches && preference("sidebar") !== "closed");
  reset();
  small.addEventListener("change", reset);
  menu.onclick = () => {
    showMenu(drawer.hidden);
    if (!small.matches) preference("sidebar", drawer.hidden ? "closed" : "open");
  };
  close.onclick = byId("shade").onclick = () => { showMenu(false); menu.focus(); };
  document.addEventListener("keydown", e => {
    if (e.key === "Escape" && !byId("shade").hidden && !document.querySelector("dialog[open]")) close.click();
  });
  for (const node of document.querySelectorAll("[data-dialog]")) {
    node.onclick = () => {
      const dialog = byId(node.dataset.dialog);
      if (dialog.id === "wl-editor") {
        const row = node.closest(".wl-entry");
        const form = dialog.querySelector("form");
        form.reset();
        dialog.querySelector("h2").textContent = row ? "업무일지 수정" : "업무일지 작성";
        form.querySelector("[formaction]").hidden = !row;
        form.elements.entry.value = row?.dataset.id || "";
        form.elements.revision.value = row?.dataset.revision || "";
        if (row) {
          form.elements.date.value = row.dataset.day;
          form.elements.group.value = row.dataset.group;
          for (const field of row.querySelectorAll("[data-field]")) {
            form.elements.namedItem(field.dataset.field).value = field.dataset.raw ?? field.textContent;
          }
        }
      }
      if (dialog.id === "edit-token") {
        const row = node.closest(".token-row").querySelector("form").elements;
        const form = dialog.querySelector("form");
        form.elements.original.value = form.elements.namedItem("name").value = row.namedItem("name").value;
        form.elements.revision.value = row.revision.value;
        form.elements.project.value = node.dataset.scope;
        form.querySelector("output").value = "";
      }
      if (node.dataset.reader) {
        byId("access-name").textContent = node.closest("summary").querySelector("strong").textContent;
        for (const form of dialog.querySelectorAll("form")) {
          form.reset();
          form.elements.user.value = node.dataset.reader;
          const select = form.querySelector("select");
          const fields = node.closest("details").querySelectorAll('input[name="'+select.name+'"]');
          const granted = new Set(Array.from(fields, field => field.value));
          for (const option of select.options) {
            option.disabled = granted.has(option.value);
            option.label = option.text + (option.disabled ? " (허용됨)" : "");
          }
        }
        const scope = dialog.querySelector('input[name="scope"]');
        if (scope) scope.checked = true;
      }
      dialog.showModal();
      loadFolders(dialog);
    };
  }
  for (const node of document.querySelectorAll("[data-close]")) {
    node.onclick = () => node.closest("dialog").close();
  }
  const selected = drawer.querySelector(".branch [aria-current]");
  const active = Array.from(drawer.querySelectorAll("nav > a,.admin-links a")).find(a =>
    a.href === location.href || (["/settings", "/trending", "/worklog"].includes(a.pathname) && location.pathname === a.pathname) ||
    (a.pathname === "/archive/tasks" && location.pathname === a.pathname &&
      !a.search && !location.search.includes("review=")));
  if (active) active.setAttribute("aria-current","page");
  document.addEventListener("keydown", e => {
    if (e.key !== "/" || e.ctrlKey || e.metaKey || e.altKey || e.target.closest("input,textarea,select,[contenteditable]") ||
        document.querySelector("dialog[open]") || document.documentElement.classList.contains("reading")) return;
    e.preventDefault();
    const quick = document.querySelector(".quick-search input");
    if (quick?.offsetWidth) quick.focus();
    else byId("search").showModal();
  });
  const fileIcon = drawer.querySelector('nav > a[href="/"] .glyph');
  function bindBranch(toggle) {
    const branch = toggle.closest(".branch");
    const panel = byId(toggle.getAttribute("aria-controls"));
    const key = "tree:" + branch.dataset.key;
    const fid = branch.dataset.folder;
    const files = panel.querySelector(":scope > .files");
    files.style.setProperty("--file-count",files.dataset.count);
    async function setOpen(open) {
      panel.hidden = !open;
      toggle.setAttribute("aria-expanded",String(open));
      toggle.textContent = open ? "−" : "+";
      toggle.title = open ? "접기" : "펼치기";
      const children = branch.hasAttribute("data-children");
      if (!open || !fid || files.dataset.loaded || (!children && files.dataset.count === "0")) return;
      files.dataset.loaded = "1";
      files.setAttribute("aria-busy","true");
      files.textContent = "파일을 불러오는 중…";
      try {
        const response = await fetch("/folder-files?folder=" + fid + (children ? "&children=1" : ""),{redirect:"error"});
        if (!response.ok) throw Error();
        const data = await response.json();
        files.replaceChildren();
        if (children) {
          files.insertAdjacentHTML("beforebegin",data.children);
          delete branch.dataset.children;
          for (const nested of panel.querySelectorAll(".tree-toggle")) bindBranch(nested);
        }
        const rows = children ? data.files : data;
        for (const file of rows) {
          const link = document.createElement("a");
          link.href = "/documents/" + file.id;
          const label = document.createElement("span");
          label.textContent = file.filename;
          link.append(label);
          if (fileIcon) link.prepend(fileIcon.cloneNode(true));
          link.title = file.title === file.filename ? file.title : file.filename + " · " + file.title;
          if (link.pathname === location.pathname) {
            selected?.removeAttribute("aria-current");
            link.setAttribute("aria-current","page");
          }
          files.append(link);
        }
      } catch {
        delete files.dataset.loaded;
        files.textContent = "닫고 다시 열어주세요.";
      } finally {
        files.removeAttribute("aria-busy");
      }
    }
    toggle.onclick = () => {
      const open = panel.hidden;
      preference(key, open ? "1" : "0");
      setOpen(open);
    };
    const showDocument = location.pathname.startsWith("/documents/") && branch.contains(selected);
    if (panel.contains(selected) || showDocument || preference(key) === "1") setOpen(true);
  }
  for (const toggle of drawer.querySelectorAll(".tree-toggle")) bindBranch(toggle);
}
for (const form of document.querySelectorAll('form[action="/archive/trash"]')) {
  form.onsubmit = () => confirm(form.elements.kind.value === "project"
    ? "프로젝트 전체와 하위 폴더, 문서를 휴지통으로 옮길까요?"
    : form.elements.kind.value === "folder"
    ? "이 폴더와 하위 폴더의 모든 문서를 휴지통으로 옮길까요?"
    : "이 문서를 휴지통으로 옮길까요?");
}
for (const form of document.querySelectorAll(".manage form[data-confirm]")) {
  form.onsubmit = () => confirm(form.dataset.confirm+"\n"+(form.elements.revoke
    ? "이 토큰을 회수하면 연결된 에이전트가 사용할 수 없습니다. 회수할까요?"
    : "이 열람 권한을 회수할까요? 다른 경로로 부여한 권한은 유지됩니다."));
}
const journalToggle = byId("wl-toggle");
if (journalToggle) {
  const groups = document.querySelectorAll(".wl-group");
  journalToggle.onclick = () => {
    const expand = !!document.querySelector(".wl-group:not([open])");
    for (const group of groups) group.open = expand;
  };
  journalToggle.closest(".wl-results").addEventListener("toggle", () => {
    const expanded = !document.querySelector(".wl-group:not([open])");
    journalToggle.setAttribute("aria-expanded",String(expanded));
    journalToggle.textContent = expanded ? "모두 접기" : "모두 펼치기";
  }, true);
}
byId("wl-editor")?.querySelector("form").addEventListener("submit", event => {
  if (event.submitter?.hasAttribute("formaction") && !confirm("이 업무일지를 영구 삭제할까요?")) event.preventDefault();
});
const orderForm = byId("project-order");
if (orderForm) {
  const list = byId("project-rows");
  const start = byId("start-order");
  const cancel = byId("cancel-order");
  const fields = orderForm.elements;
  const notice = orderForm.querySelector("output");
  let initial, dragging;

  function syncOrder() {
    fields.order.value = [...list.children].map(row => row.dataset.pid).join(",");
    orderForm.querySelector(".primary").disabled = fields.order.value === fields.before.value;
    for (const row of list.children) {
      row.querySelector("[data-up]").disabled = !row.previousElementSibling;
      row.querySelector("[data-down]").disabled = !row.nextElementSibling;
    }
  }
  function setOrdering(active) {
    orderForm.hidden = !active;
    orderForm.closest(".manage").classList.toggle("ordering", active);
    for (const row of list.children) {
      row.draggable = active;
      if (active) row.hidden = false;
    }
    if (!active) byId("filter-project").dispatchEvent(new Event("input"));
    notice.value = "";
    (active ? cancel : start).focus();
  }
  start.onclick = () => {
    initial = [...list.children];
    setOrdering(true);
    syncOrder();
  };
  cancel.onclick = () => {
    list.replaceChildren(...initial);
    setOrdering(false);
  };
  list.onclick = event => {
    if (orderForm.hidden) return;
    event.preventDefault();
    const button = event.target.closest("[data-up],[data-down]");
    if (!button) return;
    const row = button.closest(".project-group");
    if (button.hasAttribute("data-up")) row.previousElementSibling.before(row);
    else row.nextElementSibling.after(row);
    syncOrder();
    (button.disabled ? row.querySelector(".order-moves button:enabled") : button).focus();
  };
  list.ondragstart = event => {
    if (orderForm.hidden) return;
    dragging = event.target.closest(".project-group");
    event.dataTransfer.setData("text/plain", dragging.dataset.pid);
    dragging.classList.add("moving");
  };
  list.ondragover = event => {
    if (dragging) event.preventDefault();
  };
  list.ondrop = event => {
    if (!dragging) return;
    event.preventDefault();
    const row = event.target.closest(".project-group");
    if (!row || row === dragging) return;
    const moved = dragging;
    endDrag();
    if (moved.compareDocumentPosition(row) & Node.DOCUMENT_POSITION_FOLLOWING) row.after(moved);
    else row.before(moved);
    syncOrder();
  };
  function endDrag() {
    dragging?.classList.remove("moving");
    dragging = null;
  }
  list.ondragend = endDrag;
  orderForm.onsubmit = async event => {
    event.preventDefault();
    const body = new FormData(orderForm);
    body.set("inline", "1");
    list.inert = orderForm.inert = true;
    try {
      const res = await fetch(orderForm.action, {method:"POST", body});
      if (!res.ok || res.redirected) throw Error(await errorText(res));
      if (!(await res.json()).saved) throw Error("저장 결과를 확인할 수 없습니다.");
      fields.before.value = fields.order.value;
      const nav = drawer.querySelector("nav");
      for (const row of list.children) {
        const branch = nav.querySelector('a[href="/?project='+row.dataset.pid+'"]')?.closest(".branch");
        if (branch) nav.append(branch);
      }
      setOrdering(false);
    } catch (error) {
      notice.value = error.message;
    } finally {
      list.inert = orderForm.inert = false;
    }
  };
}
const allProjects = byId("all-projects");
if (allProjects) {
  const groups = [...document.querySelectorAll(".project-group")];
  const checks = () => [...document.querySelectorAll(".project-group [data-kind]")];
  const visibleProjects = () => groups.filter(g=>!g.hidden).map(g=>g.querySelector("[data-kind=project]"));
  const selected = () => checks().filter(c=>c.checked && !c.disabled);
  function mark(box, items) {
    const count = items.filter(c=>c.checked).length;
    box.checked = !!count && count === items.length;
    box.indeterminate = !!count && count < items.length;
    box.disabled = !items.length;
  }
  function update() {
    mark(allProjects,visibleProjects());
    for (const group of groups) {
      const project = group.querySelector("[data-kind=project]");
      const folders = [...group.querySelectorAll("[data-kind=folder]")];
      for (const folder of folders) {
        folder.disabled = project.checked;
        if (project.checked) folder.checked = false;
      }
      mark(group.querySelector("[data-all-folders]"),project.checked ? [] : folders);
    }
    const count = selected().length;
    byId("picked").textContent = count ? count+"개 선택" : "";
    byId("delete-picked").disabled = byId("unpick").hidden = !count;
  }
  byId("filter-project").oninput = event => {
    const term = event.target.value.trim().toLowerCase();
    for (const g of groups) {
      g.hidden = !g.querySelector("strong").textContent.toLowerCase().includes(term);
      if (g.hidden) for (const c of g.querySelectorAll("[data-kind]")) c.checked = false;
    }
    byId("no-projects").hidden = !!visibleProjects().length;
    allProjects.parentElement.lastChild.textContent = term ? " 검색 결과 전체 선택" : " 프로젝트 전체 선택";
    update();
  };
  allProjects.onchange = () => {
    for (const c of visibleProjects()) c.checked = allProjects.checked;
    update();
  };
  byId("unpick").onclick = () => {
    for (const c of checks()) c.checked = false;
    update();
  };
  function remove(items) {
    const dialog = byId("delete-items");
    const list = dialog.querySelector("ul");
    list.replaceChildren();
    const rows = items.map(c => {
      const group = c.closest(".project-group");
      const li = document.createElement("li");
      li.textContent = c.dataset.kind==="project" ? "프로젝트 · "+c.dataset.name :
        group.querySelector("strong").textContent+" / "+c.dataset.name;
      list.append(li);
      return {kind:c.dataset.kind,id:Number(c.value),project:Number(group.dataset.pid),name:c.dataset.name};
    });
    dialog.querySelector("strong").textContent = rows.length+"개 항목을 삭제할까요?";
    dialog.querySelector("[name=items]").value = JSON.stringify(rows);
    dialog.querySelector("output").value = "";
    dialog.showModal();
  }
  byId("delete-picked").onclick = () => remove(selected());
  for (const group of groups) {
    group.ontoggle = async () => {
      const loading = group.querySelector("[data-load-folders]");
      if (!group.open || !loading || loading.hasAttribute("aria-busy")) return;
      loading.setAttribute("aria-busy","true");
      try {
        const res = await fetch("/settings/folders?project="+group.dataset.pid,{redirect:"error"});
        if (!res.ok) throw Error();
        loading.outerHTML = await res.json() || "<p>하위 폴더가 없습니다.</p>";
        update();
      } catch {
        loading.removeAttribute("aria-busy");
        loading.textContent = "폴더를 가져오지 못했습니다. 접었다가 다시 펼쳐 주세요.";
      }
    };
    group.onchange = event => {
      if (event.target.matches("[data-all-folders]")) {
        for (const c of group.querySelectorAll("[data-kind=folder]")) c.checked = event.target.checked;
      }
      update();
    };
    group.onclick = event => {
      const button = event.target.closest("[data-edit],[data-delete]");
      if (!button) return;
      event.preventDefault();
      const c = button.closest("summary,.folder-line").querySelector("[data-kind]");
      if (button.hasAttribute("data-delete")) return remove([c]);
      const dialog = byId("edit-item");
      const fields = dialog.querySelector("form").elements;
      const folder = c.dataset.kind==="folder";
      const path = c.dataset.name;
      fields.kind.value = c.dataset.kind;
      fields.namedItem("item").value = c.value;
      fields.namedItem("name").maxLength = folder ? 400 : 120;
      fields.namedItem("name").value = folder ? path.split("/").pop() : path;
      dialog.querySelector("h2").textContent = folder ? "폴더 수정" : "프로젝트 이름 수정";
      dialog.querySelector("output").value = "";
      const parent = fields.parent;
      parent.closest("label").hidden = parent.disabled = dialog.querySelector("small").hidden = !folder;
      parent.replaceChildren(new Option("최상위","0"));
      if (folder) {
        const current = path.split("/").slice(0,-1).join("/");
        for (const option of group.querySelectorAll("[data-kind=folder]")) {
          const dest = option.dataset.name;
          if (dest !== path && !dest.startsWith(path+"/")) parent.add(new Option(dest,option.value,false,dest===current));
        }
      }
      dialog.showModal();
    };
  }
  update();
}
const issued = byId("issued-token");
if (issued) {
  const field = byId("issued-value");
  const status = issued.querySelector('[role="status"]');
  byId("copy-token").onclick = async () => {
    field.select();
    try {
      await navigator.clipboard.writeText(field.value);
      status.textContent = "토큰을 복사했습니다.";
    } catch {
      status.textContent = "선택된 토큰을 직접 복사하세요.";
    }
  };
  issued.onclose = () => {
    field.value = "";
    location.reload();
  };
  window.addEventListener("pagehide", () => { field.value = ""; });
}
for (const form of document.querySelectorAll('.manage dialog:not(#add-access) form')) {
  form.onsubmit = async event => {
    event.preventDefault();
    const notice = form.querySelector("output");
    const button = form.querySelector("button:not([type=button])");
    button.disabled = true;
    notice.value = "";
    try {
      const issue = form.closest("#new-token");
      const body = new FormData(form);
      if (issue) {
        body.set("inline","1");
        form.inert = true;
      }
      const res = await fetch(form.getAttribute("action"),{method:"POST",body});
      if (res.status === 409) throw Error("이미 사용 중인 이름입니다. 다른 이름을 입력하세요.");
      if (issue && res.ok && !res.redirected) {
        const result = await res.json();
        byId("issued-info").textContent = result.name + " · " + form.elements.project.selectedOptions[0].text;
        byId("issued-value").value = result.token;
        issue.close();
        issued.showModal();
        return;
      }
      if (!res.ok || !res.redirected || new URL(res.url).pathname === "/login") throw Error(await errorText(res));
      const target = new URL(res.url);
      const key = ["folder","project","reader"].find(name=>target.searchParams.has(name));
      if (key) target.hash = key+"-"+target.searchParams.get(key);
      if (target.pathname === location.pathname && target.search === location.search) {
        history.replaceState(null, "", target);
        location.reload();
      } else location.assign(target);
    } catch (error) {
      notice.value = error.message;
      button.disabled = false;
    } finally {
      form.inert = false;
    }
  };
}
const upload = byId("upload");
const sourceTypes = new Set(upload?.dataset.types.split(" "));
const excluded = new Set(upload?.dataset.excluded.split(" "));
function allowedSource(path) {
  const parts = path.toLowerCase().split("/");
  return !parts.some(part => excluded.has(part) || part.startsWith(".env")) &&
    sourceTypes.has("." + parts.at(-1).split(".").at(-1));
}
async function collectDirectory(entry, prefix, results) {
  const path = prefix + entry.name;
  if (entry.isFile) {
    if (allowedSource(path)) results.push([path, await new Promise((ok,fail) => entry.file(ok,fail))]);
    return;
  }
  if (excluded.has(entry.name.toLowerCase()) || entry.name.toLowerCase().startsWith(".env")) return;
  const reader = entry.createReader();
  while (true) {
    const entries = await new Promise((ok,fail) => reader.readEntries(ok,fail));
    if (!entries.length) return;
    for (const child of entries) await collectDirectory(child, path + "/", results);
  }
}
if (upload) {
  const mode = byId("mode");
  const dialog = byId("uploads");
  const review = byId("review");
  const output = upload.querySelector("output");
  const button = upload.querySelector("button");
  const fields = upload.elements;
  const locationField = fields.namedItem("folder");
  const currentFolder = locationField.value;
  const batch = () => ["folder","zip"].includes(mode.value) || fields.file.files.length > 1;
  let dropped = null;
  let plan;
  let generation = 0;
  function reset() {
    generation++;
    plan = null;
    byId("extras").hidden = batch();
    review.hidden = true;
    review.replaceChildren();
    output.value = "";
    button.disabled = mode.value === "folder" ? !(dropped || fields.sources.files.length) : !fields.file.files.length;
    button.textContent = "파일 확인";
  }
  function setMode(value) {
    mode.value = value;
    fields.file.multiple = value !== "version";
    fields.file.accept = value === "zip" ? ".zip" : "";
    if (!fields.file.multiple && fields.file.files.length > 1) fields.file.value = "";
    reset();
    const many = value === "folder";
    byId("single").hidden = fields.file.disabled = many;
    byId("multiple").hidden = fields.sources.disabled = !many;
    fields.title.closest("label").hidden = value === "version";
    locationField.disabled = value === "version";
    if (locationField.disabled) locationField.value = currentFolder;
  }
  if (androidApp) {
    mode.querySelector('[value="folder"]').disabled = true;
    const hint = document.createElement("small");
    hint.textContent = "앱에서는 여러 파일을 선택하거나 폴더를 ZIP으로 묶어 올리세요.";
    mode.closest("label").after(hint);
  }
  setMode("file");
  mode.onchange = () => setMode(mode.value);
  upload.oninput = event => { if (!review.contains(event.target)) reset(); };
  upload.onchange = event => { if (!review.contains(event.target)) reset(); };
  fields.sources.onchange = () => { dropped = null; };
  const version = document.querySelector("button[data-version]");
  if (version) version.onclick = () => {
    byId("tools").close();
    setMode("version");
    dialog.showModal();
  };
  const area = document.querySelector(".library");
  if (area) {
    area.ondragover = event => {
      if (!event.dataTransfer.types.includes("Files")) return;
      event.preventDefault();
      area.classList.add("drop-active");
    };
    area.ondragleave = event => {
      if (!area.contains(event.relatedTarget)) area.classList.remove("drop-active");
    };
    area.ondrop = async event => {
      event.preventDefault();
      area.classList.remove("drop-active");
      const entries = Array.from(event.dataTransfer.items, item => item.webkitGetAsEntry?.()).filter(Boolean);
      dialog.showModal();
      loadFolders(dialog);
      if (entries.some(entry => entry.isDirectory)) {
        setMode("folder");
        fields.sources.value = "";
        const files = [];
        dropped = null;
        const id = generation;
        output.value = "폴더 읽는 중";
        try {
          for (const entry of entries) await collectDirectory(entry,"",files);
          if (id !== generation) return;
          dropped = files;
          reset();
          output.value = files.length + "개 파일 선택";
        } catch { output.value = "폴더를 직접 선택하세요."; }
      } else {
        setMode("file");
        fields.file.files = event.dataTransfer.files;
        reset();
      }
    };
  }
  const maxBytes = Number(upload.dataset.maxBytes);
  const chunk = Number(upload.dataset.chunk);
  const isZip = name => name.toLowerCase().endsWith(".zip");
  const hex = bytes => Array.from(new Uint8Array(bytes), x => x.toString(16).padStart(2,"0")).join("");
  async function hash(file, item) {
    let source = file;
    if (file.size > maxBytes) {
      const hashes = [];
      for (let pos=0; pos<file.size; pos+=chunk) {
        hashes.push(await crypto.subtle.digest("SHA-256", await file.slice(pos,pos+chunk).arrayBuffer()));
        output.value = "파일 확인 중 " + Math.floor(Math.min(pos+chunk,file.size)*100/file.size) + "%";
      }
      item.parts = hashes.map(hex).join("");
      source = new Blob(hashes);
    }
    const bytes = await crypto.subtle.digest("SHA-256", await source.arrayBuffer());
    return hex(bytes);
  }
  async function sendZip(row, csrf) {
    const {file,name,hash} = row;
    let upload = row.resume?.upload ?? "";
    for (let pos=row.resume?.pos ?? 0; pos<file.size; pos+=chunk) {
      output.value = name + " · 업로드 " + Math.floor(pos*100/file.size) + "%";
      const res = await fetch("/upload/zip-chunk?" + new URLSearchParams({pos,upload}), {
        method:"POST", headers:{"X-CSRF":csrf}, body:file.slice(pos,pos+chunk)
      });
      if (!res.ok || res.redirected) throw Error(await errorText(res));
      upload = (await res.json()).upload;
    }
    return {filename:name,upload,hash,size:file.size};
  }
  async function inspect(data) {
    const many = batch();
    const files = mode.value === "folder"
      ? dropped ?? Array.from(fields.sources.files,f => [f.webkitRelativePath,f]).filter(([p]) => allowedSource(p))
      : Array.from(fields.file.files,f => [f.name,f]);
    const invalid = files.find(([p]) => !allowedSource(p) || (mode.value === "zip" && !p.toLowerCase().endsWith(".zip")));
    if (invalid) throw Error("선택한 방식에서 지원하지 않는 파일입니다. " + invalid[0]);
    if (new Set(files.map(([p])=>p.toLowerCase())).size !== files.length) throw Error("같은 파일 경로가 중복됩니다.");
    const extras = many ? [] : Array.from(fields.attachments.files);
    const total = files.reduce((sum,[,file]) => sum+file.size,0) + extras.reduce((sum,f) => sum+f.size,0);
    const {maxFiles,zipMax} = upload.dataset;
    const plain = total - files.reduce((sum,[name,f]) => sum + (isZip(name) ? f.size : 0), 0);
    if (!files.length || files.length + extras.length > Number(maxFiles) || total > Number(zipMax) || plain > maxBytes)
      throw Error("최대 " + maxFiles + "개, 일반 파일 합계 100MB, ZIP 포함 합계 2GB까지 선택하세요.");
    if (!crypto.subtle) throw Error("중복 확인을 위해 HTTPS로 접속하세요.");
    const attachments = Object.create(null);
    for (const f of extras) {
      if (f.name in attachments) throw Error("같은 이름의 첨부가 있습니다.");
      attachments[f.name] = await hash(f);
    }
    const items = [];
    for (const [name,file] of files) {
      const item = {name,size:file.size,extras:attachments};
      item.hash = await hash(file, item);
      items.push(item);
    }
    const res = await fetch("/upload/check",{method:"POST",body:new URLSearchParams({...data,items:JSON.stringify(items)})});
    if (!res.ok || res.redirected) throw Error(await errorText(res));
    const checks = await res.json();
    return files.map(([name,file],i) => ({name,file,hash:items[i].hash,stage:total>maxBytes && isZip(name),resume:checks[i].resume,...(mode.value === "zip" ? {head:0} : checks[i])}));
  }
  function showPlan(rows) {
    if (rows.some(r => r.same) && ["done","verification","next"].some(k=>fields[k].value.trim()) && !batch()) {
      output.value = "동일한 파일이라 전송하지 않습니다. 작업 기록은 문서 관리의 버전 메모에서 별도로 저장하세요.";
      button.textContent = "동일 파일";
      return;
    }
    const changed = rows.filter(r => !r.same && (r.head || r.choices)).length;
    const same = rows.filter(r => r.same).length;
    output.value = "신규 " + (rows.length-changed-same) + " · 변경 " + changed + " · 동일 " + same +
      (same ? " (동일 파일은 전송하지 않습니다)" : "");
    review.hidden = false;
    for (const row of rows) {
      const line = document.createElement("label");
      if (!row.same) {
        row.pick = document.createElement("input");
        row.pick.type = "checkbox";
        row.pick.checked = !row.other;
        line.append(row.pick);
      }
      line.append((row.same ? "동일 · " : row.head || row.choices ? "새 버전 · " : "신규 · ") + row.name +
        (row.old ? " (버전 " + row.old + "과 동일)" : row.other ? " (" + row.other + "와 내용 동일)" : ""));
      review.append(line);
      if (row.resume) line.append(row.resume.pos === row.file.size ? " · 전송 완료분 재사용" :
        " · " + Math.floor(row.resume.pos*100/row.file.size) + "%부터 이어서 전송");
      if (row.choices) {
        const select = document.createElement("select");
        select.setAttribute("aria-label",row.name + " 수정 대상");
        select.add(new Option("같은 이름의 문서를 선택하세요",""));
        for (const choice of row.choices) {
          select.add(new Option(choice.title + " · 문서 " + choice.doc + " · v" + choice.version,choice.doc));
        }
        select.onchange = () => {
          const choice = row.choices.find(c=>String(c.doc) === select.value);
          row.head = choice?.head;
          row.doc = choice?.doc;
        };
        review.append(select);
      }
    }
    if (!batch() && mode.value === "file" && changed && !rows[0].choices) {
      const label = document.createElement("label");
      label.innerHTML = '<input type="checkbox" name="separate"> 별도 문서로 등록';
      review.append(label);
    }
    const count = () => {
      const n = rows.filter(r => r.pick?.checked).length;
      button.disabled = !n || rows.some(r => r.pick?.checked && r.choices && !r.doc);
      button.textContent = n ? n + "개 업로드" : "전송할 파일 없음";
    };
    review.onchange = count;
    count();
  }
  upload.onsubmit = async event => {
    event.preventDefault();
    const id = generation;
    const many = batch();
    const data = {csrf:fields.csrf.value,folder:locationField.value};
    if (mode.value === "version") data.document = upload.dataset.doc;
    button.disabled = true;
    try {
      if (!plan) {
        output.value = "파일 확인 중…";
        const rows = await inspect(data);
        if (id !== generation) return;
        plan = rows;
        showPlan(rows);
        return;
      }
      const chosen = plan.filter(r => r.pick?.checked);
      if (!chosen.length || chosen.some(r => r.choices && !r.doc)) return;
      const body = many ? new FormData() : new FormData(upload);
      for (const [key,value] of Object.entries(data)) body.set(key,value);
      if (many) {
        if (mode.value === "zip") body.set("extract","1");
        for (const row of chosen) if (!row.stage) body.append("sources",row.file,row.name);
        body.set("expected",JSON.stringify(Object.fromEntries(chosen.map(r=>[r.name,r.head]))));
      } else {
        body.set("expected",chosen[0].head);
        if (!fields.separate?.checked && chosen[0].doc) body.set("document",chosen[0].doc);
      }
      output.value = "업로드 중…";
      upload.inert = true;
      const zips = [];
      for (const row of chosen) if (row.stage) zips.push(await sendZip(row, data.csrf));
      if (zips.length) {
        body.delete("file");
        body.set("zips", JSON.stringify(zips));
        output.value = "전송 완료 · ZIP 확인 및 저장 중…";
      }
      const res = await fetch(many ? "/archive/import" : "/upload",{method:"POST",body});
      if (!res.ok || !res.redirected || new URL(res.url).pathname === "/login") throw Error(await errorText(res));
      location.assign(res.url);
    } catch (error) {
      if (id !== generation) return;
      reset();
      output.value = ["NotReadableError","SecurityError","NotFoundError"].includes(error.name)
        ? "파일을 읽을 수 없습니다. 기기에서 파일을 다시 선택하세요." : error.message;
    } finally { upload.inert = false; }
  };
}

const reauth = byId("reauth");
if (reauth) {
  const form = reauth.querySelector("form");
  const output = form.querySelector("output");
  reauth.onclose = () => {
    form.reset();
    form.querySelector("label.reauth-secret")?.remove();
  };
  form.onsubmit = async event => {
    event.preventDefault();
    const button = form.querySelector("button");
    if (button.disabled) return;
    button.disabled = true;
    try {
      const res = await fetch("/login", {method:"POST", body:new FormData(form),redirect:"error",
        headers:{"X-DevArchive-User":drawer.dataset.user}});
      if (!res.ok) {
        output.value = res.status === 429 ? "잠시 후 다시 시도하세요." : "로그인 정보를 확인하세요.";
        return;
      }
      const {csrf} = await res.json();
      if (!csrf) throw Error();
      for (const input of document.querySelectorAll('input[name="csrf"]')) input.value = csrf;
      const target = byId("uploads")?.open ? upload.querySelector("output") : byId("edit-status");
      if (target) target.value = "로그인했습니다. 내용을 확인하고 다시 시도하세요.";
      reauth.close();
    } catch { output.value = "연결을 확인하고 다시 시도하세요."; }
    finally {
      button.disabled = false;
      const password = form.elements.namedItem("password");
      if (password) password.value = "";
    }
  };
}
async function errorText(res) {
  if (res.status === 401 || new URL(res.url).pathname === "/login" || res.headers.get("X-Session-Expired")) {
    if (reauth && !reauth.open) {
      const label = document.createElement("label");
      label.className = "reauth-secret";
      label.innerHTML = '비밀번호<input name="password" type="password" autocomplete="current-password" required autofocus>';
      reauth.querySelector(".remember").before(label);
      reauth.querySelector("output").value = "내용을 유지한 채 로그인합니다.";
      reauth.showModal();
    }
    return "로그인이 만료됐습니다. 다시 로그인하세요.";
  }
  const page = new DOMParser().parseFromString(await res.text(),"text/html");
  return page.querySelector(".login p")?.textContent || "서버에서 요청을 처리하지 못했습니다. (HTTP " + res.status + ")";
}

function applyFileTabs(frame,mode) {
  frame.contentWindow.postMessage({command:"file-tabs-mode",mode},"*");
}

document.addEventListener("click", event => {
  const link = event.target.closest("a.new-window");
  if (!link || (!androidApp && (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey))) return;
  event.preventDefault();
  if (androidApp) {
    if (link.origin === location.origin && /^\/documents\/\d+$/.test(link.pathname)) {
      const url = new URL(link.href);
      url.searchParams.delete("standalone");
      location.assign(url);
    }
  } else window.open(link.href, "_blank", "popup,noopener,noreferrer");
  link.closest("dialog")?.close();
});

function zipPreview(view) {
  const form = view.querySelector("form");
  const input = form.querySelector("input");
  const status = view.querySelector("output");
  const controls = view.querySelector(".links");
  const select = controls.querySelector("select");
  const search = controls.querySelector("input[type=search]");
  const code = view.querySelector("pre");
  let reader, password, entries, revision = 0;

  function lock() {
    revision++;
    reader?.close();
    reader = password = entries = null;
    if (input) input.value = "";
    status.value = code.textContent = "";
    select.replaceChildren();
    search.value = "";
    controls.hidden = code.hidden = true;
    form.hidden = form.inert = false;
  }
  controls.querySelector("button").onclick = lock;
  const previewLimit = (view.dataset.range === "1" ? 16 : 100) * 1024 * 1024;
  const read = entry => entry.getData(new zip.Uint8ArrayWriter(), {password, checkSignature:true, useWebWorkers:false});

  function filterEntries() {
    const query = search.value.trim().toLowerCase();
    const choices = document.createDocumentFragment();
    for (let i=0; i<entries.length && choices.childElementCount<500; i++) {
      if (entries[i].filename.toLowerCase().includes(query)) choices.append(new Option(entries[i].filename,String(i)));
    }
    select.replaceChildren(choices);
  }
  search.oninput = () => {
    revision++;
    code.hidden = true;
    filterEntries();
    select.selectedIndex = -1;
    status.value = select.length ? "파일을 선택하세요. 검색 결과는 최대 500개까지 표시합니다." : "검색 결과가 없습니다.";
  };
  select.onchange = async () => {
    const id = ++revision;
    status.value = "파일을 여는 중…";
    code.hidden = true;
    try {
      const entry = entries[Number(select.value)];
      if (entry.uncompressedSize > previewLimit || entry.compressedSize > previewLimit) {
        status.value = (previewLimit/1024/1024) + "MB를 넘는 파일은 원본 ZIP을 다운로드해 확인하세요.";
        return;
      }
      const bytes = await read(entry);
      if (id !== revision) return;
      const utf16 = (bytes[0] === 255 && bytes[1] === 254) || (bytes[0] === 254 && bytes[1] === 255);
      if (!utf16 && bytes.subarray(0,8192).includes(0)) {
        status.value = "바이너리 파일입니다. 소스나 텍스트 파일을 선택하세요.";
        return;
      }
      try {
        code.textContent = new TextDecoder(utf16 ? (bytes[0] === 255 ? "utf-16le" : "utf-16be") : "utf-8", {fatal:true}).decode(bytes);
      } catch {
        code.textContent = new TextDecoder("euc-kr").decode(bytes);
      }
      status.value = bytes.length ? "" : "빈 파일입니다.";
      code.hidden = false;
      code.scrollTop = code.scrollLeft = 0;
    } catch {
      if (id === revision) status.value = "파일을 열 수 없습니다. 파일별 암호와 압축 방식을 확인하세요.";
    }
  };
  form.onsubmit = async event => {
    event.preventDefault();
    if (form.inert) return;
    const id = ++revision;
    form.inert = true;
    password = input?.value;
    if (input) input.value = "";
    status.value = "ZIP을 불러오는 중…";
    let message = "ZIP 원본을 가져오지 못했습니다. 연결을 확인하세요.";
    try {
      await import("/static/zip-native.min.js");
      let source;
      if (view.dataset.range === "1") {
        source = new zip.HttpRangeReader(view.dataset.url, {forceRangeRequests:true, redirect:"error"});
      } else {
        const response = await fetch(view.dataset.url, {redirect:"error"});
        if (!response.ok) throw Error();
        source = new zip.BlobReader(await response.blob());
      }
      if (id !== revision) return;
      message = "ZIP을 읽지 못했습니다. 압축 방식과 파일 손상 여부를 확인하세요.";
      reader = new zip.ZipReader(source);
      const files = (await reader.getEntries()).filter(file => !file.directory);
      if (id !== revision) return;
      if (input) {
        const sample = files.filter(file => file.encrypted).sort((a,b)=>a.uncompressedSize-b.uncompressedSize)[0];
        if (!sample) throw Error();
        message = "암호가 틀렸거나 지원하지 않는 압축 방식입니다. 다시 확인하세요.";
        if (sample.uncompressedSize <= previewLimit && sample.compressedSize <= previewLimit) await read(sample);
        else await sample.getData(null, {password,checkPasswordOnly:true,useWebWorkers:false});
      }
      if (id !== revision) return;
      entries = files.sort((a,b)=>a.filename.localeCompare(b.filename));
      search.hidden = entries.length <= 500;
      filterEntries();
      form.hidden = true;
      controls.hidden = false;
      select.focus();
      await select.onchange();
    } catch {
      if (id !== revision) return;
      lock();
      status.value = message;
      input?.focus();
    }
  };
}

window.addEventListener("pagehide", () => {
  for (const button of document.querySelectorAll(".zip-reader .links button")) button.click();
});

const standaloneZip = document.querySelector(".standalone .zip-reader");
if (standaloneZip) zipPreview(standaloneZip);

function documentTabs(root) {
  const locked = root.querySelector(".zip-reader");
  if (locked) zipPreview(locked);
  const pdf = root.querySelector("iframe[data-pdf]");
  if (androidApp && pdf) {
    const link = pdf.nextElementSibling;
    link.href = pdf.dataset.pdf;
    link.removeAttribute("target");
    link.download = "";
    link.textContent = pdf.dataset.original.toLowerCase().endsWith(".pdf")
      ? "PDF 원본 다운로드" : "Office 변환 PDF 다운로드";
    link.className = "asset-row";
    pdf.remove();
  }
  const rendered = root.querySelector(".rendered");
  if (rendered) {
    const frame = rendered.querySelector("iframe");
    const apply = () => applyFileTabs(frame,preference("reader:"+rendered.dataset.doc+":tabs") || "auto");
    frame.addEventListener("load",apply);
    apply();
  }
  if (androidApp) root.querySelector(".pane-head .new-window")?.remove();
  const tabs = root.querySelectorAll("[data-tab]");
  const vid = root.dataset.vid || root.querySelector(".pane-head").dataset.vid;
  if (root.classList.contains("reading-page")) {
    const url = new URL(location.href);
    url.searchParams.set("version",vid);
    history.replaceState(history.state,"",url);
  }
  async function activate(key) {
    history.replaceState({...history.state, docTab:key, docVid:vid},"");
    for (const tab of tabs) tab.setAttribute("aria-pressed",tab.dataset.tab === key);
    for (const panel of root.querySelectorAll("[data-panel]")) {
      panel.hidden = panel.dataset.panel !== key;
    }
    const code = root.querySelector('[data-panel="source"]');
    if (key !== "source" || !code.dataset.src || code.dataset.loading) return;
    code.dataset.loading = "1";
    code.textContent = "소스를 불러오는 중…";
    try {
      const res = await fetch(code.dataset.src,{redirect:"error"});
      if (!res.ok) throw Error();
      code.textContent = await res.text();
      delete code.dataset.src;
    } catch {
      code.textContent = "소스를 불러오지 못했습니다. 소스 탭을 다시 눌러 주세요.";
    } finally { delete code.dataset.loading; }
  }
  for (const tab of tabs) tab.onclick = () => activate(tab.dataset.tab);
  const savedTab = history.state?.docVid === vid ? history.state.docTab : location.hash.slice(1);
  const initial = Array.from(tabs).find(tab => tab.dataset.tab === savedTab);
  if (initial) activate(initial.dataset.tab);
}

const filePicker = byId("link-files");
if (filePicker) {
  const form = filePicker.querySelector("form");
  const folder = form.querySelector(".file-filters select");
  const search = form.querySelector("input[type=search]");
  const all = byId("pick-visible");
  const list = form.querySelector(".file-choices");
  let files = [];
  document.querySelector('[data-dialog="link-files"]').addEventListener("click", loadChoices);
  async function loadChoices() {
    if (!filePicker.open || list.dataset.loaded) return;
    list.dataset.loaded = "1";
    try {
      const res = await fetch(list.dataset.url,{redirect:"error"});
      if (!res.ok) throw Error();
      list.insertAdjacentHTML("beforeend", await res.text());
      files = [...list.querySelectorAll("[data-path] input")];
      list.querySelector("p").textContent = "선택할 파일이 없습니다.";
      filterFiles();
    } catch {
      delete list.dataset.loaded;
      list.querySelector("p").textContent = "파일을 가져오지 못했습니다. 창을 다시 열어주세요.";
    }
  }
  const submit = form.querySelector("[type=submit]");
  const title = form.querySelector("[name=title]");
  function refresh() {
    const adding = !!form.elements.task.value;
    if (title) title.closest("label").hidden = title.disabled = adding;
    const checked = files.filter(input => input.checked);
    const visible = files.filter(input => !input.parentElement.hidden);
    const n = visible.filter(input => input.checked).length;
    all.disabled = !visible.length;
    all.checked = !!n && n === visible.length;
    all.indeterminate = !!n && n !== visible.length;
    form.querySelector(".file-choices p").hidden = !!visible.length;
    form.querySelector("strong").textContent = checked.length + "개 선택 · " + visible.length + "개 표시";
    submit.textContent = adding ? "작업에 연결" : "작업 만들기";
    submit.disabled = adding && !checked.length;
    form.elements.versions.value = JSON.stringify(checked.map(input=>Number(input.value)));
  }
  function filterFiles() {
    const path = folder.value;
    const term = search.value.trim().toLowerCase();
    for (const input of files) {
      const label = input.parentElement;
      const dir = label.dataset.path;
      label.hidden = (path && dir !== path && !dir.startsWith(path+"/")) || !label.textContent.toLowerCase().includes(term);
    }
    refresh();
  }
  folder.onchange = search.oninput = filterFiles;
  form.onchange = refresh;
  all.onchange = () => {
    for (const input of files) if (!input.parentElement.hidden) input.checked = all.checked;
  };
  byId("clear-files").onclick = () => {
    for (const input of files) input.checked = false;
    refresh();
  };
  filterFiles();
}
const copyPrompt = byId("copy-prompt");
if (copyPrompt) copyPrompt.onclick = async () => {
  const text = byId("handoff").querySelector("textarea");
  const status = byId("handoff").querySelector("[role=status]");
  text.select();
  try {
    await navigator.clipboard.writeText(text.value);
    status.textContent = "복사했습니다.";
  } catch {
    status.textContent = "선택된 내용을 직접 복사하세요.";
  }
};

if (location.hash === "#task-settings") byId("task-settings")?.showModal();
const taskFiles = byId("task-files");
if (taskFiles) {
  byId("latest-files").onclick = () => {
    for (const select of taskFiles.querySelectorAll("select")) select.selectedIndex = 0;
  };
  taskFiles.onclose = () => taskFiles.querySelector("form").reset();
}

for (const form of document.querySelectorAll(".trash-tasks")) {
  form.onsubmit = () => {
    const count = [...new FormData(form).keys()].filter(key=>key.startsWith("job-")).length;
    return count > 0 && confirm("작업 "+count+"개를 휴지통으로 옮길까요? 연결한 원본 문서는 유지되며 작업은 30일간 복원할 수 있습니다.");
  };
}
const taskStatus = byId("task-status");
if (taskStatus) {
  const jobs = [...document.querySelectorAll(".job-row")];
  const pick = byId("pick-jobs");
  const boxes = [...document.querySelectorAll(".job-row input[type=checkbox]")];
  function selection() {
    if (!pick) return;
    const active = boxes.filter(box=>!box.disabled);
    const n = active.filter(box=>box.checked).length;
    pick.disabled = !active.length;
    pick.checked = n > 0 && n === active.length;
    pick.indeterminate = n > 0 && !pick.checked;
    const button = byId("trash-jobs").querySelector("button");
    button.disabled = !n;
    button.textContent = n ? n+"개 삭제" : "선택 삭제";
  }
  if (pick) pick.onchange = () => {
    for (const box of boxes) box.checked = !box.disabled && pick.checked;
    selection();
  };
  for (const box of boxes) box.onchange = selection;
  taskStatus.onchange = () => {
    for (const job of jobs) {
      job.hidden = !!taskStatus.value && taskStatus.value !== job.dataset.status;
      const box = job.querySelector("input");
      if (box) {
        box.disabled = job.hidden;
        if (job.hidden) box.checked = false;
      }
    }
    document.querySelector(".task-list .empty").hidden = jobs.some(job=>!job.hidden);
    selection();
  };
  taskStatus.onchange();
}

const library = document.querySelector(".library");
if (library) {
  const list = byId("documents");
  const tbody = list.querySelector("tbody");
  const format = byId("format");
  const pane = byId("pane");
  const single = matchMedia("(max-width:1000px)");
  const density = byId("density");
  const state = {...history.state};
  const mode = byId("group-mode");
  const dialog = byId("compare-files");
  const expanded = new Set(state.expanded);
  const inProject = new URLSearchParams(location.search).has("project");
  const preferenceKey = library.dataset.view === "최근 열람" ? "recent-group" : "group-mode";
  mode.value = state.mode || preference(preferenceKey) || (library.dataset.view === "최근 열람" ? "all" : "name");
  let groups = 0;
  let rows = [...tbody.rows];
  let visible = [];
  let request;
  let current;
  const compare = new Intl.Collator("ko",{numeric:true,sensitivity:"base"});
  function range() {
    if (groups) {
      byId("range").textContent = "문서 "+visible.length+"개 · 묶음 "+groups+"개";
      return;
    }
    const height = visible[0]?.offsetHeight || 1;
    const first = Math.ceil(list.scrollTop / height);
    const last = Math.min(visible.length, Math.floor((list.scrollTop+list.clientHeight-list.querySelector("thead").offsetHeight)/height));
    byId("range").textContent = (height && last>first ? (first+1)+"–"+last+" / " : "")+visible.length+"개";
  }
  function chooseFiles(members) {
    byId("compare-title").textContent = members[0].dataset.filename;
    const [left,right] = dialog.querySelectorAll("select");
    for (const select of [left,right]) {
      select.replaceChildren(...members.map(row => {
        const id = row.querySelector(".name a").pathname.split("/").pop();
        return new Option(row.querySelector(".place").title+" · "+row.querySelector(".version").textContent+" · #"+id,row.dataset.vid);
      }));
      select.onchange = () => {
        select.nextElementSibling.textContent = select.selectedOptions[0].textContent;
        dialog.querySelector(".primary").disabled = left.value === right.value;
      };
    }
    right.selectedIndex = Math.max(1,members.findIndex(r=>r.dataset.hash !== members[0].dataset.hash));
    left.onchange();
    right.onchange();
    dialog.showModal();
  }
  async function showContents(members,status) {
    status.textContent = "확인 중…";
    const pending = members.filter(row=>!row.dataset.hash);
    try {
      while (pending.length) {
        if (!status.isConnected) return;
        const batch = pending.splice(0,40);
        const response = await fetch("/archive/contents?versions="+batch.map(row=>row.dataset.vid).join(","),{redirect:"error"});
        if (!response.ok) throw Error();
        const hashes = await response.json();
        batch.forEach((row,i)=>row.dataset.hash = hashes[i]);
      }
      if (!status.isConnected) return;
      const kinds = [...new Set(members.map(row=>row.dataset.hash))];
      status.textContent = kinds.length === 1 ? "원본 모두 동일" : kinds.length === members.length ? "원본 모두 다름" : "원본 "+kinds.length+"종";
      if (kinds.length > 1 && kinds.length < members.length) {
        for (const row of members) {
          row.querySelector(".name strong").dataset.kind = "원본 "+(kinds.indexOf(row.dataset.hash)+1);
        }
      }
    } catch { status.textContent = "원본 확인 실패"; }
  }
  function columnCount() {
    return [...list.querySelectorAll("thead th")].filter(th=>th.offsetWidth).length;
  }
  function addGroup(key,members,columns) {
    const first = members[0];
    const folder = mode.value === "folder";
    const header = byId("group-row").content.firstElementChild.cloneNode(true);
    header.cells[0].colSpan = columns;
    const toggle = header.querySelector(".toggle-group");
    const action = header.querySelector(".compare-group");
    const status = toggle.querySelector("small");
    const title = folder ? first.querySelector(".place").title : first.dataset.filename;
    const paths = new Set(members.map(row=>row.dataset.folder));
    toggle.querySelector("strong").textContent = title;
    toggle.querySelector("span").textContent = members.length+(!folder && paths.size===members.length ? "개 경로" : "개 문서");
    if (!folder && !inProject) {
      toggle.querySelector("strong").textContent += " · "+first.dataset.projectName;
    }
    action.hidden = folder;
    action.setAttribute("aria-label",title+" 비교");
    action.onclick = () => chooseFiles(members);
    function display(open) {
      toggle.setAttribute("aria-expanded",open);
      for (const row of members) row.hidden = !open;
      if (open && !folder) showContents(members,status);
    }
    toggle.onclick = () => {
      if (expanded.has(key)) expanded.delete(key);
      else expanded.add(key);
      display(expanded.has(key));
    };
    tbody.append(header,...members);
    display(expanded.has(key));
  }
  function updateList() {
    visible = rows.filter(row => !format.value || row.dataset.type === format.value);
    const columns = columnCount();
    const buckets = new Map();
    groups = 0;
    tbody.replaceChildren();
    for (const row of visible) {
      row.hidden = false;
      delete row.querySelector(".name strong").dataset.kind;
      row.classList.remove("file-member");
      const d = row.dataset;
      const key = mode.value === "folder" ? d.folder : mode.value === "name" ? d.project+"/"+d.filename : "v"+d.version;
      if (!buckets.has(key)) buckets.set(key,[]);
      buckets.get(key).push(row);
    }
    for (const [key,members] of buckets) {
      if (members.length === 1 && mode.value !== "folder") tbody.append(members[0]);
      else {
        groups++;
        if (mode.value === "name") {
          for (const row of members) {
            row.classList.add("file-member");
            if (!row.querySelector(".group-path")) {
              const path = document.createElement("small");
              path.className = "group-path";
              path.textContent = row.querySelector(".place").title;
              row.querySelector(".name strong").after(path);
            }
          }
        }
        addGroup(key,members,columns);
      }
    }
    byId("count").textContent = visible.length;
    list.querySelector(".empty").hidden = !!visible.length;
    if (current && !visible.includes(current)) showPane(visible.find(row=>!row.hidden));
    range();
  }
  function sort(key,reverse) {
    const values = new Map(rows.map(row => {
      const cell = row.querySelector("."+key);
      return [row,key==="date" ? cell.querySelector("time").dateTime :
        (cell.querySelector("strong") || cell).textContent.trim()];
    }));
    rows.sort((a,b)=>(reverse ? -1 : 1)*compare.compare(values.get(a),values.get(b)));
    for (const th of list.querySelectorAll("th")) {
      if (th.classList.contains(key)) th.setAttribute("aria-sort",reverse?"descending":"ascending");
      else th.removeAttribute("aria-sort");
    }
    state.sort = key;
    state.reverse = reverse;
  }
  for (const button of list.querySelectorAll("[data-sort]")) {
    button.onclick = () => {
      const key = button.dataset.sort;
      sort(key,state.sort === key ? !state.reverse : key==="date");
      list.scrollTop = 0;
      updateList();
    };
  }
  function setDensity(relaxed) {
    library.classList.toggle("relaxed",relaxed);
    density.setAttribute("aria-pressed",relaxed);
    density.querySelector("span").textContent = relaxed ? "여유 있게" : "촘촘하게";
    range();
  }
  density.onclick = () => {
    setDensity(!library.classList.contains("relaxed"));
    preference("density",density.getAttribute("aria-pressed"));
  };
  async function showPane(row) {
    if (row && !history.state?.paneId) {
      history.replaceState({...state,top:list.scrollTop,format:format.value,mode:mode.value,expanded:[...expanded],paneId:null},"");
      history.pushState({...history.state,paneId:row.dataset.vid},"");
    } else if (history.state?.paneId !== row?.dataset.vid) {
      history.replaceState({...history.state,paneId:row?.dataset.vid || null},"");
    }
    request?.abort();
    current?.classList.remove("selected");
    current = row;
    pane.hidden = !row;
    byId("single-view").setAttribute("aria-pressed",!row);
    byId("split-view").setAttribute("aria-pressed",!!row);
    if (!row) { pane.replaceChildren(); return; }
    row.classList.add("selected");
    const link = row.querySelector(".name a");
    pane.textContent = "불러오는 중…";
    request = new AbortController();
    const {signal} = request;
    try {
      const res = await fetch(link.pathname+"?pane=1&version="+row.dataset.vid,{signal,redirect:"error"});
      if (!res.ok) throw Error();
      const html = await res.text();
      if (signal.aborted) return;
      // Only server-rendered panels enter the shell. Uploaded HTML stays in the sandbox.
      pane.innerHTML = html;
      localDates(pane);
      documentTabs(pane);
      byId("close-pane").onclick = closePane;
    } catch {
      if (!signal.aborted) {
        const retry = link.cloneNode(true);
        retry.textContent = "문서를 직접 열어 확인하세요.";
        const back = document.createElement("button");
        back.textContent = "목록으로";
        back.onclick = closePane;
        pane.replaceChildren(back,retry);
      }
    }
  }
  function closePane() {
    if (history.state?.paneId) history.back();
    else showPane(null);
  }
  byId("single-view").onclick = closePane;
  byId("split-view").onclick = () => {
    if (single.matches || current) return;
    const first = tbody.querySelector("tr");
    if (first?.classList.contains("file-group")) first.querySelector('[aria-expanded="false"]')?.click();
    showPane(first?.classList.contains("file-group") ? first.nextElementSibling : first);
  };
  function restorePane() {
    const id = history.state?.paneId;
    showPane(id ? visible.find(row=>row.dataset.vid === id) : null);
  }
  window.addEventListener("popstate",restorePane);
  list.addEventListener("click",e=>{
    const row = e.target.closest("tbody tr");
    if (!row || row.classList.contains("file-group") || e.target.closest(".pin")) return;
    if (e.target.closest(".more")) {
      const menu = byId("row-actions");
      menu.querySelector("h2").textContent = row.querySelector("strong").textContent;
      menu.querySelector(".stack").replaceChildren(row.querySelector("template").content.cloneNode(true));
      if (androidApp) menu.querySelector(".new-window").textContent = "이 버전 열기";
      localDates(menu);
      menu.showModal();
      return;
    }
    if (e.ctrlKey || e.shiftKey || e.altKey || e.metaKey) return;
    if (current && !single.matches) { e.preventDefault(); showPane(row); }
    else if (!e.target.closest("a")) row.querySelector("a").click();
  });
  list.addEventListener("submit",async e=>{
    e.preventDefault();
    const button = e.target.querySelector("button");
    const data = new FormData(e.target);
    data.set("remove",button.value);
    data.set("inline","1");
    button.disabled = true;
    try {
      const res = await fetch("/favorite",{method:"POST",body:data,redirect:"error"});
      if (!res.ok) throw Error();
      const {starred} = await res.json();
      button.value = starred ? "1" : "";
      button.setAttribute("aria-pressed",starred);
      if (!starred && library.dataset.view === "즐겨찾기") {
        rows = rows.filter(row=>row !== button.closest("tr"));
        updateList();
      }
    } catch { alert("즐겨찾기를 저장하지 못했습니다. 다시 로그인하거나 권한을 확인하세요."); }
    finally { button.disabled = false; }
  });
  mode.onchange = () => {
    preference(preferenceKey,mode.value);
    list.scrollTop = 0;
    updateList();
  };
  format.onchange = () => { list.scrollTop = 0; updateList(); };
  if (state.format) format.value = state.format;
  if (state.sort) sort(state.sort,state.reverse);
  else if (library.dataset.view !== "최근 열람") {
    state.sort = "date";
    state.reverse = true;
    list.querySelector("th.date").setAttribute("aria-sort","descending");
  }
  setDensity(preference("density")==="true");
  updateList();
  list.scrollTop = state.top || 0;
  if (state.paneId) restorePane();
  list.onscroll = range;
  new ResizeObserver(()=>{
    const count = columnCount();
    for (const cell of tbody.querySelectorAll(".file-group td")) {
      if (cell.colSpan !== count) cell.colSpan = count;
    }
    range();
  }).observe(list);
  window.addEventListener("pagehide",()=>{
    byId("row-actions").close();
    dialog.close();
    history.replaceState({...state,...history.state,sort:state.sort,reverse:state.reverse,top:list.scrollTop,format:format.value,mode:mode.value,expanded:[...expanded]},"");
  });
}

const find = document.querySelector(".find");
const preview = document.querySelector(".preview");
if (find && preview) {
  const result = find.querySelector("output");
  let expiry;
  find.addEventListener("submit", (event) => {
    event.preventDefault();
    const value = find.querySelector("input").value.trim();
    if (!value) return;
    result.value = "찾는 중";
    clearTimeout(expiry);
    expiry = setTimeout(() => { result.value = "뷰어를 다시 열고 찾기를 시도하세요."; }, 1500);
    preview.contentWindow.postMessage({command: "find", value}, "*");
  });
  window.addEventListener("message", (event) => {
    if (event.source !== preview.contentWindow || event.origin !== "null" ||
        event.data?.command !== "find-result" || typeof event.data.found !== "boolean") return;
    clearTimeout(expiry);
    result.value = event.data.found ? "일치하는 텍스트를 찾았습니다." : "현재 화면에 일치하는 텍스트가 없습니다.";
  });
}

// Called only by the Android host in the trusted main frame. No native object in subframes.
if (androidApp && window === top) window.archiveBack = (discard = false) => {
  const modal = reauth?.open ? reauth : document.querySelector("dialog[open]");
  if (modal) {
    if (!modal.querySelector("form[inert]")) modal.close();
    return "handled";
  }
  if (byId("shade") && !byId("shade").hidden) byId("shade").click();
  else if (byId("palette")?.getAttribute("aria-expanded") === "true") byId("palette").click();
  else if (byId("exit") && !byId("exit").hidden) byId("exit").click();
  else if (byId("pane") && !byId("pane").hidden) byId("single-view").click();
  else return window.editorBack?.(discard) || "leave";
  return "handled";
};

const reader = document.querySelector(".rendered:not([hidden])");
const expand = byId("expand");
const page = document.querySelector(".reading-page");
if (page) {
  documentTabs(page);
  const back = byId("back-list");
  if (document.referrer) {
    const previous = new URL(document.referrer);
    if (previous.origin===location.origin && previous.pathname==="/") {
      back.href = previous.href;
      back.onclick = e => {
        if (history.length>1 && !e.ctrlKey && !e.metaKey && !e.shiftKey) { e.preventDefault(); history.back(); }
      };
    }
  }
  const leave = byId("exit");
  function full(value) {
    page.classList.toggle("expanded",value);
    document.documentElement.classList.toggle("reading",value);
    drawer.inert = document.querySelector(".top").inert = value;
    leave.hidden = !value;
    (value ? leave : expand).focus({preventScroll:true});
  }
  expand.onclick = async () => {
    full(true);
    try { await page.requestFullscreen?.(); }
    catch { /* The fixed layout also works without browser fullscreen. */ }
  };
  leave.onclick = () => {
    if (document.fullscreenElement) document.exitFullscreen();
    full(false);
  };
  document.addEventListener("fullscreenchange", () => {
    if (!document.fullscreenElement) full(false);
  });
  document.addEventListener("keydown", e => {
    if (e.key === "Escape" && !leave.hidden) leave.click();
  });
}
if (reader) {
  const palette = byId("palette");
  const bar = reader.querySelector(".reader-bar");
  const viewport = reader.querySelector(".viewport");
  const display = byId("display");
  const zoom = byId("zoom");
  const key = "reader:" + reader.dataset.doc;
  const fileTabs = byId("file-tabs-mode");
  const tabsKey = key+":tabs";
  fileTabs.value = preference(tabsKey) || "auto";
  window.addEventListener("message",event=>{
    if (event.source!==preview.contentWindow || event.origin!=="null" || event.data?.command!=="file-tabs-result") return;
    byId("file-tabs-status").value = fileTabs.value==="single" && !event.data.found
      ? "파일 탭을 찾지 못했습니다. 문서의 탭 묶음에 data-file-tabs를 지정하세요." : "";
  });
  fileTabs.onchange = () => {
    preference(tabsKey,fileTabs.value);
    applyFileTabs(preview,fileTabs.value);
    measure();
  };
  const [mode,level] = (preference(key) || "auto:1").split(":");
  display.value = mode === "pc" ? mode : "auto";
  let factor = Number(level) || 1;
  let fitting = level === "fit";
  let measured = 0;
  let timer;
  function tools(open) {
    bar.hidden = !open;
    palette.setAttribute("aria-expanded",open);
    clearTimeout(timer);
    if (open) timer = setTimeout(() => {
      if (!bar.contains(document.activeElement) || document.activeElement.matches("button:not(:focus-visible)")) tools(false);
    }, 4500);
  }
  palette.onclick = () => tools(bar.hidden);
  bar.onfocusout = bar.onpointerdown = () => { if (!bar.hidden) tools(true); };
  byId("exit").addEventListener("click", () => tools(false));
  window.addEventListener("blur", () => {
    if (document.activeElement === preview) tools(false);
  });
  function scaleFrame() {
    const width = viewport.clientWidth;
    const height = viewport.clientHeight;
    if (!width || !height) return;
    const pc = display.value === "pc";
    const base = Math.max(width,pc ? 1280 : 0);
    const frameWidth = fitting ? Math.max(base,measured) : base;
    if (fitting) factor = Math.min(1,width/frameWidth);
    const frameHeight = Math.max(Math.ceil(height/factor),pc ? 900 : height);
    const sheet = preview.parentElement;
    const x = viewport.scrollLeft / Math.max(1,sheet.clientWidth);
    const y = viewport.scrollTop / Math.max(1,sheet.clientHeight);
    sheet.style.width = Math.ceil(frameWidth*factor) + "px";
    sheet.style.height = Math.ceil(frameHeight*factor) + "px";
    preview.style.width = frameWidth + "px";
    preview.style.height = frameHeight + "px";
    preview.style.transform = "scale(" + factor + ")";
    viewport.scrollLeft = x*sheet.clientWidth;
    viewport.scrollTop = y*sheet.clientHeight;
    zoom.textContent = Math.round(factor*100) + "%";
    byId("fit").setAttribute("aria-pressed",fitting);
  }
  function measure() {
    measured = 0;
    scaleFrame();
    preview.contentWindow.postMessage({command:"measure"}, "*");
  }
  function change(value) {
    fitting = value === "fit";
    if (!fitting) factor = Math.min(3,Math.max(0.1,value));
    preference(key,display.value + ":" + (fitting ? "fit" : factor));
    measure();
  }
  new ResizeObserver(measure).observe(viewport);
  preview.addEventListener("load", measure);
  display.onchange = () => change(display.value === "pc" ? "fit" : 1);
  byId("plus").onclick = () => change(factor*1.25);
  byId("minus").onclick = () => change(factor/1.25);
  zoom.onclick = () => change(1);
  byId("fit").onclick = () => change("fit");
  window.addEventListener("message", event => {
    if (!fitting || event.source !== preview.contentWindow || event.origin !== "null" ||
        event.data?.command !== "width" || !Number.isFinite(event.data.width)) return;
    measured = Math.min(4096,Math.max(1,event.data.width));
    scaleFrame();
  });
}

const batch = byId("batch-edit");
if (batch) {
  const bundle = batch.elements.bundle;
  const clear = byId("clear-bundle");
  const rules = Array.from(batch.querySelectorAll("input[aria-controls]"));
  function syncBatch() {
    for (const rule of rules) {
      const group = byId(rule.getAttribute("aria-controls"));
      group.disabled = group.hidden = !rule.checked;
    }
    clear.hidden = !bundle.files.length;
    bundle.setCustomValidity(bundle.files[0]?.size > Number(bundle.dataset.limit) ? "24MB 이하의 파일을 선택하세요." : "");
    batch.querySelector(".primary").disabled = clear.hidden && (bundle.required || !rules.some(rule => rule.checked));
  }
  clear.onclick = () => {
    bundle.value = "";
    syncBatch();
    bundle.focus();
  };
  batch.onchange = syncBatch;
  window.addEventListener("pageshow", syncBatch);
  syncBatch();
}

const reviewForm = byId("review-form");
if (reviewForm) {
  const toggle = byId("toggle-picks");
  const total = byId("picked-count");
  const items = Array.from(reviewForm.querySelectorAll("input[type=checkbox]"));
  const conflicts = Array.from(reviewForm.querySelectorAll("select[name^=pick_]"));
  function syncReview() {
    const checked = items.filter(item => item.checked).length;
    const count = Number(total.dataset.other) + checked + conflicts.filter(select => select.value).length;
    total.textContent = count + "개 선택";
    reviewForm.querySelector(".primary").disabled = !count;
    if (toggle) toggle.textContent = checked === items.length ? "전체 해제" : "전체 선택";
  }
  if (toggle) {
    toggle.hidden = false;
    toggle.onclick = () => {
      const select = items.some(item => !item.checked);
      items.forEach(item => item.checked = select);
      syncReview();
    };
  }
  reviewForm.onchange = syncReview;
  window.addEventListener("pageshow", syncReview);
  syncReview();
}
const capture = document.querySelector("#capture-text");
if (capture && preview) {
  let pending;
  capture.onclick = () => {
    clearTimeout(pending);
    pending = setTimeout(() => { pending = null; capture.textContent = "다시 가져오기"; }, 3000);
    preview.contentWindow.postMessage({command:"snapshot"}, "*");
  };
  window.addEventListener("message", event => {
    if (!pending || event.source !== preview.contentWindow || event.origin !== "null" ||
        event.data?.command !== "screen-text" || typeof event.data.value !== "string") return;
    clearTimeout(pending);
    pending = null;
    document.querySelector("#snapshot").value = event.data.value.slice(0,100000);
    capture.textContent = "다시 가져오기";
  });
}

const trendCalendar = document.querySelector(".tn-calendar");
if (trendCalendar) {
  const narrow = matchMedia("(max-width: 1150px)");
  const fitCalendar = () => { trendCalendar.open = !narrow.matches; };
  fitCalendar();
  narrow.addEventListener("change", fitCalendar);
}
for (const link of document.querySelectorAll(".tn-load")) {
  const detail = link.parentElement;
  detail.addEventListener("toggle", async () => {
    if (!detail.open || !link.isConnected || detail.hasAttribute("aria-busy")) return;
    detail.setAttribute("aria-busy","true");
    link.textContent = "상세 정보 불러오는 중…";
    try {
      const response = await fetch(link.href,{redirect:"error"});
      if (!response.ok) throw Error();
      const page = new DOMParser().parseFromString(await response.text(),"text/html");
      const loaded = page.querySelector(".tn-detail");
      if (!loaded) throw Error();
      detail.querySelector("summary").replaceChildren(...loaded.querySelector("summary").childNodes);
      loaded.querySelector("summary").remove();
      link.replaceWith(...loaded.childNodes);
    } catch {
      link.textContent = "불러오지 못했습니다. 상세 정보 다시 열기";
    } finally { detail.removeAttribute("aria-busy"); }
  });
}
const collecting = document.querySelector(".tn [data-collecting]");
if (collecting) {
  async function checkTrending() {
    try {
      const response = await fetch("/trending/status");
      if (response.redirected || !response.ok) return location.reload();
      const state = await response.json();
      if (!state.running || state.revision !== Number(collecting.dataset.collecting)) {
        const url = new URL(location.href);
        url.searchParams.set("update","1");
        return location.replace(url);
      }
      setTimeout(checkTrending, 2000);
    } catch {
      document.querySelector(".tn output").textContent = "수집 상태 확인 실패 · 새로고침해 주세요.";
    }
  }
  setTimeout(checkTrending, 1500);
}
