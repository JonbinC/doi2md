package fetch

import (
	"encoding/base64"
	"errors"
	"io"
	"net/http"
	"net/url"
	"strings"
	"time"

	"github.com/mdtero/mdtero-relay/internal/domains"
)

const MaxBodyBytes = 32 * 1024 * 1024
const MaxRedirects = 10

const elsevierAPIHost = "api.elsevier.com"
const wileyAPIHost = "api.wiley.com"

// elsevierCredentialHeaders are only ever sent to https://api.elsevier.com.
var elsevierCredentialHeaders = []string{"X-ELS-APIKey", "X-ELS-Insttoken"}

// wileyCredentialHeaders are only ever sent to https://api.wiley.com.
var wileyCredentialHeaders = []string{"Wiley-TDM-Client-Token"}

func isExactHTTPSHostURL(u *url.URL, host string) bool {
	if u == nil || u.Scheme != "https" || u.User != nil {
		return false
	}
	port := u.Port()
	return strings.EqualFold(u.Hostname(), host) && (port == "" || port == "443")
}

func isElsevierAPIURL(u *url.URL) bool {
	return isExactHTTPSHostURL(u, elsevierAPIHost)
}

func isWileyAPIURL(u *url.URL) bool {
	return isExactHTTPSHostURL(u, wileyAPIHost)
}

// stripElsevierCredentials removes Elsevier credential headers unless the
// request targets https://api.elsevier.com. Never log these header values.
func stripElsevierCredentials(req *http.Request) {
	if isElsevierAPIURL(req.URL) {
		return
	}
	for _, name := range elsevierCredentialHeaders {
		req.Header.Del(name)
	}
}

// stripWileyCredentials removes Wiley TDM credentials unless the request
// targets https://api.wiley.com. Never log these header values.
func stripWileyCredentials(req *http.Request) {
	if isWileyAPIURL(req.URL) {
		return
	}
	for _, name := range wileyCredentialHeaders {
		req.Header.Del(name)
	}
}

func sameHostAndSecureScheme(prev, next *url.URL) bool {
	if prev == nil || next == nil {
		return false
	}
	if !strings.EqualFold(prev.Hostname(), next.Hostname()) {
		return false
	}
	if strings.EqualFold(prev.Scheme, "https") && !strings.EqualFold(next.Scheme, "https") {
		return false
	}
	return true
}

func stripSensitiveRedirectHeaders(req *http.Request, via []*http.Request) {
	stripElsevierCredentials(req)
	stripWileyCredentials(req)
	for _, prev := range via {
		if prev == nil || !sameHostAndSecureScheme(prev.URL, req.URL) {
			for _, name := range elsevierCredentialHeaders {
				req.Header.Del(name)
			}
			for _, name := range wileyCredentialHeaders {
				req.Header.Del(name)
			}
			req.Header.Del("Cookie")
			break
		}
	}
}

type Result struct {
	StatusCode int
	Headers    map[string]string
	BodyB64    string
	Error      string
	ReasonCode string
}

type redirectBlockedError struct {
	reason string
}

func (e redirectBlockedError) Error() string {
	if e.reason == "relay_fetch_too_many_redirects" {
		return "relay fetch exceeded the maximum redirect count"
	}
	return "relay redirect target is not an approved research publisher domain"
}

var newHTTPClient = func(timeout time.Duration) *http.Client {
	return &http.Client{
		Timeout: timeout,
		CheckRedirect: func(req *http.Request, via []*http.Request) error {
			if len(via) >= MaxRedirects {
				return redirectBlockedError{reason: "relay_fetch_too_many_redirects"}
			}
			if reason := domains.RejectionReason(req.URL.String()); reason != "" {
				return redirectBlockedError{reason: reason}
			}
			// Go copies custom headers to redirect targets; drop credentials and cookies off-host.
			stripSensitiveRedirectHeaders(req, via)
			return nil
		},
	}
}

func Execute(rawURL, method string, headers map[string]string, timeout time.Duration) Result {
	if reason := domains.RejectionReason(rawURL); reason != "" {
		return Result{
			Error:      "Relay fetch is limited to approved research publisher domains over HTTP/HTTPS.",
			ReasonCode: reason,
		}
	}
	method = strings.ToUpper(strings.TrimSpace(method))
	if method == "" {
		method = http.MethodGet
	}
	client := newHTTPClient(timeout)
	req, err := http.NewRequest(method, rawURL, nil)
	if err != nil {
		return Result{Error: err.Error(), ReasonCode: "relay_fetch_failed"}
	}
	for key, value := range headers {
		req.Header.Set(key, value)
	}
	stripElsevierCredentials(req)
	stripWileyCredentials(req)
	resp, err := client.Do(req)
	if err != nil {
		var blocked redirectBlockedError
		if errors.As(err, &blocked) {
			return Result{Error: blocked.Error(), ReasonCode: blocked.reason}
		}
		return Result{Error: err.Error(), ReasonCode: "relay_fetch_failed"}
	}
	defer resp.Body.Close()
	body, err := io.ReadAll(io.LimitReader(resp.Body, MaxBodyBytes+1))
	if err != nil {
		return Result{Error: err.Error(), ReasonCode: "relay_fetch_failed"}
	}
	if len(body) > MaxBodyBytes {
		return Result{
			Error:      "Relay response exceeded the maximum allowed body size.",
			ReasonCode: "relay_fetch_body_too_large",
		}
	}
	headerMap := map[string]string{}
	for key, values := range resp.Header {
		if len(values) > 0 {
			headerMap[key] = values[0]
		}
	}
	return Result{
		StatusCode: resp.StatusCode,
		Headers:    headerMap,
		BodyB64:    base64.StdEncoding.EncodeToString(body),
	}
}
