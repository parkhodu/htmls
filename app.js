for (const time of document.querySelectorAll("time[data-utc]")) {
  const date = new Date(time.dateTime.replace(" ", "T"));
  if (!Number.isNaN(date.valueOf())) {
    time.textContent = new Intl.DateTimeFormat("ko-KR", {dateStyle: "medium", timeStyle: "short"}).format(date);
  }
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
    upload.open = true;
    const field = upload.querySelector('input[name="file"]');
    if (event.dataTransfer.files.length === 1) {
      field.files = event.dataTransfer.files;
      field.setCustomValidity("");
    } else {
      field.setCustomValidity("HTML 또는 ZIP 파일을 한 번에 하나씩 올려주세요.");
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
