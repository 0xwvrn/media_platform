package main

import (
	"context"
	"fmt"
	"os"
	"path/filepath"
	"strings"

	"github.com/charmbracelet/bubbles/textinput"
	tea "github.com/charmbracelet/bubbletea"
	"github.com/charmbracelet/lipgloss"
)

var (
	titleStyle  = lipgloss.NewStyle().Bold(true).Foreground(lipgloss.Color("86"))
	dimStyle    = lipgloss.NewStyle().Foreground(lipgloss.Color("241"))
	errStyle    = lipgloss.NewStyle().Foreground(lipgloss.Color("196"))
	okStyle     = lipgloss.NewStyle().Foreground(lipgloss.Color("42"))
	warnStyle   = lipgloss.NewStyle().Foreground(lipgloss.Color("214"))
	activeStyle = lipgloss.NewStyle().Bold(true).Foreground(lipgloss.Color("229"))
)

type mediaLoadedMsg struct {
	items []MediaItem
	err   error
}

type uploadProgressMsg struct {
	mediaID string
	done    int
	total   int
}

type uploadFinishedMsg struct {
	res UploadResult
}

type deleteDoneMsg struct {
	err error
}

type redisEventMsg MediaEvent

type model struct {
	api    *APIClient
	send   func(tea.Msg)
	items  []MediaItem
	cursor int

	uploading     bool
	paused        bool
	uploadPath    string
	uploadMediaID string
	uploadDone    int
	uploadTotal   int
	cancelUpload  context.CancelFunc

	inputMode bool
	input     textinput.Model
	notice    string
	errMsg    string
}

func newModel(api *APIClient) model {
	ti := textinput.New()
	ti.Placeholder = "/path/to/file.mp4"
	ti.Width = 60
	return model{
		api:    api,
		input:  ti,
		notice: "Loading media...",
	}
}

func (m model) Init() tea.Cmd {
	return m.fetchMediaCmd()
}

func (m model) fetchMediaCmd() tea.Cmd {
	return func() tea.Msg {
		items, err := m.api.ListMedia(context.Background())
		return mediaLoadedMsg{items: items, err: err}
	}
}

func (m model) deleteMediaCmd(id string) tea.Cmd {
	return func() tea.Msg {
		return deleteDoneMsg{err: m.api.DeleteMedia(context.Background(), id)}
	}
}

func (m *model) startUpload(path, resumeID string) tea.Cmd {
	ctx, cancel := context.WithCancel(context.Background())
	m.uploading = true
	m.paused = false
	m.uploadPath = path
	m.uploadMediaID = resumeID
	m.cancelUpload = cancel
	m.errMsg = ""
	m.notice = "Uploading " + filepath.Base(cleanPath(path)) + "..."

	api := m.api
	send := m.send
	return func() tea.Msg {
		res := api.UploadFile(ctx, path, resumeID, func(id string, done, total int) {
			if send != nil {
				send(uploadProgressMsg{mediaID: id, done: done, total: total})
			}
		})
		return uploadFinishedMsg{res: res}
	}
}

func (m model) Update(msg tea.Msg) (tea.Model, tea.Cmd) {
	switch msg := msg.(type) {
	case mediaLoadedMsg:
		if msg.err != nil {
			m.errMsg = msg.err.Error()
			return m, nil
		}
		m.items = msg.items
		if m.cursor >= len(m.items) && len(m.items) > 0 {
			m.cursor = len(m.items) - 1
		}
		if m.notice == "Loading media..." {
			m.notice = ""
		}
		return m, nil

	case uploadProgressMsg:
		m.uploadMediaID = msg.mediaID
		m.uploadDone = msg.done
		m.uploadTotal = msg.total
		return m, nil

	case uploadFinishedMsg:
		m.uploading = false
		m.cancelUpload = nil
		if msg.res.Paused {
			m.paused = true
			m.uploadMediaID = msg.res.MediaID
			m.notice = fmt.Sprintf("Paused (%d/%d chunks) — press p to resume", m.uploadDone, m.uploadTotal)
			return m, m.fetchMediaCmd()
		}
		if msg.res.Err != nil {
			m.errMsg = msg.res.Err.Error()
			m.paused = msg.res.MediaID != ""
			m.uploadMediaID = msg.res.MediaID
			return m, m.fetchMediaCmd()
		}
		m.paused = false
		m.uploadPath = ""
		m.uploadMediaID = ""
		m.notice = "Upload queued for processing"
		return m, m.fetchMediaCmd()

	case deleteDoneMsg:
		if msg.err != nil {
			m.errMsg = msg.err.Error()
			return m, nil
		}
		m.notice = "Deleted media"
		return m, m.fetchMediaCmd()

	case redisEventMsg:
		m.notice = fmt.Sprintf("Event: %s (%s)", msg.Event, shortID(msg.MediaID))
		return m, m.fetchMediaCmd()

	case tea.KeyMsg:
		return m.handleKey(msg)
	}
	return m, nil
}

