package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"mime"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"time"
)

const chunkSize = 8 * 1024 * 1024

type MediaItem struct {
	ID               string `json:"id"`
	OriginalFilename string `json:"original_filename"`
	MimeType         string `json:"mime_type"`
	TotalSize        int64  `json:"total_size"`
	ChunkCount       int    `json:"chunk_count"`
	UploadedChunks   int    `json:"uploaded_chunks"`
	Status           string `json:"status"`
	ErrorMessage     string `json:"error_message"`
	CreatedAt        string `json:"created_at"`
}

type UploadStatus struct {
	MediaID             string  `json:"media_id"`
	Status              string  `json:"status"`
	ChunkCount          int     `json:"chunk_count"`
	UploadedChunks      int     `json:"uploaded_chunks"`
	ProgressPercent     float64 `json:"progress_percent"`
	MissingChunkIndexes []int   `json:"missing_chunk_indexes"`
}

type UploadOptions struct {
	Transcode   bool
	AudioFormat string
	Normalize   bool
}

type UploadResult struct {
	MediaID string
	Paused  bool
	Err     error
}

type APIClient struct {
	baseURL string
	http    *http.Client
}

func NewAPIClient(baseURL string) *APIClient {
	return &APIClient{
		baseURL: strings.TrimRight(baseURL, "/"),
		http:    &http.Client{Timeout: 60 * time.Second},
	}
}

func (c *APIClient) doJSON(ctx context.Context, method, path string, payload any, wantStatus int, out any) error {
	var body io.Reader
	if payload != nil {
		raw, err := json.Marshal(payload)
		if err != nil {
			return err
		}
		body = bytes.NewReader(raw)
	}

	req, err := http.NewRequestWithContext(ctx, method, c.baseURL+path, body)
	if err != nil {
		return err
	}
	if payload != nil {
		req.Header.Set("Content-Type", "application/json")
	}

	resp, err := c.http.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()

	if resp.StatusCode != wantStatus {
		return readAPIError(resp)
	}
	if out == nil {
		return nil
	}
	return json.NewDecoder(resp.Body).Decode(out)
}

func (c *APIClient) ListMedia(ctx context.Context) ([]MediaItem, error) {
	var items []MediaItem
	return items, c.doJSON(ctx, http.MethodGet, "/api/media", nil, http.StatusOK, &items)
}

func (c *APIClient) DeleteMedia(ctx context.Context, mediaID string) error {
	return c.doJSON(ctx, http.MethodDelete, "/api/media/"+mediaID, nil, http.StatusOK, nil)
}

func (c *APIClient) InitUpload(ctx context.Context, filename string, totalSize int64, mimeType string, chunkCount int) (string, error) {
	var out struct {
		MediaID string `json:"media_id"`
	}
	payload := map[string]any{
		"filename":    filename,
		"total_size":  totalSize,
		"mime_type":   mimeType,
		"chunk_count": chunkCount,
		"chunk_size":  chunkSize,
	}
	err := c.doJSON(ctx, http.MethodPost, "/api/media/upload/init", payload, http.StatusCreated, &out)
	return out.MediaID, err
}

func (c *APIClient) GetUploadStatus(ctx context.Context, mediaID string) (UploadStatus, error) {
	var st UploadStatus
	err := c.doJSON(ctx, http.MethodGet, "/api/media/upload/"+mediaID+"/status", nil, http.StatusOK, &st)
	return st, err
}

func (c *APIClient) CompleteUpload(ctx context.Context, mediaID string, opts UploadOptions) error {
	audioFmt := opts.AudioFormat
	if audioFmt == "" {
		audioFmt = "mp3"
	}
	payload := map[string]any{
		"media_id":     mediaID,
		"transcode":    opts.Transcode,
		"audio_format": audioFmt,
		"normalize":    opts.Normalize,
	}
	return c.doJSON(ctx, http.MethodPost, "/api/media/upload/complete", payload, http.StatusOK, nil)
}

func (c *APIClient) TranscodeMedia(ctx context.Context, mediaID, audioFormat string, normalize bool) error {
	payload := map[string]any{
		"audio_format": audioFormat,
		"normalize":    normalize,
	}
	return c.doJSON(ctx, http.MethodPost, "/api/media/"+mediaID+"/transcode", payload, http.StatusOK, nil)
}

