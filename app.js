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
    if (e.key === "Escape" && !byId("shade").hidden) close.click();
  });
  for (const node of document.querySelectorAll("[data-dialog]")) {
    node.onclick = () => {
      const dialog = byId(node.dataset.dialog);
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
      if (node.matches(".connect-file")) byId("task-file-select").focus();
    };
  }
  for (const node of document.querySelectorAll("[data-close]")) {
    node.onclick = () => node.closest("dialog").close();
  }
  const selected = drawer.querySelector(".branch [aria-current]");
  const active = Array.from(drawer.querySelectorAll("nav > a,.admin-links a")).find(a =>
    a.href === location.href || (a.pathname === "/settings" && location.pathname === a.pathname) ||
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
  for (const branch of drawer.querySelectorAll(".branch")) {
    const key = "tree:" + branch.dataset.key;
    const fid = branch.dataset.folder;
    const files = branch.querySelector(":scope > .folder-tree > .files");
    branch.ontoggle = async () => {
      preference(key, branch.open ? "1" : "0");
      if (!branch.open || !fid || files.dataset.loaded) return;
      files.dataset.loaded = "1";
      try {
        const response = await fetch("/folder-files?folder=" + fid);
        if (!response.ok) throw Error();
        const rows = await response.json();
        files.replaceChildren();
        for (const file of rows) {
          const link = document.createElement("a");
          link.href = "/documents/" + file.id;
          link.textContent = file.filename;
          if (fileIcon) link.prepend(fileIcon.cloneNode(true));
          link.title = file.title;
          if (link.pathname === location.pathname) {
            selected?.removeAttribute("aria-current");
            link.setAttribute("aria-current","page");
          }
          files.append(link);
        }
      } catch {
        delete files.dataset.loaded;
        files.textContent = "닫고 다시 열어주세요.";
      }
    };
    branch.open = (selected && branch.contains(selected)) || preference(key) === "1";
  }
}
for (const form of document.querySelectorAll('form[action="/archive/trash"]')) {
  form.onsubmit = () => confirm(form.elements.kind.value === "folder"
    ? "이 폴더와 하위 폴더의 모든 문서를 휴지통으로 옮길까요?"
    : "이 문서를 휴지통으로 옮길까요?");
}
for (const form of document.querySelectorAll(".manage form[data-confirm]")) {
  form.onsubmit = () => confirm(form.dataset.confirm+"\n"+(form.elements.revoke
    ? "이 토큰을 회수하면 연결된 에이전트가 사용할 수 없습니다. 회수할까요?"
    : "이 열람 권한을 회수할까요? 다른 경로로 부여한 권한은 유지됩니다."));
}
for (const form of document.querySelectorAll('.manage dialog:not(#add-access,#new-token) form')) {
  form.onsubmit = async event => {
    event.preventDefault();
    const notice = form.querySelector("output");
    const button = form.querySelector("button");
    button.disabled = true;
    notice.value = "";
    try {
      const res = await fetch(form.getAttribute("action"),{method:"POST",body:new FormData(form)});
      if (res.status === 409) throw Error("이미 사용 중인 이름입니다. 다른 이름을 입력하세요.");
      if (!res.ok || !res.redirected) throw Error(await errorText(res));
      const target = new URL(res.url);
      const key = ["folder","project","reader"].find(name=>target.searchParams.has(name));
      if (key) target.hash = key+"-"+target.searchParams.get(key);
      if (target.href===location.href) location.reload();
      else location.assign(target);
    } catch (error) {
      notice.value = error.message;
      button.disabled = false;
    }
  };
}
const upload = byId("upload");
const sourceTypes = new Set("java kt js jsx ts tsx py css sql xml jsp json yaml yml properties sh gradle vue c h cpp cs go rs html htm md txt diff patch log csv".split(" "));
const excluded = new Set([".git","node_modules","build","target","dist",".venv","__pycache__"]);
function allowedSource(path) {
  const parts = path.toLowerCase().split("/");
  return !parts.some(part => excluded.has(part) || part.startsWith(".env")) &&
    sourceTypes.has(parts.at(-1).split(".").at(-1));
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
  let dropped = null;
  let plan;
  let generation = 0;
  function reset() {
    generation++;
    plan = null;
    review.hidden = true;
    review.replaceChildren();
    output.value = "";
    button.disabled = mode.value === "folder" ? !(dropped || fields.sources.files.length) : !fields.file.files.length;
    button.textContent = "파일 확인";
  }
  function setMode(value) {
    mode.value = value;
    reset();
    const many = value === "folder";
    byId("single").hidden = fields.file.disabled = many;
    byId("multiple").hidden = fields.sources.disabled = !many;
    byId("extras").hidden = many;
    fields.title.closest("label").hidden = value === "version";
    locationField.disabled = value === "version";
    if (locationField.disabled) locationField.value = currentFolder;
  }
  setMode("file");
  mode.onchange = () => setMode(mode.value);
  upload.oninput = event => { if (!review.contains(event.target)) reset(); };
  upload.onchange = event => { if (!review.contains(event.target)) reset(); };
  fields.sources.onchange = () => { dropped = null; };
  const version = document.querySelector("[data-version]");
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
      const entry = event.dataTransfer.items[0]?.webkitGetAsEntry?.();
      dialog.showModal();
      if (event.dataTransfer.items.length !== 1) {
        reset();
        output.value = "파일 또는 폴더를 한 번에 하나씩 놓아주세요.";
      } else if (entry?.isDirectory) {
        setMode("folder");
        fields.sources.value = "";
        const files = [];
        dropped = null;
        const id = generation;
        output.value = "폴더 읽는 중";
        try {
          await collectDirectory(entry,"",files);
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
  async function hash(file) {
    const bytes = await crypto.subtle.digest("SHA-256", await file.arrayBuffer());
    return Array.from(new Uint8Array(bytes), x => x.toString(16).padStart(2,"0")).join("");
  }
  async function inspect(data) {
    const many = mode.value === "folder";
    const files = many ? dropped ?? Array.from(fields.sources.files,f => [f.webkitRelativePath,f]).filter(([p]) => allowedSource(p))
                       : [[fields.file.files[0].name,fields.file.files[0]]];
    const extras = many ? [] : Array.from(fields.attachments.files);
    const total = files.reduce((sum,[,file]) => sum+file.size,0) + extras.reduce((sum,f) => sum+f.size,0);
    if (!files.length || files.length>500 || total>24*1024*1024) throw Error("지원 파일 1~500개, 합계 24MB 이내로 선택하세요.");
    if (!crypto.subtle) throw Error("중복 확인을 위해 HTTPS로 접속하세요.");
    const attachments = Object.create(null);
    for (const f of extras) {
      if (f.name in attachments) throw Error("같은 이름의 첨부가 있습니다.");
      attachments[f.name] = await hash(f);
    }
    const items = [];
    for (const [name,file] of files) items.push({name,size:file.size,hash:await hash(file),extras:attachments});
    const res = await fetch("/upload/check",{method:"POST",body:new URLSearchParams({...data,items:JSON.stringify(items)})});
    if (!res.ok || res.redirected) throw Error(await errorText(res));
    const checks = await res.json();
    return files.map(([name,file],i) => ({name,file,...checks[i]}));
  }
  function showPlan(rows) {
    if (rows.some(r => r.same) && ["done","verification","next"].some(k=>fields[k].value.trim()) && mode.value !== "folder") {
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
    if (mode.value === "file" && changed && !rows[0].choices) {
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
    const many = mode.value === "folder";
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
        for (const row of chosen) body.append("sources",row.file,row.name);
        body.set("expected",JSON.stringify(Object.fromEntries(chosen.map(r=>[r.name,r.head]))));
      } else {
        body.set("expected",chosen[0].head);
        if (!fields.separate?.checked && chosen[0].doc) body.set("document",chosen[0].doc);
      }
      output.value = "업로드 중…";
      upload.inert = true;
      const res = await fetch(many ? "/archive/import" : "/upload",{method:"POST",body});
      if (!res.ok || !res.redirected || new URL(res.url).pathname === "/login") throw Error(await errorText(res));
      location.assign(res.url);
    } catch (error) {
      if (id !== generation) return;
      reset();
      output.value = error.message;
    } finally { upload.inert = false; }
  };
}

async function errorText(res) {
  const page = new DOMParser().parseFromString(await res.text(),"text/html");
  return page.querySelector(".login p")?.textContent || "로그인 상태와 연결을 확인하세요.";
}

function applyFileTabs(frame,mode) {
  frame.contentWindow.postMessage({command:"file-tabs-mode",mode},"*");
}

document.addEventListener("click", event => {
  const link = event.target.closest("a.new-window");
  if (!link || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
  event.preventDefault();
  window.open(link.href, "_blank", "popup,noopener,noreferrer");
  link.closest("dialog")?.close();
});

function documentTabs(root) {
  const pdf = root.querySelector("iframe[data-pdf]");
  if (androidApp && pdf) {
    const link = pdf.nextElementSibling;
    link.href = pdf.dataset.pdf;
    link.removeAttribute("target");
    link.download = "";
    link.textContent = "PDF 미리보기 다운로드";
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
  const tabs = root.querySelectorAll("[data-tab]");
  async function activate(key) {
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
  const initial = Array.from(tabs).find(tab => "#" + tab.dataset.tab === location.hash);
  if (initial) activate(initial.dataset.tab);
}

const taskStatus = byId("task-status");
if (taskStatus) {
  taskStatus.onchange = () => {
    const jobs = document.querySelectorAll(".job");
    for (const job of jobs) job.hidden = !!taskStatus.value && taskStatus.value !== job.dataset.status;
    document.querySelector(".task-list .empty").hidden = !!document.querySelector(".job:not([hidden])");
  };
}

const library = document.querySelector(".library");
if (library) {
  const list = byId("documents");
  const tbody = list.querySelector("tbody");
  const format = byId("format");
  const pane = byId("pane");
  const single = matchMedia("(max-width:1000px)");
  const density = byId("density");
  const state = history.state || {};
  let rows = [...tbody.rows];
  let visible = [];
  let request;
  let current;
  const compare = new Intl.Collator("ko",{numeric:true,sensitivity:"base"});
  function range() {
    const height = visible[0]?.offsetHeight || 1;
    const first = Math.ceil(list.scrollTop / height);
    const last = Math.min(visible.length, Math.floor((list.scrollTop+list.clientHeight-list.querySelector("thead").offsetHeight)/height));
    byId("range").textContent = (height && last>first ? (first+1)+"–"+last+" / " : "")+visible.length+"개";
  }
  function updateList() {
    visible = rows.filter(row => {
      row.hidden = !!format.value && row.dataset.type !== format.value;
      return !row.hidden;
    });
    byId("count").textContent = visible.length;
    list.querySelector(".empty").hidden = !!visible.length;
    if (current && !visible.includes(current)) showPane(visible[0]);
    range();
  }
  function sort(key,reverse) {
    const values = new Map(rows.map(row => {
      const cell = row.querySelector("."+key);
      return [row,key==="date" ? cell.querySelector("time").dateTime :
        (cell.querySelector("strong") || cell).textContent.trim()];
    }));
    rows.sort((a,b)=>(reverse ? -1 : 1)*compare.compare(values.get(a),values.get(b)));
    tbody.replaceChildren(...rows);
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
      const res = await fetch(link.pathname+"?pane=1",{signal,redirect:"error"});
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
    if (history.state?.mobilePane) history.back();
    else showPane(null);
  }
  byId("single-view").onclick = closePane;
  byId("split-view").onclick = () => { if (!single.matches && !current) showPane(visible[0]); };
  single.addEventListener("change",()=>{
    if (single.matches && current && !history.state?.mobilePane) {
      history.pushState({mobilePane:true},"");
    }
  });
  window.addEventListener("popstate",()=>showPane(null));
  list.addEventListener("click",e=>{
    const row = e.target.closest("tbody tr");
    if (!row || e.target.closest(".pin")) return;
    if (e.target.closest(".more")) {
      const menu = byId("row-actions");
      menu.querySelector("h2").textContent = row.querySelector("strong").textContent;
      menu.querySelector(".stack").replaceChildren(row.querySelector("template").content.cloneNode(true));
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
        button.closest("tr").remove();
        rows = [...tbody.rows];
        updateList();
      }
    } catch { alert("즐겨찾기를 저장하지 못했습니다. 다시 로그인하거나 권한을 확인하세요."); }
    finally { button.disabled = false; }
  });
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
  list.onscroll = range;
  new ResizeObserver(range).observe(list);
  window.addEventListener("pagehide",()=>{
    byId("row-actions").close();
    history.replaceState({...state,top:list.scrollTop,format:format.value},"");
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
