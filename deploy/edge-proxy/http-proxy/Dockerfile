FROM nginx@sha256:8eb04fe3b385090e9aa02961f77398ad09b6bf33ab07f6669a5bb7acce22c0d3 AS trust

FROM scratch
COPY --from=trust /etc/ssl/certs/ca-certificates.crt /etc/ssl/certs/ca-certificates.crt
COPY edge-proxy /edge-proxy
USER 65534:65534
ENTRYPOINT ["/edge-proxy"]
