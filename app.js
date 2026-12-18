for (const time of document.querySelectorAll("time[data-utc]")) {
  const date = new Date(time.dateTime.replace(" ", "T"));
  if (!Number.isNaN(date.valueOf())) {
    time.textContent = new Intl.DateTimeFormat("ko-KR", {dateStyle: "medium", timeStyle: "short"}).format(date);
  }
}

const folderForm = document.querySelector("#folder-upload");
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
let selectedSources = [];
function selectSources(files) {
  selectedSources = files.filter(([path]) => allowedSource(path));
  const total = selectedSources.reduce((sum, [,file]) => sum + file.size, 0);
  const valid = selectedSources.length > 0 && selectedSources.length <= 500 && total <= 24 * 1024 * 1024;
  folderForm.querySelector("output").textContent = valid ?
    "소스 " + selectedSources.length + "개 선택. 같은 경로의 파일은 새 버전으로 등록합니다." :
    "지원하는 소스 파일 1~500개, 합계 24MB 이내로 선택하세요.";
  folderForm.querySelector("button").disabled = !valid;
}
if (folderForm) {
  const field = folderForm.querySelector("[name=sources]");
  field.addEventListener("change", () => selectSources(Array.from(field.files, f => [f.webkitRelativePath || f.name,f])));
  folderForm.addEventListener("formdata", event => {
    if (!selectedSources.length) return;
    event.formData.delete("sources");
    for (const [path,file] of selectedSources) event.formData.append("sources",file,path);
  });
}

const area = document.querySelector(".work");
const upload = document.querySelector(".work .upload");
if (area && upload) {
  area.addEventListener("dragover", (event) => {
    if (!event.dataTransfer.types.includes("Files")) return;
    event.preventDefault();
    area.classList.add("drop-active");
  });
  area.addEventListener("dragleave", (event) => {
    if (!area.contains(event.relatedTarget)) area.classList.remove("drop-active");
  });
  area.addEventListener("drop", (event) => {
    if (!event.dataTransfer.types.includes("Files")) return;
    event.preventDefault();
    area.classList.remove("drop-active");
    const entry = event.dataTransfer.items[0]?.webkitGetAsEntry?.();
    if (entry?.isDirectory && folderForm) {
      folderForm.closest("details").open = true;
      const field = folderForm.querySelector("[name=sources]");
      field.value = "";
      field.required = false;
      selectSources([]);
      folderForm.querySelector("output").textContent = "폴더 읽는 중";
      const files = [];
      collectDirectory(entry,"",files).then(() => selectSources(files)).catch(() => {
        folderForm.querySelector("output").textContent = "폴더를 읽을 수 없습니다. 폴더를 직접 선택하세요.";
      });
      return;
    }
    upload.open = true;
    const field = upload.querySelector('input[name="file"]');
    if (event.dataTransfer.files.length === 1) {
      field.files = event.dataTransfer.files;
      field.setCustomValidity("");
    } else {
      field.setCustomValidity("HTML, 소스 또는 ZIP 파일을 한 번에 하나씩 올려주세요.");
    }
    field.reportValidity();
    field.focus();
  });
  upload.querySelector('input[name="file"]').addEventListener("change", (event) => event.target.setCustomValidity(""));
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

const compact = matchMedia("(max-width: 64rem)");
for (const panel of document.querySelectorAll(".adaptive")) {
  const update = () => { panel.open = !compact.matches; };
  compact.addEventListener("change", update);
  update();
}

const reader = document.querySelector(".rendered:not([hidden])");
if (reader) {
  const expand = reader.querySelector("#expand");
  const fit = reader.querySelector("#fit");
  const viewport = reader.querySelector(".viewport");
  expand.hidden = fit.hidden = false;
  function toggleReader() {
    const full = reader.classList.toggle("expanded");
    document.documentElement.classList.toggle("reading", full);
    document.querySelector(".top").inert = full;
    for (const sibling of reader.parentElement.children) {
      if (sibling !== reader) sibling.inert = full;
    }
    expand.textContent = full ? "닫기" : "크게 보기";
    expand.focus({preventScroll:true});
  }
  expand.addEventListener("click", toggleReader);
  document.addEventListener("keydown", event => {
    if (event.key === "Escape" && reader.classList.contains("expanded")) toggleReader();
  });

  let fitting = false;
  let measured = 0;
  function scaleFrame() {
    const scale = fitting && measured ? Math.min(1, viewport.clientWidth / measured) : 1;
    preview.style.width = preview.style.height = (100 / scale) + "%";
    preview.style.transform = "scale(" + scale + ")";
  }
  let previousWidth = 0;
  new ResizeObserver(() => {
    if (viewport.clientWidth === previousWidth) return;
    previousWidth = viewport.clientWidth;
    measured = 0;
    scaleFrame();
    measure();
  }).observe(viewport);
  function measure() {
    if (fitting) preview.contentWindow.postMessage({command:"measure"}, "*");
  }
  preview.addEventListener("load", measure);
  fit.addEventListener("click", () => {
    fitting = !fitting;
    fit.textContent = fitting ? "원래 크기" : "너비 맞춤";
    measured = 0;
    scaleFrame();
    measure();
  });
  window.addEventListener("message", event => {
    if (!fitting || event.source !== preview.contentWindow || event.origin !== "null" ||
        event.data?.command !== "width" || !Number.isFinite(event.data.width)) return;
    measured = Math.min(4096, Math.max(1, event.data.width));
    scaleFrame();
  });
}

const picks = document.querySelector("#toggle-picks");
if (picks) {
  picks.hidden = false;
  picks.onclick = () => {
    const items = Array.from(picks.form.querySelectorAll("input[type=checkbox]"));
    const select = items.some(item => !item.checked);
    items.forEach(item => item.checked = select);
    picks.textContent = select ? "전체 해제" : "전체 선택";
  };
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
