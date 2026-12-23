let modifiedEditor, originalModel, diffEditor;
let loadingEditor = false;
const source = document.querySelector("#source");
const live = document.querySelector("#live");
if (live) {
  const frame = live.querySelector("iframe");
  let timer;
  const refresh = () => {
    clearTimeout(timer);
    if (live.open) timer = setTimeout(() => frame.contentWindow.postMessage(source.value, "*"), 300);
  };
  source.addEventListener("input", refresh);
  live.addEventListener("toggle", refresh);
  frame.addEventListener("load", refresh);
}
const baseline = document.querySelector("#base");
const languages = {js:"javascript",jsx:"javascript",ts:"typescript",tsx:"typescript",htm:"html",py:"python",md:"markdown",yml:"yaml"};
const suffix = source.dataset.name.split(".").pop().toLowerCase();
const language = languages[suffix] || suffix;
const editorForm = byId("edit-source");
const tabs = byId("edit-tabs");
const compareForm = byId("compare-version");
const comparison = byId("comparison");
const photoPanel = byId("photo-form")?.closest("details");
const narrow = matchMedia("(max-width: 64rem), (pointer: coarse)");
const panes = {편집:editorForm, 비교:comparison, 미리보기:live, OCR:photoPanel};
let tab = "편집";
function selectPane(name) {
  tab = name;
  history.replaceState({...history.state,editTab:name},"");
  tabs.hidden = !narrow.matches;
  editorForm.closest("article").classList.toggle("compact",narrow.matches);
  for (const [label,pane] of Object.entries(panes)) {
    if (!pane) continue;
    pane.hidden = narrow.matches && label !== name;
    if (narrow.matches && !pane.hidden && pane.matches("details")) pane.open = true;
  }
  for (const button of tabs.children) button.setAttribute("aria-pressed",button.textContent === name);
  compareForm.hidden = narrow.matches && name !== "비교";
  const container = narrow.matches ? comparison : byId("fallback");
  if (baseline.parentElement.parentElement !== container) container.prepend(baseline.parentElement);
  layoutEditor();
}
for (const [name,pane] of Object.entries(panes)) {
  if (!pane) continue;
  const button = document.createElement("button");
  button.textContent = name;
  button.onclick = () => selectPane(name);
  tabs.append(button);
}
const originalSource = source.value;
let saving = false;
let leaving = false;
const dirty = () => !source.readOnly && source.value !== originalSource;
window.editorBack = discard => {
  if (saving) return "handled";
  if (dirty() && !discard) return "dirty";
  leaving = true;
  return "leave";
};
window.addEventListener("pageshow", () => { leaving = false; });
window.addEventListener("popstate", () => { leaving = false; });
window.addEventListener("beforeunload",event => {
  if (!leaving && (saving || dirty())) {
    event.preventDefault();
    event.returnValue = true;
  }
});
const statusLine = byId("edit-status");
compareForm.onsubmit = async event => {
  event.preventDefault();
  const params = new URLSearchParams(new FormData(compareForm));
  try {
    const res = await fetch("/archive/editor?" + params);
    if (!res.ok || res.redirected) throw Error(await errorText(res));
    const page = new DOMParser().parseFromString(await res.text(),"text/html");
    baseline.value = page.querySelector("#base").value;
    comparison.replaceChildren(...page.querySelector("#comparison").childNodes);
    selectPane("비교");
    originalModel?.setValue(baseline.value);
    history.replaceState(history.state,"","?" + params);
  } catch { statusLine.value = "기준 버전을 불러올 수 없습니다."; }
};
editorForm.onsubmit = async event => {
  event.preventDefault();
  if (saving) return;
  if (event.submitter?.name === "restore" && dirty() && !confirm("편집 내용을 버리고 이 버전으로 복원할까요?")) return;
  const data = new FormData(editorForm);
  if (event.submitter?.name === "restore") data.set("restore","1");
  saving = true;
  byId("save-options")?.close();
  const article = editorForm.closest("article");
  const saveButton = document.querySelector('[data-dialog="save-options"]');
  saveButton.disabled = true;
  article.inert = true;
  try {
    const res = await fetch(editorForm.action,{method:"POST",body:data,headers:{Accept:"application/json"}});
    if (!res.ok || res.redirected) throw Error(await errorText(res));
    const {saved} = await res.json();
    if (!/^\/documents\/\d+$/.test(saved)) throw Error("저장 결과를 확인하세요.");
    leaving = true;
    location.replace(saved);
  } catch (error) {
    leaving = saving = false;
    statusLine.value = error.message + " 편집 내용은 이 화면에 유지됩니다.";
    statusLine.scrollIntoView({block:"center"});
    article.inert = false;
    saveButton.disabled = false;
  }
};
function layoutEditor() {
  const compact = narrow.matches;
  const useMonaco = !!modifiedEditor && !compact;
  const host = byId("monaco");
  if (modifiedEditor && useMonaco === host.hidden) {
    if (compact) {
      const position = modifiedEditor.getPosition();
      const offset = modifiedEditor.getModel().getOffsetAt(position);
      const scroll = modifiedEditor.getScrollTop();
      byId("fallback").hidden = false;
      source.setSelectionRange(offset,offset);
      source.scrollTop = scroll;
    } else {
      host.hidden = false;
      diffEditor.layout();
      modifiedEditor.setPosition(modifiedEditor.getModel().getPositionAt(source.selectionStart));
      modifiedEditor.setScrollTop(source.scrollTop);
    }
  }
  host.hidden = !useMonaco;
  byId("fallback").hidden = useMonaco;
  if (useMonaco) requestAnimationFrame(()=>diffEditor.layout());
  if (compact || loadingEditor || diffEditor) return;
  loadingEditor = true;
  const loader = document.createElement("script");
  loader.src = "/static/vs/loader.js";
  loader.onload = () => {
    window.require.config({paths:{vs:location.origin+"/static/vs"}});
    window.require(["vs/editor/editor.main"], () => {
      diffEditor = monaco.editor.createDiffEditor(host, {
        automaticLayout:true, readOnly:source.readOnly, originalEditable:false,
        renderSideBySide:true, minimap:{enabled:false}, theme:"vs"
      });
      const model = monaco.editor.createModel(source.value, language);
      modifiedEditor = diffEditor.getModifiedEditor();
      originalModel = monaco.editor.createModel(baseline.value,language);
      diffEditor.setModel({original:originalModel, modified:model});
      source.addEventListener("input", () => {
        if (narrow.matches && model.getValue() !== source.value) model.setValue(source.value);
      });
      model.onDidChangeContent(() => {
        if (source.value === model.getValue()) return;
        source.value = model.getValue();
        source.dispatchEvent(new Event("input"));
      });
      layoutEditor();
    });
  };
  document.head.appendChild(loader);
}

