package main

import (
	"fmt"
	"strings"

	"github.com/charmbracelet/lipgloss"
)

const (
	colorAccent   = lipgloss.Color("#38BDF8") // sky cyan
	colorAccent2  = lipgloss.Color("#818CF8") // indigo
	colorGreen    = lipgloss.Color("#34D399") // emerald
	colorAmber    = lipgloss.Color("#FBBF24") // amber
	colorRed      = lipgloss.Color("#F87171") // rose
	colorText     = lipgloss.Color("#E2E8F0") // slate 200
	colorMuted    = lipgloss.Color("#64748B") // slate 500
	colorBorder   = lipgloss.Color("#334155") // slate 700
	colorRowBg    = lipgloss.Color("#1E293B") // slate 800
	colorDarkText = lipgloss.Color("#0F172A") // slate 900
)

var (
	appStyle = lipgloss.NewStyle().Padding(1, 2)

	headerBoxStyle = lipgloss.NewStyle().
			Border(lipgloss.RoundedBorder()).
			BorderForeground(colorBorder).
			Padding(0, 2)

	panelStyle = lipgloss.NewStyle().
			Border(lipgloss.RoundedBorder()).
			BorderForeground(colorBorder).
			Padding(0, 1)

	modalStyle = lipgloss.NewStyle().
			Border(lipgloss.RoundedBorder()).
			BorderForeground(colorAccent).
			Padding(1, 2)

	transferBoxStyle = lipgloss.NewStyle().
				Border(lipgloss.RoundedBorder()).
				BorderForeground(colorAccent2).
				Padding(0, 2)

	brandStyle = lipgloss.NewStyle().
			Bold(true).
			Foreground(colorDarkText).
			Background(colorAccent).
			Padding(0, 1)

	sectionTitleStyle = lipgloss.NewStyle().Bold(true).Foreground(colorAccent)
	textStyle         = lipgloss.NewStyle().Foreground(colorText)
	dimStyle          = lipgloss.NewStyle().Foreground(colorMuted)
	okStyle           = lipgloss.NewStyle().Bold(true).Foreground(colorGreen)
	warnStyle         = lipgloss.NewStyle().Bold(true).Foreground(colorAmber)
	errStyle          = lipgloss.NewStyle().Bold(true).Foreground(colorRed)

	tableHeaderStyle = lipgloss.NewStyle().
				Bold(true).
				Foreground(colorMuted).
				Border(lipgloss.NormalBorder(), false, false, true, false).
				BorderForeground(colorBorder)

	selectedRowStyle = lipgloss.NewStyle().
				Background(colorRowBg).
				Foreground(colorText).
				Bold(true)

	pillActiveStyle = lipgloss.NewStyle().
			Bold(true).
			Foreground(colorDarkText).
			Background(colorAccent).
			Padding(0, 1)

	pillIdleStyle = lipgloss.NewStyle().
			Foreground(colorText).
			Background(colorRowBg).
			Padding(0, 1)

	inputBoxStyle = lipgloss.NewStyle().
			Border(lipgloss.NormalBorder()).
			BorderForeground(colorBorder).
			Padding(0, 1)

	keyStyle = lipgloss.NewStyle().
			Bold(true).
			Foreground(colorAccent)

	footerStyle = lipgloss.NewStyle().
			Foreground(colorMuted).
			Padding(0, 1)
)

func renderStatusBadge(status string) string {
	switch status {
	case "READY":
		return okStyle.Render("● READY")
	case "PROCESSING":
		return warnStyle.Render("◐ PROCESSING")
	case "UPLOADING":
		return lipgloss.NewStyle().Bold(true).Foreground(colorAccent).Render("↑ UPLOADING")
	case "FAILED":
		return errStyle.Render("✕ FAILED")
	default:
		return dimStyle.Render("○ " + status)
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
	bar := lipgloss.NewStyle().Foreground(colorAccent).Render(strings.Repeat("█", filled)) +
		lipgloss.NewStyle().Foreground(colorBorder).Render(strings.Repeat("░", width-filled))
	return fmt.Sprintf("%s %5.1f%%", bar, pct)
}

func renderKeyHint(key, label string) string {
	return keyStyle.Render(key) + " " + dimStyle.Render(label)
}
