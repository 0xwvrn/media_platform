package ui

import (
	"context"
	"fmt"
	"path/filepath"

	"github.com/charmbracelet/bubbles/textinput"
	tea "github.com/charmbracelet/bubbletea"
	"github.com/charmbracelet/lipgloss"

	"media-platform/tui/internal/api"
	"media-platform/tui/internal/events"
	"media-platform/tui/internal/paths"
)

var audioFormats = []string{"mp3", "m4a", "flac", "opus", "ogg", "wav"}

type promptStep int

const (
	stepNone promptStep = iota
	stepPath
	stepMode
	stepFormat
	stepDownload
)

type mediaLoadedMsg struct {
	items []api.MediaItem
	err   error
}

type uploadProgressMsg struct {
	uploadID int
	mediaID  string
	done     int
	total    int
}

type uploadFinishedMsg struct {
	uploadID int
	res      api.UploadResult
}

type downloadProgressMsg struct {
	downloadID int
	written    int64
	total      int64
}

type downloadFinishedMsg struct {
	downloadID int
	res        api.DownloadResult
}

type actionDoneMsg struct {
	notice string
	err    error
}

type RedisEventMsg events.MediaEvent
type RedisStatusMsg bool

type activeUpload struct {
	id      int
	path    string
	mediaID string
	opts    api.UploadOptions
	done    int
	total   int
	paused  bool
	cancel  context.CancelFunc
}

type activeDownload struct {
	id       int
	mediaID  string
	filename string
	destPath string
	written  int64
	total    int64
	cancel   context.CancelFunc
}

type workerStage struct {
	stage   string
	percent float64
}

type Model struct {
	api    *api.Client
	send   func(tea.Msg)
	width  int
	height int

	items     []api.MediaItem
	showList  bool
	cursor    int
	scrollTop int
	redisLive bool

	nextUploadID   int
	uploads        []*activeUpload
	nextDownloadID int
	downloads      []*activeDownload
	workerProgress map[string]workerStage

	step              promptStep
	input             textinput.Model
	pathSuggestions   []string
	pendingPaths      []string
	downloadTarget    *api.MediaItem
	transcodeTargetID string
	wantTranscode     bool
	formatCursor      int
	normalize         bool

	notice string
	errMsg string
}

func NewModel(client *api.Client, send func(tea.Msg)) Model {
	ti := textinput.New()
	ti.Prompt = "> "
	ti.PromptStyle = accentStyle.Bold(true)
	ti.TextStyle = valueStyle
	ti.Cursor.Style = lipgloss.NewStyle().Foreground(colorCream)
	ti.Width = 56
	return Model{
		api:            client,
		send:           send,
		width:          100,
		height:         30,
		workerProgress: make(map[string]workerStage),
		input:          ti,
		normalize:      true,
		notice:         "Loading library...",
	}
}

func (m Model) Init() tea.Cmd {
	return m.fetchMediaCmd()
}

func (m Model) fetchMediaCmd() tea.Cmd {
	return func() tea.Msg {
		items, err := m.api.ListMedia(context.Background())
		return mediaLoadedMsg{items: items, err: err}
	}
}

func (m Model) mediaName(id string) string {
	for _, it := range m.items {
		if it.ID == id {
			return it.OriginalFilename
		}
	}
	for _, u := range m.uploads {
		if u.mediaID == id {
			return filepath.Base(paths.Clean(u.path))
		}
	}
	return shortID(id)
}

func (m Model) deleteMediaCmd(id string) tea.Cmd {
	name := m.mediaName(id)
	return func() tea.Msg {
		err := m.api.DeleteMedia(context.Background(), id)
		return actionDoneMsg{notice: "Deleted " + name, err: err}
	}
}

func (m Model) transcodeMediaCmd(id, format string, normalize bool) tea.Cmd {
	name := m.mediaName(id)
	return func() tea.Msg {
		err := m.api.TranscodeMedia(context.Background(), id, format, normalize)
		return actionDoneMsg{notice: fmt.Sprintf("Converting %s to %s...", name, format), err: err}
	}
}

