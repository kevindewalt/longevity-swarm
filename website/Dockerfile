FROM rust:1.95.0-bookworm AS build
WORKDIR /code
COPY engine/ engine/
ENV CARGO_BUILD_JOBS=2
RUN cd engine/rust-api && cargo build --locked --release --bin shrincs-api

FROM python:3.12-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates openssl && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY --from=build /code/engine/rust-api/target/release/shrincs-api /app/shrincs-api
COPY engine/ /app/engine/
COPY engine/LICENSE /app/www/SHRINCS-LICENSE.txt
COPY Dockerfile source_release.py source-files.json /app/
COPY deployment*.json pilot-settings*.json /app/
COPY seed/ /app/seed/
COPY www/ /app/www/
COPY service.py publisher.py records.py landing.py notify.py watch.py /app/
RUN python -B source_release.py
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
CMD ["python", "service.py"]
