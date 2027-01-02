import AppKit

// ServiceManagement launches this helper on registration as well as on login.
// Never reopen an already running window or start a second backend.
let bundle = Bundle.main
let appURL = bundle.bundleURL.deletingLastPathComponent().deletingLastPathComponent()
    .deletingLastPathComponent().deletingLastPathComponent()
guard let owner = Bundle(url: appURL)?.bundleIdentifier,
      bundle.bundleIdentifier == owner + ".LoginItem",
      NSRunningApplication.runningApplications(withBundleIdentifier: owner).isEmpty else { exit(0) }

let config = NSWorkspace.OpenConfiguration()
config.activates = false
config.createsNewApplicationInstance = false
config.arguments = ["--silent-start"]
NSWorkspace.shared.openApplication(at: appURL, configuration: config) { _, error in
    if let error = error { NSLog("Bili时光机启动失败 %@", error.localizedDescription) }
    exit(0)
}
RunLoop.main.run()
