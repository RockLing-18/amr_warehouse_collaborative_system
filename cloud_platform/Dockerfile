FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY server/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt
COPY server/amr_cloud ./amr_cloud
COPY web/dist ./web/dist
RUN useradd -r -u 10001 cloud && mkdir -p /data && chown cloud:cloud /data
USER cloud
EXPOSE 9000
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:9000/ready')" || exit 1
CMD ["python", "-m", "amr_cloud"]
