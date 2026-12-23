FROM docker.io/library/python:3.13-slim-trixie@sha256:608ead88b4be5e5f73e861b3fc7cc07076c9565a907051140a252e4d7be36534
# The service is stdlib-only. Remove unnecessary package-install tooling,
# including ensurepip's bundled pip wheel, from the runtime image.
RUN python -m pip uninstall -y pip \
    && rm -rf /usr/local/lib/python3.13/ensurepip \
    && python -c "import importlib.util as i; assert i.find_spec('pip') is None and i.find_spec('ensurepip') is None"
WORKDIR /app
COPY --chmod=0444 bounded_http.py app.py n8n_digest.py .
USER 65532:65532
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
EXPOSE 8307
CMD ["python", "app.py"]
