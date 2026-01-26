package ui

import (
	"fmt"
	"strings"

	"github.com/charmbracelet/lipgloss"
)

const (
	colorCream = lipgloss.Color("#E6DFCE")
	colorSand  = lipgloss.Color("#C4B396")
	colorMuted = lipgloss.Color("#8C8272")
	colorRule  = lipgloss.Color("#524C42")
	colorInk   = lipgloss.Color("#181614")
	colorWarn  = lipgloss.Color("#D4A373")
	colorErr   = lipgloss.Color("#C97B63")
)

var (
	titleStyle   = lipgloss.NewStyle().Bold(true).Foreground(colorCream)
	sectionStyle = lipgloss.NewStyle().Bold(true).Foreground(colorCream)
	labelStyle   = lipgloss.NewStyle().Foreground(colorMuted)
	valueStyle   = lipgloss.NewStyle().Foreground(colorCream)
	accentStyle  = lipgloss.NewStyle().Foreground(colorSand)
	ruleStyle    = lipgloss.NewStyle().Foreground(colorRule)
	warnStyle    = lipgloss.NewStyle().Foreground(colorWarn)
	errStyle     = lipgloss.NewStyle().Bold(true).Foreground(colorErr)

	selectedRowStyle = lipgloss.NewStyle().
				Background(colorCream).
				Foreground(colorInk).
				Bold(true)

	pillActiveStyle = lipgloss.NewStyle().
			Bold(true).
			Background(colorCream).
			Foreground(colorInk).
			Padding(0, 1)

	pillIdleStyle = lipgloss.NewStyle().
			Foreground(colorMuted).
			Padding(0, 1)

	footerBarStyle = lipgloss.NewStyle().
			Background(colorCream).
			Foreground(colorInk).
			Padding(0, 2)
)

func renderRule(width int) string {
	return ruleStyle.Render(strings.Repeat("─", max(20, width)))
}

func renderStatusBadge(status string) string {
	switch status {
	case "DONE":
		return accentStyle.Render("● DONE")
	case "PROCESSING":
		return warnStyle.Render("◐ WORKING")
	case "UPLOADING":
		return valueStyle.Render("↑ UPLOADING")
	case "FAILED":
		return errStyle.Render("✕ FAILED")
	default:
		return labelStyle.Render("○ " + status)
	}
}

func renderProgressBar(pct float64, width int) string {
	if width < 10 {
		width = 10
	}
	if pct < 0 {
		pct = 0
	}
	if pct > 100 {
		pct = 100
	}
	filled := int((pct / 100.0) * float64(width))
	if filled > width {
		filled = width
	}
	track := accentStyle.Render(strings.Repeat("█", filled)) +
		ruleStyle.Render(strings.Repeat("·", width-filled))
	return fmt.Sprintf("[%s] %5.1f%%", track, pct)
}
