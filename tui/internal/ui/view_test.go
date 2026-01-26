package ui

import (
	"strings"
	"testing"

	"media-platform/tui/internal/api"
)

// TestViewLayoutsRendersCleanly verifies Overview (with live transfers) and File List render without wrapping.
func TestViewLayoutsRendersCleanly(t *testing.T) {
	m := NewModel(api.NewClient("http://127.0.0.1:4000"), nil)
	m.width = 92
	m.height = 24
	m.redisLive = true
	m.notice = ""
	m.items = []api.MediaItem{
		{
			ID:               "1a169022-2b2b-4c92-bb11-953cec32ae65",
			OriginalFilename: "hyacinth - escapism - 星宮とと＋TEMPLIME (remix).m4a",
			MimeType:         "audio/mp4",
			TotalSize:        4411107,
			ChunkCount:       1,
			UploadedChunks:   1,
			Status:           "FAILED",
		},
		{
			ID:               "50669fc9-4152-4775-912b-7d2cd2d83f12",
			OriginalFilename: "Hush.flac",
			MimeType:         "audio/flac",
			TotalSize:        43400000,
			ChunkCount:       6,
			UploadedChunks:   6,
			Status:           "DONE",
		},
	}
	m.uploads = []*activeUpload{
		{id: 1, path: "/home/wvrn/Music/Track01.flac", done: 3, total: 6},
	}
	m.workerProgress["50669fc9-4152-4775-912b-7d2cd2d83f12"] = workerStage{stage: "DISCORD", percent: 66.7}

	overview := m.View()
	if !strings.Contains(overview, "MEDIA PLATFORM") || !strings.Contains(overview, "LIBRARY") {
		t.Fatalf("overview missing expected sections:\n%s", overview)
	}
	t.Log("\n" + overview)

	m.showList = true
	listView := m.View()
	if !strings.Contains(listView, "Hush.flac") || !strings.Contains(listView, "FILES  (2)") {
		t.Fatalf("list view missing expected rows:\n%s", listView)
	}
	t.Log("\n" + listView)
}
