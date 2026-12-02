package main

import (
	"context"
	"encoding/json"
	"flag"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"time"

	"github.com/mdtero/mdtero-relay/internal/auth"
	"github.com/mdtero/mdtero-relay/internal/browserfetch"
	"github.com/mdtero/mdtero-relay/internal/browserworker"
	"github.com/mdtero/mdtero-relay/internal/client"
	"github.com/mdtero/mdtero-relay/internal/config"
	"github.com/mdtero/mdtero-relay/internal/service"
)

// version is overridden by the release build with -ldflags -X main.version=...
// so the binary and the published install manifest always agree.
var version = "0.1.10"

func main() {
	if len(os.Args) < 2 {
		printUsage()
		os.Exit(2)
	}

	switch os.Args[1] {
	case "serve":
		os.Exit(runServe(os.Args[2:]))
	case "status":
		os.Exit(runStatus(os.Args[2:]))
	case "login":
		os.Exit(runLogin(os.Args[2:]))
	case "browser-open":
		os.Exit(runBrowserOpen(os.Args[2:]))
	case "install":
		os.Exit(runInstall(os.Args[2:]))
	case "uninstall":
		os.Exit(runUninstall(os.Args[2:]))
	case "version", "-v", "--version":
		fmt.Println("mdtero-relay", version)
	case "help", "-h", "--help":
		printUsage()
	default:
		fmt.Fprintf(os.Stderr, "unknown command: %s\n\n", os.Args[1])
		printUsage()
		os.Exit(2)
	}
}

func printUsage() {
	fmt.Print(`Mdtero campus relay — keep one command running on a campus-network machine.

Usage:
  mdtero-relay install [--api-key <key>] [--browser=false] [--local-browser auto|headless|off] [--label <name>]
  mdtero-relay serve [--label <name>]
  mdtero-relay status [--json]
  mdtero-relay login [--browser] [--api-key <key>] [--label <name>]
  mdtero-relay browser-open <publisher-url>
  mdtero-relay uninstall
  mdtero-relay version

One-line install:
  macOS/Linux: curl -fsSL https://mdtero.com/relay | bash
  Linux ARMv7 campus board (headless browser):
    curl -fsSL https://mdtero.com/relay | bash -s -- --api-key <key> --local-browser headless
  Windows: irm https://mdtero.com/relay.ps1 | iex
`)
}

func runBrowserOpen(args []string) int {
	if len(args) != 1 || strings.TrimSpace(args[0]) == "" {
		fmt.Fprintln(os.Stderr, "Usage: mdtero-relay browser-open <publisher-url>")
		return 2
	}
	browser := browserfetch.FromEnv()
	if browser == nil || !browser.Enabled() {
		fmt.Fprintln(os.Stderr, "Authorized browser capture is not configured on this relay.")
		return 1
	}
	result := browser.Prepare(context.Background(), strings.TrimSpace(args[0]), 120*time.Second)
	if result.Error != "" || result.ReasonCode != "" {
		message := strings.TrimSpace(result.Error)
		if message == "" {
			message = strings.TrimSpace(result.ReasonCode)
		}
		if message == "" {
			message = "Could not open the authorized browser."
		}
		fmt.Fprintln(os.Stderr, message)
		return 1
	}
	fmt.Println("Mdtero Access browser is ready. Complete any institution sign-in or publisher challenge there, then retry the paper task.")
	return 0
}

func runServe(args []string) int {
	fs := flag.NewFlagSet("serve", flag.ExitOnError)
	label := fs.String("label", "", "Optional relay label shown in status")
	_ = fs.Parse(args)

	cfg, err := config.Load()
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 1
	}
	config.ApplyLocalBrowserEnv(cfg)
	worker, workerErr := browserworker.Start()
	if workerErr != nil {
		// Browser capture is an optional local enhancement. Campus HTTP relay
		// remains usable when Python/Playwright is unavailable or a profile is
		// temporarily busy.
		fmt.Printf("Browser capture is unavailable; continuing with campus HTTP relay (%s).\n", workerErr)
	} else if worker != nil && browserworker.HeadlessPreferred() {
		fmt.Println("Browser capture: headless Chromium worker started for this campus relay.")
	}
	defer worker.Stop()
	if err := client.Run(cfg, client.Options{
		Label:   *label,
		Browser: browserfetch.FromEnv(),
		Logger: func(format string, args ...any) {
			fmt.Printf(format+"\n", args...)
		},
	}); err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 1
	}
	return 0
}

