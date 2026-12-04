// PaperFlow's desktop entry point runs before Python or Git is available.
package main

import (
	"crypto/sha256"
	_ "embed"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
	"time"
)

//go:embed assets.json
var assets []byte

type artifact struct {
	URL        string
	SHA256     string
	Bytes      int64
	Executable string
}

type toolset struct{ Python, Git artifact }

func resourceDir() (string, error) {
	exe, err := os.Executable()
	if err != nil {
		return "", err
	}
	dir := filepath.Dir(exe)
	switch runtime.GOOS {
	case "darwin":
		return filepath.Join(dir, "..", "Resources"), nil
	case "linux":
		return filepath.Dir(dir), nil
	}
	return dir, nil
}

func dataDir() (string, error) {
	home, err := os.UserHomeDir()
	if err != nil {
		return "", err
	}
	switch runtime.GOOS {
	case "darwin":
		return filepath.Join(home, "Library", "Application Support", "PaperFlow"), nil
	case "windows":
		dir := os.Getenv("LOCALAPPDATA")
		if dir == "" {
			return "", errors.New("无法定位 LocalAppData")
		}
		return filepath.Join(dir, "PaperFlow"), nil
	}
	dir := os.Getenv("XDG_DATA_HOME")
	if dir == "" {
		dir = filepath.Join(home, ".local", "share")
	}
	return filepath.Join(dir, "PaperFlow"), nil
}

func download(a artifact, dest string) error {
	client := http.Client{Timeout: 10 * time.Minute}
	response, err := client.Get(a.URL)
	if err != nil {
		return err
	}
	defer response.Body.Close()
	if response.StatusCode != http.StatusOK {
		return fmt.Errorf("HTTP %s", response.Status)
	}
	f, err := os.Create(dest)
	if err != nil {
		return err
	}
	h := sha256.New()
	n, err := io.Copy(io.MultiWriter(f, h), io.LimitReader(response.Body, a.Bytes+1))
	closeErr := f.Close()
	if err != nil {
		return err
	}
	if closeErr != nil {
		return closeErr
	}
	if n != a.Bytes || hex.EncodeToString(h.Sum(nil)) != a.SHA256 {
		return errors.New("下载文件的大小或 SHA-256 校验失败")
	}
	return nil
}

func executableExists(path string) bool {
	info, err := os.Stat(path)
	return err == nil && info.Mode().IsRegular()
}

// Only publish a complete directory. Racing installers can reuse the winner.
func prepare(name string, a artifact, toolsDir string, log io.Writer) (string, error) {
	root := filepath.Join(toolsDir, name+"-"+a.SHA256[:16])
	exe := filepath.Join(root, filepath.FromSlash(a.Executable))
	if executableExists(exe) {
		return root, nil
	}
	stage, err := os.MkdirTemp(toolsDir, ".stage-")
	if err != nil {
		return "", err
	}
	defer os.RemoveAll(stage)
	payload := filepath.Join(stage, "payload")
	if err = os.Mkdir(payload, 0700); err != nil {
		return "", err
	}
	archive := filepath.Join(stage, "download.tar.gz")
	fmt.Fprintf(log, "Downloading %s from %s\n", name, a.URL)
	for attempt := 0; attempt < 2; attempt++ {
		err = download(a, archive)
		if err == nil {
			break
		}
		fmt.Fprintln(log, err)
	}
	if err != nil {
		return "", fmt.Errorf("%s 下载失败: %w", name, err)
	}
	tar := "/usr/bin/tar"
	if runtime.GOOS == "windows" {
		tar = filepath.Join(os.Getenv("SystemRoot"), "System32", "tar.exe")
	}
	unpack := command(tar, "-xzf", archive, "-C", payload)
	unpack.Stdout, unpack.Stderr = log, log
	if err = unpack.Run(); err != nil {
		return "", fmt.Errorf("解压 %s: %w", name, err)
	}
	verify := command(filepath.Join(payload, filepath.FromSlash(a.Executable)), "--version")
	verify.Stdout, verify.Stderr = log, log
	if err = verify.Run(); err != nil {
		return "", fmt.Errorf("%s 无法启动: %w", name, err)
	}
	if err = os.Rename(payload, root); err != nil && !executableExists(exe) {
		// An interrupted external cleanup may have left a partial cache.
		if moveErr := os.Rename(root, filepath.Join(stage, "incomplete")); moveErr != nil && !os.IsNotExist(moveErr) {
			return "", moveErr
		}
		if err = os.Rename(payload, root); err != nil && !executableExists(exe) {
			return "", err
		}
	}
	return root, nil
}

