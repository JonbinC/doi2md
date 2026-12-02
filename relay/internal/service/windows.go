package service

import (
	"os"
	"os/exec"
	"path/filepath"
	"strings"
)

type windowsManager struct{}

func windowsQuote(value string) string {
	if value == "" {
		return `""`
	}
	if !strings.ContainsAny(value, " \t\n\"") {
		return value
	}
	return `"` + strings.ReplaceAll(value, `"`, `\"`) + `"`
}

func buildWindowsTaskRun(binaryPath, logPath string, args ...string) string {
	effectiveArgs := normalizeServeArgs(args)
	parts := make([]string, 0, 1+len(effectiveArgs))
	parts = append(parts, `"`+strings.ReplaceAll(binaryPath, `"`, `\"`)+`"`)
	for _, arg := range effectiveArgs {
		parts = append(parts, windowsQuote(arg))
	}
	inner := strings.Join(parts, " ") + ` >> "` + strings.ReplaceAll(logPath, `"`, `\"`) + `" 2>&1`
	return `cmd.exe /d /c "` + inner + `"`
}

func (windowsManager) Install(binaryPath string, args ...string) error {
	logPath, err := LogPath()
	if err != nil {
		return err
	}
	if err := os.MkdirAll(filepath.Dir(logPath), 0o755); err != nil {
		return err
	}
	taskName := "MdteroCampusRelay"
	taskRun := buildWindowsTaskRun(binaryPath, logPath, args...)
	if err := runCommand("schtasks", "/Create", "/F", "/SC", "ONLOGON", "/RL", "LIMITED", "/TN", taskName, "/TR", taskRun); err != nil {
		return err
	}
	return runCommand("schtasks", "/Run", "/TN", taskName)
}

func (windowsManager) Uninstall() error {
	taskName := "MdteroCampusRelay"
	_ = runCommand("schtasks", "/End", "/TN", taskName)
	return runCommand("schtasks", "/Delete", "/F", "/TN", taskName)
}

func (windowsManager) Status() (string, error) {
	taskName := "MdteroCampusRelay"
	out, err := exec.Command("schtasks", "/Query", "/TN", taskName).CombinedOutput()
	if err != nil {
		return "not_installed", nil
	}
	if strings.Contains(strings.ToLower(string(out)), "running") {
		return "running", nil
	}
	return "installed", nil
}
