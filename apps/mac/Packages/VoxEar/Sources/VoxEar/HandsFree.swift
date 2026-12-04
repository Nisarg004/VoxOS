import Foundation
import VoxCore

/// Hands-free listening (ADR-0010). The brain turns it on (`voice.listen`) while a task runs or while a question
/// waits for a spoken answer. Mic samples go through `SpeechSegmenter` on the audio thread; each speech segment
/// becomes `speech_start` (hands_free) → `audio.frame`s → `speech_end`. With `holdOnSpeech`, speech start calls
/// `onSpeechStart` synchronously, which puts the guard on hold before the next action (no main-thread hop).
///
/// While VoxOS itself is speaking (read-back, earcons) the listener is muted, so it doesn't hear itself.
public final class HandsFreeListener: @unchecked Sendable {
    public enum Emit: Sendable {
        case start(id: String, held: Bool, preroll: [Data])
        case frame(Data)
        case end(id: String, forced: Bool)
    }

    private let lock = NSLock()
    private var segmenter = SpeechSegmenter()
    private var mode: ListenMode = .off
    private var holdOnSpeech = false
    private var currentID: String?
    private var mutedUntil: ContinuousClock.Instant?
    private var mutedWhile = false
    private var mutedSince: ContinuousClock.Instant?
    /// A playback that never reports its end can't mute listening for longer than this.
    public static let maxMute: Duration = .seconds(30)
    private var suspended = false  // push-to-talk owns the mic
    /// Called on the audio thread at speech start; returns true when the run was put on hold.
    public var onSpeechStart: (@Sendable (String) -> Bool)?
    public var emit: (@Sendable (Emit) -> Void)?

    public init() {}

    public var isOn: Bool { lock.withLock { mode != .off } }
    public var listenMode: ListenMode { lock.withLock { mode } }

    /// Applies `voice.listen`. Returns the outputs of ending a segment in progress (mode off).
    public func configure(mode: ListenMode, holdOnSpeech: Bool, maxUtteranceMs: Int?) {
        let pending: [Emit] = lock.withLock {
            self.mode = mode
            self.holdOnSpeech = holdOnSpeech && mode == .run
            if mode == .off { return endLocked() }
            if let maxUtteranceMs, !segmenter.inSpeech { segmenter = SpeechSegmenter(maxUtteranceMs: maxUtteranceMs) }
            return []
        }
        for e in pending { emit?(e) }
    }

    /// Mute while VoxOS speaks (`true` until `mute(false)`), or for a short time (earcons).
    public func mute(_ on: Bool, tail: Duration = .milliseconds(250)) {
        let pending: [Emit] = lock.withLock {
            mutedWhile = on
            mutedSince = on ? .now : nil
            if !on { mutedUntil = .now + tail }
            return on ? endLocked() : []
        }
        for e in pending { emit?(e) }
    }

    public func mute(for d: Duration) {
        lock.withLock { mutedUntil = max(mutedUntil ?? .now, .now + d) }
    }

    /// Push-to-talk takes the mic: end any hands-free segment; resume afterwards.
    public func suspend(_ on: Bool) {
        let pending: [Emit] = lock.withLock {
            suspended = on
            return on ? endLocked() : []
        }
        for e in pending { emit?(e) }
    }

    /// Mic (or injected) samples, 16 kHz mono.
    public func feed(_ samples: [Int16]) {
        var startHold: String?
        let outs: [Emit] = lock.withLock {
            guard mode != .off, !suspended else { return [] }
            if mutedWhile, let since = mutedSince, ContinuousClock.now - since > Self.maxMute { mutedWhile = false }
            if mutedWhile || (mutedUntil.map { ContinuousClock.now < $0 } ?? false) {
                return endLocked()
            }
            var result: [Emit] = []
            for o in segmenter.feed(samples) {
                switch o {
                case .start(let preroll):
                    let id = "h-\(UUID().uuidString.prefix(8))"
                    currentID = id
                    if holdOnSpeech { startHold = id }
                    result.append(.start(id: id, held: false, preroll: preroll))
                case .frame(let d):
                    result.append(.frame(d))
                case .end(let forced):
                    if let id = currentID { result.append(.end(id: id, forced: forced)) }
                    currentID = nil
                }
            }
            return result
        }
        for e in outs {
            if case .start(let id, _, let preroll) = e {
                // Hold first (the guard is thread-safe), then tell the brain.
                let held = startHold == id ? (onSpeechStart?(id) ?? false) : false
                emit?(.start(id: id, held: held, preroll: preroll))
            } else {
                emit?(e)
            }
        }
    }

    private func endLocked() -> [Emit] {
        var out: [Emit] = []
        for o in segmenter.reset() {
            if case .frame(let d) = o { out.append(.frame(d)) }
        }
        if let id = currentID { out.append(.end(id: id, forced: true)) }
        currentID = nil
        return out
    }
}
