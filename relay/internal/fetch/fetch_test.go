package fetch

import (
	"net/http"
	"testing"
	"time"
)

func TestRedirectPolicyBlocksDisallowedTarget(t *testing.T) {
	client := newHTTPClient(5 * time.Second)
	redirectReq, err := http.NewRequest(http.MethodGet, "https://example.com/private.pdf", nil)
	if err != nil {
		t.Fatal(err)
	}
	previousReq, err := http.NewRequest(http.MethodGet, "https://doi.org/10.1038/nature12373", nil)
	if err != nil {
		t.Fatal(err)
	}

	err = client.CheckRedirect(redirectReq, []*http.Request{previousReq})
	if err == nil {
		t.Fatal("expected redirect rejection")
	}
	blocked, ok := err.(redirectBlockedError)
	if !ok {
		t.Fatalf("expected redirectBlockedError, got %T", err)
	}
	if blocked.reason != "relay_url_domain_not_allowed" {
		t.Fatalf("unexpected rejection reason: %s", blocked.reason)
	}
}

func TestElsevierCredentialsOnlySentToElsevierAPI(t *testing.T) {
	client := newHTTPClient(5 * time.Second)
	prev, _ := http.NewRequest(http.MethodGet, "https://api.elsevier.com/content/article/doi/10.1/x", nil)
	next, _ := http.NewRequest(http.MethodGet, "https://www.sciencedirect.com/science/article/pii/X", nil)
	next.Header.Set("X-ELS-APIKey", "k")
	next.Header.Set("X-ELS-Insttoken", "t")
	next.Header.Set("Accept", "text/xml")
	if err := client.CheckRedirect(next, []*http.Request{prev}); err != nil {
		t.Fatalf("unexpected redirect error: %v", err)
	}
	if next.Header.Get("X-ELS-APIKey") != "" || next.Header.Get("X-ELS-Insttoken") != "" {
		t.Fatal("Elsevier credentials leaked to cross-host redirect")
	}
	if next.Header.Get("Accept") != "text/xml" {
		t.Fatal("non-credential header should be kept")
	}

	same, _ := http.NewRequest(http.MethodGet, "https://api.elsevier.com/content/article/pii/X", nil)
	same.Header.Set("X-ELS-APIKey", "k")
	stripElsevierCredentials(same)
	if same.Header.Get("X-ELS-APIKey") != "k" {
		t.Fatal("credentials should be kept for https://api.elsevier.com")
	}
	for _, raw := range []string{"http://api.elsevier.com/x", "https://api.elsevier.com.evil.test/x", "https://api.elsevier.com:8443/x", "https://u:p@api.elsevier.com/x"} {
		r, _ := http.NewRequest(http.MethodGet, raw, nil)
		r.Header.Set("X-ELS-APIKey", "k")
		stripElsevierCredentials(r)
		if r.Header.Get("X-ELS-APIKey") != "" {
			t.Fatalf("credentials should be stripped for %s", raw)
		}
	}
}

func TestWileyAndCookieHeadersStrippedOnCrossHostRedirects(t *testing.T) {
	client := newHTTPClient(5 * time.Second)
	prev, _ := http.NewRequest(http.MethodGet, "https://api.wiley.com/onlinelibrary/tdm/v1/articles/10.1002%2Fdemo", nil)
	next, _ := http.NewRequest(http.MethodGet, "https://onlinelibrary.wiley.com/doi/pdfdirect/10.1002/demo", nil)
	next.Header.Set("Wiley-TDM-Client-Token", "wiley-secret")
	next.Header.Set("Cookie", "session=secret")
	next.Header.Set("Accept", "application/pdf")
	if err := client.CheckRedirect(next, []*http.Request{prev}); err != nil {
		t.Fatalf("unexpected redirect error: %v", err)
	}
	if next.Header.Get("Wiley-TDM-Client-Token") != "" {
		t.Fatal("Wiley TDM token leaked to cross-host redirect")
	}
	if next.Header.Get("Cookie") != "" {
		t.Fatal("Cookie header leaked to cross-host redirect")
	}
	if next.Header.Get("Accept") != "application/pdf" {
		t.Fatal("non-credential header should be kept")
	}

	sameHostNext, _ := http.NewRequest(http.MethodGet, "https://onlinelibrary.wiley.com/doi/pdf/10.1002/demo", nil)
	sameHostPrev, _ := http.NewRequest(http.MethodGet, "https://onlinelibrary.wiley.com/doi/full/10.1002/demo", nil)
	sameHostNext.Header.Set("Cookie", "session=keep")
	if err := client.CheckRedirect(sameHostNext, []*http.Request{sameHostPrev}); err != nil {
		t.Fatalf("unexpected same-host redirect error: %v", err)
	}
	if sameHostNext.Header.Get("Cookie") != "session=keep" {
		t.Fatal("same-host HTTPS Cookie header should be kept")
	}

	bounceBack, _ := http.NewRequest(http.MethodGet, "https://api.wiley.com/final", nil)
	bounceBack.Header.Set("Wiley-TDM-Client-Token", "wiley-secret")
	bounceBack.Header.Set("Cookie", "session=secret")
	if err := client.CheckRedirect(bounceBack, []*http.Request{prev, next}); err != nil {
		t.Fatalf("unexpected bounce-back redirect error: %v", err)
	}
	if bounceBack.Header.Get("Wiley-TDM-Client-Token") != "" || bounceBack.Header.Get("Cookie") != "" {
		t.Fatal("headers should stay stripped after an intermediate cross-host redirect")
	}

	sameWiley, _ := http.NewRequest(http.MethodGet, "https://api.wiley.com/other", nil)
	sameWiley.Header.Set("Wiley-TDM-Client-Token", "wiley-secret")
	stripWileyCredentials(sameWiley)
	if sameWiley.Header.Get("Wiley-TDM-Client-Token") != "wiley-secret" {
		t.Fatal("Wiley TDM token should be kept for https://api.wiley.com")
	}
	for _, raw := range []string{"http://api.wiley.com/x", "https://api.wiley.com.evil.test/x", "https://api.wiley.com:8443/x", "https://u:p@api.wiley.com/x"} {
		r, _ := http.NewRequest(http.MethodGet, raw, nil)
		r.Header.Set("Wiley-TDM-Client-Token", "wiley-secret")
		stripWileyCredentials(r)
		if r.Header.Get("Wiley-TDM-Client-Token") != "" {
			t.Fatalf("Wiley TDM token should be stripped for %s", raw)
		}
	}
}
