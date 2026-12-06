// scaudio: the Mac's system audio (what's playing), as raw mono float32 PCM
// at 16 kHz on stdout, via ScreenCaptureKit -- no loopback driver needed.
// Used by plugins/music_visualizer.py. Needs Screen Recording permission for
// the app that launches it. Exits when stdin closes (its parent is gone).
//
//   scaudio [--exclude-pid PID]     audio of PID's app is left out
import Foundation
import ScreenCaptureKit
import CoreMedia

final class Sink: NSObject, SCStreamOutput, SCStreamDelegate {
    let out = FileHandle.standardOutput
    func stream(_ s: SCStream, didOutputSampleBuffer sb: CMSampleBuffer, of type: SCStreamOutputType) {
        guard type == .audio, sb.isValid else { return }
        try? sb.withAudioBufferList { abl, _ in
            guard let buf = abl.first, let data = buf.mData else { return }
            out.write(Data(bytes: data, count: Int(buf.mDataByteSize)))
        }
    }
    func stream(_ stream: SCStream, didStopWithError error: Error) {
        FileHandle.standardError.write("stopped: \(error)\n".data(using: .utf8)!)
        exit(2)
    }
}

var excludePid: pid_t = -1
let args = CommandLine.arguments
if let i = args.firstIndex(of: "--exclude-pid"), i + 1 < args.count { excludePid = pid_t(args[i + 1]) ?? -1 }

var keep: (SCStream, Sink)?
Task {
    do {
        let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
        guard let display = content.displays.first else { FileHandle.standardError.write("no display\n".data(using: .utf8)!); exit(3) }
        let skip = content.applications.filter { $0.processID == excludePid }
        let filter = SCContentFilter(display: display, excludingApplications: skip, exceptingWindows: [])
        let cfg = SCStreamConfiguration()
        cfg.capturesAudio = true
        cfg.sampleRate = 16000
        cfg.channelCount = 1
        cfg.excludesCurrentProcessAudio = true
        cfg.width = 2; cfg.height = 2                                   // video is mandatory; make it nothing
        cfg.minimumFrameInterval = CMTime(value: 1, timescale: 1)
        let sink = Sink()
        let stream = SCStream(filter: filter, configuration: cfg, delegate: sink)
        try stream.addStreamOutput(sink, type: .audio, sampleHandlerQueue: DispatchQueue(label: "scaudio"))
        try await stream.startCapture()
        keep = (stream, sink)
    } catch {
        FileHandle.standardError.write("error: \(error)\n".data(using: .utf8)!)
        exit(1)
    }
}
Thread.detachNewThread {                                                // parent gone -> stdin EOF -> leave
    while FileHandle.standardInput.availableData.count > 0 {}
    exit(0)
}
dispatchMain()
