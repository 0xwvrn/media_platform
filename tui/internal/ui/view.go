package ui

import (
	"fmt"
	"path/filepath"
	"slices"
	"strings"

	"github.com/charmbracelet/lipgloss"

	"media-platform/tui/internal/paths"
)

func (m Model) View() string {
	w := min(80, max(64, m.width-6))
	var blocks []string

	blocks = append(blocks, lipgloss.NewStyle().Width(w).Align(lipgloss.Center).Render(titleStyle.Render("MEDIA PLATFORM")))
	blocks = append(blocks, "")

	if bars := m.renderTransfers(w); bars != "" {
		blocks = append(blocks, bars)
		blocks = append(blocks, "")
	}

	blocks = append(blocks, renderRule(w))

	if m.step != stepNone {
		blocks = append(blocks, m.renderPrompt(w))
	} else if m.showList {
		blocks = append(blocks, m.renderTable(w))
	} else {
		blocks = append(blocks, m.renderOverview(w))
	}

	blocks = append(blocks, renderRule(w))
	blocks = append(blocks, m.renderStatusLine(w))
	blocks = append(blocks, "")
	blocks = append(blocks, m.renderFooter(w))

	content := lipgloss.NewStyle().Width(w).Render(strings.Join(blocks, "\n"))
	return lipgloss.Place(
		max(w+4, m.width),
		max(18, m.height),
		lipgloss.Center,
		lipgloss.Center,
		content,
	)
}

func (m Model) renderTransfers(w int) string {
	var lines []string
	barWidth := max(16, w-44)
	metaMax := max(12, w-barWidth-23)

	for _, u := range m.uploads {
		tag := "Upload:  "
		if u.paused {
			tag = "Paused:  "
		}
		pct := 0.0
		if u.total > 0 {
			pct = (float64(u.done) / float64(u.total)) * 100.0
		}
		meta := truncate(fmt.Sprintf("(%s • %d/%d)", filepath.Base(paths.Clean(u.path)), u.done, u.total), metaMax)
		lines = append(lines, fmt.Sprintf(
			"%s %s %s",
			valueStyle.Bold(true).Render(tag),
			renderProgressBar(pct, barWidth),
			labelStyle.Render(meta),
		))
	}

	for _, d := range m.downloads {
		pct := 0.0
		if d.total > 0 {
			pct = (float64(d.written) / float64(d.total)) * 100.0
		}
		meta := truncate(fmt.Sprintf("(%s • %s)", d.filename, formatBytes(d.written)), metaMax)
		lines = append(lines, fmt.Sprintf(
			"%s %s %s",
			valueStyle.Bold(true).Render("Download:"),
			renderProgressBar(pct, barWidth),
			labelStyle.Render(meta),
		))
	}

	if len(m.workerProgress) > 0 {
		ids := make([]string, 0, len(m.workerProgress))
		for id := range m.workerProgress {
			ids = append(ids, id)
		}
		slices.Sort(ids)

		for _, id := range ids {
			st := m.workerProgress[id]
			tag := "Convert: "
			if st.stage == "DISCORD" {
				tag = "Discord: "
			}
			meta := truncate(fmt.Sprintf("(%s)", m.mediaName(id)), metaMax)
			lines = append(lines, fmt.Sprintf(
				"%s %s %s",
				valueStyle.Bold(true).Render(tag),
				renderProgressBar(st.percent, barWidth),
				labelStyle.Render(meta),
			))
		}
	}

	return strings.Join(lines, "\n")
}