func platformTools(dir string) (toolset, string, error) {
	var manifest map[string]toolset
	if err := json.Unmarshal(assets, &manifest); err != nil {
		return toolset{}, "", err
	}
	set, ok := manifest[runtime.GOOS+"-"+runtime.GOARCH]
	if !ok {
		return toolset{}, "", errors.New("当前平台没有对应的工具包")
	}
	toolsDir := filepath.Join(dir, "tools")
	if err := os.MkdirAll(toolsDir, 0700); err != nil {
		return toolset{}, "", err
	}
	return set, toolsDir, nil
}

func install(vault, dir string, log io.Writer) error {
	bundle, err := resourceDir()
	if err != nil {
		return err
	}
	set, toolsDir, err := platformTools(dir)
	if err != nil {
		return err
	}
	py, err := prepare("python", set.Python, toolsDir, log)
	if err != nil {
		return err
	}
	git, err := prepare("git", set.Git, toolsDir, log)
	if err != nil {
		return err
	}
	setup := command(filepath.Join(py, filepath.FromSlash(set.Python.Executable)),
		"-I", filepath.Join(bundle, "install-core.py"), "--vault", vault, "--data", dir, "--git-root", git)
	setup.Dir = dir
	setup.Stdout, setup.Stderr = log, log
	return setup.Run()
}

func run(args []string) error {
	var vault string
	var err error
	if len(args) == 2 && args[0] == "--vault" {
		vault = args[1]
	} else if len(args) == 0 {
		vault, err = chooseFolder()
		if err != nil || vault == "" {
			return err
		}
	} else {
		return errors.New("usage: PaperFlow [--vault DIRECTORY]")
	}
	vault, err = filepath.Abs(vault)
	if err != nil {
		return err
	}
	info, err := os.Stat(vault)
	if err != nil || !info.IsDir() {
		return fmt.Errorf("论文库目录不可用: %s", vault)
	}
	data, err := dataDir()
	if err != nil {
		return err
	}
	if err = os.MkdirAll(data, 0700); err != nil {
		return err
	}
	log, err := os.CreateTemp(data, "install-*.log")
	if err != nil {
		return err
	}
	defer log.Close()
	if len(args) == 0 && runtime.GOOS == "darwin" {
		showMessage("正在准备 Python、Git 和论文库，首次安装可能需要几分钟。", false)
	}
	if err = install(vault, data, log); err != nil {
		reason := err.Error()
		if _, ok := err.(*exec.ExitError); ok {
			if stat, e := log.Stat(); e == nil {
				n := min(stat.Size(), int64(32*1024))
				tail, _ := io.ReadAll(io.NewSectionReader(log, stat.Size()-n, n))
				for _, line := range strings.Split(string(tail), "\n") {
					if strings.HasPrefix(line, "ValueError: ") || strings.HasPrefix(line, "RuntimeError: ") || strings.HasPrefix(line, "ERROR: ") {
						reason = strings.TrimSpace(line)
						break
					}
				}
			}
		}
		return fmt.Errorf("安装未完成。%s\n日志：%s\n可重新双击安装器继续。", reason, log.Name())
	}
	if len(args) == 0 {
		msg := "已安装到 " + vault + "。\n在 Obsidian 打开此目录，并按提示信任社区插件。\n重新打开 Zotero。首次使用时，在「工具 → 插件」中打开「PaperFlow for Zotero」开关。启用后会自动连接此库，无需填写令牌。"
		var receipt struct {
			RestartCore bool `json:"restart_core"`
		}
		b, _ := os.ReadFile(filepath.Join(vault, ".paperflow", "runtime", "desktop-install.json"))
		if json.Unmarshal(b, &receipt) == nil && receipt.RestartCore {
			msg += "\n旧版 Core 正在运行，下次重启电脑后会切换到新版。"
		}
		showMessage(msg, false)
	}
	return nil
}

