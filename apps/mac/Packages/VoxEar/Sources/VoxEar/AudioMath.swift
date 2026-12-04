import Foundation

/// Splits a PCM16 byte stream into fixed-size chunks (100 ms at 16 kHz mono = 3,200 bytes by default).
/// Sarvam's realtime STT wants ~100 ms frames (docs/DEPENDENCIES.md).
public struct PCMChunker: Sendable {
    public let chunkBytes: Int
    private var pending = Data()

    public init(chunkBytes: Int = 3200) { self.chunkBytes = chunkBytes }

    /// Appends bytes and returns every complete chunk.
    public mutating func push(_ data: Data) -> [Data] {
        pending.append(data)
        var out: [Data] = []
        while pending.count >= chunkBytes {
            out.append(pending.prefix(chunkBytes))
            pending.removeFirst(chunkBytes)
        }
        return out
    }

    /// The remainder (key-up): whatever is buffered, possibly shorter than a chunk.
    public mutating func flush() -> Data? {
        defer { pending.removeAll(keepingCapacity: true) }
        return pending.isEmpty ? nil : Data(pending)
    }
}

/// Energy-based voice activity detection with an adaptive noise floor (ADR-0009: a model-free VAD; Sarvam's
/// server VAD and push-to-talk do end-of-speech). Fed 20 ms frames of PCM16.
public struct EnergyVAD: Sendable {
    public enum Event: Equatable, Sendable { case speechStart, speechEnd }

    public var marginDB: Double = 12
    public var startFrames = 3  // 60 ms above the threshold
    public var endFrames = 15  // 300 ms below it
    public private(set) var noiseFloorDB: Double = -60
    public private(set) var inSpeech = false
    private var above = 0
    private var below = 0

    public init() {}

    public static func dbfs(_ samples: ArraySlice<Int16>) -> Double {
        guard !samples.isEmpty else { return -120 }
        var sum = 0.0
        for s in samples {
            let v = Double(s) / 32768
            sum += v * v
        }
        let rms = (sum / Double(samples.count)).squareRoot()
        return rms > 0 ? 20 * log10(rms) : -120
    }

    /// Ends speech without an event (a segment cut at its maximum length); the next loud frames start anew.
    public mutating func forceEnd() {
        inSpeech = false
        above = 0
        below = 0
    }

    /// One 20 ms frame. Returns an event when the state changes.
    public mutating func feed(_ frame: ArraySlice<Int16>) -> Event? {
        let level = Self.dbfs(frame)
        let threshold = noiseFloorDB + marginDB
        if !inSpeech {
            // Track the floor only outside speech: fast down, slow up.
            noiseFloorDB = level < noiseFloorDB ? level * 0.3 + noiseFloorDB * 0.7 : level * 0.02 + noiseFloorDB * 0.98
            noiseFloorDB = max(-90, min(noiseFloorDB, -20))
        }
        if level > threshold {
            above += 1
            below = 0
            if !inSpeech, above >= startFrames {
                inSpeech = true
                return .speechStart
            }
        } else {
            below += 1
            above = 0
            if inSpeech, below >= endFrames {
                inSpeech = false
                return .speechEnd
            }
        }
        return nil
    }
}

/// Hands-free speech segmentation (ADR-0010): mic samples in, speech segments out. Keeps the last
/// `prerollChunks` chunks while nobody speaks, so the start of the first word (before the VAD is sure) isn't
/// lost. A segment ends after the VAD's silence window or at `maxSamples` (forced).
public struct SpeechSegmenter: Sendable {
    public enum Output: Equatable, Sendable {
        case start(preroll: [Data])
        case frame(Data)
        case end(forced: Bool)
    }

    public var vad = EnergyVAD()
    public var prerollChunks = 3
    public var maxSamples = 16_000 * 8
    public private(set) var inSpeech = false
    private var chunker = PCMChunker()
    private var preroll: [Data] = []
    private var carry: [Int16] = []
    private var spoken = 0

    public init(maxUtteranceMs: Int = 8000) {
        maxSamples = 16 * max(1000, maxUtteranceMs)
    }

    /// 16 kHz mono samples, any count. The VAD runs on 20 ms frames; audio goes out in 100 ms chunks.
    public mutating func feed(_ samples: [Int16]) -> [Output] {
        var out: [Output] = []
        var i = 0
        carry.append(contentsOf: samples)
        // Walk 20 ms VAD frames; chunk the audio up to each frame boundary so start/end land in order.
        while carry.count - i >= 320 {
            let frame = Array(carry[i..<i + 320])
            i += 320
            let event = vad.feed(frame[...])
            if event == .speechStart, !inSpeech {
                // The frames that triggered the VAD belong to the speech: push them after the preroll.
                inSpeech = true
                spoken = 0
                out.append(.start(preroll: preroll))
                preroll.removeAll()
            }
            let chunks = chunker.push(Self.bytes(frame))
            if inSpeech {
                spoken += 320
                out += chunks.map { .frame($0) }
                if event == .speechEnd || spoken >= maxSamples {
                    if let rest = chunker.flush() { out.append(.frame(rest)) }
                    out.append(.end(forced: event != .speechEnd))
                    inSpeech = false
                    if event != .speechEnd { vad.forceEnd() }
                }
            } else {
                preroll += chunks
                if preroll.count > prerollChunks { preroll.removeFirst(preroll.count - prerollChunks) }
            }
        }
        carry.removeFirst(i)
        return out
    }

