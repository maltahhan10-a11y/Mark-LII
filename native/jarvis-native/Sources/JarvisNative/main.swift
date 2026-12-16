// jarvis-native <ears|voice|brain|hands> --socket PATH [--model ultra|v3|redux] [--voice bm_george] [--parent PID]
import Foundation

setvbuf(stdout, nil, _IOLBF, 0)
var args = Array(CommandLine.arguments.dropFirst())
let job = args.isEmpty ? "" : args.removeFirst()
func option(_ name: String) -> String? {
    guard let i = args.firstIndex(of: "--" + name), i + 1 < args.count else { return nil }
    return args[i + 1]
}
guard let path = option("socket") else {
    FileHandle.standardError.write(Data("usage: jarvis-native ears|voice|brain|hands --socket PATH\n".utf8))
    exit(64)
}

// Started by JARVIS rather than launchd: leave when he does.
if let p = option("parent").flatMap({ Int32($0) }) {
    Thread.detachNewThread {
        while kill(p, 0) == 0 { sleep(2) }
        unlink(path)
        exit(0)
    }
}

let service: Service
switch job {
case "ears": service = Ears(model: option("model") ?? "ultra")
case "voice": service = Voice(voice: option("voice") ?? "bm_george")
case "brain":
    guard #available(macOS 26.0, *) else { print("needs macOS 26"); exit(69) }
    service = Brain()
case "hands": service = Hands()
default: exit(64)
}

Task.detached(priority: .userInitiated) {
    do {
        try await service.start()
        print("[\(job)] ready, \(footprintMB()) MB")
        try serve(service, at: path)
    } catch {
        print("[\(job)] \(error)")
        // 69: this Mac cannot run the part. launchd is told not to restart it.
        exit("\(error)".contains("not available") ? 69 : 1)
    }
}
dispatchMain()
