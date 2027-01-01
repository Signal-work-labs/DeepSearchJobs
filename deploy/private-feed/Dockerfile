FROM docker.io/library/python:3.13-alpine3.24@sha256:9ef1a599f863231c3d91e941389bfdc4a2d6070557243d54df1a4e57015b960e
# Upgrade from Alpine's signed package repositories; the image scan remains strict.
RUN apk upgrade --no-cache
# The service is stdlib-only. Remove unnecessary package-install tooling,
# including ensurepip's bundled pip wheel, from the runtime image.
RUN python -m pip uninstall -y pip \
    && rm -rf /usr/local/lib/python3.13/ensurepip \
    && python -c "import importlib.util as i; assert i.find_spec('pip') is None and i.find_spec('ensurepip') is None"
WORKDIR /app
COPY --chmod=0444 bounded_http.py app.py n8n_digest.py employer_verify.py .
USER 65532:65532
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
EXPOSE 8307
CMD ["python", "app.py"]