    /// Mic off: end a segment in progress and forget the preroll.
    public mutating func reset() -> [Output] {
        var out: [Output] = []
        if inSpeech {
            if let rest = chunker.flush() { out.append(.frame(rest)) }
            out.append(.end(forced: true))
        }
        self = SpeechSegmenter(maxUtteranceMs: maxSamples / 16)
        return out
    }

    static func bytes(_ samples: [Int16]) -> Data {
        samples.withUnsafeBufferPointer { Data(buffer: $0) }
    }
}

/// Minimal WAV (RIFF PCM16) building and reading.
public enum WAV {
    public static func make(pcm16: Data, sampleRate: Int, channels: Int = 1) -> Data {
        var d = Data()
        func u32(_ v: UInt32) { withUnsafeBytes(of: v.littleEndian) { d.append(contentsOf: $0) } }
        func u16(_ v: UInt16) { withUnsafeBytes(of: v.littleEndian) { d.append(contentsOf: $0) } }
        d.append(contentsOf: Array("RIFF".utf8))
        u32(UInt32(36 + pcm16.count))
        d.append(contentsOf: Array("WAVEfmt ".utf8))
        u32(16)
        u16(1)
        u16(UInt16(channels))
        u32(UInt32(sampleRate))
        u32(UInt32(sampleRate * channels * 2))
        u16(UInt16(channels * 2))
        u16(16)
        d.append(contentsOf: Array("data".utf8))
        u32(UInt32(pcm16.count))
        d.append(pcm16)
        return d
    }

    /// Duration in seconds of a PCM WAV, or nil if it isn't one.
    public static func duration(_ wav: Data) -> Double? {
        guard wav.count >= 44, wav.prefix(4) == Data("RIFF".utf8) else { return nil }
        func u32(_ at: Int) -> UInt32 {
            wav.subdata(in: at..<at + 4).withUnsafeBytes { $0.loadUnaligned(as: UInt32.self) }.littleEndian
        }
        let byteRate = u32(28)
        guard byteRate > 0 else { return nil }
        // Find the "data" chunk (TTS may add LIST chunks).
        var i = 12
        while i + 8 <= wav.count {
            let id = String(decoding: wav.subdata(in: i..<i + 4), as: UTF8.self)
            let size = Int(u32(i + 4))
            if id == "data" { return Double(min(size, wav.count - i - 8)) / Double(byteRate) }
            i += 8 + size
        }
        return nil
    }
}

/// Earcon sounds, synthesized (no audio assets): short, distinct, soft (PRD §6.2).
public enum ToneSynth {
    public static let sampleRate = 44_100

    /// Each tone: (frequency Hz, duration ms). 0 Hz = silence. 8 ms fades avoid clicks.
    public static func wav(_ tones: [(Double, Int)], volume: Double = 0.25) -> Data {
        var pcm = Data()
        for (freq, ms) in tones {
            let n = sampleRate * ms / 1000
            let fade = max(1, sampleRate * 8 / 1000)
            for i in 0..<n {
                var v = freq > 0 ? sin(2 * Double.pi * freq * Double(i) / Double(sampleRate)) : 0
                let env = min(1, Double(min(i, n - 1 - i)) / Double(fade))
                v *= volume * env
                let s = Int16(max(-1, min(1, v)) * 32767)
                withUnsafeBytes(of: s.littleEndian) { pcm.append(contentsOf: $0) }
            }
        }
        return WAV.make(pcm16: pcm, sampleRate: sampleRate)
    }

    public static func tones(for kind: String) -> [(Double, Int)] {
        switch kind {
        case "listening": [(880, 60)]
        case "heard": [(660, 50), (0, 30), (880, 50)]
        case "needs_you": [(740, 90), (0, 60), (740, 90)]
        case "done": [(523, 70), (659, 70), (784, 110)]
        case "stopped": [(659, 80), (440, 140)]
        default: [(220, 180)]  // error
        }
    }
}

/// What the face needs from the ear, before the brain hears anything.
public enum LocalVoiceEvent: Sendable, Equatable {
    case pressed
    case released(cancelled: Bool)
    /// Mic level, 0…1 (−60…−10 dBFS mapped linearly), about 20 times a second while the mic is on.
    case level(Double)
}

/// Mic level for the Pulse ring and the voice bar (audio thread in, throttled callbacks out).
public final class LevelMeter: @unchecked Sendable {
    public static let speech = 0.35
    public static let quiet = 0.15
    private let lock = NSLock()
    private var _last = 0.0
    private var lastEmit = ContinuousClock.now - .seconds(1)
    public var interval: Duration = .milliseconds(50)
    public var onLevel: (@Sendable (Double) -> Void)?

    public init() {}

    public var last: Double { lock.withLock { _last } }

    public static func level(dbfs: Double) -> Double {
        min(1, max(0, (dbfs + 60) / 50))
    }

    public func feed(_ samples: [Int16]) {
        guard !samples.isEmpty else { return }
        let level = Self.level(dbfs: EnergyVAD.dbfs(samples[...]))
        let emit: Bool = lock.withLock {
            // Fast attack, slower release, so the ring doesn't flicker between words.
            _last = level > _last ? level : _last * 0.6 + level * 0.4
            let now = ContinuousClock.now
            guard now - lastEmit >= interval else { return false }
            lastEmit = now
            return true
        }
        if emit { onLevel?(last) }
    }
}
