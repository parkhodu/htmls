FROM node:22-alpine AS editor
WORKDIR /editor
RUN npm install --ignore-scripts --no-audit --no-fund monaco-editor@0.52.2
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-kor tesseract-ocr-eng libreoffice-writer libreoffice-calc fonts-noto-cjk && rm -rf /var/lib/apt/lists/*
ENV OMP_THREAD_LIMIT=1
WORKDIR /app
COPY --from=editor /editor/node_modules/monaco-editor/min/vs ./vs
COPY workbench.py archive.py archive.css editor.js ./
COPY app.py storage.py pages.py manage.py mcp_upload.py app.css app.js base.css tokens.css ./
COPY android/DevArchive.apk ./android/
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DOCS_BIND=0.0.0.0 DOCS_DATA=/data
RUN mkdir /data && chown 10001:10001 /data
USER 10001:10001
EXPOSE 8080 8081
CMD ["python", "manage.py", "serve"]
