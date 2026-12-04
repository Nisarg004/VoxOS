// Records the default microphone to a 16 kHz mono PCM16 WAV until a line arrives on stdin (or a max length).
// Used by `voxos-eval audio record` (human audio fixtures, PRD §10.3). Built once into build/voxos-record.
//
//   build/voxos-record out.wav [max_seconds]
//
// Prints "REC" when capture runs and "SAVED <seconds>" at the end. Needs the Microphone permission of the
// terminal it runs in (macOS asks once).
@preconcurrency import AVFoundation
import Foundation

let args = CommandLine.arguments
guard args.count >= 2 else {
    FileHandle.standardError.write(Data("usage: voxos-record out.wav [max_seconds]\n".utf8))
    exit(2)
}
let out = URL(fileURLWithPath: args[1])
let maxSeconds = args.count > 2 ? Double(args[2]) ?? 15 : 15

let sem = DispatchSemaphore(value: 0)
var granted = false
AVCaptureDevice.requestAccess(for: .audio) { ok in
    granted = ok
    sem.signal()
}
sem.wait()
guard granted else {
    FileHandle.standardError.write(Data("microphone permission denied (System Settings → Privacy → Microphone)\n".utf8))
    exit(3)
}

let engine = AVAudioEngine()
let input = engine.inputNode
let format = input.outputFormat(forBus: 0)
let target = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: 16_000, channels: 1, interleaved: true)!
guard format.sampleRate > 0, let converter = AVAudioConverter(from: format, to: target) else {
    FileHandle.standardError.write(Data("no usable input device\n".utf8))
    exit(4)
}
final class Sink: @unchecked Sendable {
    let lock = NSLock()
    var pcm = Data()
}
let sink = Sink()
input.installTap(onBus: 0, bufferSize: 2048, format: format) { buffer, _ in
    let cap = AVAudioFrameCount(Double(buffer.frameLength) * 16_000 / buffer.format.sampleRate) + 64
    guard let outBuf = AVAudioPCMBuffer(pcmFormat: target, frameCapacity: cap) else { return }
    var supplied = false
    var err: NSError?
    converter.convert(to: outBuf, error: &err) { _, status in
        if supplied {
            status.pointee = .noDataNow
            return nil
        }
        supplied = true
        status.pointee = .haveData
        return buffer
    }
    guard err == nil, let ch = outBuf.int16ChannelData, outBuf.frameLength > 0 else { return }
    let data = Data(bytes: ch[0], count: Int(outBuf.frameLength) * 2)
    sink.lock.withLock { sink.pcm.append(data) }
}
do {
    try engine.start()
} catch {
    FileHandle.standardError.write(Data("could not start the mic: \(error)\n".utf8))
    exit(4)
}
print("REC")
fflush(stdout)

let stop = DispatchSemaphore(value: 0)
Thread.detachNewThread {
    _ = readLine()
    stop.signal()
}
_ = stop.wait(timeout: .now() + maxSeconds)
engine.stop()
input.removeTap(onBus: 0)

let pcm = sink.lock.withLock { sink.pcm }
var wav = Data()
func u32(_ v: UInt32) { withUnsafeBytes(of: v.littleEndian) { wav.append(contentsOf: $0) } }
func u16(_ v: UInt16) { withUnsafeBytes(of: v.littleEndian) { wav.append(contentsOf: $0) } }
wav.append(contentsOf: Array("RIFF".utf8))
u32(UInt32(36 + pcm.count))
wav.append(contentsOf: Array("WAVEfmt ".utf8))
u32(16)
u16(1)
u16(1)
u32(16_000)
u32(32_000)
u16(2)
u16(16)
wav.append(contentsOf: Array("data".utf8))
u32(UInt32(pcm.count))
wav.append(pcm)
do {
    try wav.write(to: out)
} catch {
    FileHandle.standardError.write(Data("could not write \(out.path): \(error)\n".utf8))
    exit(5)
}
print(String(format: "SAVED %.2f", Double(pcm.count) / 32_000))
