package main

import (
	"context"
	"crypto/tls"
	"errors"
	"io"
	"log"
	"log/slog"
	"net"
	"net/http"
	"net/http/httputil"
	"net/url"
	"os"
	"os/signal"
	"strings"
	"syscall"
	"time"

	"golang.org/x/net/http2"
	"golang.org/x/net/http2/h2c"
)

const (
	defaultAddress  = "127.0.0.1:18080"
	upstreamHost    = "freedomvpn.taile485ac.ts.net"
	upstreamURL     = "https://" + upstreamHost
	grpcContentType = "application/grpc"
	funnelHost      = "regru-relay-ru.taile485ac.ts.net"
)

var listenAddress = addressFromEnv()

func main() {
	if len(os.Args) > 1 && os.Args[1] == "healthcheck" {
		healthcheck()
		return
	}

	upstream, err := url.Parse(upstreamURL)
	if err != nil {
		log.Fatal("invalid upstream URL")
	}

	proxyHTTP := newReverseProxy(upstream, false)
	proxyGRPC := newReverseProxy(upstream, true)
	handler := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/_edge_health" {
			w.Header().Set("Content-Type", "text/plain; charset=utf-8")
			w.WriteHeader(http.StatusOK)
			_, _ = io.WriteString(w, "ok\n")
			return
		}

		if strings.HasPrefix(strings.ToLower(r.Header.Get("Content-Type")), grpcContentType) {
			proxyGRPC.ServeHTTP(w, r)
			return
		}
		proxyHTTP.ServeHTTP(w, r)
	})

	listener, err := net.Listen("tcp", listenAddress)
	if err != nil {
		log.Fatal("cannot listen on proxy address")
	}

	server := &http.Server{
		Handler:           h2c.NewHandler(handler, &http2.Server{}),
		ReadHeaderTimeout: 10 * time.Second,
		IdleTimeout:       120 * time.Second,
		MaxHeaderBytes:    1 << 20,
	}

	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer stop()
	go func() {
		if err := server.Serve(listener); err != nil && !errors.Is(err, http.ErrServerClosed) {
			slog.Error("proxy listener stopped")
			stop()
		}
	}()

	<-ctx.Done()
	shutdownCtx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	if err := server.Shutdown(shutdownCtx); err != nil {
		slog.Error("proxy shutdown timed out")
		_ = server.Close()
	}
}

func newReverseProxy(upstream *url.URL, forceHTTP2 bool) *httputil.ReverseProxy {
	transport := &http.Transport{
		Proxy:                 nil,
		DialContext:           (&net.Dialer{Timeout: 10 * time.Second, KeepAlive: 30 * time.Second}).DialContext,
		ForceAttemptHTTP2:     forceHTTP2,
		MaxIdleConns:          100,
		MaxIdleConnsPerHost:   16,
		IdleConnTimeout:       90 * time.Second,
		TLSHandshakeTimeout:   10 * time.Second,
		ExpectContinueTimeout: time.Second,
		TLSClientConfig: &tls.Config{
			MinVersion: tls.VersionTLS12,
			ServerName: upstream.Hostname(),
		},
	}

	return &httputil.ReverseProxy{
		Rewrite: func(pr *httputil.ProxyRequest) {
			originalHost := pr.In.Host
			pr.SetURL(upstream)
			pr.Out.Host = upstream.Host
			pr.SetXForwarded()
			pr.Out.Header.Set("X-Forwarded-Host", originalHost)
			pr.Out.Header.Set("X-Forwarded-Proto", "https")
		},
		Transport:     transport,
		FlushInterval: -1,
		ModifyResponse: func(resp *http.Response) error {
			location := resp.Header.Get("Location")
			if location == "" {
				return nil
			}
			redirect, err := url.Parse(location)
			if err == nil && redirect.Scheme == "https" && redirect.Hostname() == upstream.Hostname() {
				redirect.Host = funnelHost
				resp.Header.Set("Location", redirect.String())
			}
			return nil
		},
		ErrorLog: log.New(io.Discard, "", 0),
		ErrorHandler: func(w http.ResponseWriter, _ *http.Request, _ error) {
			http.Error(w, "Bad Gateway", http.StatusBadGateway)
		},
	}
}

func healthcheck() {
	client := &http.Client{Timeout: 3 * time.Second}
	resp, err := client.Get("http://" + listenAddress + "/_edge_health")
	if err != nil {
		os.Exit(1)
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		os.Exit(1)
	}
}

func addressFromEnv() string {
	if address := os.Getenv("EDGE_LISTEN_ADDRESS"); address != "" {
		return address
	}
	return defaultAddress
}