func (m Model) renderOverview(w int) string {
	var totalBytes int64
	doneCount := 0
	workingCount := 0
	failCount := 0
	for _, it := range m.items {
		totalBytes += it.TotalSize
		switch it.Status {
		case "DONE":
			doneCount++
		case "PROCESSING", "UPLOADING":
			workingCount++
		case "FAILED":
			failCount++
		}
	}

	uploadSummary := "None"
	uploadStyle := labelStyle
	if len(m.uploads) > 0 {
		paused := 0
		for _, u := range m.uploads {
			if u.paused {
				paused++
			}
		}
		if paused == len(m.uploads) {
			uploadSummary = fmt.Sprintf("%d paused", paused)
			uploadStyle = warnStyle
		} else {
			uploadSummary = fmt.Sprintf("%d active", len(m.uploads)-paused)
			uploadStyle = accentStyle
		}
	}

	downloadSummary := "None"
	downloadStyle := labelStyle
	if len(m.downloads) > 0 {
		downloadSummary = fmt.Sprintf("%d active", len(m.downloads))
		downloadStyle = accentStyle
	}

	stateSummary := "Idle"
	stateStyle := accentStyle
	if !m.redisLive {
		stateSummary = "Offline"
		stateStyle = errStyle
	} else if workingCount > 0 {
		stateSummary = fmt.Sprintf("%d working", workingCount)
		stateStyle = warnStyle
	} else if failCount > 0 {
		stateSummary = fmt.Sprintf("%d failed", failCount)
		stateStyle = errStyle
	}

	colWidth := (w - 4) / 2
	left := strings.Join([]string{
		sectionStyle.Render("LIBRARY"),
		kvLine("Files:", fmt.Sprintf("%d", len(m.items)), colWidth, valueStyle),
		kvLine("Total Size:", formatBytes(totalBytes), colWidth, valueStyle),
		kvLine("Done:", fmt.Sprintf("%d", doneCount), colWidth, accentStyle),
	}, "\n")

	right := strings.Join([]string{
		sectionStyle.Render("ACTIVITY"),
		kvLine("Uploads:", uploadSummary, colWidth, uploadStyle),
		kvLine("Downloads:", downloadSummary, colWidth, downloadStyle),
		kvLine("Status:", stateSummary, colWidth, stateStyle),
	}, "\n")

	leftBlock := lipgloss.NewStyle().Width(colWidth).Render(left)
	rightBlock := lipgloss.NewStyle().Width(colWidth).Render(right)
	return lipgloss.JoinHorizontal(lipgloss.Top, leftBlock, "    ", rightBlock)
}

func (m Model) renderPrompt(w int) string {
	var lines []string
	switch m.step {
	case stepPath:
		lines = append(lines, sectionStyle.Render("UPLOAD"))
		lines = append(lines, "")
		lines = append(lines, labelStyle.Render("Path: ")+m.input.View())
		if len(m.pathSuggestions) > 0 {
			shown := m.pathSuggestions
			if len(shown) > 6 {
				shown = shown[:6]
			}
			lines = append(lines, labelStyle.Render("      "+strings.Join(shown, "   ")))
		} else {
			lines = append(lines, labelStyle.Render("      file path, folder, or comma-separated paths"))
		}

	case stepMode:
		summary := fmt.Sprintf("%d files", len(m.pendingPaths))
		if len(m.pendingPaths) == 1 {
			summary = filepath.Base(paths.Clean(m.pendingPaths[0]))
		}
		lines = append(lines, sectionStyle.Render("CONVERT BEFORE UPLOADING?")+"  "+labelStyle.Render("("+summary+")"))
		lines = append(lines, "")
		keep := pillIdleStyle.Render("KEEP ORIGINAL")
		convert := pillIdleStyle.Render("CONVERT")
		if !m.wantTranscode {
			keep = pillActiveStyle.Render("KEEP ORIGINAL")
		} else {
			convert = pillActiveStyle.Render("CONVERT")
		}
		lines = append(lines, keep+"   "+convert)

	case stepDownload:
		sub := ""
		if m.downloadTarget != nil {
			sub = fmt.Sprintf("(%s • %s)", m.downloadTarget.OriginalFilename, formatBytes(m.downloadTarget.TotalSize))
		}
		lines = append(lines, sectionStyle.Render("DOWNLOAD FILE")+"  "+labelStyle.Render(sub))
		lines = append(lines, "")
		lines = append(lines, labelStyle.Render("Save to: ")+m.input.View())
		if len(m.pathSuggestions) > 0 {
			shown := m.pathSuggestions
			if len(shown) > 6 {
				shown = shown[:6]
			}
			lines = append(lines, labelStyle.Render("         "+strings.Join(shown, "   ")))
		} else {
			lines = append(lines, labelStyle.Render("         file path or destination folder"))
		}

	case stepFormat:
		title := sectionStyle.Render("CHOOSE FORMAT")
		if m.transcodeTargetID != "" {
			title += "  " + labelStyle.Render("("+m.mediaName(m.transcodeTargetID)+")")
		}
		lines = append(lines, title)
		lines = append(lines, "")

		var pills []string
		for i, f := range audioFormats {
			if i == m.formatCursor {
				pills = append(pills, pillActiveStyle.Render(strings.ToUpper(f)))
			} else {
				pills = append(pills, pillIdleStyle.Render(f))
			}
		}
		norm := accentStyle.Render("ON")
		if !m.normalize {
			norm = labelStyle.Render("OFF")
		}
		lines = append(lines, labelStyle.Render("Format:    ")+strings.Join(pills, " "))
		lines = append(lines, labelStyle.Render("Normalize: ")+norm+labelStyle.Render("  (videos convert to MP4)"))
	}
	return strings.Join(lines, "\n")
}

