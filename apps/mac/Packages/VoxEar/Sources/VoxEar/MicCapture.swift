@preconcurrency import AVFoundation
import Foundation

/// Microphone → PCM16 16 kHz mono, in 100 ms chunks (PRD §6.1). Runs while push-to-talk is held, or while the
/// brain has hands-free listening on (a task runs or a question waits for an answer, ADR-0010).
/// The tap runs on the audio thread; chunks and VAD events are handed to `onChunk` / `onVAD` there.
public final class MicCapture: @unchecked Sendable {
    public static let sampleRate: Double = 16_000

    private let engine = AVAudioEngine()
    private let target = AVAudioFormat(
        commonFormat: .pcmFormatInt16, sampleRate: 16_000, channels: 1, interleaved: true)!
    private let lock = NSLock()
    private var converter: AVAudioConverter?
    private var chunker = PCMChunker()
    private var vad = EnergyVAD()
    private var vadCarry: [Int16] = []
    private var running = false
    public var onChunk: (@Sendable (Data) -> Void)?
    public var onVAD: (@Sendable (EnergyVAD.Event) -> Void)?
    /// Every converted buffer (16 kHz mono), for hands-free segmentation (ADR-0010).
    public var onSamples: (@Sendable ([Int16]) -> Void)?

    public init() {}

    public var isRunning: Bool { lock.withLock { running } }

    public static var authorization: AVAuthorizationStatus { AVCaptureDevice.authorizationStatus(for: .audio) }

    /// Asks once (shows the macOS Microphone prompt). True when granted.
    public static func requestAccess() async -> Bool {
        switch authorization {
        case .authorized: return true
        case .notDetermined: return await AVCaptureDevice.requestAccess(for: .audio)
        default: return false
        }
    }

    public func start() throws {
        lock.lock()
        defer { lock.unlock() }
        guard !running else { return }
        let input = engine.inputNode
        let format = input.outputFormat(forBus: 0)
        guard format.sampleRate > 0, let conv = AVAudioConverter(from: format, to: target) else {
            throw NSError(domain: "VoxEar", code: 1, userInfo: [NSLocalizedDescriptionKey: "no usable input device"])
        }
        converter = conv
        chunker = PCMChunker()
        vad = EnergyVAD()
        vadCarry = []
        input.installTap(onBus: 0, bufferSize: 1024, format: format) { [weak self] buffer, _ in
            self?.process(buffer)
        }
        engine.prepare()
        try engine.start()
        running = true
    }

    /// Stops capture and emits the last partial chunk.
    public func stop() {
        lock.lock()
        guard running else {
            lock.unlock()
            return
        }
        engine.inputNode.removeTap(onBus: 0)
        engine.stop()
        running = false
        let rest = chunker.flush()
        lock.unlock()
        if let rest { onChunk?(rest) }
    }

    private func process(_ buffer: AVAudioPCMBuffer) {
        lock.lock()
        guard running, let converter else {
            lock.unlock()
            return
        }
        let ratio = target.sampleRate / buffer.format.sampleRate
        let capacity = AVAudioFrameCount(Double(buffer.frameLength) * ratio) + 64
        guard let out = AVAudioPCMBuffer(pcmFormat: target, frameCapacity: capacity) else {
            lock.unlock()
            return
        }
        var supplied = false
        var error: NSError?
        converter.convert(to: out, error: &error) { _, status in
            if supplied {
                status.pointee = .noDataNow
                return nil
            }
            supplied = true
            status.pointee = .haveData
            return buffer
        }
        guard error == nil, let ch = out.int16ChannelData, out.frameLength > 0 else {
            lock.unlock()
            return
        }
        let samples = Array(UnsafeBufferPointer(start: ch[0], count: Int(out.frameLength)))
        let data = samples.withUnsafeBufferPointer { Data(buffer: $0) }
        let chunks = chunker.push(data)
        // VAD on 20 ms frames (320 samples).
        vadCarry.append(contentsOf: samples)
        var events: [EnergyVAD.Event] = []
        while vadCarry.count >= 320 {
            if let e = vad.feed(vadCarry[0..<320]) { events.append(e) }
            vadCarry.removeFirst(320)
        }
        lock.unlock()
        onSamples?(samples)
        for c in chunks { onChunk?(c) }
        for e in events { onVAD?(e) }
    }
}