func runStatus(args []string) int {
	fs := flag.NewFlagSet("status", flag.ContinueOnError)
	jsonOutput := fs.Bool("json", false, "Print a machine-readable status object")
	outletTarget := fs.String("outlet", "", "Optional outlet label to query")
	if err := fs.Parse(args); err != nil {
		return 2
	}

	cfg, err := config.Load()
	if err != nil {
		if *jsonOutput {
			printJSON(map[string]any{"connected": false, "reason_code": "config_error", "error": err.Error()})
			return 1
		}
		fmt.Fprintln(os.Stderr, err)
		return 1
	}
	config.ApplyLocalBrowserEnv(cfg)
	browser := browserfetch.FromEnv()
	browserStatus := localBrowserStatus(browser)
	if !cfg.Authenticated() {
		payload := map[string]any{
			"connected":     false,
			"reason_code":   "auth_missing",
			"action_hint":   "Run `mdtero-relay login` or re-run the installer.",
			"local_browser": browserStatus,
		}
		if *jsonOutput {
			printJSON(payload)
			return 1
		}
		fmt.Println("Campus relay: auth missing")
		fmt.Println("Run `mdtero-relay login` or re-run the installer.")
		printLocalBrowserStatus(browserStatus)
		return 1
	}
	payload, err := client.FetchStatusWithOutlet(cfg, *outletTarget)
	if err != nil {
		if *jsonOutput {
			printJSON(map[string]any{
				"connected":     false,
				"reason_code":   "status_unavailable",
				"error":         err.Error(),
				"local_browser": browserStatus,
			})
			return 1
		}
		fmt.Fprintln(os.Stderr, err)
		return 1
	}
	payload["local_browser"] = browserStatus
	if *jsonOutput {
		printJSON(payload)
		if connected, _ := payload["connected"].(bool); !connected {
			return 1
		}
		return 0
	}
	if connected, _ := payload["connected"].(bool); connected {
		fmt.Println("Campus relay: connected")
		if label, ok := payload["label"].(string); ok && strings.TrimSpace(label) != "" {
			fmt.Println("Label:", label)
		}
		if outlet, ok := payload["outlet"].(map[string]any); ok {
			if city, ok := outlet["city"].(string); ok && strings.TrimSpace(city) != "" {
				fmt.Println("Network:", city)
			} else {
				fmt.Println("Network: campus outlet detected")
			}
		}
		if outlets, ok := payload["outlets"].([]any); ok && len(outlets) > 1 {
			fmt.Printf("Connected outlets (%d):\n", len(outlets))
			for _, item := range outlets {
				if o, ok := item.(map[string]any); ok {
					lbl, _ := o["label"].(string)
					rid, _ := o["relay_id"].(string)
					isAct, _ := o["is_active"].(bool)
					star := " "
					if isAct {
						star = "*"
					}
					if lbl == "" {
						lbl = "unlabeled"
					}
					fmt.Printf(" %s %s (%s)\n", star, lbl, rid)
				}
			}
		}
		printLocalBrowserStatus(browserStatus)
		fmt.Println(payload["action_hint"])
		return 0
	}
	fmt.Println("Campus relay: offline")
	printLocalBrowserStatus(browserStatus)
	fmt.Println(payload["action_hint"])
	for _, command := range []string{"mdtero-relay install", "mdtero-relay serve"} {
		fmt.Println(" ", command)
	}
	return 1
}

func localBrowserStatus(browser *browserfetch.Client) map[string]any {
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
	defer cancel()
	health := browser.Health(ctx)
	mode := browserworker.Mode()
	payload := map[string]any{
		"mode":           mode,
		"headless":       browserworker.HeadlessPreferred(),
		"enabled":        browserworker.Enabled(),
		"configured":     health.Configured,
		"reachable":      health.Reachable,
		"session_active": health.SessionActive,
		"status":         health.Status,
	}
	if mode == "headless" {
		payload["action_hint"] = "Headless capture covers IP-authorized and open pages; use a desktop Relay or the extension for interactive institution login/challenges."
	}
	return payload
}

func printLocalBrowserStatus(payload map[string]any) {
	mode, _ := payload["mode"].(string)
	if mode == "" {
		mode = browserworker.Mode()
	}
	configured, _ := payload["configured"].(bool)
	if !configured {
		if mode == "off" {
			fmt.Println("Browser capture: off")
			return
		}
		if mode == "headless" {
			fmt.Println("Browser capture: headless requested but not configured")
			return
		}
		fmt.Println("Browser capture: not configured")
		return
	}
	reachable, _ := payload["reachable"].(bool)
	headless, _ := payload["headless"].(bool)
	label := "Browser capture"
	if headless {
		label = "Browser capture (headless)"
	}
	if !reachable {
		fmt.Printf("%s: configured, worker offline\n", label)
		return
	}
	active, _ := payload["session_active"].(bool)
	if active {
		fmt.Printf("%s: ready (session active)\n", label)
		return
	}
	fmt.Printf("%s: ready (no active session)\n", label)
}

func printJSON(payload map[string]any) {
	encoder := json.NewEncoder(os.Stdout)
	encoder.SetIndent("", "  ")
	_ = encoder.Encode(payload)
}