const restoredTab = history.state?.editTab;
selectPane(Object.keys(panes).includes(restoredTab) && panes[restoredTab] ? restoredTab :
  new URLSearchParams(location.search).has("base") ? "비교" : tab);
narrow.addEventListener("change",()=>selectPane(tab));

const photo = document.querySelector("#photo-form");
if (photo) {
  const canvas = photo.querySelector("canvas");
  const transcript = photo.querySelector("#transcript");
  const status = photo.querySelector("output");
  let selected = false;
  for (const input of photo.querySelectorAll("input[type=file]")) {
    input.onchange = async () => {
      selected = false;
      canvas.hidden = true;
      const file = input.files[0];
      if (!file) return;
      try {
        const bitmap = await createImageBitmap(file);
        const scale = Math.min(1,2400 / Math.max(bitmap.width,bitmap.height));
        canvas.width = Math.round(bitmap.width * scale);
        canvas.height = Math.round(bitmap.height * scale);
        const context = canvas.getContext("2d");
        context.fillStyle = "#fff";
        context.fillRect(0,0,canvas.width,canvas.height);
        context.drawImage(bitmap,0,0,canvas.width,canvas.height);
        bitmap.close();
        canvas.hidden = false;
        selected = true;
        status.value = "사진을 확인한 후 인식 또는 저장을 선택하세요.";
      } catch { status.value = "사진을 열 수 없습니다."; }
    };
  }
  photo.addEventListener("click", async event => {
    const button = event.target.closest("button");
    if (!button || button.id === "insert-text") return;
    const id = button.dataset.read || button.dataset.remove;
    if (!id && !selected) { status.value = "사진을 먼저 선택하세요."; return; }
    if (button.dataset.remove && !confirm("저장한 사진을 삭제할까요?")) return;
    const data = new FormData(photo);
    data.set("op",button.dataset.op || (button.dataset.remove ? "remove" : "recognize"));
    status.value = "처리 중입니다.";
    button.disabled = true;
    try {
      if (id) data.set("photo",id);
      else data.set("image",await new Promise(resolve=>canvas.toBlob(resolve,"image/png")),"photo.png");
      const res = await fetch(photo.action,{method:"POST",body:data});
      const result = await res.json();
      status.value = result.message;
      if (result.text) transcript.value = result.text;
      if (res.ok && button.dataset.remove) button.closest("details").remove();
    } catch { status.value = "사진 처리에 실패했습니다. 로그인과 연결을 확인하세요."; }
    finally { button.disabled = false; }
  });
  document.querySelector("#insert-text").onclick = () => {
    if (!transcript.value) return;
    selectPane("편집");
    if (modifiedEditor && !narrow.matches) {
      modifiedEditor.executeEdits("ocr", [{range:modifiedEditor.getSelection(),text:transcript.value}]);
      modifiedEditor.focus();
    } else {
      source.setRangeText(transcript.value,source.selectionStart,source.selectionEnd,"end");
      source.dispatchEvent(new Event("input"));
      source.focus();
    }
    status.value = "편집기에 삽입했습니다. 검토 후 새 버전으로 저장하세요.";
  };
}
