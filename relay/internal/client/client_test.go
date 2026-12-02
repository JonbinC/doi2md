package client

import (
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/gorilla/websocket"
	"github.com/mdtero/mdtero-relay/internal/browserfetch"
	"github.com/mdtero/mdtero-relay/internal/campus"
)

func TestRunOnceRegistersAndReturnsFetchResult(t *testing.T) {
	upgrader := websocket.Upgrader{}
	resultCh := make(chan map[string]any, 1)

	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		conn, err := upgrader.Upgrade(w, r, nil)
		if err != nil {
			t.Errorf("upgrade failed: %v", err)
			return
		}
		defer conn.Close()

		if err := conn.WriteJSON(map[string]any{"type": "hello", "user_id": 7}); err != nil {
			t.Errorf("write hello failed: %v", err)
			return
		}

		var register map[string]any
		if err := conn.ReadJSON(&register); err != nil {
			t.Errorf("read register failed: %v", err)
			return
		}
		if register["type"] != "register" {
			t.Errorf("unexpected register type: %v", register["type"])
			return
		}
		if register["label"] != "lab-mac" {
			t.Errorf("unexpected label: %v", register["label"])
			return
		}

		if err := conn.WriteJSON(map[string]any{"type": "registered", "relay_id": "relay-1"}); err != nil {
			t.Errorf("write registered failed: %v", err)
			return
		}
		if err := conn.WriteJSON(map[string]any{
			"type":       "fetch",
			"request_id": "req-1",
			"url":        "https://example.com/private.pdf",
			"method":     "GET",
			"headers":    map[string]any{},
			"timeout":    5,
		}); err != nil {
			t.Errorf("write fetch failed: %v", err)
			return
		}

		var result map[string]any
		if err := conn.ReadJSON(&result); err != nil {
			t.Errorf("read fetch_result failed: %v", err)
			return
		}
		resultCh <- result
	}))
	defer server.Close()

	wsURL := "ws" + strings.TrimPrefix(server.URL, "http")
	var logs []string
	err := runOnce(
		wsURL,
		http.Header{"Authorization": []string{"ApiKey mdt_test"}},
		"lab-mac",
		campus.OutletSummary{ASN: "AS786", City: "Nottingham"},
		nil,
		func(format string, args ...any) { logs = append(logs, fmt.Sprintf(format, args...)) },
	)
	if err == nil {
		t.Fatal("expected runOnce to return after server closes the websocket")
	}
	if !strings.Contains(strings.Join(logs, "\n"), "relay_id=relay-1") {
		t.Fatalf("assigned relay_id was not logged: %q", logs)
	}

	result := <-resultCh
	if result["type"] != "fetch_result" {
		t.Fatalf("unexpected result type: %v", result["type"])
	}
	if result["request_id"] != "req-1" {
		t.Fatalf("unexpected request id: %v", result["request_id"])
	}
	if result["reason_code"] != "relay_url_domain_not_allowed" {
		t.Fatalf("unexpected reason_code: %v", result["reason_code"])
	}
}

