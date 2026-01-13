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

var audioFormats = []string{"mp3", "m4a", "flac", "opus", "ogg", "wav"}

type promptStep int

const (
	stepNone promptStep = iota
	stepPath
	stepMode
	stepFormat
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

type actionDoneMsg struct {
	notice string
	err    error
}

type redisEventMsg MediaEvent
type redisStatusMsg bool

type model struct {
	api    *APIClient
	send   func(tea.Msg)
	width  int
	height int

	items     []MediaItem
	showList  bool
	cursor    int
	scrollTop int
	redisLive bool

	uploading     bool
	paused        bool
	uploadPath    string
	uploadMediaID string
	uploadOpts    UploadOptions
	uploadDone    int
	uploadTotal   int
	cancelUpload  context.CancelFunc

	transcodingID  string
	transcodingPct float64

	step              promptStep
	input             textinput.Model
	pathSuggestions   []string
	pendingPath       string
	transcodeTargetID string
	wantTranscode     bool
	formatCursor      int
	normalize         bool

	notice string
	errMsg string
}

func newModel(api *APIClient) model {
	ti := textinput.New()
	ti.Prompt = "› "
	ti.PromptStyle = lipgloss.NewStyle().Foreground(colorAccent).Bold(true)
	ti.TextStyle = textStyle
	ti.Width = 60
	return model{
		api:       api,
		width:     100,
		height:    30,
		input:     ti,
		normalize: true,
		notice:    "Loading media library...",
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
		err := m.api.DeleteMedia(context.Background(), id)
		return actionDoneMsg{notice: "Deleted media " + shortID(id), err: err}
	}
}

func (m model) transcodeMediaCmd(id, format string, normalize bool) tea.Cmd {
	return func() tea.Msg {
		err := m.api.TranscodeMedia(context.Background(), id, format, normalize)
		return actionDoneMsg{notice: fmt.Sprintf("Queued transcode (%s) for %s", format, shortID(id)), err: err}
	}
}

func (m *model) startUpload(path, resumeID string, opts UploadOptions) tea.Cmd {
	ctx, cancel := context.WithCancel(context.Background())
	m.uploading = true
	m.paused = false
	m.uploadPath = path
	m.uploadMediaID = resumeID
	m.uploadOpts = opts
	m.cancelUpload = cancel
	m.errMsg = ""
	m.notice = "Uploading " + filepath.Base(cleanPath(path)) + "..."

	api := m.api
	send := m.send
	return func() tea.Msg {
		res := api.UploadFile(ctx, path, resumeID, opts, func(id string, done, total int) {
			if send != nil {
				send(uploadProgressMsg{mediaID: id, done: done, total: total})
			}
		})
		return uploadFinishedMsg{res: res}
	}
}

func (m *model) resetPrompt() {
	m.step = stepNone
	m.pathSuggestions = nil
	m.pendingPath = ""
	m.transcodeTargetID = ""
	m.wantTranscode = false
	m.formatCursor = 0
	m.normalize = true
	m.input.Blur()
	m.input.SetValue("")
}

func (m model) visibleRows() int {
	reserved := 11
	if m.step != stepNone {
		reserved += 8
	}
	if m.uploading || m.paused || m.transcodingID != "" {
		reserved += 4
	}
	return max(5, m.height-reserved)
}

func (m *model) clampScroll() {
	if len(m.items) == 0 {
		m.cursor = 0
		m.scrollTop = 0
		return
	}
	if m.cursor >= len(m.items) {
		m.cursor = len(m.items) - 1
	}
	if m.cursor < 0 {
		m.cursor = 0
	}
	rows := m.visibleRows()
	if m.cursor < m.scrollTop {
		m.scrollTop = m.cursor
	}
	if m.cursor >= m.scrollTop+rows {
		m.scrollTop = m.cursor - rows + 1
	}
}

func (m model) Update(msg tea.Msg) (tea.Model, tea.Cmd) {
	switch msg := msg.(type) {
	case tea.WindowSizeMsg:
		m.width = msg.Width
		m.height = msg.Height
		m.input.Width = max(30, min(80, m.width-18))
		m.clampScroll()
		return m, nil

	case redisStatusMsg:
		m.redisLive = bool(msg)
		return m, nil

	case mediaLoadedMsg:
		if msg.err != nil {
			m.errMsg = msg.err.Error()
			return m, nil
		}
		m.items = msg.items
		m.clampScroll()
		if m.notice == "Loading media library..." {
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
			m.notice = fmt.Sprintf("Upload paused (%d/%d chunks) — press p to resume", m.uploadDone, m.uploadTotal)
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

	case actionDoneMsg:
		if msg.err != nil {
			m.errMsg = msg.err.Error()
			return m, nil
		}
		m.notice = msg.notice
		return m, m.fetchMediaCmd()

	case redisEventMsg:
		switch msg.Event {
		case "processing.progress":
			if pct, ok := msg.Data["percent"].(float64); ok {
				m.transcodingID = msg.MediaID
				m.transcodingPct = pct
				return m, nil
			}
		case "processing.ready", "processing.failed":
			if m.transcodingID == msg.MediaID {
				m.transcodingID = ""
				m.transcodingPct = 0
			}
		}
		m.notice = fmt.Sprintf("%s • %s", msg.Event, shortID(msg.MediaID))
		return m, m.fetchMediaCmd()

	case tea.KeyMsg:
		return m.handleKey(msg)
	}
	return m, nil
}

func (m model) handleKey(msg tea.KeyMsg) (tea.Model, tea.Cmd) {
	switch m.step {
	case stepPath:
		return m.handlePathKey(msg)
	case stepMode:
		return m.handleModeKey(msg)
	case stepFormat:
		return m.handleFormatKey(msg)
	}

	switch msg.String() {
	case "ctrl+c", "q":
		if m.cancelUpload != nil {
			m.cancelUpload()
		}
		return m, tea.Quit
	case "l":
		m.showList = !m.showList
		m.errMsg = ""
		if m.showList {
			return m, m.fetchMediaCmd()
		}
		return m, nil
	case "esc":
		if m.showList {
			m.showList = false
			return m, nil
		}
	case "up", "k":
		if m.showList && m.cursor > 0 {
			m.cursor--
			m.clampScroll()
		}
	case "down", "j":
		if m.showList && m.cursor < len(m.items)-1 {
			m.cursor++
			m.clampScroll()
		}
	case "r":
		m.errMsg = ""
		m.notice = "Refreshing..."
		return m, m.fetchMediaCmd()
	case "u":
		if m.uploading {
			m.notice = "Upload in progress — press p to pause first"
			return m, nil
		}
		m.resetPrompt()
		m.step = stepPath
		m.errMsg = ""
		m.input.Focus()
		return m, textinput.Blink
	case "t":
		if !m.showList || len(m.items) == 0 || m.cursor >= len(m.items) {
			return m, nil
		}
		item := m.items[m.cursor]
		if item.Status != "READY" {
			m.errMsg = "Can only transcode READY files"
			return m, nil
		}
		m.resetPrompt()
		m.step = stepFormat
		m.transcodeTargetID = item.ID
		m.errMsg = ""
		return m, nil
	case "p":
		if m.uploading && m.cancelUpload != nil {
			m.cancelUpload()
			m.notice = "Pausing upload..."
			return m, nil
		}
		if m.paused && m.uploadPath != "" {
			return m, m.startUpload(m.uploadPath, m.uploadMediaID, m.uploadOpts)
		}
	case "d":
		if m.showList && len(m.items) > 0 && m.cursor < len(m.items) {
			m.errMsg = ""
			return m, m.deleteMediaCmd(m.items[m.cursor].ID)
		}
	}
	return m, nil
}

func (m model) handlePathKey(msg tea.KeyMsg) (tea.Model, tea.Cmd) {
	switch msg.Type {
	case tea.KeyEsc:
		m.resetPrompt()
		return m, nil
	case tea.KeyTab:
		completed, matches := completePath(m.input.Value())
		if completed != "" {
			m.input.SetValue(completed)
			m.input.CursorEnd()
		}
		m.pathSuggestions = matches
		m.errMsg = ""
		return m, nil
	case tea.KeyEnter:
		raw := strings.TrimSpace(m.input.Value())
		if raw == "" {
			m.resetPrompt()
			return m, nil
		}
		info, err := os.Stat(cleanPath(raw))
		if err != nil {
			m.errMsg = err.Error()
			return m, nil
		}
		if info.IsDir() {
			m.errMsg = "path is a directory, not a file"
			return m, nil
		}
		m.pendingPath = raw
		m.pathSuggestions = nil
		m.errMsg = ""
		m.input.Blur()
		m.step = stepMode
		return m, nil
	}
	var cmd tea.Cmd
	m.input, cmd = m.input.Update(msg)
	m.pathSuggestions = nil
	return m, cmd
}

func (m model) handleModeKey(msg tea.KeyMsg) (tea.Model, tea.Cmd) {
	switch msg.String() {
	case "esc":
		m.resetPrompt()
	case "left", "right", "h", "l", "tab":
		m.wantTranscode = !m.wantTranscode
	case "n":
		m.wantTranscode = false
	case "y":
		m.wantTranscode = true
	case "enter":
		if !m.wantTranscode {
			path := m.pendingPath
			m.resetPrompt()
			return m, m.startUpload(path, "", UploadOptions{Transcode: false})
		}
		m.step = stepFormat
	}
	return m, nil
}

func (m model) handleFormatKey(msg tea.KeyMsg) (tea.Model, tea.Cmd) {
	switch msg.String() {
	case "esc":
		m.resetPrompt()
	case "left", "h":
		if m.formatCursor > 0 {
			m.formatCursor--
		}
	case "right", "l":
		if m.formatCursor < len(audioFormats)-1 {
			m.formatCursor++
		}
	case "n":
		m.normalize = !m.normalize
	case "enter":
		format := audioFormats[m.formatCursor]
		normalize := m.normalize
		if m.transcodeTargetID != "" {
			id := m.transcodeTargetID
			m.resetPrompt()
			return m, m.transcodeMediaCmd(id, format, normalize)
		}
		path := m.pendingPath
		m.resetPrompt()
		return m, m.startUpload(path, "", UploadOptions{
			Transcode:   true,
			AudioFormat: format,
			Normalize:   normalize,
		})
	}
	return m, nil
}

func (m model) renderHeader(boxWidth int) string {
	left := brandStyle.Render("◈ MEDIA PLATFORM") + "  " + dimStyle.Render(m.api.baseURL)

	var totalBytes int64
	for _, it := range m.items {
		totalBytes += it.TotalSize
	}
	redisPill := dimStyle.Render("○ Redis offline")
	if m.redisLive {
		redisPill = okStyle.Render("● Redis live")
	}
	right := fmt.Sprintf(
		"%s  %s  %s",
		dimStyle.Render(fmt.Sprintf("%d files", len(m.items))),
		dimStyle.Render(formatBytes(totalBytes)),
		redisPill,
	)

	innerWidth := max(20, boxWidth-8)
	gap := max(2, innerWidth-lipgloss.Width(left)-lipgloss.Width(right))
	return headerBoxStyle.Width(boxWidth - 2).Render(left + strings.Repeat(" ", gap) + right)
}

func (m model) renderTransferBanner(boxWidth int) string {
	if m.uploading || m.paused {
		badge := lipgloss.NewStyle().Bold(true).Foreground(colorAccent).Render("↑ UPLOADING")
		if m.paused {
			badge = warnStyle.Render("⏸ PAUSED")
		}
		pct := 0.0
		if m.uploadTotal > 0 {
			pct = (float64(m.uploadDone) / float64(m.uploadTotal)) * 100.0
		}
		name := truncate(filepath.Base(cleanPath(m.uploadPath)), 22)
		chunksText := fmt.Sprintf("(%d/%d chunks)", m.uploadDone, m.uploadTotal)
		used := lipgloss.Width(badge) + len(name) + len(chunksText) + 19
		barWidth := max(10, min(32, (boxWidth-6)-used))
		content := fmt.Sprintf(
			"%s  %s  %s  %s",
			badge,
			textStyle.Bold(true).Render(name),
			renderProgressBar(pct, barWidth),
			dimStyle.Render(chunksText),
		)
		return transferBoxStyle.Width(boxWidth - 2).Render(content)
	}

	if m.transcodingID != "" {
		barWidth := max(14, min(36, boxWidth-42))
		content := fmt.Sprintf(
			"%s  %s  %s",
			warnStyle.Render("◐ TRANSCODING"),
			textStyle.Render(shortID(m.transcodingID)),
			renderProgressBar(m.transcodingPct, barWidth),
		)
		return transferBoxStyle.Width(boxWidth - 2).Render(content)
	}
	return ""
}

func (m model) renderPrompt(boxWidth int) string {
	var b strings.Builder
	switch m.step {
	case stepPath:
		b.WriteString(sectionTitleStyle.Render("Upload File") + "  " + dimStyle.Render("Step 1 of 3") + "\n\n")
		b.WriteString(inputBoxStyle.Width(max(30, boxWidth-12)).Render(m.input.View()) + "\n")
		if len(m.pathSuggestions) > 0 {
			shown := m.pathSuggestions
			if len(shown) > 6 {
				shown = shown[:6]
			}
			b.WriteString(dimStyle.Render("  "+strings.Join(shown, "   ")) + "\n")
		}
		b.WriteString("\n" + renderKeyHint("tab", "complete") + "   " + renderKeyHint("enter", "continue") + "   " + renderKeyHint("esc", "cancel"))

	case stepMode:
		name := filepath.Base(cleanPath(m.pendingPath))
		b.WriteString(sectionTitleStyle.Render("Processing Mode") + "  " + dimStyle.Render("Step 2 of 3 • "+name) + "\n\n")
		lossless := pillIdleStyle.Render("Lossless (keep original)")
		transcode := pillIdleStyle.Render("Transcode (FFmpeg)")
		if !m.wantTranscode {
			lossless = pillActiveStyle.Render("● Lossless (keep original)")
		} else {
			transcode = pillActiveStyle.Render("● Transcode (FFmpeg)")
		}
		b.WriteString(lossless + "   " + transcode + "\n\n")
		b.WriteString(
			renderKeyHint("←/→", "select") + "   " +
				renderKeyHint("enter", "confirm") + "   " +
				renderKeyHint("esc", "cancel"),
		)

	case stepFormat:
		title := sectionTitleStyle.Render("Output Format") + "  " + dimStyle.Render("Step 3 of 3 • audio format (videos → H.264 MP4)")
		if m.transcodeTargetID != "" {
			title = sectionTitleStyle.Render("Transcode Media") + "  " + dimStyle.Render(shortID(m.transcodeTargetID)+" • audio format (videos → MP4)")
		}
		b.WriteString(title + "\n\n")

		var pills []string
		for i, f := range audioFormats {
			if i == m.formatCursor {
				pills = append(pills, pillActiveStyle.Render(strings.ToUpper(f)))
			} else {
				pills = append(pills, pillIdleStyle.Render(f))
			}
		}
		norm := okStyle.Render("Normalize: ON")
		if !m.normalize {
			norm = dimStyle.Render("Normalize: OFF")
		}
		b.WriteString(strings.Join(pills, " ") + "    " + norm + "\n\n")
		b.WriteString(
			renderKeyHint("←/→", "format") + "   " +
				renderKeyHint("n", "toggle normalize") + "   " +
				renderKeyHint("enter", "start") + "   " +
				renderKeyHint("esc", "cancel"),
		)
	}
	return modalStyle.Width(boxWidth - 2).Render(b.String())
}

func (m model) renderTable(boxWidth int) string {
	innerWidth := max(60, boxWidth-6)
	nameCol := max(16, innerWidth-48)

	headerLine := fmt.Sprintf(
		"  %-*s  %9s  %-10s  %6s  %-13s",
		nameCol, "FILENAME", "SIZE", "TYPE", "CHUNKS", "STATUS",
	)
	var rows []string
	rows = append(rows, tableHeaderStyle.Width(innerWidth).Render(headerLine))

	if len(m.items) == 0 {
		empty := lipgloss.NewStyle().
			Width(innerWidth).
			Padding(2, 0).
			Align(lipgloss.Center).
			Foreground(colorMuted).
			Render("No files yet — press " + keyStyle.Render("u") + dimStyle.Render(" to upload your first file"))
		rows = append(rows, empty)
		return panelStyle.Width(boxWidth - 2).Render(strings.Join(rows, "\n"))
	}

	limit := m.visibleRows()
	end := min(len(m.items), m.scrollTop+limit)
	for i := m.scrollTop; i < end; i++ {
		item := m.items[i]
		cursor := "  "
		if i == m.cursor {
			cursor = lipgloss.NewStyle().Foreground(colorAccent).Bold(true).Render("▸ ")
		}

		chunksStr := fmt.Sprintf("%d/%d", item.UploadedChunks, item.ChunkCount)
		rowText := fmt.Sprintf(
			"%s%-*s  %9s  %-10s  %6s  %s",
			cursor,
			nameCol, truncate(item.OriginalFilename, nameCol),
			formatBytes(item.TotalSize),
			truncate(shortMime(item.MimeType), 10),
			chunksStr,
			renderStatusBadge(item.Status),
		)

		if i == m.cursor {
			rowText = selectedRowStyle.Width(innerWidth).Render(rowText)
		} else {
			rowText = textStyle.Width(innerWidth).Render(rowText)
		}
		rows = append(rows, rowText)
	}

	if len(m.items) > limit {
		scrollInfo := dimStyle.Render(fmt.Sprintf("  showing %d–%d of %d", m.scrollTop+1, end, len(m.items)))
		rows = append(rows, scrollInfo)
	}

	return panelStyle.Width(boxWidth - 2).Render(strings.Join(rows, "\n"))
}

func (m model) View() string {
	boxWidth := max(68, m.width-4)
	var sections []string

	sections = append(sections, m.renderHeader(boxWidth))

	if banner := m.renderTransferBanner(boxWidth); banner != "" {
		sections = append(sections, banner)
	}

	if m.step != stepNone {
		sections = append(sections, m.renderPrompt(boxWidth))
	}

	if m.showList {
		sections = append(sections, m.renderTable(boxWidth))
	} else if m.step == stepNone {
		innerWidth := max(60, boxWidth-6)
		home := lipgloss.NewStyle().
			Width(innerWidth).
			Padding(2, 0).
			Align(lipgloss.Center).
			Render(
				textStyle.Bold(true).Render("Ready") + "\n\n" +
					renderKeyHint("u", "upload a file") + "     " + renderKeyHint("l", fmt.Sprintf("view uploaded files (%d)", len(m.items))),
			)
		sections = append(sections, panelStyle.Width(boxWidth-2).Render(home))
	}

	if m.errMsg != "" {
		sections = append(sections, errStyle.Render("  ✕ "+m.errMsg))
	} else if m.notice != "" {
		sections = append(sections, dimStyle.Render("  • "+m.notice))
	}

	var hintList []string
	if m.showList {
		hintList = []string{
			renderKeyHint("u", "upload"),
			renderKeyHint("l", "hide list"),
			renderKeyHint("t", "transcode"),
			renderKeyHint("p", "pause/resume"),
			renderKeyHint("d", "delete"),
			renderKeyHint("r", "refresh"),
			renderKeyHint("↑/↓", "navigate"),
			renderKeyHint("q", "quit"),
		}
	} else {
		hintList = []string{
			renderKeyHint("u", "upload"),
			renderKeyHint("l", "list files"),
			renderKeyHint("p", "pause/resume"),
			renderKeyHint("q", "quit"),
		}
	}
	sections = append(sections, footerStyle.Render(strings.Join(hintList, "   ")))

	return appStyle.Render(strings.Join(sections, "\n"))
}

func shortMime(mimeType string) string {
	if parts := strings.SplitN(mimeType, "/", 2); len(parts) == 2 {
		return parts[1]
	}
	return mimeType
}

func completePath(raw string) (string, []string) {
	cleaned := cleanPath(raw)
	if cleaned == "" {
		if cwd, err := os.Getwd(); err == nil {
			cleaned = cwd + "/"
		}
	}

	dir, prefix := filepath.Dir(cleaned), filepath.Base(cleaned)
	if strings.HasSuffix(cleaned, string(os.PathSeparator)) {
		dir, prefix = cleaned, ""
	}

	entries, err := os.ReadDir(dir)
	if err != nil {
		return raw, nil
	}

	var names []string
	var fulls []string
	for _, e := range entries {
		name := e.Name()
		if !strings.HasPrefix(name, prefix) {
			continue
		}
		if prefix == "" && strings.HasPrefix(name, ".") {
			continue
		}
		full := filepath.Join(dir, name)
		if e.IsDir() {
			name += "/"
			full += "/"
		}
		names = append(names, name)
		fulls = append(fulls, full)
	}

	if len(fulls) == 0 {
		return raw, nil
	}
	if len(fulls) == 1 {
		return fulls[0], nil
	}
	return commonPrefix(fulls), names
}

func commonPrefix(items []string) string {
	prefix := items[0]
	for _, s := range items[1:] {
		for !strings.HasPrefix(s, prefix) && len(prefix) > 0 {
			prefix = prefix[:len(prefix)-1]
		}
	}
	return prefix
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
	if maxLen <= 1 {
		return "…"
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
