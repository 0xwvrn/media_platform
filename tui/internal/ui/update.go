package ui

import (
	"fmt"
	"path/filepath"
	"strings"

	"github.com/charmbracelet/bubbles/textinput"
	tea "github.com/charmbracelet/bubbletea"

	"media-platform/tui/internal/api"
	"media-platform/tui/internal/paths"
)

func (m Model) Update(msg tea.Msg) (tea.Model, tea.Cmd) {
	switch msg := msg.(type) {
	case tea.WindowSizeMsg:
		m.width = msg.Width
		m.height = msg.Height
		m.input.Width = max(30, min(80, m.width-18))
		m.clampScroll()
		return m, nil

	case RedisStatusMsg:
		m.redisLive = bool(msg)
		return m, nil

	case mediaLoadedMsg:
		if msg.err != nil {
			m.errMsg = msg.err.Error()
			return m, nil
		}
		m.items = msg.items
		m.clampScroll()
		if m.notice == "Loading library..." {
			m.notice = ""
		}
		return m, nil

	case uploadProgressMsg:
		if u := m.findUpload(msg.uploadID); u != nil {
			u.mediaID = msg.mediaID
			u.done = msg.done
			u.total = msg.total
		}
		return m, nil

	case uploadFinishedMsg:
		u := m.findUpload(msg.uploadID)
		if u != nil {
			u.cancel = nil
		}
		if msg.res.Paused {
			if u != nil {
				u.paused = true
				u.mediaID = msg.res.MediaID
				m.notice = fmt.Sprintf("Paused %s (%d/%d chunks) — press p to resume", filepath.Base(u.path), u.done, u.total)
			}
			return m, m.fetchMediaCmd()
		}
		if msg.res.Err != nil {
			m.errMsg = msg.res.Err.Error()
			if u != nil && msg.res.MediaID != "" {
				u.paused = true
				u.mediaID = msg.res.MediaID
			} else {
				m.removeUpload(msg.uploadID)
			}
			return m, m.fetchMediaCmd()
		}
		m.notice = "Upload queued for processing"
		if u != nil {
			m.notice = fmt.Sprintf("Queued %s for Discord upload", filepath.Base(u.path))
			m.removeUpload(msg.uploadID)
		}
		return m, m.fetchMediaCmd()

	case downloadProgressMsg:
		if d := m.findDownload(msg.downloadID); d != nil {
			d.written = msg.written
			if msg.total > 0 {
				d.total = msg.total
			}
		}
		return m, nil

	case downloadFinishedMsg:
		m.removeDownload(msg.downloadID)
		if msg.res.Err != nil {
			m.errMsg = msg.res.Err.Error()
			return m, nil
		}
		m.notice = fmt.Sprintf("Saved %s (%s)", msg.res.Path, formatBytes(msg.res.Bytes))
		return m, nil

	case actionDoneMsg:
		if msg.err != nil {
			m.errMsg = msg.err.Error()
			return m, nil
		}
		m.notice = msg.notice
		return m, m.fetchMediaCmd()

	case RedisEventMsg:
		name := m.mediaName(msg.MediaID)
		switch msg.Event {
		case "processing.progress":
			if pct, ok := msg.Data["percent"].(float64); ok {
				m.workerProgress[msg.MediaID] = workerStage{stage: "CONVERT", percent: pct}
				return m, nil
			}
		case "processing.discord_upload":
			if pct, ok := msg.Data["percent"].(float64); ok {
				m.workerProgress[msg.MediaID] = workerStage{stage: "DISCORD", percent: pct}
				return m, nil
			}
		case "processing.done":
			delete(m.workerProgress, msg.MediaID)
			m.notice = "Finished " + name
			return m, m.fetchMediaCmd()
		case "processing.failed":
			delete(m.workerProgress, msg.MediaID)
			m.errMsg = "Failed to process " + name
			return m, m.fetchMediaCmd()
		case "processing.retrying":
			m.notice = "Retrying " + name + "..."
			return m, m.fetchMediaCmd()
		case "processing.started", "upload.queued", "transcode.queued", "media.deleted":
			return m, m.fetchMediaCmd()
		}
		return m, nil

	case tea.KeyMsg:
		return m.handleKey(msg)
	}
	return m, nil
}

