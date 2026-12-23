"""Install the pinned OPUS-MT English to Korean model during image build."""
import hashlib
import os
from pathlib import Path
from urllib.request import urlopen

MODEL = Path(os.getenv("TREND_MODEL","dist/trend-model"))
BASE = "https://huggingface.co/eskara1398/opus-mt-tc-big-en-ko-ct2/resolve/c4722b722b477acb3635059af5e7aa0fc1769084/"
FILES = {
    "config.json":"72901fbd8abd89fb5cf4a388f26fc681f5c4c58a1e1a88b30b879f107270e7ee",
    "source.spm":"3d0591e65c49541d82f48df33d7b322c3d4ee7aa0ee8747f9a7f9355dbf22c95",
    "target.spm":"3d2aa641a0890d8966ab8703b109895a4e522713ce99b4a0192bfacb495bc97c",
    "source_vocabulary.json":"a87e56c72f921d1c1fffe747098228bdb7a5cb7b16b86372a34419b1bb275028",
    "target_vocabulary.json":"e9d0300fce8fa7a734a7cede1b0faf9dba3328432652e607d2c8eebdb026e8b1",
    "model.bin":"b18f51c71494a256a4862e2e1595f1b6dc93c6a00d47114d807b6ed4cb1c3600",
}


def install():
    MODEL.mkdir(parents=True, exist_ok=True)
    for name, digest in FILES.items():
        target = MODEL/name
        if target.exists():
            with target.open("rb") as f:
                if hashlib.file_digest(f,"sha256").hexdigest()==digest:
                    continue
        temp = MODEL/(name+".part")
        with urlopen(BASE+name,timeout=90) as response, temp.open("wb") as f:
            checksum = hashlib.sha256()
            while chunk := response.read(1024*1024):
                checksum.update(chunk)
                f.write(chunk)
        if checksum.hexdigest()!=digest:
            raise ValueError(f"모델 파일 검증 실패 {name}")
        temp.replace(target)


if __name__ == "__main__":
    install()