func (m *Model) findUpload(id int) *activeUpload {
	for _, u := range m.uploads {
		if u.id == id {
			return u
		}
	}
	return nil
}

func (m *Model) removeUpload(id int) {
	for i, u := range m.uploads {
		if u.id == id {
			m.uploads = append(m.uploads[:i], m.uploads[i+1:]...)
			return
		}
	}
}

func (m *Model) launchUpload(u *activeUpload) tea.Cmd {
	ctx, cancel := context.WithCancel(context.Background())
	u.paused = false
	u.cancel = cancel

	client := m.api
	send := m.send
	uploadID := u.id
	path := u.path
	resumeID := u.mediaID
	opts := u.opts

	return func() tea.Msg {
		res := client.UploadFile(ctx, path, resumeID, opts, func(mediaID string, done, total int) {
			if send != nil {
				send(uploadProgressMsg{uploadID: uploadID, mediaID: mediaID, done: done, total: total})
			}
		})
		return uploadFinishedMsg{uploadID: uploadID, res: res}
	}
}

func (m *Model) startUploads(filePaths []string, opts api.UploadOptions) tea.Cmd {
	var cmds []tea.Cmd
	for _, path := range filePaths {
		m.nextUploadID++
		u := &activeUpload{
			id:   m.nextUploadID,
			path: path,
			opts: opts,
		}
		m.uploads = append(m.uploads, u)
		cmds = append(cmds, m.launchUpload(u))
	}
	m.errMsg = ""
	if len(filePaths) == 1 {
		m.notice = "Uploading " + filepath.Base(paths.Clean(filePaths[0])) + "..."
	} else {
		m.notice = fmt.Sprintf("Uploading %d files simultaneously...", len(filePaths))
	}
	return tea.Batch(cmds...)
}

func (m *Model) findDownload(id int) *activeDownload {
	for _, d := range m.downloads {
		if d.id == id {
			return d
		}
	}
	return nil
}

func (m *Model) removeDownload(id int) {
	for i, d := range m.downloads {
		if d.id == id {
			m.downloads = append(m.downloads[:i], m.downloads[i+1:]...)
			return
		}
	}
}

func (m *Model) startDownload(item api.MediaItem, destPath string) tea.Cmd {
	ctx, cancel := context.WithCancel(context.Background())
	m.nextDownloadID++
	d := &activeDownload{
		id:       m.nextDownloadID,
		mediaID:  item.ID,
		filename: item.OriginalFilename,
		destPath: destPath,
		total:    item.TotalSize,
		cancel:   cancel,
	}
	m.downloads = append(m.downloads, d)
	m.errMsg = ""
	m.notice = "Downloading " + item.OriginalFilename + "..."

	client := m.api
	send := m.send
	downloadID := d.id
	mediaID := item.ID

	return func() tea.Msg {
		res := client.DownloadFile(ctx, mediaID, destPath, func(written, total int64) {
			if send != nil {
				send(downloadProgressMsg{downloadID: downloadID, written: written, total: total})
			}
		})
		return downloadFinishedMsg{downloadID: downloadID, res: res}
	}
}

func (m *Model) resetPrompt() {
	m.step = stepNone
	m.pathSuggestions = nil
	m.pendingPaths = nil
	m.downloadTarget = nil
	m.transcodeTargetID = ""
	m.wantTranscode = false
	m.formatCursor = 0
	m.normalize = true
	m.input.Blur()
	m.input.SetValue("")
}

func (m Model) visibleRows() int {
	reserved := 11
	if m.step != stepNone {
		reserved += 8
	}
	if bannerLines := len(m.uploads) + len(m.downloads) + len(m.workerProgress); bannerLines > 0 {
		reserved += bannerLines + 3
	}
	return max(5, m.height-reserved)
}

func (m *Model) clampScroll() {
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
