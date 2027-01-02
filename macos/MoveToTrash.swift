import Foundation
guard CommandLine.arguments.count == 2 else { exit(2) }
try FileManager.default.trashItem(at: URL(fileURLWithPath: CommandLine.arguments[1]), resultingItemURL: nil)
