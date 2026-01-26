package services

import (
	"context"
	"fmt"
	"net/http"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"syscall"
	"time"

	"github.com/redis/go-redis/v9"
)

const (
	apiLogPath    = "/tmp/media-platform-api.log"
	workerLogPath = "/tmp/media-platform-worker.log"
)

type managedProc struct {
	cmd     *exec.Cmd
	done    chan struct{}
	exitErr error
	log     *os.File
}

func (p *managedProc) stop() {
	defer p.log.Close()

	select {
	case <-p.done:
		return
	default:
	}

	_ = syscall.Kill(-p.cmd.Process.Pid, syscall.SIGTERM)
	select {
	case <-p.done:
	case <-time.After(4 * time.Second):
		_ = syscall.Kill(-p.cmd.Process.Pid, syscall.SIGKILL)
		<-p.done
	}
}

type Manager struct {
	procs []*managedProc
}

func Start(apiURL, redisAddr string) (*Manager, error) {
	mgr := &Manager{}

	root, err := findProjectRoot()
	if err != nil {
		return nil, err
	}
	pythonBin := filepath.Join(root, ".venv", "bin", "python")

	if !isAPIHealthy(apiURL) {
		host, port := parseHostPort(apiURL)
		proc, err := startProcess(
			root,
			apiLogPath,
			pythonBin,
			"-m", "uvicorn", "backend.main:app",
			"--host", host,
			"--port", port,
		)
		if err != nil {
			mgr.Stop()
			return nil, fmt.Errorf("failed to start API server: %w", err)
		}
		mgr.procs = append(mgr.procs, proc)

		if err := waitForAPI(apiURL, proc, 12*time.Second); err != nil {
			mgr.Stop()
			return nil, err
		}
	}

	if !hasActiveWorker(redisAddr) {
		proc, err := startProcess(
			root,
			workerLogPath,
			pythonBin,
			"-m", "worker.main",
		)
		if err != nil {
			mgr.Stop()
			return nil, fmt.Errorf("failed to start worker: %w", err)
		}
		mgr.procs = append(mgr.procs, proc)

		select {
		case <-proc.done:
			mgr.Stop()
			return nil, fmt.Errorf("worker exited early (%v):\n%s", proc.exitErr, readLogTail(workerLogPath))
		case <-time.After(400 * time.Millisecond):
		}
	}

	return mgr, nil
}

func (m *Manager) Stop() {
	for i := len(m.procs) - 1; i >= 0; i-- {
		m.procs[i].stop()
	}
	m.procs = nil
}

func startProcess(workDir, logPath, bin string, args ...string) (*managedProc, error) {
	logFile, err := os.Create(logPath)
	if err != nil {
		return nil, err
	}

	cmd := exec.Command(bin, args...)
	cmd.Dir = workDir
	cmd.Stdout = logFile
	cmd.Stderr = logFile
	cmd.SysProcAttr = &syscall.SysProcAttr{Setpgid: true}

	if err := cmd.Start(); err != nil {
		_ = logFile.Close()
		return nil, err
	}

	p := &managedProc{
		cmd:  cmd,
		done: make(chan struct{}),
		log:  logFile,
	}
	go func() {
		p.exitErr = cmd.Wait()
		close(p.done)
	}()

	return p, nil
}

func isAPIHealthy(apiURL string) bool {
	client := &http.Client{Timeout: 800 * time.Millisecond}
	resp, err := client.Get(strings.TrimRight(apiURL, "/") + "/health")
	if err != nil {
		return false
	}
	_ = resp.Body.Close()
	return resp.StatusCode == http.StatusOK
}

func waitForAPI(apiURL string, proc *managedProc, timeout time.Duration) error {
	deadline := time.Now().Add(timeout)
	for time.Now().Before(deadline) {
		if isAPIHealthy(apiURL) {
			return nil
		}
		select {
		case <-proc.done:
			return fmt.Errorf("API server exited early (%v):\n%s", proc.exitErr, readLogTail(apiLogPath))
		case <-time.After(150 * time.Millisecond):
		}
	}
	return fmt.Errorf("timed out waiting for API server at %s:\n%s", apiURL, readLogTail(apiLogPath))
}

func hasActiveWorker(redisAddr string) bool {
	ctx, cancel := context.WithTimeout(context.Background(), 800*time.Millisecond)
	defer cancel()

	rdb := redis.NewClient(&redis.Options{Addr: redisAddr})
	defer rdb.Close()

	keys, err := rdb.Keys(ctx, "worker:heartbeat:*").Result()
	return err == nil && len(keys) > 0
}

func parseHostPort(apiURL string) (string, string) {
	u, err := url.Parse(apiURL)
	if err != nil {
		return "127.0.0.1", "4000"
	}
	host := u.Hostname()
	if host == "" {
		host = "127.0.0.1"
	}
	port := u.Port()
	if port == "" {
		port = "4000"
	}
	return host, port
}

func findProjectRoot() (string, error) {
	if envRoot := os.Getenv("PROJECT_ROOT"); envRoot != "" && isProjectRoot(envRoot) {
		return envRoot, nil
	}

	var starts []string
	if exe, err := os.Executable(); err == nil {
		if resolved, err := filepath.EvalSymlinks(exe); err == nil {
			exe = resolved
		}
		starts = append(starts, filepath.Dir(exe))
	}
	if cwd, err := os.Getwd(); err == nil {
		starts = append(starts, cwd)
	}

	for _, start := range starts {
		dir := start
		for range 6 {
			if isProjectRoot(dir) {
				return dir, nil
			}
			parent := filepath.Dir(dir)
			if parent == dir {
				break
			}
			dir = parent
		}
	}
	return "", fmt.Errorf("could not locate project root containing .venv/bin/python and backend/main.py")
}

func isProjectRoot(dir string) bool {
	if _, err := os.Stat(filepath.Join(dir, ".venv", "bin", "python")); err != nil {
		return false
	}
	_, err := os.Stat(filepath.Join(dir, "backend", "main.py"))
	return err == nil
}

func readLogTail(path string) string {
	raw, err := os.ReadFile(path)
	if err != nil {
		return ""
	}
	lines := strings.Split(strings.TrimSpace(string(raw)), "\n")
	if len(lines) > 12 {
		lines = lines[len(lines)-12:]
	}
	return strings.Join(lines, "\n")
}
