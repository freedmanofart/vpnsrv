FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
RUN pip install --no-cache-dir 'PyYAML==6.0.3'
COPY kit-sub.py /opt/kit/kit-sub.py
USER 65534:65534
ENTRYPOINT ["python", "/opt/kit/kit-sub.py"]
