// Run with swift for an attended machine's background Reader acceptance test.
import AppKit
import CoreGraphics
import Foundation

func fail(_ message: String) -> Never {
    FileHandle.standardError.write(Data((message + "\n").utf8))
    exit(1)
}

let arguments = Array(CommandLine.arguments.dropFirst())
guard arguments.count == 2, ["start", "observe"].contains(arguments[0]),
      let seconds = Int(arguments[1]), seconds > 0 else {
    fail("Usage: swift scripts/macos_zotero_background.swift start|observe SECONDS")
}
let workspace = NSWorkspace.shared
let bundle = "org.zotero.zotero"
let end = ProcessInfo.processInfo.systemUptime + Double(seconds)
var launchedPID: pid_t?
var hasReaderWindow = false

// Register before launch, so even a short activation between samples fails.
let observer = workspace.notificationCenter.addObserver(
    forName: NSWorkspace.didActivateApplicationNotification, object: nil, queue: .main
) { notification in
    if let app = notification.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication,
       app.bundleIdentifier == bundle {
        fail("Zotero was activated during observation.")
    }
}

func inspect(_ app: NSRunningApplication) {
    guard !app.isTerminated && !app.isActive && workspace.frontmostApplication?.processIdentifier != app.processIdentifier else {
        fail("Zotero exited or took foreground focus.")
    }
    guard let windows = CGWindowListCopyWindowInfo([.optionAll, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] else {
        fail("WindowServer did not return a window inventory.")
    }
    let pid = Int(app.processIdentifier)
    hasReaderWindow = false
    for window in windows where window[kCGWindowOwnerPID as String] as? Int == pid
        && window[kCGWindowLayer as String] as? Int == 0 {
        if window[kCGWindowIsOnscreen as String] as? Bool == true {
            fail("A Zotero window is on screen.")
        }
        guard let title = window[kCGWindowName as String] as? String, !title.isEmpty else { continue }
        guard title == "Zotero" || title.hasSuffix(" - Zotero") else {
            fail("Zotero has an additional titled window. Background Reader test stopped.")
        }
        hasReaderWindow = true
    }
}

let running = NSRunningApplication.runningApplications(withBundleIdentifier: bundle)
guard running.count <= 1 else { fail("Multiple Zotero instances are running.") }
if let app = running.first {
    launchedPID = app.processIdentifier
    inspect(app)
} else {
    guard arguments[0] == "start" else { fail("No running Zotero to observe.") }
    guard let url = workspace.urlForApplication(withBundleIdentifier: bundle) else {
        fail("Zotero is not installed.")
    }
    let config = NSWorkspace.OpenConfiguration()
    config.activates = false
    config.hides = true
    config.promptsUserIfNeeded = false
    config.addsToRecentItems = false
    // Silent startup defers the update elevation dialog but normally omits
    // the main window too. Request only Zotero's own bundled Reader host.
    config.environment = ["MOZ_APP_SILENT_START": "1"]
    config.arguments = ["-chrome", "chrome://zotero/content/zoteroPane.xhtml"]
    workspace.openApplication(at: url, configuration: config) { app, error in
        guard let app = app, error == nil else { fail(error?.localizedDescription ?? "Could not launch Zotero.") }
        launchedPID = app.processIdentifier
    }
}

repeat {
    RunLoop.current.run(until: Date(timeIntervalSinceNow: 0.1))
    if let pid = launchedPID {
        guard let app = NSRunningApplication(processIdentifier: pid) else { fail("Zotero exited.") }
        inspect(app)
    }
} while ProcessInfo.processInfo.systemUptime < end
workspace.notificationCenter.removeObserver(observer)
guard let pid = launchedPID, let app = NSRunningApplication(processIdentifier: pid),
      app.isHidden, hasReaderWindow else { fail("No hidden Zotero main window could be verified.") }
print("Observed Zotero PID \(pid) for \(seconds)s with a hidden main window and no activation.")
