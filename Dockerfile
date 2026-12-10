FROM python:3.13-alpine

RUN adduser -D -u 10001 usntracker && mkdir /data && chown usntracker:usntracker /data
WORKDIR /app
COPY usntracker ./usntracker

USER usntracker
ENV PYTHONUNBUFFERED=1 \
    USN_DB=/data/usntracker.db \
    USN_LISTEN=0.0.0.0:8000
VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3)"
CMD ["python", "-m", "usntracker"]
