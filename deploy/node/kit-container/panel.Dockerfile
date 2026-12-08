FROM nginx@sha256:8eb04fe3b385090e9aa02961f77398ad09b6bf33ab07f6669a5bb7acce22c0d3
WORKDIR /usr/local/x-ui
COPY --chmod=755 x-ui ./x-ui
COPY --chmod=755 bin/xray-linux-amd64 ./bin/xray-linux-amd64
COPY bin/geoip.dat bin/geosite.dat ./bin/
ENTRYPOINT ["/usr/local/x-ui/x-ui"]
CMD ["run"]