func runLogin(args []string) int {
	fs := flag.NewFlagSet("login", flag.ExitOnError)
	apiKey := fs.String("api-key", "", "Mdtero API key")
	apiBase := fs.String("api-base", config.DefaultAPIBase, "Mdtero API base URL")
	label := fs.String("label", "", "Optional relay label")
	browser := fs.Bool("browser", true, "Open browser OAuth login when --api-key is not provided")
	timeout := fs.Duration("timeout", 3*time.Minute, "How long to wait for browser login")
	_ = fs.Parse(args)

	cfg, err := config.Load()
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 1
	}
	if strings.TrimSpace(*apiBase) != "" {
		cfg.APIBaseURL = strings.TrimRight(strings.TrimSpace(*apiBase), "/")
	}
	if strings.TrimSpace(*label) != "" {
		cfg.Label = strings.TrimSpace(*label)
	}

	if strings.TrimSpace(*apiKey) != "" {
		cfg.APIKey = strings.TrimSpace(*apiKey)
	} else if *browser {
		result, err := auth.WebLogin(*timeout)
		if err != nil {
			fmt.Fprintln(os.Stderr, err)
			return 1
		}
		cfg.APIKey = result.APIKey
		if result.Prefix != "" {
			fmt.Println("Saved API key prefix:", result.Prefix)
		}
	} else if !cfg.Authenticated() {
		fmt.Fprintln(os.Stderr, "Provide --api-key or use browser login (default).")
		return 2
	}

	if !cfg.Authenticated() {
		fmt.Fprintln(os.Stderr, "Mdtero API key is missing after login.")
		return 1
	}
	if err := config.Save(cfg); err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 1
	}
	fmt.Println("Saved Mdtero relay credentials.")
	return 0
}

func runInstall(args []string) int {
	fs := flag.NewFlagSet("install", flag.ExitOnError)
	apiKey := fs.String("api-key", "", "Mdtero API key")
	apiBase := fs.String("api-base", config.DefaultAPIBase, "Mdtero API base URL")
	label := fs.String("label", "", "Optional relay label")
	localBrowser := fs.String("local-browser", "", "Local capture mode: auto, headless, or off")
	browser := fs.Bool("browser", true, "Use browser OAuth login when no API key is configured")
	timeout := fs.Duration("timeout", 3*time.Minute, "How long to wait for browser login")
	_ = fs.Parse(args)

	cfg, err := config.Load()
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 1
	}
	if strings.TrimSpace(*apiKey) != "" {
		cfg.APIKey = strings.TrimSpace(*apiKey)
	}
	if strings.TrimSpace(*apiBase) != "" {
		cfg.APIBaseURL = strings.TrimRight(strings.TrimSpace(*apiBase), "/")
	}
	if strings.TrimSpace(*label) != "" {
		cfg.Label = strings.TrimSpace(*label)
	}
	if strings.TrimSpace(*localBrowser) != "" {
		cfg.LocalBrowser = config.NormalizeLocalBrowser(*localBrowser)
	}
	if !cfg.Authenticated() && *browser {
		result, loginErr := auth.WebLogin(*timeout)
		if loginErr != nil {
			fmt.Fprintln(os.Stderr, loginErr)
			return 1
		}
		cfg.APIKey = result.APIKey
	}
	if !cfg.Authenticated() {
		fmt.Println("Mdtero API key required for a headless install.")
		fmt.Println("Get one at https://mdtero.com/settings/api-keys")
		fmt.Println("Then rerun: mdtero-relay install --api-key <key> --browser=false")
		fmt.Println("Campus SBC with headless Chromium: add --local-browser headless")
		return 1
	}
	if err := config.Save(cfg); err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 1
	}
	config.ApplyLocalBrowserEnv(cfg)
	if browserStatus, browserErr := browserworker.Ensure(); browserErr != nil {
		fmt.Printf("Browser capture: skipped (%s). Campus HTTP relay remains available.\n", browserErr)
	} else if browserStatus.Status == "ready" {
		if cfg.LocalBrowser == config.LocalBrowserHeadless {
			fmt.Println("Browser capture: prepared in headless mode and will start with the Relay.")
			fmt.Println("Interactive institution login still needs a desktop Relay, browser-open, or the extension.")
		} else {
			fmt.Println("Browser capture: prepared for this desktop and will start with the Relay.")
		}
	}

	binaryPath, err := os.Executable()
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 1
	}
	binaryPath, err = filepath.EvalSymlinks(binaryPath)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 1
	}

	manager := service.New()
	if err := manager.Install(binaryPath, "serve"); err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 1
	}
	status, _ := manager.Status()
	fmt.Printf("Campus relay installed (%s).\n", status)
	fmt.Println("It will start automatically on login and reconnect in the background.")
	fmt.Println("Check status anytime with: mdtero-relay status")
	fmt.Println("Browser capture starts automatically on supported desktop installs; use --local-browser headless on campus boards without a display.")
	return 0
}

func runUninstall(args []string) int {
	_ = args
	if err := service.New().Uninstall(); err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 1
	}
	fmt.Println("Campus relay service removed.")
	return 0
}
