package config

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestNormalizeLocalBrowser(t *testing.T) {
	cases := map[string]string{
		"":                 LocalBrowserAuto,
		"auto":             LocalBrowserAuto,
		"HEADLESS":         LocalBrowserHeadless,
		"headless-browser": LocalBrowserHeadless,
		"off":              LocalBrowserOff,
		"false":            LocalBrowserOff,
	}
	for input, want := range cases {
		if got := NormalizeLocalBrowser(input); got != want {
			t.Fatalf("NormalizeLocalBrowser(%q)=%q want %q", input, got, want)
		}
	}
}

func TestRelayIDPersistedAcrossSaveAndLoad(t *testing.T) {
	dir := t.TempDir()
	t.Setenv("MDTERO_RELAY_CONFIG_DIR", dir)

	if err := Save(Config{APIKey: "mdt_test", APIBaseURL: DefaultAPIBase, Label: "lab"}); err != nil {
		t.Fatalf("Save failed: %v", err)
	}
	first, err := Load()
	if err != nil {
		t.Fatalf("first Load failed: %v", err)
	}
	if strings.TrimSpace(first.RelayID) == "" || len(first.RelayID) != 36 {
		t.Fatalf("expected persisted UUID relay_id, got %q", first.RelayID)
	}
	second, err := Load()
	if err != nil {
		t.Fatalf("second Load failed: %v", err)
	}
	if second.RelayID != first.RelayID {
		t.Fatalf("relay_id changed across Load calls: %q vs %q", first.RelayID, second.RelayID)
	}
}

func TestLoadBackfillsRelayIDForExistingConfigWithoutLeakingEnvKey(t *testing.T) {
	dir := t.TempDir()
	t.Setenv("MDTERO_RELAY_CONFIG_DIR", dir)
	t.Setenv(EnvAPIKey, "env_secret_key")

	configFile := filepath.Join(dir, "config.json")
	if err := os.WriteFile(configFile, []byte(`{"api_base_url":"https://api.mdtero.com","label":"legacy"}`), 0o600); err != nil {
		t.Fatalf("write legacy config failed: %v", err)
	}

	cfg, err := Load()
	if err != nil {
		t.Fatalf("Load failed: %v", err)
	}
	if cfg.RelayID == "" {
		t.Fatal("expected Load to backfill RelayID")
	}
	raw, err := os.ReadFile(configFile)
	if err != nil {
		t.Fatalf("ReadFile failed: %v", err)
	}
	if strings.Contains(string(raw), "env_secret_key") {
		t.Fatalf("Load backfilling relay_id must not persist env API key to disk: %s", string(raw))
	}
	reloaded, err := Load()
	if err != nil {
		t.Fatalf("reload failed: %v", err)
	}
	if reloaded.RelayID != cfg.RelayID {
		t.Fatalf("expected stable RelayID, got %q vs %q", reloaded.RelayID, cfg.RelayID)
	}
}