func main() {
	if err := run(os.Args[1:]); err != nil {
		if len(os.Args) == 1 {
			showMessage(err.Error(), true)
		} else {
			fmt.Fprintln(os.Stderr, err)
		}
		os.Exit(1)
	}
}

func chooseFolder() (string, error) {
	const title = "选择或新建 Obsidian 论文库目录，随后会自动下载 Python、Git 并安装 PaperFlow"
	var cmd *exec.Cmd
	var cancelCodeOne bool
	switch runtime.GOOS {
	case "darwin":
		cmd = command("/usr/bin/osascript", "-e", `try
return POSIX path of (choose folder with prompt "`+title+`")
on error number -128
return ""
end try`)
	case "windows":
		cmd = powershell(`Add-Type -AssemblyName System.Windows.Forms
[Console]::OutputEncoding = New-Object Text.UTF8Encoding($false)
$d = New-Object System.Windows.Forms.FolderBrowserDialog
$d.Description = '` + title + `'
if ($d.ShowDialog() -eq 'OK') { [Console]::Write($d.SelectedPath) }
$d.Dispose()`)
	default:
		if bin, e := exec.LookPath("zenity"); e == nil {
			cancelCodeOne = true
			cmd = command(bin, "--file-selection", "--directory", "--title="+title)
		} else if bin, e := exec.LookPath("kdialog"); e == nil {
			cancelCodeOne = true
			cmd = command(bin, "--title", title, "--getexistingdirectory", os.Getenv("HOME"))
		} else {
			// The portable Python also carries Tk for desktops without a picker utility.
			dir, err := dataDir()
			if err != nil {
				return "", err
			}
			set, toolsDir, err := platformTools(dir)
			if err != nil {
				return "", err
			}
			root, err := prepare("python", set.Python, toolsDir, os.Stderr)
			if err != nil {
				return "", err
			}
			cmd = command(filepath.Join(root, filepath.FromSlash(set.Python.Executable)),
				"-I", "-c", `import sys, tkinter as tk
from tkinter import filedialog
window = tk.Tk()
window.withdraw()
print(filedialog.askdirectory(parent=window, title=sys.argv[1], mustexist=True))
window.destroy()`, title)
		}
	}
	out, err := cmd.Output()
	if e, ok := err.(*exec.ExitError); ok && cancelCodeOne && e.ExitCode() == 1 {
		return "", nil
	}
	return strings.TrimRight(string(out), "\r\n"), err
}

func powershell(script string) *exec.Cmd {
	return command(filepath.Join(os.Getenv("SystemRoot"), "System32", "WindowsPowerShell", "v1.0", "powershell.exe"),
		"-NoLogo", "-NoProfile", "-STA", "-Command", script)
}

func showMessage(msg string, failed bool) {
	switch runtime.GOOS {
	case "darwin":
		if !failed {
			_ = command("/usr/bin/osascript", "-e", `on run argv
display notification (item 1 of argv) with title "PaperFlow"
end run`, msg).Run()
			return
		}
		_ = command("/usr/bin/osascript", "-e", `on run argv
display dialog (item 1 of argv) with title "PaperFlow" buttons {"好"} default button 1
end run`, msg).Run()
	case "windows":
		cmd := powershell(`Add-Type -AssemblyName System.Windows.Forms
[void][System.Windows.Forms.MessageBox]::Show($env:PAPERFLOW_INSTALL_MESSAGE,'PaperFlow')`)
		cmd.Env = append(os.Environ(), "PAPERFLOW_INSTALL_MESSAGE="+msg)
		_ = cmd.Run()
	default:
		if bin, e := exec.LookPath("zenity"); e == nil {
			_ = command(bin, "--info", "--no-markup", "--title=PaperFlow", "--text="+msg).Run()
		} else if bin, e := exec.LookPath("kdialog"); e == nil {
			_ = command(bin, "--title", "PaperFlow", "--msgbox", msg).Run()
		} else {
			fmt.Fprintln(os.Stderr, msg)
		}
	}
}
