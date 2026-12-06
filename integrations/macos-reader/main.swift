// Compatibility entry point for installed previews. Route through the Edge extension.
// Its worker and interpreter path are part of the signed bundle.
import Foundation

let bundle = Bundle.main
guard let python = bundle.object(forInfoDictionaryKey: "PaperFlowPython") as? String,
      let worker = bundle.url(forResource: "mac_reader_client", withExtension: "py") else {
    exit(1)
}
let process = Process()
process.executableURL = URL(fileURLWithPath: python)
process.arguments = ["-I", worker.path] + Array(CommandLine.arguments.dropFirst())
process.standardInput = FileHandle.nullDevice
process.standardOutput = FileHandle.standardOutput
process.standardError = FileHandle.standardError
do {
    try process.run()
    process.waitUntilExit()
    exit(process.terminationStatus)
} catch {
    FileHandle.standardError.write(Data("无法启动 PaperFlow 运行环境。\n".utf8))
    exit(1)
}
