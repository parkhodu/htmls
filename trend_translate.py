"""Translate only the public GitHub excerpts, never the user's documents."""
import json
import logging
import re

from storage import database
from trend_model import MODEL

HEADINGS = {
    "usage":"사용법", "how to use":"사용 방법", "getting started":"시작하기",
    "quick start":"빠른 시작", "quickstart":"빠른 시작", "examples":"예제", "example":"예제",
    "use cases":"활용 사례", "features":"주요 기능", "overview":"개요", "installation":"설치",
    "install":"설치", "setup":"설정", "configuration":"환경 설정", "requirements":"요구 사항",
    "prerequisites":"사전 준비", "documentation":"문서", "docs":"문서", "demo":"데모",
    "used by":"사용처", "case studies":"도입 사례", "community":"커뮤니티",
    "take a screenshot:":"스크린샷 찍기", "run tests":"테스트 실행", "development":"개발",
    "news":"소식", "new":"신규", "experiments":"실험", "providers":"제공 업체", "repository":"저장소",
    "screenshots":"화면 예시", "packages":"패키지", "disclaimer":"유의 사항", "plugins":"플러그인",
    "commands":"명령어", "guide":"가이드", "concepts":"핵심 개념", "others":"기타", "about":"소개",
    "performance":"성능", "important":"중요", "uninstall":"제거 방법", "why":"사용 이유", "tools":"도구",
    "skills":"스킬", "catalog":"목록", "hot":"인기", "agents guide":"에이전트 가이드",
    "development workflows":"개발 절차", "cross-model workflows":"여러 모델을 함께 사용하는 방법",
    "multi-harness guide":"여러 실행 환경을 위한 가이드", "project webpage":"프로젝트 홈페이지",
    "available skills":"사용 가능한 스킬", "transitions":"전환 효과",
}
PROTECTED = re.compile(r"https?://[^\s<>]*[^\s<>.,;:!?)]|[\w.-]+/[\w./-]+|[\w.-]+\.(?:json|yaml|yml|py|js|ts|sh|md|txt)\b"
                       r"|--[\w-]+|[A-Z][A-Z0-9]+_[A-Z0-9_]+|<\d+>")
COMMAND = re.compile(r"^(?:[$%>]\s|(?:npm|npx|pip3?|brew|docker|git|curl|wget|yarn|pnpm|sudo|cargo|python3?)\s+[-\w])")


def sources(rows):
    strings = {}
    for row in rows:
        info = json.loads(row["info"]) if row["info"] else {}
        strings.setdefault(row["detail"],set())
        for _,label in info.get("links",[]):
            strings.setdefault(label,set())
        for blocks in info.get("sections",{}).values():
            for block in blocks:
                strings.setdefault(block["heading"],set())
                if not block["code"]:
                    strings.setdefault(block["text"],set()).update(block.get("inline",[]))
    return {s:protected for s,protected in strings.items() if s and re.search("[a-zA-Z]{2}",s)
            and not re.search("[가-힣ぁ-ヿ一-鿿]",s) and not COMMAND.match(s) and s not in protected}


def cached(con, strings):
    result = {}
    keys = list(strings)
    for offset in range(0,len(keys),400):
        batch = keys[offset:offset+400]
        marks = ",".join("?" for _ in batch)
        result.update(con.execute(f"SELECT original,korean FROM trend_ko WHERE original IN ({marks})",batch))
    return result


def protect(text, inline):
    tokens = []
    def replace(match):
        tokens.append(match[0])
        return f"<{len(tokens)}>"
    patterns = [re.escape(s) for s in sorted(inline,key=len,reverse=True) if s]
    masked = re.sub("|".join(patterns+[PROTECTED.pattern]),replace,text)
    return masked,tokens


def restore(output, tokens):
    output = re.sub(r"<\s*(\d+)\s*>",r"<\1>",output.strip())
    markers = re.findall(r"<(\d+)>",output)
    if (sorted(markers)!=sorted(str(i+1) for i in range(len(tokens)))
            or not re.search("[가-힣]",output) or "⁇" in output or "<unk>" in output):
        return ""
    return re.sub(r"<(\d+)>",lambda m:tokens[int(m[1])-1],output)


def batch_model():
    import ctranslate2
    import sentencepiece
    source = sentencepiece.SentencePieceProcessor(model_file=str(MODEL/"source.spm"))
    target = sentencepiece.SentencePieceProcessor(model_file=str(MODEL/"target.spm"))
    model = ctranslate2.Translator(str(MODEL),device="cpu",compute_type="int8",intra_threads=2)
    def translate(sentences):
        inputs = [source.encode(text,out_type=str)+["</s>"] for text in sentences]
        results = model.translate_batch(inputs,beam_size=1,max_batch_size=12,replace_unknowns=True,
                                        max_decoding_length=320,no_repeat_ngram_size=5)
        return [target.decode(r.hypotheses[0]) for r in results]
    return translate


def translate_day(day):
    try:
        _fill(day)
        return True
    except Exception as exc:
        logging.warning("Trending Korean translation unavailable (%s)",type(exc).__name__)
        return False


def _fill(day):
    with database() as con:
        rows = con.execute("""SELECT DISTINCT r.detail,g.info FROM trend_rows r
            LEFT JOIN trend_guides g ON g.repo=r.repo AND g.day=r.day WHERE r.day=?""",(day,))
        texts = sources(rows)
        already = cached(con,texts)
    pending, save = [], []
    for text in texts:
        if text in already:
            continue
        masked,tokens = protect(text,texts[text])
        masked = re.sub(r"[\U0001f000-\U0001faff\u2600-\u27bf\ufe0f\u200d]+"," ",masked).strip()
        label = masked.lower().strip(" []:")
        if label in HEADINGS:
            save.append((text, HEADINGS[label]))
        elif re.search("[a-zA-Z]{2}",masked) and not re.fullmatch(r"[\w.-]+",masked):
            parts = re.split(r"(?<=[.!?])\s+(?=[A-Z])",masked)
            pending.append((text,parts,tokens))
    if save:
        with database() as con:
            con.executemany("INSERT OR IGNORE INTO trend_ko VALUES(?,?)",save)
    if not pending:
        return
    translate = batch_model()
    for offset in range(0,len(pending),36):
        group = pending[offset:offset+36]
        results = iter(translate([part for _,parts,_ in group for part in parts]))
        save = []
        for original,parts,tokens in group:
            output = " ".join(next(results) for _ in parts)
            korean = restore(output,tokens)
            if not korean and tokens and not re.search(r"REF\d+",original):
                # Some translations omit consecutive numbered placeholders.
                retry = re.sub(r"<(\d+)>",r"REF\1"," ".join(parts))
                output = translate([retry])[0]
                korean = restore(re.sub(r"REF\s*(\d+)",r"<\1>",output),tokens)
            if korean:
                save.append((original,korean))
        with database() as con:
            con.executemany("INSERT OR IGNORE INTO trend_ko VALUES(?,?)",save)