func (m model) handleKey(msg tea.KeyMsg) (tea.Model, tea.Cmd) {
	if m.inputMode {
		switch msg.Type {
		case tea.KeyEsc:
			m.inputMode = false
			m.input.Blur()
			return m, nil
		case tea.KeyEnter:
			path := strings.TrimSpace(m.input.Value())
			m.inputMode = false
			m.input.Blur()
			m.input.SetValue("")
			if path == "" {
				return m, nil
			}
			return m, m.startUpload(path, "")
		}
		var cmd tea.Cmd
		m.input, cmd = m.input.Update(msg)
		return m, cmd
	}

	switch msg.String() {
	case "ctrl+c", "q":
		if m.cancelUpload != nil {
			m.cancelUpload()
		}
		return m, tea.Quit
	case "up", "k":
		if m.cursor > 0 {
			m.cursor--
		}
	case "down", "j":
		if m.cursor < len(m.items)-1 {
			m.cursor++
		}
	case "r":
		m.errMsg = ""
		m.notice = "Refreshing..."
		return m, m.fetchMediaCmd()
	case "u":
		if m.uploading {
			m.notice = "Wait for current upload or press p to pause"
			return m, nil
		}
		m.inputMode = true
		m.errMsg = ""
		m.input.Focus()
		return m, textinput.Blink
	case "p":
		if m.uploading && m.cancelUpload != nil {
			m.cancelUpload()
			m.notice = "Pausing upload..."
			return m, nil
		}
		if m.paused && m.uploadPath != "" {
			return m, m.startUpload(m.uploadPath, m.uploadMediaID)
		}
	case "d":
		if len(m.items) > 0 && m.cursor < len(m.items) {
			m.errMsg = ""
			return m, m.deleteMediaCmd(m.items[m.cursor].ID)
		}
	}
	return m, nil
}

func (m model) View() string {
	var b strings.Builder

	b.WriteString(titleStyle.Render("Media Platform TUI"))
	b.WriteString("  " + dimStyle.Render(m.api.baseURL) + "\n\n")

	if m.inputMode {
		b.WriteString("File path to upload:\n")
		b.WriteString(m.input.View() + "\n")
		b.WriteString(dimStyle.Render("enter: upload  •  esc: cancel") + "\n\n")
	}

	if m.uploading || m.paused {
		state := "Uploading"
		if m.paused {
			state = "Paused"
		}
		pct := 0
		if m.uploadTotal > 0 {
			pct = (m.uploadDone * 100) / m.uploadTotal
		}
		bar := fmt.Sprintf("%s %s [%d/%d chunks • %d%%]", state, filepath.Base(cleanPath(m.uploadPath)), m.uploadDone, m.uploadTotal, pct)
		b.WriteString(warnStyle.Render(bar) + "\n\n")
	}

	if len(m.items) == 0 {
		b.WriteString(dimStyle.Render("No uploaded files yet. Press 'u' to upload a file.") + "\n")
	} else {
		for i, item := range m.items {
			prefix := "  "
			name := fmt.Sprintf("%-32s", truncate(item.OriginalFilename, 32))
			if i == m.cursor {
				prefix = "> "
				name = activeStyle.Render(name)
			}
			line := fmt.Sprintf(
				"%s%s  %-9s  %d/%d chunks  %s",
				prefix,
				name,
				formatBytes(item.TotalSize),
				item.UploadedChunks,
				item.ChunkCount,
				renderStatus(item.Status),
			)
			b.WriteString(line + "\n")
		}
	}

	b.WriteString("\n")
	if m.errMsg != "" {
		b.WriteString(errStyle.Render("Error: "+m.errMsg) + "\n")
	} else if m.notice != "" {
		b.WriteString(dimStyle.Render(m.notice) + "\n")
	}

	b.WriteString(dimStyle.Render("u: upload  •  p: pause/resume  •  d: delete  •  r: refresh  •  ↑/↓: move  •  q: quit") + "\n")
	return b.String()
}

func renderStatus(s string) string {
	switch s {
	case "READY":
		return okStyle.Render(s)
	case "FAILED":
		return errStyle.Render(s)
	default:
		return warnStyle.Render(s)
	}
}

func formatBytes(n int64) string {
	const unit = 1024
	if n < unit {
		return fmt.Sprintf("%d B", n)
	}
	div, exp := int64(unit), 0
	for v := n / unit; v >= unit; v /= unit {
		div *= unit
		exp++
	}
	return fmt.Sprintf("%.1f %ciB", float64(n)/float64(div), "KMGTPE"[exp])
}

func shortID(id string) string {
	if len(id) > 8 {
		return id[:8]
	}
	return id
}

func truncate(s string, maxLen int) string {
	r := []rune(s)
	if len(r) <= maxLen {
		return s
	}
	return string(r[:maxLen-1]) + "…"
}

func envOr(key, fallback string) string {
	if v := os.Getenv(key); v != "" {
		return v
	}
	return fallback
}

func main() {
	apiURL := envOr("API_URL", "http://127.0.0.1:4000")
	redisAddr := envOr("REDIS_ADDR", "127.0.0.1:6379")

	m := newModel(NewAPIClient(apiURL))
	var p *tea.Program
	m.send = func(msg tea.Msg) {
		if p != nil {
			p.Send(msg)
		}
	}

	p = tea.NewProgram(m, tea.WithAltScreen())

	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	go ListenRedisEvents(ctx, redisAddr, p)

	if _, err := p.Run(); err != nil {
		fmt.Fprintf(os.Stderr, "tui error: %v\n", err)
		os.Exit(1)
	}
}
