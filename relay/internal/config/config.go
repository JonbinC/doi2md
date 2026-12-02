package config

import (
	"crypto/rand"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strings"
)

const (
	DefaultAPIBase = "https://api.mdtero.com"
	EnvAPIKey      = "MDTERO_API_KEY"
	EnvAPIBase     = "MDTERO_API_URL"
	EnvLocalBrowser = "MDTERO_LOCAL_BROWSER"
)

// Local browser modes for the optional Playwright/CDP sidecar.
const (
	LocalBrowserAuto     = "auto"
	LocalBrowserHeadless = "headless"
	LocalBrowserOff      = "off"
)

type Config struct {
	APIKey       string `json:"api_key"`
	APIBaseURL   string `json:"api_base_url"`
	Label        string `json:"label,omitempty"`
	RelayID      string `json:"relay_id,omitempty"`
	LocalBrowser string `json:"local_browser,omitempty"`
}

// NewRelayID returns a random UUIDv4 hex string used to identify a relay
// installation across WebSocket reconnects.
func NewRelayID() (string, error) {
	var buf [16]byte
	if _, err := rand.Read(buf[:]); err != nil {
		return "", err
	}
	buf[6] = (buf[6] & 0x0f) | 0x40
	buf[8] = (buf[8] & 0x3f) | 0x80
	return fmt.Sprintf("%08x-%04x-%04x-%04x-%012x", buf[0:4], buf[4:6], buf[6:8], buf[8:10], buf[10:16]), nil
}

func Dir() (string, error) {
	if override := strings.TrimSpace(os.Getenv("MDTERO_RELAY_CONFIG_DIR")); override != "" {
		return filepath.Abs(override)
	}
	home, err := os.UserHomeDir()
	if err != nil {
		return "", err
	}
	if strings.EqualFold(os.Getenv("OS"), "Windows_NT") {
		base := os.Getenv("APPDATA")
		if base == "" {
			base = filepath.Join(home, "AppData", "Roaming")
		}
		return filepath.Join(base, "mdtero-relay"), nil
	}
	if xdg := strings.TrimSpace(os.Getenv("XDG_CONFIG_HOME")); xdg != "" {
		return filepath.Join(xdg, "mdtero-relay"), nil
	}
	return filepath.Join(home, ".config", "mdtero-relay"), nil
}

func Path() (string, error) {
	dir, err := Dir()
	if err != nil {
		return "", err
	}
	return filepath.Join(dir, "config.json"), nil
}

func Load() (Config, error) {
	cfg := Config{APIBaseURL: DefaultAPIBase}
	if key := strings.TrimSpace(os.Getenv(EnvAPIKey)); key != "" {
		cfg.APIKey = key
	}
	if base := strings.TrimSpace(os.Getenv(EnvAPIBase)); base != "" {
		cfg.APIBaseURL = strings.TrimRight(base, "/")
	}

	path, err := Path()
	if err != nil {
		return cfg, err
	}
	raw, err := os.ReadFile(path)
	if err != nil {
		if errors.Is(err, os.ErrNotExist) {
			return cfg, nil
		}
		return cfg, err
	}
	var file Config
	if err := json.Unmarshal(raw, &file); err != nil {
		return cfg, err
	}
	if cfg.APIKey == "" {
		cfg.APIKey = strings.TrimSpace(file.APIKey)
	}
	if cfg.APIBaseURL == DefaultAPIBase && strings.TrimSpace(file.APIBaseURL) != "" {
		cfg.APIBaseURL = strings.TrimRight(strings.TrimSpace(file.APIBaseURL), "/")
	}
	cfg.Label = strings.TrimSpace(file.Label)
	cfg.RelayID = strings.TrimSpace(file.RelayID)
	if cfg.RelayID == "" {
		if id, idErr := NewRelayID(); idErr == nil {
			cfg.RelayID = id
			file.RelayID = id
			_ = writeConfigFile(path, file)
		}
	}
	if mode := strings.TrimSpace(os.Getenv(EnvLocalBrowser)); mode != "" {
		cfg.LocalBrowser = NormalizeLocalBrowser(mode)
	} else if mode := strings.TrimSpace(file.LocalBrowser); mode != "" {
		cfg.LocalBrowser = NormalizeLocalBrowser(mode)
	} else {
		cfg.LocalBrowser = LocalBrowserAuto
	}
	return cfg, nil
}

// EnsureRelayID guarantees cfg.RelayID is populated and persists it to the
// config file when missing without overwriting existing file fields with
// environment-only overrides.
func EnsureRelayID(cfg *Config) (string, error) {
	if cfg != nil && strings.TrimSpace(cfg.RelayID) != "" {
		return strings.TrimSpace(cfg.RelayID), nil
	}
	id, err := NewRelayID()
	if err != nil {
		return "", err
	}
	if cfg != nil {
		cfg.RelayID = id
	}
	path, err := Path()
	if err != nil {
		return id, err
	}
	var fileCfg Config
	if raw, readErr := os.ReadFile(path); readErr == nil {
		_ = json.Unmarshal(raw, &fileCfg)
	}
	if strings.TrimSpace(fileCfg.RelayID) != "" {
		if cfg != nil {
			cfg.RelayID = strings.TrimSpace(fileCfg.RelayID)
		}
		return strings.TrimSpace(fileCfg.RelayID), nil
	}
	fileCfg.RelayID = id
	if err := writeConfigFile(path, fileCfg); err != nil {
		return id, err
	}
	return id, nil
}

func writeConfigFile(path string, cfg Config) error {
	if err := os.MkdirAll(filepath.Dir(path), 0o700); err != nil {
		return err
	}
	payload, err := json.MarshalIndent(cfg, "", "  ")
	if err != nil {
		return err
	}
	return os.WriteFile(path, append(payload, '\n'), 0o600)
}

func NormalizeLocalBrowser(value string) string {
	switch strings.ToLower(strings.TrimSpace(value)) {
	case LocalBrowserHeadless, "headless-browser", "server":
		return LocalBrowserHeadless
	case LocalBrowserOff, "false", "0", "disabled", "none":
		return LocalBrowserOff
	default:
		return LocalBrowserAuto
	}
}

func Save(cfg Config) error {
	path, err := Path()
	if err != nil {
		return err
	}
	cfg.LocalBrowser = NormalizeLocalBrowser(cfg.LocalBrowser)
	if strings.TrimSpace(cfg.RelayID) == "" {
		id, idErr := NewRelayID()
		if idErr != nil {
			return idErr
		}
		cfg.RelayID = id
	}
	return writeConfigFile(path, cfg)
}

func ApplyLocalBrowserEnv(cfg Config) {
	mode := NormalizeLocalBrowser(cfg.LocalBrowser)
	_ = os.Setenv(EnvLocalBrowser, mode)
	if mode == LocalBrowserHeadless {
		_ = os.Setenv("MDTERO_BROWSER_HEADLESS", "true")
	}
}

func (c Config) Authenticated() bool {
	return strings.TrimSpace(c.APIKey) != ""
}

func WSURL(apiBase string) string {
	base := strings.TrimRight(strings.TrimSpace(apiBase), "/")
	switch {
	case strings.HasPrefix(base, "https://"):
		return "wss://" + strings.TrimPrefix(base, "https://") + "/api/v1/relay/ws"
	case strings.HasPrefix(base, "http://"):
		return "ws://" + strings.TrimPrefix(base, "http://") + "/api/v1/relay/ws"
	default:
		return base + "/api/v1/relay/ws"
	}
}
