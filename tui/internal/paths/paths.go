package paths

import (
	"fmt"
	"os"
	"path/filepath"
	"strings"
)

func DefaultDownloadPath(filename string) string {
	name := filepath.Base(filename)
	if home, err := os.UserHomeDir(); err == nil {
		downloads := filepath.Join(home, "Downloads")
		if info, err := os.Stat(downloads); err == nil && info.IsDir() {
			return filepath.Join(downloads, name)
		}
	}
	return name
}

func ResolveSavePath(raw, defaultFilename string) (string, error) {
	p := Clean(raw)
	if p == "" {
		return "", fmt.Errorf("destination path is required")
	}
	info, err := os.Stat(p)
	if strings.HasSuffix(p, string(os.PathSeparator)) || (err == nil && info.IsDir()) {
		return filepath.Join(p, filepath.Base(defaultFilename)), nil
	}
	return p, nil
}

func Clean(raw string) string {
	p := strings.Trim(strings.TrimSpace(raw), `"'`)
	if strings.HasPrefix(p, "~/") {
		if home, err := os.UserHomeDir(); err == nil {
			return filepath.Join(home, p[2:])
		}
	}
	return p
}

func CompleteInput(raw string) (string, []string) {
	if idx := strings.LastIndex(raw, ","); idx >= 0 {
		prefix := raw[:idx+1]
		tail := raw[idx+1:]
		leading := tail[:len(tail)-len(strings.TrimLeft(tail, " "))]
		completed, matches := completeOne(strings.TrimSpace(tail))
		if completed == "" {
			return raw, matches
		}
		return prefix + leading + completed, matches
	}
	return completeOne(raw)
}

func Resolve(raw string) ([]string, error) {
	seen := make(map[string]bool)
	var out []string
	add := func(p string) {
		if !seen[p] {
			seen[p] = true
			out = append(out, p)
		}
	}

	for _, part := range strings.Split(raw, ",") {
		p := Clean(part)
		if p == "" {
			continue
		}
		info, err := os.Stat(p)
		if err != nil {
			return nil, err
		}
		if !info.IsDir() {
			add(p)
			continue
		}
		files, err := listDirFiles(p)
		if err != nil {
			return nil, err
		}
		for _, f := range files {
			add(f)
		}
	}

	if len(out) == 0 {
		return nil, fmt.Errorf("no valid file paths provided")
	}
	return out, nil
}

func listDirFiles(dir string) ([]string, error) {
	entries, err := os.ReadDir(dir)
	if err != nil {
		return nil, err
	}
	var files []string
	for _, e := range entries {
		if e.IsDir() || strings.HasPrefix(e.Name(), ".") {
			continue
		}
		files = append(files, filepath.Join(dir, e.Name()))
	}
	if len(files) == 0 {
		return nil, fmt.Errorf("directory has no files: %s", dir)
	}
	return files, nil
}

func completeOne(raw string) (string, []string) {
	cleaned := Clean(raw)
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