func (c *APIClient) UploadChunk(ctx context.Context, mediaID string, index int, data []byte) error {
	req, err := http.NewRequestWithContext(ctx, http.MethodPut, c.baseURL+"/api/media/upload/chunk", bytes.NewReader(data))
	if err != nil {
		return err
	}
	req.Header.Set("Content-Type", "application/octet-stream")
	req.Header.Set("x-media-id", mediaID)
	req.Header.Set("x-chunk-index", fmt.Sprintf("%d", index))

	resp, err := c.http.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()

	if resp.StatusCode != http.StatusOK {
		return readAPIError(resp)
	}
	return nil
}

func (c *APIClient) UploadFile(
	ctx context.Context,
	rawPath string,
	resumeMediaID string,
	opts UploadOptions,
	onProgress func(mediaID string, done, total int),
) UploadResult {
	path := cleanPath(rawPath)
	f, err := os.Open(path)
	if err != nil {
		return UploadResult{MediaID: resumeMediaID, Err: err}
	}
	defer f.Close()

	info, err := f.Stat()
	if err != nil {
		return UploadResult{MediaID: resumeMediaID, Err: err}
	}
	if info.IsDir() {
		return UploadResult{Err: errors.New("path is a directory, not a file")}
	}
	if info.Size() == 0 {
		return UploadResult{Err: errors.New("cannot upload an empty file")}
	}

	totalSize := info.Size()
	totalChunks := int(math.Ceil(float64(totalSize) / float64(chunkSize)))
	mimeType := mime.TypeByExtension(filepath.Ext(path))
	if mimeType == "" {
		mimeType = "application/octet-stream"
	}

	mediaID := resumeMediaID
	var pending []int
	doneCount := 0

	if mediaID == "" {
		mediaID, err = c.InitUpload(ctx, filepath.Base(path), totalSize, mimeType, totalChunks)
		if err != nil {
			return UploadResult{Err: err}
		}
		for i := range totalChunks {
			pending = append(pending, i)
		}
	} else {
		st, err := c.GetUploadStatus(ctx, mediaID)
		if err != nil {
			return UploadResult{MediaID: mediaID, Err: err}
		}
		pending = st.MissingChunkIndexes
		doneCount = st.UploadedChunks
	}

	if onProgress != nil {
		onProgress(mediaID, doneCount, totalChunks)
	}

	buf := make([]byte, chunkSize)
	for _, idx := range pending {
		if ctx.Err() != nil {
			return UploadResult{MediaID: mediaID, Paused: true}
		}

		offset := int64(idx) * chunkSize
		expected := int(min(int64(chunkSize), totalSize-offset))
		n, err := f.ReadAt(buf[:expected], offset)
		if err != nil && !errors.Is(err, io.EOF) {
			return UploadResult{MediaID: mediaID, Err: err}
		}

		if err := c.UploadChunk(ctx, mediaID, idx, buf[:n]); err != nil {
			if ctx.Err() != nil {
				return UploadResult{MediaID: mediaID, Paused: true}
			}
			return UploadResult{MediaID: mediaID, Err: err}
		}

		doneCount++
		if onProgress != nil {
			onProgress(mediaID, doneCount, totalChunks)
		}
	}

	if err := c.CompleteUpload(ctx, mediaID, opts); err != nil {
		return UploadResult{MediaID: mediaID, Err: err}
	}
	return UploadResult{MediaID: mediaID}
}

func cleanPath(raw string) string {
	p := strings.Trim(strings.TrimSpace(raw), `"'`)
	if strings.HasPrefix(p, "~/") {
		if home, err := os.UserHomeDir(); err == nil {
			return filepath.Join(home, p[2:])
		}
	}
	return p
}

func readAPIError(resp *http.Response) error {
	raw, _ := io.ReadAll(io.LimitReader(resp.Body, 4096))
	var parsed struct {
		Detail any `json:"detail"`
	}
	if json.Unmarshal(raw, &parsed) == nil && parsed.Detail != nil {
		return fmt.Errorf("API %d: %v", resp.StatusCode, parsed.Detail)
	}
	return fmt.Errorf("API %d: %s", resp.StatusCode, strings.TrimSpace(string(raw)))
}