func (m Model) renderTable(w int) string {
	nameCol := max(18, w-35)
	var rows []string

	rows = append(rows, sectionStyle.Render(fmt.Sprintf("FILES  (%d)", len(m.items))))
	header := fmt.Sprintf("  %s  %9s  %6s  %-11s", padRight("NAME", nameCol), "SIZE", "PARTS", "STATUS")
	rows = append(rows, labelStyle.Render(header))

	if len(m.items) == 0 {
		rows = append(rows, "")
		rows = append(rows, labelStyle.Render("  No files yet — press [u] to upload."))
		return strings.Join(rows, "\n")
	}

	limit := m.visibleRows()
	end := min(len(m.items), m.scrollTop+limit)
	for i := m.scrollTop; i < end; i++ {
		item := m.items[i]
		name := padRight(item.OriginalFilename, nameCol)
		parts := fmt.Sprintf("%d/%d", item.UploadedChunks, item.ChunkCount)
		if i == m.cursor {
			statusText := item.Status
			if statusText == "PROCESSING" {
				statusText = "WORKING"
			}
			line := fmt.Sprintf(
				"▸ %s  %9s  %6s  %-11s",
				name,
				formatBytes(item.TotalSize),
				parts,
				statusText,
			)
			rows = append(rows, selectedRowStyle.Width(w).Render(line))
			continue
		}

		line := fmt.Sprintf(
			"  %s  %9s  %6s  %s",
			name,
			formatBytes(item.TotalSize),
			parts,
			renderStatusBadge(item.Status),
		)
		rows = append(rows, valueStyle.Render(line))
	}

	if len(m.items) > limit {
		rows = append(rows, labelStyle.Render(fmt.Sprintf("  showing %d–%d of %d", m.scrollTop+1, end, len(m.items))))
	}
	return strings.Join(rows, "\n")
}

func (m Model) renderStatusLine(w int) string {
	if m.errMsg != "" {
		return errStyle.Render("Error: " + truncate(m.errMsg, w-8))
	}
	if m.notice != "" {
		return labelStyle.Render(truncate(m.notice, w))
	}
	if m.showList {
		return labelStyle.Render("Select a file with ↑/↓, press Enter to download.")
	}
	return labelStyle.Render("Press [u] to upload or [l] to browse your files.")
}

func (m Model) renderFooter(w int) string {
	var text string
	switch m.step {
	case stepPath:
		text = "[tab] Complete   [enter] Next   [esc] Cancel"
	case stepMode:
		text = "[←/→] Choose   [enter] Confirm   [esc] Cancel"
	case stepFormat:
		text = "[←/→] Format   [n] Normalize   [enter] Start   [esc] Cancel"
	case stepDownload:
		text = "[tab] Complete   [enter] Save   [esc] Cancel"
	default:
		if m.showList {
			text = "[enter] Download  [t] Convert  [d] Delete  [u] Upload  [l] Back  [q] Quit"
		} else if len(m.uploads) > 0 {
			text = fmt.Sprintf("[u] Upload   [l] Files (%d)   [p] Pause/Resume   [q] Quit", len(m.items))
		} else {
			text = fmt.Sprintf("[u] Upload   [l] Files (%d)   [q] Quit", len(m.items))
		}
	}
	return lipgloss.NewStyle().Width(w).Align(lipgloss.Center).Render(footerBarStyle.Render(text))
}

func kvLine(label, value string, width int, valStyle lipgloss.Style) string {
	gap := max(2, width-lipgloss.Width(label)-lipgloss.Width(value))
	return labelStyle.Render(label) + strings.Repeat(" ", gap) + valStyle.Render(value)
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

func truncate(s string, maxWidth int) string {
	if lipgloss.Width(s) <= maxWidth {
		return s
	}
	if maxWidth <= 1 {
		return "…"
	}
	var out []rune
	width := 0
	for _, r := range s {
		rw := lipgloss.Width(string(r))
		if width+rw > maxWidth-1 {
			break
		}
		out = append(out, r)
		width += rw
	}
	return string(out) + "…"
}

func padRight(s string, width int) string {
	s = truncate(s, width)
	pad := width - lipgloss.Width(s)
	if pad > 0 {
		return s + strings.Repeat(" ", pad)
	}
	return s
}
