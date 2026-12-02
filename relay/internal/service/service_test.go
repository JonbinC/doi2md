package service

import (
	"strings"
	"testing"
)

func TestBuildSystemdUnitAvoidsDuplicateServeAndPreservesDisplayEnv(t *testing.T) {
	env := func(key string) string {
		switch key {
		case "DISPLAY":
			return ":0"
		case "WAYLAND_DISPLAY":
			return "wayland-0"
		case "XAUTHORITY":
			return "/home/alice/.Xauthority"
		default:
			return ""
		}
	}

	unit := buildSystemdUnit("/usr/local/bin/mdtero-relay", "/home/alice/.local/state/mdtero-relay/relay.log", env, "serve")
	if strings.Contains(unit, "serve serve") {
		t.Fatalf("systemd unit contains duplicate serve: %s", unit)
	}
	if !strings.Contains(unit, "/usr/local/bin/mdtero-relay serve >>") {
		t.Fatalf("unexpected ExecStart command in systemd unit: %s", unit)
	}
	for _, want := range []string{
		`Environment="DISPLAY=:0"`,
		`Environment="WAYLAND_DISPLAY=wayland-0"`,
		`Environment="XAUTHORITY=/home/alice/.Xauthority"`,
	} {
		if !strings.Contains(unit, want) {
			t.Fatalf("systemd unit missing %s:\n%s", want, unit)
		}
	}

	unitNoArgs := buildSystemdUnit("/usr/local/bin/mdtero-relay", "/tmp/relay.log", func(string) string { return "" })
	if !strings.Contains(unitNoArgs, "/usr/local/bin/mdtero-relay serve >>") {
		t.Fatalf("expected default serve subcommand when args omitted: %s", unitNoArgs)
	}
}

func TestBuildWindowsTaskRunAvoidsDuplicateServeAndWrapsSchtasksCommand(t *testing.T) {
	got := buildWindowsTaskRun(`C:\Program Files\Mdtero\mdtero-relay.exe`, `C:\Users\Alice Smith\AppData\Local\mdtero-relay\relay.log`, "serve")
	if strings.Contains(got, "serve serve") {
		t.Fatalf("Windows task command contains duplicate serve: %s", got)
	}
	want := `cmd.exe /d /c ""C:\Program Files\Mdtero\mdtero-relay.exe" serve >> "C:\Users\Alice Smith\AppData\Local\mdtero-relay\relay.log" 2>&1"`
	if got != want {
		t.Fatalf("buildWindowsTaskRun() = %q, want %q", got, want)
	}
}
