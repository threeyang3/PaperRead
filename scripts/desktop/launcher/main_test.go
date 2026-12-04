package main

import (
	"crypto/sha256"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"testing"
)

func TestChecksumRequiredBeforeExtraction(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { fmt.Fprint(w, "wrong") }))
	defer server.Close()
	dir := t.TempDir()
	a := artifact{URL: server.URL, Bytes: 5, SHA256: fmt.Sprintf("%x", sha256.Sum256([]byte("right"))), Executable: "bin/git"}
	if _, err := prepare("git", a, dir, io.Discard); err == nil {
		t.Fatal("accepted damaged download")
	}
	entries, err := os.ReadDir(dir)
	if err != nil || len(entries) != 0 {
		t.Fatal("failed download left a published or staging directory", err)
	}
}
func TestCancelledDownloadCanBeRetried(t *testing.T) {
	expected := []byte("verified bytes")
	a := artifact{Bytes: int64(len(expected)), SHA256: fmt.Sprintf("%x", sha256.Sum256(expected))}
	hits := 0
	s := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		hits++
		if hits == 1 {
			w.Write(expected[:3])
			return
		}
		w.Write(expected)
	}))
	defer s.Close()
	a.URL = s.URL
	dest := filepath.Join(t.TempDir(), "file")
	if download(a, dest) == nil {
		t.Fatal("accepted truncated download")
	}
	if err := download(a, dest); err != nil {
		t.Fatal(err)
	}
}
