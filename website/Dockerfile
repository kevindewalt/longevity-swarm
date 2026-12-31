FROM python:3.12-slim-bookworm
WORKDIR /app
COPY Dockerfile source_release.py source-files.json /app/
COPY deployment*.json /app/
COPY www/ /app/www/
COPY service.py landing.py notify.py watch.py /app/
RUN python -B source_release.py
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
CMD ["python", "service.py"]
