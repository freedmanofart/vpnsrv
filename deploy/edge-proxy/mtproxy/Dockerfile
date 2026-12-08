FROM alpine:3.22 AS build
RUN apk add --no-cache ca-certificates
COPY mtg-linux-amd64 /usr/local/bin/mtg
RUN chmod 0555 /usr/local/bin/mtg

FROM scratch
COPY --from=build /etc/ssl/certs/ca-certificates.crt /etc/ssl/certs/ca-certificates.crt
COPY --from=build /usr/local/bin/mtg /usr/local/bin/mtg
ENTRYPOINT ["/usr/local/bin/mtg"]
