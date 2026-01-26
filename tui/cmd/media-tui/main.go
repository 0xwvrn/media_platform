package main

import (
	"context"
	"fmt"
	"os"
	"os/signal"
	"syscall"

	tea "github.com/charmbracelet/bubbletea"

	"media-platform/tui/internal/api"
	"media-platform/tui/internal/events"
	"media-platform/tui/internal/services"
	"media-platform/tui/internal/ui"
)

func envOr(key, fallback string) string {
	if v := os.Getenv(key); v != "" {
		return v
	}
	return fallback
}

func main() {
	apiURL := envOr("API_URL", "http://127.0.0.1:4000")
	redisAddr := envOr("REDIS_ADDR", "127.0.0.1:6379")

	if os.Getenv("TUI_NO_AUTOSTART") != "1" {
		fmt.Fprintln(os.Stderr, "Starting media-platform API server and worker...")
		mgr, err := services.Start(apiURL, redisAddr)
		if err != nil {
			fmt.Fprintf(os.Stderr, "startup error: %v\n", err)
			os.Exit(1)
		}
		defer mgr.Stop()
	}

	var p *tea.Program
	send := func(msg tea.Msg) {
		if p != nil {
			p.Send(msg)
		}
	}

	m := ui.NewModel(api.NewClient(apiURL), send)
	p = tea.NewProgram(m, tea.WithAltScreen())

	sigCh := make(chan os.Signal, 1)
	signal.Notify(sigCh, syscall.SIGHUP, syscall.SIGTERM)
	go func() {
		<-sigCh
		p.Quit()
	}()
	defer signal.Stop(sigCh)

	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	go events.Listen(
		ctx,
		redisAddr,
		func(live bool) { send(ui.RedisStatusMsg(live)) },
		func(ev events.MediaEvent) { send(ui.RedisEventMsg(ev)) },
	)

	if _, err := p.Run(); err != nil {
		fmt.Fprintf(os.Stderr, "tui error: %v\n", err)
		os.Exit(1)
	}
}
