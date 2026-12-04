@preconcurrency import AVFoundation
import Foundation

/// Plays the brain's speech (Sarvam WAV) or speaks text with the built-in voice (AVSpeech fallback), and
/// earcons. `stop()` is barge-in: it silences everything at once (PRD §6.2).
@MainActor
public final class SpeechOutput: NSObject {
    public enum Finish: Sendable { case done, stopped }

    private var player: AVAudioPlayer?
    private var earconPlayers: [AVAudioPlayer] = []
    private let synth = AVSpeechSynthesizer()
    private var currentID: String?
    private var earcons: [String: Data] = [:]
    /// (speak id, finished or stopped) for `voice.event` playback_done / playback_stopped.
    public var onFinish: ((String, Finish) -> Void)?

    public override init() {
        super.init()
        synth.delegate = self
        for kind in ["listening", "heard", "needs_you", "done", "stopped", "error"] {
            earcons[kind] = ToneSynth.wav(ToneSynth.tones(for: kind))
        }
    }

    public var isSpeaking: Bool { (player?.isPlaying ?? false) || synth.isSpeaking }

    /// Cloud speech. Returns false if the audio can't be played (the caller falls back to `speakLocal`).
    @discardableResult
    public func play(wav: Data, id: String) -> Bool {
        stop()
        guard let p = try? AVAudioPlayer(data: wav) else { return false }
        p.delegate = self
        player = p
        currentID = id
        return p.play()
    }

    /// The built-in voice: Hindi for hi-IN/mixed, Indian English for en-IN.
    public func speakLocal(_ text: String, language: String?, id: String) {
        stop()
        let u = AVSpeechUtterance(string: text)
        let lang = language == "en-IN" ? "en-IN" : "hi-IN"
        u.voice = AVSpeechSynthesisVoice(language: lang) ?? AVSpeechSynthesisVoice(language: "en-US")
        currentID = id
        synth.speak(u)
    }

    public func earcon(_ kind: String) {
        guard let data = earcons[kind] ?? earcons["error"], let p = try? AVAudioPlayer(data: data) else { return }
        earconPlayers.removeAll { !$0.isPlaying }
        earconPlayers.append(p)
        p.play()
    }

    /// Barge-in: stop speech now.
    public func stop() {
        let id = currentID
        let was = isSpeaking
        player?.stop()
        player = nil
        if synth.isSpeaking { synth.stopSpeaking(at: .immediate) }
        currentID = nil
        if was, let id { onFinish?(id, .stopped) }
    }

    fileprivate func finished(_ stopped: Bool) {
        guard let id = currentID else { return }
        currentID = nil
        player = nil
        onFinish?(id, stopped ? .stopped : .done)
    }
}

extension SpeechOutput: AVAudioPlayerDelegate {
    public nonisolated func audioPlayerDidFinishPlaying(_ player: AVAudioPlayer, successfully flag: Bool) {
        Task { @MainActor in self.finished(!flag) }
    }
}

extension SpeechOutput: AVSpeechSynthesizerDelegate {
    public nonisolated func speechSynthesizer(_ s: AVSpeechSynthesizer, didFinish utterance: AVSpeechUtterance) {
        Task { @MainActor in self.finished(false) }
    }
}