func (m Model) handleKey(msg tea.KeyMsg) (tea.Model, tea.Cmd) {
	switch m.step {
	case stepPath:
		return m.handlePathKey(msg)
	case stepMode:
		return m.handleModeKey(msg)
	case stepFormat:
		return m.handleFormatKey(msg)
	case stepDownload:
		return m.handleDownloadKey(msg)
	}

	switch msg.String() {
	case "ctrl+c", "q":
		for _, u := range m.uploads {
			if u.cancel != nil {
				u.cancel()
			}
		}
		for _, d := range m.downloads {
			if d.cancel != nil {
				d.cancel()
			}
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
		m.resetPrompt()
		m.step = stepPath
		m.errMsg = ""
		m.input.Focus()
		return m, textinput.Blink
	case "s", "enter":
		if !m.showList || len(m.items) == 0 || m.cursor >= len(m.items) {
			return m, nil
		}
		item := m.items[m.cursor]
		if item.Status != "DONE" {
			m.errMsg = "Can only download DONE files"
			return m, nil
		}
		m.resetPrompt()
		m.step = stepDownload
		m.downloadTarget = &item
		m.errMsg = ""
		m.input.SetValue(paths.DefaultDownloadPath(item.OriginalFilename))
		m.input.CursorEnd()
		m.input.Focus()
		return m, textinput.Blink
	case "t":
		if !m.showList || len(m.items) == 0 || m.cursor >= len(m.items) {
			return m, nil
		}
		item := m.items[m.cursor]
		if item.Status != "DONE" {
			m.errMsg = "Can only transcode DONE files"
			return m, nil
		}
		m.resetPrompt()
		m.step = stepFormat
		m.transcodeTargetID = item.ID
		m.errMsg = ""
		return m, nil
	case "p":
		pausedAny := false
		for _, u := range m.uploads {
			if !u.paused && u.cancel != nil {
				u.cancel()
				pausedAny = true
			}
		}
		if pausedAny {
			m.notice = "Pausing active uploads..."
			return m, nil
		}
		var resumeCmds []tea.Cmd
		for _, u := range m.uploads {
			if u.paused {
				resumeCmds = append(resumeCmds, m.launchUpload(u))
			}
		}
		if len(resumeCmds) > 0 {
			m.errMsg = ""
			m.notice = fmt.Sprintf("Resuming %d upload(s)...", len(resumeCmds))
			return m, tea.Batch(resumeCmds...)
		}
	case "d":
		if m.showList && len(m.items) > 0 && m.cursor < len(m.items) {
			m.errMsg = ""
			return m, m.deleteMediaCmd(m.items[m.cursor].ID)
		}
	}
	return m, nil
}

func (m Model) handlePathKey(msg tea.KeyMsg) (tea.Model, tea.Cmd) {
	switch msg.Type {
	case tea.KeyEsc:
		m.resetPrompt()
		return m, nil
	case tea.KeyTab:
		completed, matches := paths.CompleteInput(m.input.Value())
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
		resolved, err := paths.Resolve(raw)
		if err != nil {
			m.errMsg = err.Error()
			return m, nil
		}
		m.pendingPaths = resolved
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

func (m Model) handleModeKey(msg tea.KeyMsg) (tea.Model, tea.Cmd) {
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
			filePaths := m.pendingPaths
			m.resetPrompt()
			return m, m.startUploads(filePaths, api.UploadOptions{Transcode: false})
		}
		m.step = stepFormat
	}
	return m, nil
}

func (m Model) handleDownloadKey(msg tea.KeyMsg) (tea.Model, tea.Cmd) {
	switch msg.Type {
	case tea.KeyEsc:
		m.resetPrompt()
		return m, nil
	case tea.KeyTab:
		completed, matches := paths.CompleteInput(m.input.Value())
		if completed != "" {
			m.input.SetValue(completed)
			m.input.CursorEnd()
		}
		m.pathSuggestions = matches
		m.errMsg = ""
		return m, nil
	case tea.KeyEnter:
		if m.downloadTarget == nil {
			m.resetPrompt()
			return m, nil
		}
		dest, err := paths.ResolveSavePath(m.input.Value(), m.downloadTarget.OriginalFilename)
		if err != nil {
			m.errMsg = err.Error()
			return m, nil
		}
		item := *m.downloadTarget
		m.resetPrompt()
		return m, m.startDownload(item, dest)
	}
	var cmd tea.Cmd
	m.input, cmd = m.input.Update(msg)
	m.pathSuggestions = nil
	return m, cmd
}

func (m Model) handleFormatKey(msg tea.KeyMsg) (tea.Model, tea.Cmd) {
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
		filePaths := m.pendingPaths
		m.resetPrompt()
		return m, m.startUploads(filePaths, api.UploadOptions{
			Transcode:   true,
			AudioFormat: format,
			Normalize:   normalize,
		})
	}
	return m, nil
}
