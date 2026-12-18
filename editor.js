let modifiedEditor;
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
if (window.matchMedia("(min-width: 64rem) and (pointer: fine)").matches) {
  const loader = document.createElement("script");
  loader.src = "/static/vs/loader.js";
  loader.onload = () => {
    window.require.config({paths:{vs:"/static/vs"}});
    window.require(["vs/editor/editor.main"], () => {
      const host = document.querySelector("#monaco");
      host.hidden = false;
      const editor = monaco.editor.createDiffEditor(host, {
        automaticLayout:true, readOnly:source.readOnly, originalEditable:false,
        renderSideBySide:true, minimap:{enabled:false}, theme:"vs"
      });
      const model = monaco.editor.createModel(source.value, language);
      modifiedEditor = editor.getModifiedEditor();
      editor.setModel({original:monaco.editor.createModel(baseline.value,language), modified:model});
      model.onDidChangeContent(() => {
        source.value = model.getValue();
        source.dispatchEvent(new Event("input"));
      });
      document.querySelector("#fallback").hidden = true;
    });
  };
  document.head.appendChild(loader);
}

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
    if (modifiedEditor) {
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
