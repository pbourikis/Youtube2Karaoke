// Kyma's Windows launcher. Only the bootstrap needs a compiled language.
// Build with build.py, which supplies the embedded payload and attribution.
package main

import (
	"archive/zip"
	"bytes"
	"crypto/sha256"
	_ "embed"
	"fmt"
	"io"
	"os"
	"os/exec"
	"os/signal"
	"path/filepath"
)

//go:embed runtime.zip
var payload []byte

// The runtime is immutable per build. Videos, tools and models live outside it,
// so a new release can sit next to the existing data without overwriting it.
func runtimeDir(root string) (string, error) {
	dir := filepath.Join(root, fmt.Sprintf("app-%x", sha256.Sum256(payload))[:16])
	python := filepath.Join(dir, "python.exe")
	if _, err := os.Stat(python); err == nil {
		return dir, nil
	}
	fmt.Println("Preparing the portable folder...")
	if err := os.MkdirAll(root, 0755); err != nil {
		return "", err
	}
	tmp, err := os.MkdirTemp(root, ".app-")
	if err != nil {
		return "", err
	}
	defer os.RemoveAll(tmp)
	reader, err := zip.NewReader(bytes.NewReader(payload), int64(len(payload)))
	if err != nil {
		return "", err
	}
	for _, entry := range reader.File {
		if !filepath.IsLocal(entry.Name) || !entry.Mode().IsRegular() {
			return "", fmt.Errorf("invalid application file %q", entry.Name)
		}
		out := filepath.Join(tmp, entry.Name)
		if err = os.MkdirAll(filepath.Dir(out), 0755); err != nil {
			return "", err
		}
		in, err := entry.Open()
		if err != nil {
			return "", err
		}
		f, err := os.OpenFile(out, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0644)
		if err != nil {
			in.Close()
			return "", err
		}
		_, err = io.Copy(f, in)
		in.Close()
		closeErr := f.Close()
		if err != nil {
			return "", err
		}
		if closeErr != nil {
			return "", closeErr
		}
	}
	if err := os.Rename(tmp, dir); err != nil {
		// A second launch may have published the same complete runtime first.
		if _, installed := os.Stat(python); installed != nil {
			return "", err
		}
	}
	return dir, nil
}

func launch() error {
	exe, err := os.Executable()
	if err != nil {
		return err
	}
	dir, err := runtimeDir(filepath.Join(filepath.Dir(exe), "KymaData"))
	if err != nil {
		return fmt.Errorf("move Kyma.exe to a writable folder with enough free space and retry. %w", err)
	}
	params := []string{"-I", "-B", "-X", "utf8", "-u", filepath.Join(dir, "app", "portable_start.py")}
	cmd := exec.Command(filepath.Join(dir, "python.exe"), append(params, os.Args[1:]...)...)
	cmd.Stdout, cmd.Stderr, cmd.Stdin = os.Stdout, os.Stderr, os.Stdin
	// Both processes share a console. Let Python handle Ctrl+C and finish its cleanup.
	stop := make(chan os.Signal, 1)
	signal.Notify(stop, os.Interrupt)
	defer signal.Stop(stop)
	return cmd.Run()
}

func main() {
	fmt.Println("Kyma  |  Portable karaoke studio")
	if err := launch(); err != nil {
		if exit, ok := err.(*exec.ExitError); ok {
			if exit.ExitCode() == 130 {
				return
			}
		}
		fmt.Fprintln(os.Stderr, "Kyma stopped.", err)
		if len(os.Args) == 1 {
			fmt.Print("Press Enter to close this window.")
			fmt.Scanln()
		}
		os.Exit(1)
	}
}
