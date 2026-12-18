FROM python:3.12-slim
WORKDIR /app
COPY app.py storage.py pages.py manage.py app.css app.js base.css tokens.css ./
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DOCS_BIND=0.0.0.0 DOCS_DATA=/data
RUN mkdir /data && chown 10001:10001 /data
USER 10001:10001
EXPOSE 8080 8081
CMD ["python", "manage.py", "serve"]
