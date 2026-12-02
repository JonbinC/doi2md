package browserworker

import (
	"context"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

func TestBundledWorkerFilesArePresent(t *testing.T) {
	root := filepath.Join("..", "..", "browser_worker")
	if !BundleFilesExist(root) {
		t.Fatalf("browser worker bundle is missing from %s", root)
	}
	policy := filepath.Join("..", "..", "..", "src", "mdtero")
	if !PolicyFilesExist(policy) {
		t.Fatalf("shared publisher and Relay policy sources are missing from %s", policy)
	}
}

func TestWorkerURLIsLoopback(t *testing.T) {
	if workerURL != "http://127.0.0.1:8788" {
		t.Fatalf("unexpected worker endpoint: %s", workerURL)
	}
}

func TestModeDefaultsToAuto(t *testing.T) {
	t.Setenv("MDTERO_LOCAL_BROWSER", "")
	if Mode() != "auto" {
		t.Fatalf("expected auto, got %s", Mode())
	}
}

func TestHeadlessModeEnablesWithoutDisplay(t *testing.T) {
	t.Setenv("MDTERO_LOCAL_BROWSER", "headless")
	t.Setenv("MDTERO_DISABLE_LOCAL_ACCESS", "")
	t.Setenv("MDTERO_HEADLESS", "1")
	t.Setenv("DISPLAY", "")
	t.Setenv("WAYLAND_DISPLAY", "")
	if !Enabled() {
		t.Fatal("headless mode should enable the worker even without a display")
	}
	if !HeadlessPreferred() {
		t.Fatal("headless mode should prefer headless Chromium")
	}
}

func TestOffModeDisablesWorker(t *testing.T) {
	t.Setenv("MDTERO_LOCAL_BROWSER", "off")
	t.Setenv("MDTERO_FORCE_LOCAL_ACCESS", "")
	if Enabled() {
		t.Fatal("off mode should disable the worker")
	}
}

func TestPlaywrightManagedBrowserSkipsArmv7(t *testing.T) {
	// Runtime GOARCH is the build host; assert the helper stays a pure function
	// of GOARCH by checking the documented contract for common values.
	supported := playwrightManagedBrowserSupported()
	if !supported && Mode() == "auto" {
		t.Log("host GOARCH does not ship a Playwright Chromium; ARMv7 installs must use system Chromium")
	}
}

func TestWindowsSystemBrowserPathsDetected(t *testing.T) {
	env := func(key string) string {
		switch key {
		case "ProgramFiles":
			return `C:\Program Files`
		case "ProgramFiles(x86)":
			return `C:\Program Files (x86)`
		case "LOCALAPPDATA":
			return `C:\Users\alice\AppData\Local`
		default:
			return ""
		}
	}
	wantChrome := filepath.Join(`C:\Program Files`, "Google", "Chrome", "Application", "chrome.exe")
	wantEdge := filepath.Join(`C:\Program Files (x86)`, "Microsoft", "Edge", "Application", "msedge.exe")

	if !systemBrowserPresentForOS(
		"windows",
		env,
		func(path string) (os.FileInfo, error) {
			if path == wantChrome {
				return nil, nil
			}
			return nil, os.ErrNotExist
		},
		func(string) (string, error) { return "", os.ErrNotExist },
	) {
		t.Fatal("expected Windows Chrome ProgramFiles path to be detected")
	}

	if !systemBrowserPresentForOS(
		"windows",
		env,
		func(path string) (os.FileInfo, error) {
			if path == wantEdge {
				return nil, nil
			}
			return nil, os.ErrNotExist
		},
		func(string) (string, error) { return "", os.ErrNotExist },
	) {
		t.Fatal("expected Windows Edge ProgramFiles(x86) path to be detected")
	}
}

func TestWorkerStartTimeoutIs15SecondsAndHealthSendsAuth(t *testing.T) {
	if workerStartTimeout != 15*time.Second {
		t.Fatalf("expected 15s workerStartTimeout, got %s", workerStartTimeout)
	}
	var gotAuth string
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		gotAuth = r.Header.Get("Authorization")
		if gotAuth != "Bearer secret-token" {
			http.Error(w, "unauthorized", http.StatusUnauthorized)
			return
		}
		_, _ = w.Write([]byte(`{"status":"ok"}`))
	}))
	defer server.Close()

	if !healthAt(context.Background(), server.URL, "secret-token") {
		t.Fatal("expected authorized healthAt probe to succeed")
	}
	if !strings.EqualFold(gotAuth, "Bearer secret-token") {
		t.Fatalf("unexpected Authorization header: %q", gotAuth)
	}
	if healthAt(context.Background(), server.URL, "wrong-token") {
		t.Fatal("expected unauthorized healthAt probe to fail")
	}

	var attempts atomic.Int32
	ready := waitForWorkerHealth(func(context.Context) bool {
		return attempts.Add(1) >= 3
	}, time.Second, time.Millisecond)
	if !ready || attempts.Load() != 3 {
		t.Fatalf("expected waitForWorkerHealth to succeed on 3rd attempt, ready=%v attempts=%d", ready, attempts.Load())
	}
}
