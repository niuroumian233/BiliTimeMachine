import AppKit

// A separate process keeps the AppKit panel on the main thread while the local server runs.
let application = NSApplication.shared
application.setActivationPolicy(.accessory)
let picker = NSOpenPanel()
picker.title = "Bili时光机 · 缓存保存位置"
let old = CommandLine.arguments.contains("--old")
picker.message = old ? "选择包含 BV 视频文件夹的旧缓存库" : "选择保存新视频、离线网页和弹幕的主位置"
if CommandLine.arguments.contains("--move") {
    picker.title = "Bili时光机 · 迁移缓存库"
    picker.message = "选择迁移目标，可新建文件夹"
}
picker.prompt = "选择文件夹"
picker.canChooseFiles = false
picker.canChooseDirectories = true
picker.canCreateDirectories = !old
picker.allowsMultipleSelection = false
if let path = CommandLine.arguments.dropFirst().first, !path.hasPrefix("--") {
    picker.directoryURL = URL(fileURLWithPath: path, isDirectory: true)
}
application.activate(ignoringOtherApps: true)
if picker.runModal() == .OK, let selected = picker.url {
    FileHandle.standardOutput.write(Data(selected.path.utf8))
}