func TestRelayCapabilitiesAdvertiseBrowserOnlyWhenWorkerIsReachable(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/health" {
			http.NotFound(w, r)
			return
		}
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{"status":"ok","session_active":false}`))
	}))
	defer server.Close()

	t.Setenv(browserfetch.EnvWorkerURL, server.URL)
	t.Setenv(browserfetch.EnvWorkerToken, "local-token")
	client := browserfetch.FromEnv()
	if client == nil {
		t.Fatal("expected browser client from test environment")
	}
	caps := relayCapabilities(client)
	if len(caps) != 3 || caps[1] != "browser_fetch" || caps[2] != "browser_fulltext" {
		t.Fatalf("unexpected capabilities: %#v", caps)
	}

	t.Setenv(browserfetch.EnvWorkerURL, "http://127.0.0.1:1")
	caps = relayCapabilities(browserfetch.FromEnv())
	if len(caps) != 1 || caps[0] != "http_fetch" {
		t.Fatalf("unreachable worker must not advertise browser capture: %#v", caps)
	}
}

func TestRunOnceSendsRelayIDAndDispatchesSlowBrowserFetchWithoutBlockingPing(t *testing.T) {
	workerServer := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/health":
			w.Header().Set("Content-Type", "application/json")
			_, _ = w.Write([]byte(`{"status":"ok","session_active":true}`))
		case "/v1/fetch":
			// Simulate a slow browser fetch while the relay continues answering pings.
			time.Sleep(250 * time.Millisecond)
			w.Header().Set("Content-Type", "application/json")
			_, _ = w.Write([]byte(`{"status_code":200,"headers":{"content-type":"text/html"},"body_b64":"PGh0bWw+PC9odG1sPg=="}`))
		default:
			http.NotFound(w, r)
		}
	}))
	defer workerServer.Close()

	t.Setenv(browserfetch.EnvWorkerURL, workerServer.URL)
	t.Setenv(browserfetch.EnvWorkerToken, "local-token")
	browser := browserfetch.FromEnv()
	if browser == nil {
		t.Fatal("expected browser client")
	}

	upgrader := websocket.Upgrader{}
	gotRegister := make(chan map[string]any, 1)
	gotMessages := make(chan []map[string]any, 1)
	wsServer := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		conn, err := upgrader.Upgrade(w, r, nil)
		if err != nil {
			t.Errorf("upgrade failed: %v", err)
			return
		}
		defer conn.Close()

		if err := conn.WriteJSON(map[string]any{"type": "hello", "user_id": 7}); err != nil {
			t.Errorf("write hello failed: %v", err)
			return
		}
		var register map[string]any
		if err := conn.ReadJSON(&register); err != nil {
			t.Errorf("read register failed: %v", err)
			return
		}
		gotRegister <- register
		if err := conn.WriteJSON(map[string]any{"type": "registered", "relay_id": "stable-relay-uuid"}); err != nil {
			t.Errorf("write registered failed: %v", err)
			return
		}

		if err := conn.WriteJSON(map[string]any{
			"type":       "browser_fetch",
			"request_id": "bf-1",
			"recipe":     "article_fulltext",
			"url":        "https://onlinelibrary.wiley.com/doi/full/10.1002/demo",
			"timeout":    10,
		}); err != nil {
			t.Errorf("write browser_fetch failed: %v", err)
			return
		}
		if err := conn.WriteJSON(map[string]any{"type": "ping"}); err != nil {
			t.Errorf("write ping failed: %v", err)
			return
		}

		var received []map[string]any
		for len(received) < 2 {
			var msg map[string]any
			if err := conn.ReadJSON(&msg); err != nil {
				t.Errorf("read ws message failed: %v", err)
				return
			}
			if msg["type"] == "ping" {
				continue
			}
			received = append(received, msg)
		}
		gotMessages <- received
	}))
	defer wsServer.Close()

	wsURL := "ws" + strings.TrimPrefix(wsServer.URL, "http")
	_ = runOnceWithRelayID(
		wsURL,
		http.Header{"Authorization": []string{"ApiKey mdt_test"}},
		"lab-pc",
		"stable-relay-uuid",
		campus.OutletSummary{ASN: "AS786", City: "Nottingham"},
		browser,
		func(string, ...any) {},
	)

	reg := <-gotRegister
	if reg["relay_id"] != "stable-relay-uuid" {
		t.Fatalf("expected relay_id in register payload, got %#v", reg["relay_id"])
	}
	msgs := <-gotMessages
	if msgs[0]["type"] != "pong" {
		t.Fatalf("expected pong before slow browser_fetch finishes, got order: %#v", msgs)
	}
	if msgs[1]["type"] != "browser_fetch_result" || msgs[1]["request_id"] != "bf-1" || msgs[1]["status_code"] != float64(200) {
		t.Fatalf("unexpected browser_fetch_result: %#v", msgs[1])
	}
}
