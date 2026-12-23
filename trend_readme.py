"""Extract plain, attributed excerpts from GitHub's rendered README."""
from html.parser import HTMLParser
from io import BytesIO
import re
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

import mistune
from PIL import Image

# A use case or demo is not evidence of an actual deployment.
SECTIONS = (
    ("cases", r"case stud|who (?:is using|uses)|used (?:in production|by)|our customers|success stor|adopters|도입 사례|사용 기업|적용 사례|客户案例"),
    ("examples", r"example|use.?case|showcase|demo|sample|recipe|tutorial|walkthrough|workflows?|experiments?|real.world|scenarios?|try (?:it|a )|screenshots?|예시|예제|활용|데모|示例|场景|案例"),
    ("install", r"install|prerequisit|requirement|set.?up|dependencies|build environment|설치|준비 사항|요구 사항|사전 조건|安装|依赖"),
    ("usage", r"usage|quick.?start|get(?:ting)? started|how to|first steps|^run\b|running|deploy|configuration|commands|start (?:here|your)|^using |^use (?:it |as )|^rendering |^build |^available skills|\bcli\b|사용법|사용 방법|시작|실행|배포|使用|入门|启动"),
    ("features", r"feature|capabilit|what (?:is|can)|how it works|highlight|overview|why |주요 기능|개요|특징|특성|기능|介绍|特性|功能"),
    ("skip", r"repository structure|directory structure|project layout|file tree|contents|contributors?|contributi|sponsor|citation|credits|license|acknowledg|changelog|roadmap|badge|목차|라이선스|기여|후원|目录|贡献"),
)
LIMITS = {"intro":2, "features":5, "install":5, "usage":6, "examples":6, "cases":5}
DOCS = re.compile(r"\bdocs?\b|documentation|example|tutorial|demo|quick.?start|guide|playground|manual|case stud|cookbook|문서|예제|가이드|시작|示例|文档", re.I)


def section(title):
    return next((key for key, pattern in SECTIONS if re.search(pattern, title, re.I)), "")


def link(base, href):
    if not href or href.startswith("#") or len(href) > 600 or re.search(r"[\s\\\x00-\x1f]", href):
        return ""
    try:
        url = urljoin(base, href)
        parts = urlsplit(url)
        if parts.scheme == "https" and parts.hostname and not parts.username and parts.port in (None,443):
            return url
    except ValueError:
        pass
    return ""


def raw_url(repo, url):
    # Only fetch files from the repository currently being collected.
    for prefix in (f"https://github.com/{repo}/raw/", f"https://github.com/{repo}/blob/",
                   f"https://raw.githubusercontent.com/{repo}/"):
        if url.startswith(prefix):
            path = url[len(prefix):].split("#")[0].split("?")[0]
            if path and ".." not in path.split("/"):
                return f"https://raw.githubusercontent.com/{repo}/{path}"
    return ""


class Readme(HTMLParser):
    def __init__(self, repo, source):
        super().__init__()
        self.repo, self.source = repo, source
        self.sections = {}
        self.links = {}
        self.images = []
        self.korean = ""
        self.headings = {}
        self.tag = self.href = ""
        self.parts = []
        self.anchor = []
        self.block_link = ""
        self.link_text = []
        self.inline = []
        self.code_start = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ("h1","h2","h3","h4","h5","h6","p","li","tr","pre"):
            self.flush()
            self.tag = tag
            self.block_link = ""
            self.link_text = []
            self.inline = []
            self.code_start = None
        if tag=="code" and self.tag and self.tag!="pre":
            self.code_start = len(self.parts)
        if tag in ("br","td","th"):
            self.parts.append(" ")
        if tag == "a":
            self.href = link(self.source, attrs.get("href"))
            self.anchor = []
        if tag == "img":
            src = link(self.source, attrs.get("src"))
            raw = raw_url(self.repo, src)
            if re.fullmatch(r"https://github.com/(?:user-attachments/assets|"+re.escape(self.repo)+r"/assets/\d+)/[\da-fA-F-]{36}",src):
                raw = src
            alt = (attrs.get("alt") or "").strip()[:120]
            if raw and not re.search(r"logo|badge|shield|avatar|icon|sponsor|\.svg\b",raw+" "+alt,re.I):
                score = bool(re.search(r"screen|demo|example|preview|teaser|showcase|화면|예시",raw+" "+alt,re.I))
                self.images.append((score, raw, alt))

    def handle_data(self, text):
        if self.tag:
            self.parts.append(text)
        if self.href:
            self.anchor.append(text)

    def handle_endtag(self, tag):
        if tag=="code" and self.code_start is not None:
            snippet = " ".join("".join(self.parts[self.code_start:]).split())
            if snippet:
                self.inline.append(snippet)
            self.code_start = None
        if tag == "a" and self.href:
            label = " ".join("".join(self.anchor).split())[:90]
            if re.search(r"한국어|\bkorean\b|readme[._-]ko\b",label+" "+self.href,re.I):
                if raw_url(self.repo,self.href) and self.href.lower().endswith(".md"):
                    self.korean = self.href
            if label:
                self.link_text.append(label)
                if not self.block_link:
                    self.block_link = self.href
            if label and not re.search(r"contribut|issue|changelog",label,re.I) and (
                    DOCS.search(label) or section(label) in ("install","usage","cases")):
                self.links.setdefault(self.href,label)
            self.href = ""
        if tag == self.tag:
            self.flush()

    def flush(self):
        tag, text = self.tag, "".join(self.parts).strip()
        self.tag, self.parts = "", []
        if not tag or not text:
            return
        if tag != "pre":
            text = " ".join(text.split())
        if tag.startswith("h"):
            level = int(tag[1])
            self.headings = {n:v for n,v in self.headings.items() if n < level}
            self.headings[level] = ("" if level==1 and len(text)>24 else section(text),text[:100])
            return
        if len(self.link_text) >= 3 and sum(map(len,self.link_text)) >= len(text)*0.7:
            return
        key = next((k for k,_ in reversed(self.headings.values()) if k), "")
        heading = next(reversed(self.headings.values()), ("",""))[1]
        if tag=="pre" and key not in ("cases","examples","skip"):
            if re.search(r"^(?:[$>]\s*)?(?:[\w.-]+ ){1,2}(?:install|add|i)\s",text,re.M):
                key = "install"
            elif key in ("","features"):
                key = "usage"
        if not key:
            key = "intro" if not self.headings or max(self.headings) == 1 else "features"
        if key in ("features","intro") and tag!="pre" and re.search(
                r"\b(?:used in production by|deployed at|adopted by|in production at)\b|실제 도입 사례",text,re.I):
            key = "cases"
        if key == "skip" or (tag != "pre" and (len(text)<(2 if key=="cases" else 5) or text.count("|")>=3)):
            return
        items = self.sections.setdefault(key,[])
        code = tag == "pre"
        if any(item["text"] == text for item in items):
            return
        if len(items) >= LIMITS[key]:
            # Keep different scenarios visible instead of filling the preview with one walkthrough.
            if key in ("examples","cases") and all(i["heading"] != heading for i in items):
                duplicate = next((i for i in reversed(items) if sum(j["heading"]==i["heading"] for j in items)>1),None)
                if not duplicate:
                    return
                items.remove(duplicate)
            elif code and not any(i["code"] for i in items):
                items.pop()
            else:
                return
        size = 1400 if code else 420
        if len(text) > size:
            text = text[:size].rstrip() + ("\n…" if code else "…")
        items.append(dict(text=text,code=code,heading=heading,link=self.block_link))
        if self.inline:
            items[-1]["inline"] = [s for s in self.inline if s in text]


class ImageRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # GitHub redirects uploaded screenshots to its public object store.
        if (urlsplit(req.full_url).hostname == "github.com" and
                newurl.startswith(("https://github-production-user-asset-6210df.s3.amazonaws.com/",
                                   "https://user-images.githubusercontent.com/"))):
            return super().redirect_request(req, fp, code, msg, headers, newurl)
        return None


def download(url, limit):
    with build_opener(ImageRedirect).open(Request(url,headers={"User-Agent":"DevArchive-Trending"}),timeout=7) as response:
        data = response.read(limit+1)
        if len(data) > limit:
            raise ValueError("README 자료 용량 초과")
        return data


def thumbnail(src):
    data = download(src, 4_000_000)
    with Image.open(BytesIO(data), formats=("PNG","JPEG","WEBP","GIF")) as image:
        w,h = image.size
        if min(w,h)<110 or w*h > 12_000_000 or max(w,h)>6*min(w,h):
            raise ValueError("미리보기 크기 제한")
        image.thumbnail((960,600))
        pixels = image.convert("RGBA")
        preview = Image.new("RGB",image.size,"white")
        preview.paste(pixels,mask=pixels.getchannel("A"))
        out = BytesIO()
        preview.save(out,format="JPEG",quality=82)
        return out.getvalue()


def markdown(repo, href):
    try:
        text = download(raw_url(repo,href),300_000).decode("utf-8-sig")
        doc = Readme(repo,href)
        doc.feed(mistune.html(text))
        doc.flush()
        return doc
    except (OSError,ValueError,RecursionError):
        return None


def extract(repo, page):
    match = re.search(r'<article\b[^>]*\bmarkdown-body\b[^>]*>(.*?)</article>',page,re.S)
    if not match:
        raise ValueError("README 없음")
    source = f"https://github.com/{repo}#readme"
    readme = Readme(repo,source)
    readme.feed(match[1])
    readme.flush()
    links = readme.links
    if readme.korean:
        local = markdown(repo,readme.korean)
        if local and local.sections:
            readme.sections.update(local.sections)
            links = local.links | links
            source = readme.korean
    # Follow at most one explicitly linked example or quick-start inside this repository.
    for key in ("examples","usage"):
        if key in readme.sections:
            continue
        href = next((url for url,label in links.items() if section(label)==key
                     and url.lower().endswith(".md") and raw_url(repo,url) and url!=source),None)
        if href:
            doc = markdown(repo,href)
            if doc and doc.sections:
                blocks = [item for kind in dict.fromkeys((key,"intro","usage","features")) for item in doc.sections.get(kind,[])]
                if blocks:
                    readme.sections[key] = blocks[:LIMITS[key]]
                    links = {href:links[href]} | links
            break
    for match in re.finditer(r'href="(/'+re.escape(repo)+r'/tree/[^"]+/(examples?|demos?|samples?|tutorials?))"',page,re.I):
        links.setdefault("https://github.com"+match[1],"저장소 예제 · "+match[2])
    if not readme.sections and not links:
        raise ValueError("README 내용 없음")
    info = dict(sections=readme.sections,source=source,links=list(links.items())[:6])
    candidates = sorted(readme.images,key=lambda x:not x[0])
    for _,src,alt in candidates[:2]:
        try:
            image = thumbnail(src)
            info.update(image=src,alt=alt)
            return info,image
        except (OSError,ValueError,Image.DecompressionBombError,SyntaxError,OverflowError):
            continue
    return info,None
